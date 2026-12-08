"""The MCP server project: protocol, auth, the tools over the agent's data API, and the platform's own MCP client."""
import pytest

pytestmark = pytest.mark.integration

AUTH = {"Authorization": "Bearer test-mcp-token", "Accept": "application/json, text/event-stream"}


def rpc(c, method, params=None, mid=1, headers=None):
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}, headers={**AUTH, **(headers or {})})
    assert r.status_code == 200, r.text
    return r.json()


def call(c, name, arguments=None, headers=None):
    return rpc(c, "tools/call", {"name": name, "arguments": arguments or {}}, headers=headers)["result"]


def test_health_needs_no_token(mcp_http):
    r = mcp_http.get("/health")
    assert r.status_code == 200 and r.json()["datasets"] > 10


def test_requests_without_the_token_or_from_an_unknown_host_are_refused(mcp_http):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    assert mcp_http.post("/mcp", json=body, headers={"Accept": AUTH["Accept"]}).status_code == 401
    assert mcp_http.post("/mcp", json=body, headers={**AUTH, "Authorization": "Bearer nope"}).status_code == 401
    assert mcp_http.post("/mcp", json=body, headers={**AUTH, "Host": "evil.example"}).status_code in (403, 421)


def test_handshake_and_tool_list(mcp_http):
    init = rpc(mcp_http, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})["result"]
    assert init["serverInfo"]["name"] == "secforce-data" and "tools" in init["capabilities"] and "run_sql" in init["instructions"]
    tools = {t["name"]: t for t in rpc(mcp_http, "tools/list")["result"]["tools"]}
    assert {"list_datasets", "describe_dataset", "query_dataset", "query_vulnerability", "query_server", "list_metrics",
            "describe_metric", "retrieve_metric", "run_sql"} <= set(tools)
    schema = tools["query_vulnerability"]["inputSchema"]
    props = schema["properties"]
    assert props["fields"]["items"] == {"$ref": "#/$defs/field"}
    assert {"severity", "application.business_unit"} <= set(schema["$defs"]["field"]["enum"])
    assert "overdue" in props["conditions"]["items"]["enum"] and "server" in props["related"]["items"]["properties"]["dataset"]["enum"]
    assert all(t["annotations"]["readOnlyHint"] for t in tools.values())


def test_dataset_tools(mcp_http):
    res = call(mcp_http, "query_vulnerability", {"output": "count", "filters": {"severity": "critical"}})
    assert not res.get("isError") and res["structuredContent"]["value"] > 0 and '"value"' in res["content"][0]["text"]
    agg = call(mcp_http, "query_dataset", {"dataset": "vulnerability", "output": "pivot", "rows": ["application.criticality"], "columns": "severity"})
    assert agg["structuredContent"]["pivot"]["column_values"]
    d = call(mcp_http, "describe_dataset", {"dataset": "server"})["structuredContent"]
    assert any(f["name"] == "environment" and f.get("values") for f in d["fields"])
    assert any(x["dataset"] == "vulnerability" for x in call(mcp_http, "list_datasets")["structuredContent"]["datasets"])


def test_refusals_come_back_as_tool_errors_with_the_reason(mcp_http):
    bad = call(mcp_http, "query_vulnerability", {"filters": {"sevrity": "x"}})
    assert bad["isError"] and "no field 'sevrity'" in bad["content"][0]["text"]
    assert call(mcp_http, "query_dataset", {"dataset": "../admin"})["isError"]
    assert call(mcp_http, "no_such_tool")["isError"]


def test_metric_tools(mcp_http):
    metrics = call(mcp_http, "list_metrics")["structuredContent"]["metrics"]
    key = metrics[0]["metric"]
    assert call(mcp_http, "describe_metric", {"metric": key})["structuredContent"]["key"] == key
    v = call(mcp_http, "retrieve_metric", {"metric": key, "output": "value"})
    assert not v.get("isError") and "value" in v["structuredContent"]


def test_sql_is_the_last_resort(mcp_http):
    assert "reason" in call(mcp_http, "run_sql", {"sql": "SELECT 1 AS x FROM secdata.servers", "reason": ""})["content"][0]["text"]
    assert call(mcp_http, "run_sql", {"sql": "DELETE FROM secdata.servers", "reason": "testing the validator here"})["isError"]
    ok = call(mcp_http, "run_sql", {"sql": "SELECT s.environment, COUNT(*) AS n FROM secdata.servers s GROUP BY s.environment",
                                    "reason": "needs a window function the dataset tools cannot express"})
    assert not ok.get("isError") and ok["structuredContent"]["last_resort"] is True


def test_the_role_header_applies_that_roles_policy(mcp_http, monkeypatch):
    from secforce_mcp import agent_api

    seen = []
    real = agent_api._call

    def spy(method, path, *, role=None, **kw):
        seen.append(role)
        return real(method, path, role=role, **kw)

    monkeypatch.setattr(agent_api, "_call", spy)
    call(mcp_http, "query_server", {"output": "count"}, headers={"X-SecForce-Role": "auditor"})
    assert seen == ["auditor"]


def test_platform_mcp_client_can_use_this_server(mcp_http, monkeypatch):
    """The metric service's MCP connector can source a metric from this server."""
    import httpx

    from secforce_shared.data_access import connectors

    class Open:  # the connector opens its own client; hand it the running test client without restarting the app
        def __enter__(self):
            return mcp_http

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(httpx, "Client", lambda **kw: Open())
    monkeypatch.setenv("SECFORCE_MCP_TOKEN", "test-mcp-token")
    data, record = connectors.mcp_call({"key": "secforce-mcp", "provider": "mcp", "url": "http://testserver/mcp", "read_only": True,
                                        "auth": {"type": "bearer", "env": "SECFORCE_MCP_TOKEN"}},
                                       tool="query_server", arguments={"output": "aggregate", "group_by": ["environment"]})
    assert record["kind"] == "mcp" and data["output"] == "aggregate" and data["rows"]
