# Data service project (MCP server)

Governed access to SecForce's security data for any MCP client (Claude, IDE agents, other services), so callers ask
for data with typed parameters instead of writing SQL.

| | Path | Runs on |
|---|---|---|
| MCP (official MCP Python SDK, Streamable HTTP) | `mcp-server/secforce_mcp/server.py` | http://localhost:8004/mcp |
| Internal REST for the platform's services (the agent) | `mcp-server/secforce_mcp/rest.py` | http://localhost:8004/v1/... (`X-Internal-Token`) |
| Health | | http://localhost:8004/health |

The data tools live here, not in the agent. The service connects to the database: ontology, policies and metric
definitions come from the metadata tables, and the security data is read through the read-only analytics connection of
the governed `QueryExecutor` (validated, allowlisted, row-capped, logged). The query engine lives here
(`secforce_mcp/engine/`), and the agent reads every record through this service, its record lists and drill-downs
included (`/v1/records/select`, `/v1/records/anchors`, `/v1/records/hops`), and every other query the agent runs
(`/v1/sql/execute`: validated again here and run on the read-only role; the agent has no analytics connection). The request
format is documented in [docs/dataset-queries.md](../docs/dataset-queries.md).

## Tools

| Tool | What it does |
|---|---|
| `list_datasets` | The datasets (ontology entities) the role can query |
| `describe_dataset` | Fields (type, operators, known values), referenced datasets (`<dataset>.<field>`), related datasets, named conditions, outputs and measures |
| `query_<dataset>` | One per dataset, its fields and conditions enumerated in the input schema: `table` (paged records), `count`, `aggregate` (group_by + measures) or `pivot` |
| `query_dataset` | The same with `dataset` as an argument |
| `list_metrics`, `describe_metric`, `retrieve_metric` | The metric service: value, breakdown, trend or raw records of a governed metric |
| `list_relationships` | How datasets relate: meaning, cardinality, direction and join keys (filter by dataset or name one) |
| `find_path` | The ways two datasets connect, shortest first, e.g. `security_incident → asset → server → vulnerability` |
| `resolve_terms` | What the words of a question refer to: datasets, fields, glossary terms with definitions, metrics, named conditions |
| `find_records` | Records a text names by display name or id (`Advisor API` → application `APP024`), to use in `ids` or `related` |
| `related_records` | Records of a target dataset linked to given records (the servers of `APP024`), as a table, count, aggregate or pivot |
| `run_sql` | **Last resort**: one validated read-only SELECT, `reason` required, 200 rows, restricted columns masked, refused for roles whose policy blocks ad-hoc SQL |

Order of preference, also given to clients in the server's instructions: a metric, then a dataset query, then SQL.
Every tool is read-only, the ontology tools included: they only show what the role's policy lets it read (a path never
goes through a denied dataset, a restricted name is never matched), and ontology changes stay in the admin Studio's
draft, review and publish flow. Results come as structured content plus JSON text (first 50 rows).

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
| `DATABASE_URL`, `ANALYTICS_DATABASE_URL` | see `.env.example` | Metadata (read/write role) and security data (read-only role) |
| `INTERNAL_API_TOKEN` | | Required as `X-Internal-Token` on the internal REST API |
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

The tests run the service in-process against the test database: the query engine checked against hand-written SQL,
policy, last-resort SQL, the internal REST API, MCP protocol and auth, every tool, refusals as tool errors, the role
header, and the platform's own MCP connector calling the server. The agent's tests call it in-process too.
