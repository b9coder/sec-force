"""Dataset query interface: typed queries over every ontology dataset (table, count, aggregate, pivot), its MCP server,
and the agent preferring a dataset query over generated SQL."""
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from secforce_agent.datasets import catalog
from secforce_agent.datasets import query as dq
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.ontology.service import OntologyService
from secforce_shared.studio import policies
from secforce_shared.testing import AS_OF

pytestmark = pytest.mark.integration


@pytest.fixture
def env(db):
    return OntologyService(db), QueryExecutor(db, max_rows=20000), deepcopy(policies.BASELINE)


def _sql(ex, sql):
    return ex.run(sql, {}, purpose="test check", max_rows=1000).rows


def run(env, **req):
    onto, ex, pol = env
    return dq.run(onto, ex, req, policy=pol, as_of=AS_OF)


def test_describe_lists_fields_values_references_and_conditions(env):
    onto, ex, pol = env
    d = catalog.describe(onto, pol, "vulnerability", ex)
    f = {x["name"]: x for x in d["fields"]}
    assert f["severity"]["type"] == "string" and set(f["severity"]["values"]) == {"critical", "high", "medium", "low"}
    assert f["cvss_score"]["type"] == "number" and "between" in f["cvss_score"]["operators"]
    assert f["detected_at"]["type"] == "time" and "month" in f["detected_at"]["buckets"]
    assert {r["dataset"] for r in d["references"]} >= {"application", "server"}
    assert {"server", "application"} <= {r["dataset"] for r in d["related"]}
    assert {"overdue", "recurring"} <= {c["name"] for c in d["conditions"]}


def test_count_and_filters_reconcile_with_the_table(env):
    onto, ex, _ = env
    n = run(env, dataset="vulnerability", output="count", filters={"severity": "critical", "status": "open"})["value"]
    want = _sql(ex, "SELECT COUNT(*) AS n FROM secdata.vulnerabilities WHERE severity = 'critical' AND status = 'open'")[0]["n"]
    assert n == want > 0
    n2 = run(env, dataset="vulnerability", output="count", filters=[{"field": "cvss_score", "op": "between", "value": [9, 10]},
                                                                      {"field": "remediated_at", "op": "is_null", "value": True}])["value"]
    assert n2 == _sql(ex, "SELECT COUNT(*) AS n FROM secdata.vulnerabilities WHERE cvss_score BETWEEN 9 AND 10 AND remediated_at IS NULL")[0]["n"]


def test_aggregate_by_a_referenced_field_with_filtered_and_duration_measures(env):
    onto, ex, _ = env
    out = run(env, dataset="vulnerability", output="aggregate", group_by=["application.business_unit"],
              filters={"severity": ["critical", "high"]},
              measures=[{"fn": "count"}, {"fn": "count", "filters": [{"field": "remediated_at", "op": "is_null", "value": True}], "as": "open"},
                        {"fn": "median", "field": "remediated_at", "since": "detected_at", "as": "median_days_to_fix"}])
    assert out["columns"] == ["application_business_unit", "count", "open", "median_days_to_fix"]
    want = {r["bu"]: r for r in _sql(ex, "SELECT a.business_unit AS bu, COUNT(*) AS n, COUNT(*) FILTER (WHERE v.remediated_at IS NULL) AS open "
                                         "FROM secdata.vulnerabilities v LEFT JOIN secdata.applications a ON a.application_id = v.application_id "
                                         "WHERE v.severity IN ('critical', 'high') GROUP BY a.business_unit")}
    assert {r["application_business_unit"]: (r["count"], r["open"]) for r in out["rows"]} == {k: (v["n"], v["open"]) for k, v in want.items()}
    counts = [r["count"] for r in out["rows"]]
    assert counts == sorted(counts, reverse=True)  # default: largest first
    assert all(r["median_days_to_fix"] is None or r["median_days_to_fix"] > 0 for r in out["rows"])


def test_pivot_cells_add_up_to_the_count(env):
    out = run(env, dataset="vulnerability", output="pivot", rows=["application.criticality"], columns="severity")
    assert out["pivot"]["column_values"] and set(out["pivot"]["column_values"]) <= {"critical", "high", "medium", "low", ""}
    total = sum(v or 0 for r in out["rows"] for k, v in r.items() if k in out["pivot"]["column_values"])
    assert total == run(env, dataset="vulnerability", output="count")["value"]


def test_time_buckets_and_relative_windows_use_the_as_of_date(env):
    out = run(env, dataset="vulnerability", output="aggregate", group_by=[{"field": "detected_at", "bucket": "month"}],
              filters=[{"field": "detected_at", "op": "last_days", "value": 90}])
    months = [r["detected_at_month"] for r in out["rows"]]
    assert months == sorted(months) and 3 <= len(months) <= 4
    assert sum(r["count"] for r in out["rows"]) == run(env, dataset="vulnerability", output="count", conditions=[],
                                                       filters=[{"field": "detected_at", "op": "last_days", "value": 90}])["value"]


def test_table_pages_through_records_related_through_relationships(env):
    onto, ex, _ = env
    req = {"dataset": "vulnerability", "related": [{"dataset": "server", "filters": {"environment": "production"}}], "conditions": ["overdue"],
           "fields": ["vulnerability_id", "severity", "server.environment", "sla_due_at"], "sort": ["-cvss_score"], "page_size": 7}
    p1 = run(env, **req)
    p2 = run(env, **{**req, "page": 2})
    assert p1["columns"] == ["vulnerability_id", "severity", "server_environment", "sla_due_at"]
    assert len(p1["rows"]) == 7 and p1["pagination"]["total"] > 14 and p1["pagination"]["has_more"]
    assert not {r["vulnerability_id"] for r in p1["rows"]} & {r["vulnerability_id"] for r in p2["rows"]}
    assert {r["server_environment"] for r in p1["rows"] + p2["rows"]} == {"production"}
    assert "past due" in p1["explanation"] and "servers (environment = production)" in p1["explanation"]
    assert p1["record_ids"] == [r["vulnerability_id"] for r in p1["rows"]]


def test_related_through_several_hops_and_ids_agrees_with_the_count(env):
    agg = run(env, dataset="security_alert", output="aggregate", group_by=["severity"], related=[{"dataset": "application", "ids": ["APP024"]}])
    n = run(env, dataset="security_alert", output="count", related=[{"dataset": "application", "ids": ["APP024"]}])["value"]
    assert agg["hops"] and sum(r["count"] for r in agg["rows"]) == n > 0


def test_ids_restrict_to_a_record_selection(env):
    out = run(env, dataset="vulnerability", ids=["VUL00098", "VUL00189", "NOPE"], fields=["vulnerability_id"])
    assert sorted(r["vulnerability_id"] for r in out["rows"]) == ["VUL00098", "VUL00189"]


@pytest.mark.parametrize("req, words", [
    ({"dataset": "vulnerabilitee"}, "unknown dataset"),
    ({"dataset": "vulnerability", "filters": {"sevrity": "critical"}}, "no field 'sevrity'"),
    ({"dataset": "vulnerability", "filters": [{"field": "severity", "op": "gt", "value": "x"}]}, "operator 'gt' is not allowed"),
    ({"dataset": "vulnerability", "filters": [{"field": "cvss_score", "op": "gte", "value": "high"}]}, "not a valid value"),
    ({"dataset": "vulnerability", "filters": {"team.name": "x"}}, "does not reference dataset 'team'"),
    ({"dataset": "vulnerability", "output": "aggregate", "measures": [{"fn": "avg", "field": "severity"}]}, "needs a number field"),
    ({"dataset": "vulnerability", "output": "aggregate", "group_by": ["severity"], "sort": ["-nope"]}, "sort by an output column"),
    ({"dataset": "vulnerability", "output": "pivot", "rows": ["severity"]}, "needs `columns`"),
    ({"dataset": "vulnerability", "output": "pivot", "rows": ["severity"], "columns": "cve_id"}, "too many to pivot"),
    ({"dataset": "vulnerability", "conditions": ["sideways"]}, "condition 'sideways' does not apply"),
    ({"dataset": "vulnerability", "related": [{"dataset": "server"}]}, "needs filters or ids"),
])
def test_requests_that_do_not_fit_are_refused_with_a_reason(env, req, words):
    with pytest.raises(dq.DatasetQueryError, match=words):
        run(env, **req)


def test_policy_hides_denied_datasets_and_fields(env):
    onto, ex, pol = env
    pol.update(denied_entities=["third_party"], denied_attributes=["vulnerability.cvss_score"])
    assert "third_party" not in {d["dataset"] for d in catalog.list_datasets(onto, pol)}
    with pytest.raises(dq.DatasetQueryError, match="unknown dataset"):
        run(env, dataset="third_party", output="count")
    with pytest.raises(dq.DatasetQueryError, match="policy restricts vulnerability.cvss_score"):
        run(env, dataset="vulnerability", output="aggregate", measures=[{"fn": "avg", "field": "cvss_score"}])
    rows = run(env, dataset="vulnerability", page_size=3)
    assert "cvss_score" not in rows["columns"] and rows["rows"]
    assert {"restricted": True} .items() <= next(f for f in catalog.describe(onto, pol, "vulnerability")["fields"] if f["name"] == "cvss_score").items()


# ----------------------------------------------------------------------------- MCP server
@pytest.fixture
def mcp(services):
    c = TestClient(services["agent"], headers={"X-Internal-Token": "test-internal-token"})

    def rpc(method, params=None, mid=1):
        r = c.post("/mcp", json={"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})
        assert r.status_code == 200, r.text
        return r.json()

    rpc.client = c
    return rpc


def test_mcp_handshake_and_tool_list(mcp):
    init = mcp("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})["result"]
    assert init["protocolVersion"] == "2025-06-18" and "tools" in init["capabilities"] and "run_sql" in init["instructions"]
    assert mcp.client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    tools = {t["name"]: t for t in mcp("tools/list")["result"]["tools"]}
    assert {"list_datasets", "describe_dataset", "query_dataset", "query_vulnerability", "retrieve_metric", "run_sql"} <= set(tools)
    schema = tools["query_vulnerability"]["inputSchema"]["properties"]
    assert {"severity", "application.business_unit"} <= set(schema["fields"]["items"]["enum"])
    assert "overdue" in schema["conditions"]["items"]["enum"]
    assert all(t["annotations"]["readOnlyHint"] for t in tools.values())


def test_mcp_dataset_tools_answer_and_explain_errors(mcp):
    res = mcp("tools/call", {"name": "query_vulnerability", "arguments": {"output": "count", "filters": {"severity": "critical"}}})["result"]
    assert not res.get("isError") and res["structuredContent"]["value"] > 0 and '"value"' in res["content"][0]["text"]
    bad = mcp("tools/call", {"name": "query_vulnerability", "arguments": {"filters": {"sevrity": "x"}}})["result"]
    assert bad["isError"] and "no field 'sevrity'" in bad["content"][0]["text"]
    d = mcp("tools/call", {"name": "describe_dataset", "arguments": {"dataset": "server"}})["result"]["structuredContent"]
    assert d["dataset"] == "server" and any(f["name"] == "environment" and f.get("values") for f in d["fields"])


def test_mcp_metric_tools(mcp):
    metrics = mcp("tools/call", {"name": "list_metrics", "arguments": {}})["result"]["structuredContent"]["metrics"]
    assert metrics
    key = metrics[0]["metric"]
    d = mcp("tools/call", {"name": "describe_metric", "arguments": {"metric": key}})["result"]["structuredContent"]
    assert d["metric"] == key and "outputs" in d


def test_mcp_sql_is_the_last_resort(mcp):
    no_reason = mcp("tools/call", {"name": "run_sql", "arguments": {"sql": "SELECT 1 AS x FROM secdata.servers", "reason": ""}})["result"]
    assert no_reason["isError"] and "reason" in no_reason["content"][0]["text"]
    dml = mcp("tools/call", {"name": "run_sql", "arguments": {"sql": "DELETE FROM secdata.servers", "reason": "testing the validator here"}})["result"]
    assert dml["isError"] and "rejected" in dml["content"][0]["text"]
    ok = mcp("tools/call", {"name": "run_sql", "arguments": {
        "sql": "SELECT s.environment, COUNT(*) AS n FROM secdata.servers s GROUP BY s.environment",
        "reason": "needs a window function the dataset tools cannot express"}})["result"]
    assert not ok.get("isError") and ok["structuredContent"]["last_resort"] is True and ok["structuredContent"]["rows"]


def test_mcp_http_endpoint_answers_a_batch_and_rejects_unknown_methods(mcp):
    r = mcp.client.post("/mcp", json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "id": 2, "method": "resources/list"}])
    a, b = r.json()
    assert a["result"] == {} and b["error"]["code"] == -32601


def test_platform_mcp_client_can_call_the_server(services, monkeypatch):
    """The metric service's own MCP connector speaks to this server (so a metric can be sourced from a dataset query)."""
    import httpx

    from secforce_shared.data_access import connectors

    agent = TestClient(services["agent"])
    monkeypatch.setattr(httpx, "Client", lambda **kw: agent)
    monkeypatch.setenv("SECFORCE_MCP_TOKEN", "test-internal-token")
    data, record = connectors.mcp_call({"key": "self", "provider": "mcp", "url": "http://testserver/mcp", "read_only": True,
                                        "auth": {"type": "header", "header": "X-Internal-Token", "env": "SECFORCE_MCP_TOKEN"}},
                                       tool="query_server", arguments={"output": "aggregate", "group_by": ["environment"]})
    assert record["kind"] == "mcp" and data["output"] == "aggregate" and data["rows"]


# ----------------------------------------------------------------------------- the agent prefers a dataset query
def test_agent_fills_in_a_dataset_query_retries_once_and_falls_back_to_sql_only_when_not_expressible(db):
    from types import SimpleNamespace as NS

    from secforce_agent.agents.llm import DatasetFilterIn, DatasetGroupIn, DatasetMeasureIn, DatasetQueryPlan
    from secforce_agent.agents.nodes.core import _dataset_adhoc

    plans = iter([
        DatasetQueryPlan(expressible=True, dataset="vulnerability", output="aggregate", group_by=[DatasetGroupIn(field="scaner")]),
        DatasetQueryPlan(expressible=True, dataset="vulnerability", output="aggregate", group_by=[DatasetGroupIn(field="scanner")],
                         filters=[DatasetFilterIn(field="severity", op="in", value=["critical", "high"])],
                         measures=[DatasetMeasureIn(fn="avg", field="remediated_at", since="detected_at", name="avg_days_to_fix")],
                         sort=["-avg_days_to_fix"], explanation="Mean days to fix per scanner."),
        DatasetQueryPlan(expressible=False, reason="needs a running total"),
    ])
    asks = []

    class LLM:
        is_live = True

        def plan_dataset_query(self, q, ctx):
            asks.append((q, ctx))
            return next(plans)

    rt = {"db": db, "ontology": OntologyService(db), "executor": QueryExecutor(db), "llm": LLM(), "llm_cfg": {}}
    state = {"question": "Which scanners take longest to fix critical and high vulns?", "context": {"role": "analyst"}}
    out, why = _dataset_adhoc(state, rt, state["question"], ["vulnerability"])
    assert why is None and len(asks) == 2 and "no field 'scaner'" in asks[1][0] and "## vulnerability" in asks[0][1]
    a = out["adhoc"]
    assert a["kind"] == "dataset_query" and a["columns"] == ["scanner", "avg_days_to_fix"] and a["request"]["dataset"] == "vulnerability"
    days = [r["avg_days_to_fix"] for r in a["rows"]]
    assert days == sorted(days, reverse=True) and "no SQL written" in out["_summary"]
    out, why = _dataset_adhoc(state, rt, "running total of findings", ["vulnerability"])
    assert out is None and why == "needs a running total"
