# MCP server project

Governed access to SecForce's security data for any MCP client (Claude, IDE agents, other services), so callers ask
for data with typed parameters instead of writing SQL.

| | Path | Runs on |
|---|---|---|
| MCP server (official MCP Python SDK, Streamable HTTP) | `mcp-server/secforce_mcp/server.py` | http://localhost:8004/mcp, health at `/health` |

It has no database connection and no business logic of its own. Every tool calls the agent service's data API
(`/v1/datasets`, `/v1/metrics`, `/v1/sql/run`), where the ontology, the caller's policy and the governed query executor
apply. The request format is documented in [docs/dataset-queries.md](../docs/dataset-queries.md).

## Tools

| Tool | What it does |
|---|---|
| `list_datasets` | The datasets (ontology entities) the role can query |
| `describe_dataset` | Fields (type, operators, known values), referenced datasets (`<dataset>.<field>`), related datasets, named conditions, outputs and measures |
| `query_<dataset>` | One per dataset, its fields and conditions enumerated in the input schema: `table` (paged records), `count`, `aggregate` (group_by + measures) or `pivot` |
| `query_dataset` | The same with `dataset` as an argument |
| `list_metrics`, `describe_metric`, `retrieve_metric` | The metric service: value, breakdown, trend or raw records of a governed metric |
| `run_sql` | **Last resort**: one validated read-only SELECT, `reason` required, 200 rows, restricted columns masked, refused for roles whose policy blocks ad-hoc SQL |

Order of preference, also given to clients in the server's instructions: a metric, then a dataset query, then SQL.
Every tool is read-only. Results come as structured content plus JSON text (first 50 rows).

## Connecting a client

Clients send `Authorization: Bearer <MCP_API_TOKEN>` and may send `X-SecForce-Role: <role>` to query under that role's
policy (default: the baseline policy, or `MCP_DEFAULT_ROLE`).

```bash
claude mcp add --transport http secforce-data http://localhost:8004/mcp --header "Authorization: Bearer secforce-local-mcp-token"
```

The platform itself can use the server as a metric `data_source` (provider `mcp`, `auth: {type: bearer, env: ...}`).

## Settings (environment)

| Variable | Default | Meaning |
|---|---|---|
| `AGENT_API_URL` | `http://localhost:8003` | The agent service |
| `INTERNAL_API_TOKEN` | | Sent to the agent as `X-Internal-Token` |
| `MCP_API_TOKEN` | | Bearer token clients must send; empty turns the check off (local development only, logged as a warning) |
| `MCP_HOST`, `MCP_PORT` | `127.0.0.1`, `8004` | Where `secforce-mcp` listens |
| `MCP_ALLOWED_HOSTS` | `localhost:*,127.0.0.1:*,[::1]:*,mcp-server:*` | Host headers accepted (DNS rebinding protection); `*` accepts any |
| `MCP_SQL_TOOL` | `true` | `false` removes `run_sql` |
| `MCP_PER_DATASET_TOOLS` | `true` | `false` offers only `query_dataset` (fewer tools for clients with a small tool budget) |
| `MCP_DEFAULT_ROLE` | | Role used when a client sends none |
| `MCP_CATALOG_TTL_SECONDS` | `60` | How long the per-role dataset list behind the tool list is cached |

## Run and test

```bash
docker compose -p secforce up -d --build mcp-server     # or scripts/run-dev.sh, or: secforce-mcp
scripts/test.sh mcp
```

The tests run the server and the agent in-process against the test database: protocol and auth, every tool, refusals
as tool errors, the role header, and the platform's own MCP connector calling the server.
