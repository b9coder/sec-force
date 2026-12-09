# Three team projects in one repo

SecForce is split into three projects, each owned by one team, plus a shared layer that all three depend on.
They live in one repository (see `.github/CODEOWNERS`) and share one PostgreSQL database and one migration chain.

| Project | Folder | Runs as | Port (host) | Owner |
|---|---|---|---|---|
| **Chat**: analyst workspace and its API | `chat/web`, `chat/api` | `chat-web` (nginx), `chat-api` (FastAPI, runs the scheduler) | 8080, 8001 | Team 1 |
| **Admin**: admin portal and its API | `admin/web`, `admin/api` | `admin-web` (nginx), `admin-api` (FastAPI) | 8081, 8002 | Team 2 |
| **Agent**: LangGraph agent, analytics, playbooks, sandbox | `agent` | `agent` (FastAPI, internal) | 8003 | Team 3 |
| **Data service**: dataset queries, metrics, last-resort SQL over MCP and internal REST | `mcp-server` | `mcp-server` (MCP SDK + Starlette, reads the DB) | 8004 | Team 3 (proposed) |
| Shared | `shared/python`, `shared/web`, `shared/postgres` | Python package `secforce_shared`, npm package `@secforce/web`, migrations | | All three |

Ports 8000 and 5173 are not used by any service or script (another project uses them).

## Layout

```
secforce/
├─ shared/
│  ├─ python/        secforce_shared: config, db, models, schemas, Alembic migrations, data_access (SQL validator,
│  │                 providers, executor), ontology service, Studio registry/identity/metrics/queries/policies,
│  │                 settings service, prompt service, sample-data generator, metadata contract, agent client
│  ├─ web/           @secforce/web: design system, charts, insights, exploration, prompts components, hooks,
│  │                 API client, types, cross-app links (lib/apps.tsx)
│  ├─ postgres/      init.sql (roles)
│  └─ sample_datasets/
├─ agent/            secforce_agent: agents (graph, nodes, LLM), analytics, exploration, playbooks, sandbox,
│                    service.py (HTTP API), api/plans.py, metadata.py (admin API client), tests
├─ chat/
│  ├─ api/           chat_api: chat + SSE, investigations, plans (approve/reject), Prompt Library, dashboard,
│  │                 exports, jobs, scheduler, email
│  └─ web/           Chat, Security Intelligence, Investigations, Analysis Plans, Scheduled Jobs
├─ admin/
│  ├─ api/           admin_api: ontology, catalog, playbooks, Studio, evaluation, explorer, settings,
│  │                 prompt management, feedback summary, metadata API; domain packs (YAML) and their loader
│  └─ web/           every /admin page
├─ mcp-server/       secforce_mcp: data service (dataset, metric, last-resort SQL tools) over MCP and internal REST;
│                    connects to the database; owns the query engine (secforce_mcp.engine)
├─ tests/e2e/        cross-project API tests (all three apps in-process)
└─ docker-compose.yml
```

## How the projects talk to each other

```
 chat-web :8080 ──nginx──▶ chat-api :8001 ──────────┐ start / resume investigations (SSE),
        │ admin paths          │                     │ plans, domain expansion, graph
        └──────────────▶ admin-api :8002 ◀───────────┤
 admin-web :8081 ─nginx─▶      │  ▲                  ▼
                               │  │ metadata API   agent :8003
                               │  └──────────────── (reads every admin-managed definition over HTTP)
                               └──▶ capability tests, eval runs, glossary tests, sandbox validation
                               ╲            │              ╱
                                ╲───── PostgreSQL (one database, one migration chain) ─────╱
```

* **The agent is its own HTTP service** (`agent/secforce_agent/service.py`). The chat API starts and resumes
  investigations through it and relays its Server-Sent Events to the browser unchanged; the admin API calls it to
  test capabilities, metrics, playbooks and glossary terms and to run evaluation cases. Both use
  `secforce_shared.agent_client`, so call sites keep the signatures they had before the split.
* **Admin-managed metadata reaches the agent only through the admin API.** `GET /internal/metadata/v1/...` serves
  domains, data tables, ontology entities and relationships (with attributes and implementations), capabilities,
  playbooks, published Studio artifacts (glossary, metrics, queries, data sources, policies, output schemas,
  evaluation cases) and settings. The agent's `AdminApiMetadata` caches each response for `METADATA_CACHE_SECONDS`
  (default 5). A guard on the agent's database session raises if agent code selects from a metadata table, so the
  contract can't erode silently. The agent still writes its own run data (investigations, plans, insights, query
  audit). It has no connection to the analytical `secdata` schema: see the data service below.
* **The data service** (`mcp-server`, :8004) owns the dataset query tools. It reads the database itself (metadata
  tables and, through the read-only analytics role, the security data) and serves them over MCP (`/mcp`, bearer token)
  and internal REST (`/v1/...`). **The agent reads security data only through it** (`secforce_shared.data_service_client`,
  `DATA_SERVICE_URL`): dataset queries, record lists and drill-downs (`/v1/records/*`), and every other query it runs
  (capability templates, metric definitions, signals, threat intel, relationship hops, planner value lookups). The
  agent's `QueryExecutor` still validates and logs each query, then its provider is the data service
  (`POST /v1/sql/execute`), which validates it again and runs it on the read-only analytics role. Setting:
  `AGENT_DATA_ACCESS` (`service`, the default; `direct` gives the agent a connection of its own again).
* **Internal calls** (`/v1/*` on the agent, `/internal/*` on the APIs) need the `X-Internal-Token` header matching
  `INTERNAL_API_TOKEN`. nginx never proxies `/internal` or the agent.
* **Routing.** Both web servers route the admin-owned API paths (`/api/domains`, `ontology`, `capabilities`,
  `playbooks`, `studio`, `evaluation`, `explorer`, `settings`, `admin`, `feedback`) to the admin API and everything
  else under `/api` to the chat API, so either UI can call any endpoint. The Vite dev servers proxy the same way.
* **Cross-links.** The chat sidebar's *Admin portal* goes to `:8081/admin`; the admin portal's *Back to analyst
  workspace* goes to `:8080/chat`. Old `/admin/...` and `/catalog/...` addresses on 8080 redirect to 8081.
  Override with `VITE_CHAT_URL` / `VITE_ADMIN_URL`.
* **Database bootstrap.** A one-shot `bootstrap` service applies the migrations, generates sample data on first
  start and loads the domain packs before any API starts.
* **Scheduler** runs only in the chat API. The admin Settings page reads its status from `/internal/scheduler`.

## Rules for each team

* Change only your folder. A change to `shared/` needs review from all three teams (CODEOWNERS).
* A new table or column is a migration in `shared/python/migrations`, never in a project folder.
* The agent must not query metadata tables. Add the field to the metadata API (`admin_api/routers/metadata.py`
  and `secforce_shared/metadata.py`) instead.
* The chat and admin APIs never import `secforce_agent`; they call the agent service.

## Known gaps

* The chat API still reads a few admin-managed tables directly from the database: prompts (Prompt Library),
  policies for CSV exports, and domain and capability names in jobs, the dashboard and the scheduler. Moving these to the metadata API would give the
  admin team full ownership of them.
* Plans are approved in the chat API (it rewrites the chat message) but stored and revised by the agent.
