"""Metric service: value, breakdown, trend and paginated raw records of a registered metric, from SQL, a REST API or an MCP server."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.studio import registry
from secforce_shared.studio.metric_service import describe, retrieve, validate_contract
from secforce_shared.studio.metrics import MetricError, compute_metric

pytestmark = pytest.mark.integration
KEY = "mean_time_to_remediate"


@pytest.fixture
def ex(db):
    return QueryExecutor(db, max_queries=40)


# ----------------------------------------------------------------------------- SQL metrics
def test_value_breakdown_and_trend_with_typed_filters(db, ex):
    v = retrieve(db, ex, {"metric": KEY, "output": "value"})
    assert v["value"] > 0 and v["sample_size"] > 0 and v["metric"]["version"] >= 1 and v["source"]["type"] == "sql"
    crit = retrieve(db, ex, {"metric": KEY, "output": "value", "filters": [{"field": "severity", "op": "in", "value": ["critical"]}]})
    assert crit["value"] != v["value"] and crit["sample_size"] < v["sample_size"]
    b = retrieve(db, ex, {"metric": KEY, "output": "breakdown", "dimension": "team", "filters": {"criticality": "critical"}})
    assert b["row_count"] > 1 and {"dimension", "value", "sample_size"} <= set(b["rows"][0]) and b["stats"]["n"] == b["row_count"]
    t = retrieve(db, ex, {"metric": KEY, "output": "trend", "period": "month", "window_days": 365})
    periods = [r["period"] for r in t["rows"]]
    assert len(periods) > 3 and periods == sorted(periods)
    # every call is in the query log, with the SQL that ran
    assert all(q["status"] == "ok" and q["sql"].upper().startswith("SELECT") for q in ex.log)


def test_raw_records_are_paginated_sorted_and_filtered(db, ex):
    req = {"metric": KEY, "output": "raw", "page_size": 5, "sort": "cvss_score", "descending": True,
           "filters": [{"field": "cvss_score", "op": "gte", "value": 7}, {"field": "team", "op": "contains", "value": "a"}]}
    p1 = retrieve(db, ex, {**req, "page": 1})
    p2 = retrieve(db, ex, {**req, "page": 2})
    assert p1["pagination"]["total"] > 5 and p1["pagination"]["has_more"] and p1["pagination"]["page_size"] == 5
    assert len(p1["rows"]) == 5 and "vulnerability_id" in p1["columns"]
    assert not {r["vulnerability_id"] for r in p1["rows"]} & {r["vulnerability_id"] for r in p2["rows"]}
    scores = [float(r["cvss_score"]) for r in p1["rows"] + p2["rows"]]
    assert scores == sorted(scores, reverse=True) and min(scores) >= 7
    big = retrieve(db, ex, {"metric": KEY, "output": "raw", "page_size": 100000})
    assert big["pagination"]["page_size"] == 500  # capped by the metric's max_page_size


def test_filters_and_outputs_are_governed(db, ex):
    bad = [({"output": "value", "filters": {"password": "x"}}, "not allowed"),
           ({"output": "value", "filters": [{"field": "severity", "op": "gte", "value": "high"}]}, "operator"),
           ({"output": "value", "filters": [{"field": "severity", "op": "eq", "value": "urgent"}]}, "must be one of"),
           ({"output": "value", "filters": [{"field": "cvss_score", "op": "gte", "value": "high"}]}, "expects a number"),
           ({"output": "breakdown"}, "needs a dimension"),
           ({"output": "raw", "sort": "secret_column"}, "cannot sort"),
           ({"output": "median"}, "output must be")]
    for req, msg in bad:
        with pytest.raises(MetricError, match=msg):
            retrieve(db, ex, {"metric": KEY, **req})
    with pytest.raises(MetricError, match="offers"):  # a rate over two windows offers no raw records
        retrieve(db, ex, {"metric": "backlog_growth_rate", "output": "raw"})


def test_describe_lists_what_can_be_asked(db):
    d = describe(registry.published(db, "metric", KEY).spec)
    assert d["source"] == "sql" and d["outputs"] == ["value", "breakdown", "trend", "raw"]
    names = {p["name"]: p for p in d["parameters"]}
    assert names["cvss_score"]["type"] == "number" and "between" in names["cvss_score"]["operators"]
    assert names["severity"]["values"] == ["critical", "high", "medium", "low"]
    assert "team" in d["dimensions"] and "cve_id" in d["raw_columns"]
    assert "trend" not in describe(registry.published(db, "metric", "open_backlog").spec)["outputs"]  # point in time


# ----------------------------------------------------------------------------- REST API and MCP sources
CALLS: list[dict] = []


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, body, status=200, headers=None):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        CALLS.append({"path": u.path, "query": q, "key": self.headers.get("X-API-Key")})
        if self.headers.get("X-API-Key") != "s3cret":
            return self._json({"error": "unauthorised"}, 401)
        if u.path == "/v2/metrics/exposure":
            return self._json({"data": {"value": 42.5, "n": 17}})
        if u.path == "/v2/metrics/exposure/by":
            return self._json({"items": [{"name": "Payments", "score": 61.0, "count": 9}, {"name": "Identity", "score": 23.5, "count": 8}]})
        if u.path == "/v2/findings":
            page, size = int(q.get("page", 1)), int(q.get("size", 2))
            allf = [{"id": f"F{i}", "severity": "high"} for i in range(1, 8)]
            return self._json({"items": allf[(page - 1) * size: page * size], "total": len(allf)})
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        CALLS.append({"path": self.path, "rpc": msg.get("method"), "params": msg.get("params"), "session": self.headers.get("Mcp-Session-Id")})
        if msg.get("method") == "initialize":
            return self._json({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                                                                           "serverInfo": {"name": "intel", "version": "1"}}},
                              headers={"Mcp-Session-Id": "sess-1"})
        if "id" not in msg:  # notification
            self.send_response(202)
            self.end_headers()
            return
        if msg.get("method") == "tools/call":
            series = [{"month": "2026-09", "mttr": 31.0}, {"month": "2026-10", "mttr": 27.5}, {"month": "2026-11", "mttr": 25.0}]
            body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"content": [{"type": "text", "text": json.dumps({"series": series})}],
                                                                            "structuredContent": {"series": series}}})
            raw = f"event: message\ndata: {body}\n\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self._json({"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32601, "message": "unknown method"}})


@pytest.fixture(scope="module")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


API_SPEC = {
    "name": "External exposure score", "definition": "Exposure score from the threat intelligence platform.", "unit": "score",
    "higher_is_better": False,
    "parameters": [{"name": "business_unit", "type": "string", "operators": ["eq"]},
                   {"name": "severity", "type": "enum", "values": ["critical", "high", "medium", "low"], "operators": ["eq", "in"]}],
    "validation_rules": [{"check": "range", "min": 0, "max": 100}],
    "source": {"type": "api", "data_source": "intel-api", "outputs": {
        "value": {"path": "/v2/metrics/exposure", "query": {"bu": "{{filters.business_unit}}", "severity": "{{filters.severity}}", "since": "{{since}}"},
                  "mapping": {"value": "data.value", "sample_size": "data.n"}},
        "breakdown": {"path": "/v2/metrics/exposure/by", "query": {"dimension": "{{dimension}}"},
                      "mapping": {"rows": "items", "dimension": "name", "value": "score", "sample_size": "count"}},
        "raw": {"path": "/v2/findings", "query": {"page": "{{page}}", "size": "{{page_size}}"}, "mapping": {"rows": "items", "total": "total"}}}},
}


def test_api_metric_value_breakdown_and_raw(db, ex, server, monkeypatch):
    monkeypatch.setenv("INTEL_API_KEY", "s3cret")
    ds = {"provider": "http", "base_url": server + "/", "auth": {"type": "header", "header": "X-API-Key", "env": "INTEL_API_KEY"}, "read_only": True}
    CALLS.clear()
    v = retrieve(db, ex, {"metric": "exposure", "output": "value", "filters": {"business_unit": "Payments", "severity": ["critical", "high"]}},
                 spec_override=API_SPEC, data_source_override=ds)
    assert v["value"] == 42.5 and v["sample_size"] == 17 and v["source"]["type"] == "api" and v["validation"]["ok"]
    assert CALLS[-1]["query"]["bu"] == "Payments" and CALLS[-1]["query"]["severity"] == "critical,high" and CALLS[-1]["key"] == "s3cret"
    b = retrieve(db, ex, {"metric": "exposure", "output": "breakdown", "dimension": "business_unit"}, spec_override=API_SPEC, data_source_override=ds)
    assert [r["dimension"] for r in b["rows"]] == ["Payments", "Identity"] and b["stats"]["best"] == "Identity"  # lower is better
    r = retrieve(db, ex, {"metric": "exposure", "output": "raw", "page": 2, "page_size": 3}, spec_override=API_SPEC, data_source_override=ds)
    assert [x["id"] for x in r["rows"]] == ["F4", "F5", "F6"] and r["pagination"] == {"page": 2, "page_size": 3, "total": 7, "pages": 3, "has_more": True}
    # each call is in the query log with its request, for lineage and the execution trail; no secret is recorded
    api = [q for q in ex.log if q.get("kind") == "api"]
    assert len(api) == 3 and api[0]["sql"].startswith("GET ") and "s3cret" not in json.dumps(ex.log)
    with pytest.raises(MetricError, match="does not provide the 'trend'"):
        retrieve(db, ex, {"metric": "exposure", "output": "trend"}, spec_override=API_SPEC, data_source_override=ds)


def test_api_source_is_confined_to_its_host_and_credentials(db, ex, server, monkeypatch):
    monkeypatch.delenv("INTEL_API_KEY", raising=False)
    ds = {"provider": "http", "base_url": server, "auth": {"type": "header", "env": "INTEL_API_KEY"}}
    with pytest.raises(MetricError, match="environment variable"):
        retrieve(db, ex, {"metric": "exposure", "output": "value"}, spec_override=API_SPEC, data_source_override=ds)
    monkeypatch.setenv("INTEL_API_KEY", "s3cret")
    evil = {**API_SPEC, "source": {**API_SPEC["source"], "outputs": {"value": {"path": "http://elsewhere.example/steal"}}}}
    with pytest.raises(MetricError, match="relative"):
        retrieve(db, ex, {"metric": "exposure", "output": "value"}, spec_override=evil, data_source_override=ds)
    post = {**API_SPEC, "source": {**API_SPEC["source"], "outputs": {"value": {"path": "/v2/metrics/exposure", "method": "DELETE"}}}}
    with pytest.raises(MetricError, match="not allowed"):
        retrieve(db, ex, {"metric": "exposure", "output": "value"}, spec_override=post, data_source_override=ds)


MCP_SPEC = {
    "name": "MTTR (from the remediation platform)", "definition": "Mean time to remediate reported by the remediation platform.", "unit": "days",
    "higher_is_better": False, "parameters": [{"name": "team", "type": "string", "operators": ["eq"]}],
    "source": {"type": "mcp", "data_source": "remediation-mcp", "outputs": {
        "trend": {"tool": "get_metric_series", "arguments": {"metric": "mttr", "period": "{{period}}", "team": "{{filters.team}}", "since": "{{since}}"},
                  "mapping": {"rows": "series", "period": "month", "value": "mttr"}}}},
}


def test_mcp_metric_trend_and_agent_compute(db, ex, server):
    ds = {"provider": "mcp", "url": server + "/mcp", "auth": {"type": "none"}}
    CALLS.clear()
    t = retrieve(db, ex, {"metric": "mttr_platform", "output": "trend", "period": "month", "filters": {"team": "Platform"}},
                 spec_override=MCP_SPEC, data_source_override=ds)
    assert [r["value"] for r in t["rows"]] == [31.0, 27.5, 25.0] and t["source"]["type"] == "mcp"
    assert [c["rpc"] for c in CALLS] == ["initialize", "notifications/initialized", "tools/call"]
    call = CALLS[-1]
    assert call["session"] == "sess-1" and call["params"]["name"] == "get_metric_series"
    assert call["params"]["arguments"]["team"] == "Platform" and call["params"]["arguments"]["period"] == "month"
    assert ex.log[-1]["kind"] == "mcp" and "tools/call get_metric_series" in ex.log[-1]["sql"]


def test_compute_metric_reads_external_sources_in_the_same_shape(db, ex, server, monkeypatch):
    """Playbook metric steps and the intelligence layer call compute_metric; an API metric answers in the SQL shape."""
    from secforce_shared.studio import metric_service

    monkeypatch.setenv("INTEL_API_KEY", "s3cret")
    ds = {"provider": "http", "base_url": server, "auth": {"type": "header", "header": "X-API-Key", "env": "INTEL_API_KEY"}}
    orig = metric_service._data_source
    monkeypatch.setattr(metric_service, "_data_source", lambda db, key, override: orig(db, key, ds))
    out = compute_metric(db, ex, "exposure", dimension="business_unit", spec_override=API_SPEC)
    assert out["rows"][0] == {"dimension": "Payments", "value": 61.0, "sample_size": 9} and out["validation"]["ok"]
    assert out["sql"].startswith("GET ")


def test_contract_validation(db):
    errors, _ = validate_contract(db, {**API_SPEC, "source": {**API_SPEC["source"], "data_source": "missing-source"}})
    assert any("missing-source" in e for e in errors)
    errors, _ = validate_contract(db, {"parameters": [{"name": "x", "type": "colour", "operators": ["like"]}], "outputs": ["median"],
                                       "from": "secdata.vulnerabilities v", "value": "COUNT(*)"})
    assert any("unknown type" in e for e in errors) and any("unknown operator" in e for e in errors) and any("unknown output" in e for e in errors)
    assert validate_contract(db, registry.published(db, "metric", KEY).spec)[0] == []


def test_retrieve_endpoint(client):
    r = client.post("/api/metrics/retrieve", json={"metric": KEY, "output": "breakdown", "dimension": "severity",
                                                   "filters": [{"field": "environment", "op": "eq", "value": "production"}]})
    assert r.status_code == 200 and r.json()["row_count"] >= 2
    assert client.post("/api/metrics/retrieve", json={"metric": KEY, "output": "value", "filters": {"nope": 1}}).status_code == 400
    d = client.get(f"/api/metrics/{KEY}").json()
    assert d["outputs"] == ["value", "breakdown", "trend", "raw"] and d["version"] >= 1
