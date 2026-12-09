"""Read-only ontology exploration (secforce_shared.datasets.explore) and the data service's ontology tools and routes."""
from copy import deepcopy

import pytest

from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.datasets import explore
from secforce_shared.datasets import query as dq
from secforce_shared.ontology.service import OntologyService
from secforce_shared.studio import policies
from secforce_shared.testing import AS_OF

AUTH = {"Authorization": "Bearer test-mcp-token", "Accept": "application/json, text/event-stream"}


def rpc(c, method, params=None):
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def call(c, name, arguments=None):
    return rpc(c, "tools/call", {"name": name, "arguments": arguments or {}})["result"]

pytestmark = pytest.mark.integration


@pytest.fixture
def env(admin_db):
    return admin_db, OntologyService(admin_db), QueryExecutor(admin_db, max_rows=20000), deepcopy(policies.BASELINE)


def test_relationships_carry_meaning_and_join_keys(env):
    _, onto, _, pol = env
    rels = explore.relationships(onto, pol, dataset="server")["relationships"]
    hosted = next(r for r in rels if r["relationship"] == "application.hosted_on.server")
    assert hosted["cardinality"] and hosted["executable"] and hosted["join"]["source_key"] and hosted["business_meaning"]
    assert all("server" in (r["source"], r["target"]) for r in rels)
    assert explore.relationships(onto, pol, relationship="application.hosted_on.server")["count"] == 1
    with pytest.raises(explore.ExploreError, match="no relationship"):
        explore.relationships(onto, pol, relationship="nope")


def test_paths_are_shortest_first_and_read_as_a_chain(env):
    _, onto, _, pol = env
    p = explore.paths(onto, pol, "security_incident", "vulnerability")
    assert p["paths"] and p["paths"][0]["datasets"][0] == "security_incident" and p["paths"][0]["datasets"][-1] == "vulnerability"
    assert [x["hops"] for x in p["paths"]] == sorted(x["hops"] for x in p["paths"])
    assert "→" in p["paths"][0]["reads"]
    assert explore.paths(onto, pol, "application", "server", max_hops=1)["paths"][0]["hops"] == 1
    with pytest.raises(explore.ExploreError, match="same dataset"):
        explore.paths(onto, pol, "server", "server")


def test_paths_do_not_go_through_datasets_the_role_cannot_read(env):
    _, onto, _, pol = env
    open_ = explore.paths(onto, pol, "security_incident", "server")["paths"]
    assert any("asset" in p["datasets"] for p in open_)
    pol["denied_entities"] = ["asset"]
    assert not any("asset" in p["datasets"] for p in explore.paths(onto, pol, "security_incident", "server")["paths"])
    with pytest.raises(explore.ExploreError, match="unknown dataset"):
        explore.paths(onto, pol, "asset", "server")


def test_resolve_terms_maps_words_to_datasets_fields_glossary_metrics_and_conditions(env):
    db, onto, _, pol = env
    r = explore.resolve_terms(db, onto, pol, "overdue critical vulns on internet facing apps and mean time to remediate")
    assert {"vulnerability", "application"} <= {d["dataset"] for d in r["datasets"]}
    assert "application.internet_facing" in {f["field"] for f in r["fields"]}
    assert any(c["condition"] == "overdue" and "vulnerability" in c["datasets"] for c in r["conditions"])
    assert r["glossary"] and r["metrics"]
    with pytest.raises(explore.ExploreError):
        explore.resolve_terms(db, onto, pol, "  ")


def test_find_records_by_name_and_by_id(env):
    _, onto, ex, pol = env
    found = {f["dataset"]: f for f in explore.find_records(onto, ex, pol, "what about pro-db-0077 and Advisor API, also APP024")["found"]}
    assert {"id": "APP024", "name": "Advisor API"} in found["application"]["matches"]
    assert found["server"]["matches"][0]["id"] == "SRV0077"
    only = explore.find_records(onto, ex, pol, "pro-db-0077", datasets=["server"])["found"]
    assert [f["dataset"] for f in only] == ["server"]
    assert explore.find_records(onto, ex, pol, "nothing named here")["found"] == []


def test_find_records_does_not_match_on_restricted_names(env):
    _, onto, ex, pol = env
    pol["denied_attributes"] = ["server.hostname"]
    assert "server" not in {f["dataset"] for f in explore.find_records(onto, ex, pol, "pro-db-0077")["found"]}


def test_related_records_agrees_with_a_related_dataset_query(env):
    _, onto, ex, pol = env
    rr = explore.related_records(onto, ex, pol, {"dataset": "application", "ids": ["APP024"], "target": "server",
                                                 "fields": ["server_id", "hostname"]}, as_of=AS_OF)
    same = dq.run(onto, ex, {"dataset": "server", "output": "count", "related": [{"dataset": "application", "ids": ["APP024"]}]},
                  policy=pol, as_of=AS_OF)
    assert rr["pagination"]["total"] == same["value"] > 0 and rr["from"] == {"dataset": "application", "ids": ["APP024"]}
    n = explore.related_records(onto, ex, pol, {"dataset": "application", "ids": "APP024", "target": "vulnerability", "output": "aggregate",
                                                "group_by": ["severity"]}, as_of=AS_OF)
    assert n["rows"] and "severity" in n["columns"]
    with pytest.raises(explore.ExploreError, match="needs `ids`"):
        explore.related_records(onto, ex, pol, {"dataset": "application", "target": "server"})


# ----------------------------------------------------------------------------- MCP tools and REST routes
def test_ontology_tools_over_mcp(mcp_http):
    tools = {t["name"]: t for t in rpc(mcp_http, "tools/list")["result"]["tools"]}
    assert {"list_relationships", "find_path", "resolve_terms", "find_records", "related_records"} <= set(tools)
    assert tools["related_records"]["inputSchema"]["required"] == ["dataset", "ids", "target"]
    assert call(mcp_http, "list_relationships", {"dataset": "server"})["structuredContent"]["count"] > 0
    assert call(mcp_http, "find_path", {"source": "security_incident", "target": "vulnerability"})["structuredContent"]["paths"]
    assert call(mcp_http, "resolve_terms", {"text": "critical vulns"})["structuredContent"]["datasets"]
    f = call(mcp_http, "find_records", {"text": "Advisor API"})["structuredContent"]["found"]
    assert f[0]["matches"][0]["id"] == "APP024"
    rr = call(mcp_http, "related_records", {"dataset": "application", "ids": ["APP024"], "target": "server", "output": "count"})
    assert not rr.get("isError") and rr["structuredContent"]["value"] > 0
    bad = call(mcp_http, "find_path", {"source": "server", "target": "no_such"})
    assert bad["isError"] and "unknown dataset" in bad["content"][0]["text"]


def test_ontology_rest_routes(mcp_http):
    h = {"X-Internal-Token": "test-internal-token"}
    assert mcp_http.get("/v1/ontology/relationships", params={"dataset": "server"}, headers=h).json()["count"] > 0
    assert mcp_http.get("/v1/ontology/path", params={"source": "application", "target": "server"}, headers=h).json()["paths"]
    assert mcp_http.get("/v1/ontology/path", params={"source": "application", "target": "server", "max_hops": "x"}, headers=h).status_code == 400
    assert mcp_http.post("/v1/ontology/resolve", json={"text": "critical vulns"}, headers=h).json()["datasets"]
    assert mcp_http.post("/v1/ontology/records", json={"text": "pro-db-0077"}, headers=h).json()["found"]
    r = mcp_http.post("/v1/ontology/related", json={"dataset": "application", "ids": ["APP024"], "target": "server", "output": "count"}, headers=h)
    assert r.status_code == 200 and r.json()["value"] > 0
    assert mcp_http.get("/v1/ontology/relationships").status_code == 401
