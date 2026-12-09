"""The dataset query engine (secforce_mcp.engine) and the data service's internal REST API: typed queries over
every ontology dataset (table, count, aggregate, pivot), policy, and last-resort SQL."""
from copy import deepcopy

import pytest

from secforce_mcp.engine import catalog
from secforce_mcp.engine import query as dq
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.ontology.service import OntologyService
from secforce_shared.studio import policies
from secforce_shared.testing import AS_OF

pytestmark = pytest.mark.integration


@pytest.fixture
def env(admin_db):
    db = admin_db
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


# ----------------------------------------------------------------------------- internal REST API (what the agent calls)
@pytest.fixture
def api(mcp_http):
    mcp_http.headers["X-Internal-Token"] = "test-internal-token"
    yield mcp_http
    mcp_http.headers.pop("X-Internal-Token", None)


def test_rest_lists_describes_and_queries_datasets(api):
    detail = api.get("/v1/datasets", params={"detail": True}).json()["datasets"]
    v = next(d for d in detail if d["dataset"] == "vulnerability")
    assert {"severity", "cvss_score"} <= {f["name"] for f in v["fields"]} and not any(f.get("values") for f in v["fields"])
    assert any(f.get("values") for f in api.get("/v1/datasets/server").json()["fields"])
    r = api.post("/v1/datasets/vulnerability/query", json={"output": "count", "filters": {"severity": "critical"}})
    assert r.status_code == 200 and r.json()["value"] > 0
    bad = api.post("/v1/datasets/vulnerability/query", json={"filters": {"sevrity": "x"}})
    assert bad.status_code == 400 and "no field 'sevrity'" in bad.json()["detail"]


def test_rest_lists_metrics(api):
    metrics = api.get("/v1/metrics").json()["metrics"]
    assert metrics and {"metric", "name", "unit"} <= set(metrics[0])


def test_sql_is_the_last_resort(api):
    no_reason = api.post("/v1/sql/run", json={"sql": "SELECT 1 AS x FROM secdata.servers"})
    assert no_reason.status_code == 400 and "reason" in no_reason.json()["detail"]
    dml = api.post("/v1/sql/run", json={"sql": "DELETE FROM secdata.servers", "reason": "testing the validator here"})
    assert dml.status_code == 400 and "rejected" in dml.json()["detail"]
    ok = api.post("/v1/sql/run", json={"sql": "SELECT s.environment, COUNT(*) AS n FROM secdata.servers s GROUP BY s.environment",
                                       "reason": "needs a window function the dataset tools cannot express", "caller": "test"}).json()
    assert ok["last_resort"] is True and ok["rows"]


def test_sql_respects_the_roles_policy(env):
    from secforce_mcp.engine import sql as last_resort

    onto, ex, pol = env
    with pytest.raises(last_resort.SQLRefused, match="does not allow ad-hoc SQL"):
        last_resort.run(onto, ex, {**pol, "allow_adhoc_sql": False}, "SELECT 1 AS x FROM secdata.servers", "a long enough reason")
    with pytest.raises(last_resort.SQLRefused, match="denies reading server"):
        last_resort.run(onto, ex, {**pol, "denied_entities": ["server"]}, "SELECT s.server_id FROM secdata.servers s", "a long enough reason")
    out = last_resort.run(onto, ex, {**pol, "denied_attributes": ["vulnerability.cvss_score"]},
                          "SELECT v.vulnerability_id, v.cvss_score FROM secdata.vulnerabilities v LIMIT 3", "a long enough reason")
    assert out["masked_columns"] == ["cvss_score"] and {r["cvss_score"] for r in out["rows"]} == {"•••"}


def test_rest_needs_the_internal_token(mcp_http):
    assert mcp_http.get("/v1/datasets").status_code == 401
    assert mcp_http.get("/v1/datasets", headers={"X-Internal-Token": "nope"}).status_code == 401


# ----------------------------------------------------------------------------- the agent's data requests and drill-downs
def test_records_select_runs_a_selection_and_returns_its_queries(api):
    spec = {"target": "server", "filters": [], "conditions": [], "segments": [],
            "anchor": {"entity": "application", "ids": ["APP024"], "names": ["Advisor API"],
                       "path": [{"relationship": "application.hosted_on.server", "forward": True}]}}
    r = api.post("/v1/records/select", json={"spec": spec}).json()
    assert r["entity"] == "server" and r["rows"] and r["row_count"] == len(r["rows"]) and r["hops"]
    assert any("secdata.servers" in q["tables"] for q in r["queries"]) and "ANY(:ids)" in r["sql"]


def test_records_select_policy_can_narrow_never_widen(api):
    spec = {"target": "vulnerability", "filters": [{"column": "severity", "values": ["critical"]}]}
    masked = api.post("/v1/records/select", json={"spec": spec, "policy": {"denied_attributes": ["vulnerability.cvss_score"]}}).json()
    assert masked["rows"] and all(row["cvss_score"] == "•••" for row in masked["rows"])
    denied = api.post("/v1/records/select", json={"spec": spec, "policy": {"denied_entities": ["vulnerability"]}})
    assert denied.status_code == 400 and denied.json()["kind"] == "permission"
    widened = api.post("/v1/records/select", json={"spec": spec, "policy": {"max_rows": 10 ** 9}}).json()
    assert widened["row_cap"] <= 5000
    unknown = api.post("/v1/records/select", json={"spec": {"target": "nope"}})
    assert unknown.status_code == 400 and unknown.json()["kind"] == "lookup"


def test_records_anchors_and_hops(api):
    a = api.post("/v1/records/anchors", json={"text": "servers of Advisor API", "candidates": {"application": 1, "server": 0}}).json()
    assert a["anchors"][0]["entity"] == "application" and "APP024" in a["anchors"][0]["ids"] and a["queries"]
    h = api.post("/v1/records/hops", json={"path": [{"relationship": "application.hosted_on.server", "forward": True}], "ids": ["APP024"]}).json()
    assert h["ids"] and h["hops"][0]["relationship"] == "application.hosted_on.server"
    bad = api.post("/v1/records/hops", json={"path": [{"relationship": "nope", "forward": True}], "ids": ["APP024"]})
    assert bad.status_code == 400 and bad.json()["kind"] == "lookup"


# ----------------------------------------------------------------------------- the agent's governed executor, remote
def test_execute_runs_validated_read_only_sql_with_typed_parameters(api):
    r = api.post("/v1/sql/execute", json={"sql": "SELECT COUNT(*) AS n FROM secdata.vulnerabilities v WHERE v.detected_at >= :since",
                                          "params": {"since": {"$type": "date", "value": "2024-01-01"}}, "max_rows": 5})
    assert r.status_code == 200 and r.json()["rows"][0]["n"] > 0
    big = api.post("/v1/sql/execute", json={"sql": "SELECT s.server_id FROM secdata.servers s", "max_rows": 10 ** 9}).json()
    assert big["row_count"] <= 50000
    bad = api.post("/v1/sql/execute", json={"sql": "DELETE FROM secdata.servers"})
    assert bad.status_code == 400 and bad.json()["kind"] == "rejected"
    err = api.post("/v1/sql/execute", json={"sql": "SELECT 1 / (COUNT(*) - COUNT(*)) AS x FROM secdata.servers s"})
    assert err.status_code == 400 and err.json()["kind"] == "error"
    assert api.post("/v1/sql/execute", json={"sql": "SELECT 1", "params": {"x": {"$type": "bogus"}}}).status_code == 400


def test_tables_lists_only_the_security_data_schema(api):
    t = api.get("/v1/sql/tables", params={"schema": "secdata"}).json()["tables"]
    assert "secdata.servers" in t and any(c["name"] == "hostname" for c in t["secdata.servers"])
    assert api.get("/v1/sql/tables", params={"schema": "public"}).status_code == 400
