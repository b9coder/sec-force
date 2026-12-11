# SecForce: Agentic Information Security Intelligence Platform

SecForce turns Vulnerability Management, SOC and Third-Party Risk data into evidence-backed security intelligence. Analysts ask questions in plain language; a LangGraph agent maps them to a configurable **ontology**, selects governed **analytical capabilities**, runs their **playbooks** through a read-only query layer, compares results against baselines, and returns prioritised findings with the SQL, relationships and evidence behind them. The same analyses run on a schedule and arrive as HTML email reports.

* **Frontend:** React 19, TypeScript, Vite, Tailwind, shadcn-style components (Radix), Lucide, React Router, TanStack Query, Recharts, React Flow
* **Backend:** Python 3.12+, FastAPI, Pydantic, SQLAlchemy 2, PostgreSQL, Alembic, sqlglot, Pandas, httpx
* **Agent:** LangGraph and LangChain, with Anthropic Claude, OpenAI, OpenRouter or a deterministic local model
* **Jobs:** APScheduler, Jinja HTML email, SMTP or a dev outbox

The code is three projects in one repo, each owned by a team: **chat** (analyst workspace and its API), **admin** (admin portal and its API) and **agent** (the agent service). They share one database and a `shared/` layer. See [docs/project-split.md](docs/project-split.md).

## Quick start

### Docker

```bash
cp .env.example .env            # optional: add OPENROUTER_API_KEY, ANTHROPIC_API_KEY or OPENAI_API_KEY
docker compose -p secforce up --build -d
```

| | |
|---|---|
| Analyst workspace (chat) | http://localhost:8080 |
| Admin portal | http://localhost:8081/admin |
| Chat API docs | http://localhost:8001/docs |
| Admin API docs | http://localhost:8002/docs |
| Agent service docs (internal) | http://localhost:8003/docs |
| Mailpit (SMTP sink, used when `EMAIL_MODE=smtp`) | http://localhost:8025 |

On first start a one-shot `bootstrap` service migrates the database, generates the deterministic sample datasets (seed 42, anchored to today) and loads the domain packs; the APIs start after it.

### Local development

Requirements: PostgreSQL 14+, Python 3.12+, Node 20+.

```bash
scripts/dev-setup.sh     # roles + database, one .venv for all projects, migrations, sample data, domain packs, npm install
scripts/run-dev.sh       # chat API :8001, admin API :8002, agent :8003, chat UI :5180, admin UI :5181/admin
scripts/test.sh          # every project's pytest + type check and vitest (scripts/test.sh agent runs one)
scripts/seed.sh          # regenerate sample data (SEED_AS_OF=YYYY-MM-DD for a fixed date)
```

### Using OpenRouter

Put your key in `.env` (never in code or the UI). With only this key set, `LLM_PROVIDER=auto` picks OpenRouter:

```bash
OPENROUTER_API_KEY=sk-or-...
LLM_PROVIDER=openrouter                 # optional; auto also works when it is the only key
LLM_MODEL=                              # optional; default ~anthropic/claude-sonnet-latest
```

Any OpenRouter model id works in `LLM_MODEL` or under Settings, LLM, model (for example `anthropic/claude-sonnet-4.6` or `openai/gpt-4.1`). Pick a model that supports tool calling: intent parsing and SQL generation use it for structured output. Restart the agent service after changing `.env`. The sidebar then shows `openrouter`, and Settings shows `OPENROUTER_API_KEY set` without revealing the value.

### Without API keys

Everything works offline. With no `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`, the agent uses a deterministic local model for intent parsing, narratives and hypotheses. All analytics are computed from data in either case, and the sidebar and Settings page show which model is in use. Emails default to **dev mode**: each message is stored in the outbox (Scheduled Jobs, then Email outbox) and written to the chat API's outbox folder (`data/email_outbox/*.eml`). Set `EMAIL_MODE=smtp` plus the `SMTP_*` variables to deliver.

### Enterprise package repositories (Artifactory, Nexus)

`docker compose build` uses the public PyPI, npm registry and Docker Hub images unless `.env` names mirrors (all
optional; see `.env.example`, "Package repositories"):

| Setting | Used for |
|---|---|
| `PYPI_INDEX_URL`, `PYPI_EXTRA_INDEX_URL`, `PYPI_TRUSTED_HOST` | pip in the four Python images (written to `/etc/pip.conf`) |
| `docker/wheels/*.whl`, `PYPI_NO_INDEX` | wheels you only have as files (e.g. SQLAlchemy), installed first; `true` = only from that folder |
| `NPM_REGISTRY` | `npm ci` in the two web images (lockfile URLs are rewritten to it) |
| `PYTHON_IMAGE`, `NODE_IMAGE`, `NGINX_IMAGE`, `POSTGRES_IMAGE`, `MAILPIT_IMAGE` | base and service images from a Docker mirror |
| `PYPI_NETRC_FILE`, `NPM_NPMRC_FILE` | paths to a `.netrc` / `.npmrc` with credentials |

Credentials stay out of URLs: the two files are BuildKit secrets, mounted only while packages install and never stored
in an image layer or its history. They need Docker Compose 2.17 or later, so they live in an extra file you add only
when the mirrors need a login: `docker compose -p secforce -f docker-compose.yml -f docker-compose.credentials.yml up --build -d`. Then `docker compose build --no-cache` once to pick up a changed repository.

## Two portals

* **Analyst workspace** (http://localhost:8080/chat): Chat, Security Intelligence, Investigations and Scheduled Jobs.
* **Admin portal** (http://localhost:8081/admin): an overview plus the Agent Intelligence Studio (Security Context Management, business glossary, metric registry, approved queries and data sources, agent policies, output schemas, evaluation and governance), Ontology, Analytical Catalog, Playbooks, Data Explorer and Settings, for managing what the agent knows, can run and how it is configured. Open it from *Admin portal* at the bottom of the analyst sidebar. Old addresses such as `localhost:8080/catalog/VM-001` or `localhost:8080/admin/...` redirect to the admin portal.

## Walkthrough (definition of done)

1. **Chat:** ask *“Which applications are not remediating vulnerabilities effectively?”*. Progress streams live through the 26 workflow steps.
2. **Context:** open *How the agent answered* to see the domain, resolved entities (Application, Vulnerability, Team), relationships, the selected capability (VM-001), data sources, and query count.
3. **Findings:** the insight card shows severity, classification and confidence; metrics against peer baselines; the backlog trend chart; affected applications; evidence rows; methodology; scoring; SQL; playbook steps; and cross-domain hypotheses. Use the feedback buttons to rate it.
4. **Create an entity:** in the Admin portal, go to Ontology, choose New entity, pick `secdata.risk_exceptions` (deliberately unmapped), set the primary key to `exception_id`, and add synonyms such as *exception* and *waiver*.
5. **Define a relationship:** drag from Vulnerability to Risk Exception in the graph, or use New relationship. Name it `HAS_EXCEPTION` and use this SQL: `SELECT x.vulnerability_id, x.exception_id FROM secdata.risk_exceptions x`. Click Validate & preview. Unsafe SQL (for example `DELETE …` or a table outside the allowlist) is rejected.
6. **See it in the graph:** the new edge appears in violet. Click it to execute it and inspect the rows.
7. **Use it:** in Chat, ask *“Which vulnerabilities have risk exceptions?”*. The agent resolves the new entity and runs a validated ad-hoc query over the new relationship.
8. **Manage the catalog:** in the Admin portal's Analytical Catalog, open VM-001. You can run a test, clone it, deactivate it, or edit it. An edit to a published capability becomes a draft revision that must be validated, approved and published in the Agent Intelligence Studio before agents use it.
9. **Playbooks:** create one from a template, then add, reorder and configure typed steps, and save a new version.
10. **Schedule:** in Scheduled Jobs, choose New job. Select the Vulnerability domain and capabilities, set it to weekly on Monday at 08:00 in your time zone, and add recipients.
11. **Run it:** click Run now and watch the run log. Then use Preview email, check Email outbox, or send a Test email.
12. **History:** in Investigations, open any run to see its findings, the full agent trace, every governed query, and the plan. No prompts or secrets are shown.
13. **Dashboard:** Security Intelligence shows KPIs, signal state and trend charts, all computed from the data.
14. **Data Explorer** (Admin portal): browse entity records with filters, follow relationships from any record, preview governed SQL, and see which tables feed which capabilities.
15. **Explore conversationally:** ask *“Show me the top four applications with the highest security concerns”*, click one to drill into its risks, signals, vulnerabilities, trend, incidents and third parties, then ask *“Show me the top applications across the enterprise that are not getting remediated”*, tick a few rows and choose Compare selected, or ask *“Compare these applications and explain why they are considered high risk”*. See [docs/conversational-exploration.md](docs/conversational-exploration.md).
16. **Governed analysis** (Agent Intelligence Studio): ask *“Show me the top 10 applications with the most critical vulnerabilities”* (approved query), *“Compare remediation performance across application owners”* (registered metrics by owner), *“Why is the vulnerability posture of Policy Engine deteriorating?”* (diagnostic playbook with sandboxed Python), and *“What is the return on investment of our vulnerability remediation program?”* (declined and recorded as a capability gap). Open the plan link under each answer, then try Evaluation, Run all cases. See [docs/agent-intelligence.md](docs/agent-intelligence.md).

17. **Prompt Library:** on a new conversation, pick a Featured prompt, bookmark prompts (they appear under My Favorites for your identity only), or search the Prompt Library by text, domain, category and analysis type. Prompts with inputs, such as *Analyze application security posture*, ask for them and show the resolved question first. In the Admin portal, Prompt Management lets you create, edit, publish, archive and feature prompts, reorder and preview the landing page, and see usage analytics. A prompt only starts the conversation: the agent plans and runs it like any typed question, and each execution records the prompt version it used.
18. **Data requests:** ask *“Show me list of vulns associated with pro-db-0077”*, *“List critical open vulnerabilities on Policy Engine”* or *“Export all incidents involving assets”*. The answer leads with the records: how many matched, what stands out (severity and status mix, overdue, age, repeats), then a searchable table and **Download CSV**, then the additional analysis, scoped to the named asset's applications. The agent finds the named thing (server, application, vendor, CVE…) by matching the question against the ontology, follows registered relationships to the records, and applies values the question names (critical, open…) as filters. The CSV is re-run on the server from the query stored with the answer, under the downloader's own policy (row limit, masked attributes), and is audited. Any other table in an answer has a CSV button too.
19. **Follow-ups on the records:** after a data request, ask *“Can you analyze these vulns and show me interesting insights”* (the same records re-read and profiled; only analyses that can be restricted to their applications, servers, CVEs and components run, plus a posture diagnosis when they belong to one application; every query of those analyses reads only the set's records and the applications or servers it is defined by, so counts, peer comparisons and trends are within the set, and *How discovered* says so), *“Show only the ones past their due date”* or *“Show only the critical ones”* (narrows the same selection), or *“Show the security incidents related to these”* (follows the ontology to related records). Naming something else (*“…on Policy Engine”*), saying *across the enterprise* / *all applications* / *instead*, or asking an unrelated question starts a new segment. The bar above the message box shows what follow-ups apply to; **Clear** makes the next question start fresh.
20. **Conditions on related things:** *“Show me analysis for all the vulns associated with internet facing apps”*, *“Analyze vulnerabilities on production servers of critical applications”*, *“list escalated incidents”*, or after a list, *“show only the ones on internet facing apps”*. Attributes of nearby entities named in the question (boolean flags such as internet-facing, and values such as production, critical or tier 1 placed before the entity's name) select those entities first, and the records are restricted to them (by their reference column, or by following the ontology). The answer, the table's badges, the SQL and the CSV all show and apply the same conditions.
21. **Domain-first analysis:** ask *“Which teams have the most overdue critical vulnerabilities?”*. The answer stays in Vulnerability Management (enterprise-wide within it); the banner under the answer says so and lists the related domains the findings connect to, with **Expand to Security Operations (SOC)**. Choosing it re-runs the same analysis with SOC's own analyses added and correlates the findings (links corroborated by SOC's analyses are marked). *“Are there security incidents connected to vulnerable servers?”* is cross-domain from the start because it names both domains. Follow-ups keep the scope. **Analytical plan** under each answer shows the scope and why, the data sources, every plan step with its status, each capability's playbook steps, and where Python ran.
22. **Security context:** in the Admin portal, open *Security Context Management*. The Vulnerability Management sample definitions (Critical Vulnerability, Critical Application, Internet-Facing Application, Overdue and Aged Vulnerability, plus criteria, risk rules, guidance and policies) are *in review, pending SME approval*: agents ignore them. Approve and publish some (as an approver), then ask *“Identify the 10 most concerning applications based on vulnerability exposure.”* Each row shows its classifications (yes, no, not determined) and any priority points; **Security context used** lists every definition by name and version with how it was applied, confirmed facts, potential signals and the data that is missing (risk exceptions are not mapped, and attributes such as known exploitation are absent), which is reported rather than assumed. Retire a definition and ask again: it is no longer used. See [docs/security-context.md](docs/security-context.md).

23. **AI Knowledge Manager:** in the Admin portal, open *AI Knowledge Manager* and ask *“Add a metric to measure vulnerability remediation effectiveness over 90 days”*. It finds the existing remediation metrics and entities, drafts one new metric plus an update to the glossary term, and shows the plan, the record preview with where each value came from, and validation. Submit it, then switch *Acting as* to an approver (another user name), open it under *Awaiting approval*, approve and publish. Ask *“Help me define what constitutes a critical application”* to see it ask for the criteria and stop at conflicts with existing definitions, or *“Review all Vulnerability Management knowledge”* for a prioritised remediation plan that changes nothing. See [docs/knowledge-manager.md](docs/knowledge-manager.md).

## Layout

```
chat/                  Team 1
  api/chat_api/        chat + SSE, investigations, plans, Prompt Library, dashboard, exports, jobs, scheduler, email
  web/                 Chat, Security Intelligence, Investigations, Analysis Plans, Scheduled Jobs (React)
admin/                 Team 2
  api/admin_api/       ontology, catalog, playbooks, Studio, evaluation, explorer, settings, prompt management,
                       metadata API for the agent, domain packs (YAML) and their loader
  web/                 the admin portal (React)
agent/                 Team 3
  secforce_agent/      agents (LangGraph graph, nodes, LLM), analytics, exploration, playbooks, sandbox,
                       service.py (HTTP API), metadata.py (reads admin metadata over HTTP)
  tests/
shared/                all teams
  python/              secforce_shared (config, db, models, schemas, data_access, ontology, Studio registry,
                       settings, prompts, agent client) + Alembic migrations
  web/                 @secforce/web: design system, shared components, hooks, API client, types
  postgres/ sample_datasets/
tests/e2e/             cross-project API tests
docs/                  architecture, project split, ontology design, agent workflows, analytical capabilities, API reference
```

## Security model

* **Read-only analytics.** Every query from capabilities, relationships, the explorer or the LLM is validated with sqlglot: one SELECT, allowlisted tables and columns, no DML, DDL or dangerous functions. It then runs in a `READ ONLY` transaction on a SELECT-only role, with a statement timeout and a row limit.
* **Secrets.** API keys and the SMTP password come from environment variables only. They are never stored, returned by the API or logged, and a redacting log filter masks credentials in URLs.
* **Safe evaluation.** Playbook criteria and templates use a restricted AST evaluator instead of `eval`.
* **Python sandbox.** Analysis code runs in an ephemeral child process (or Docker with `SANDBOX_BACKEND=docker`) with no network, no secrets, an import allow-list, and CPU, memory, time and output limits. Every run is audited.
* **Governed definitions.** Agents use only published glossary terms, metrics, queries, policies and schemas. Policies merge most-restrictive-wins and cannot be loosened by the question or the LLM.
* **Governance.** Each investigation records its plan, its queries (purpose, tables, rows, duration) and every step, and can require analyst approval before running (Settings, then Agent behaviour).

## Integration points

| Area | Where | How |
|---|---|---|
| LLM provider | `agent/secforce_agent/agents/llm.py` | Set `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`, or add a provider in `LLMClient.chat()` |
| Data platform | `shared/python/secforce_shared/data_access/providers.py` | Implement `DataProvider` (`execute`, `list_tables`) for Starburst, Snowflake or Elastic |
| Email | `chat/api/chat_api/email/service.py` | `EMAIL_MODE=smtp` and `SMTP_*`, or replace `_smtp_send` with an API-based sender |
| New domain | `admin/api/admin_api/domains/<domain>/` | Add YAML, then run `scripts/seed.sh` (or `python -m admin_api.seed.load_domains`) |
| New analysis | `agent/secforce_agent/analytics/functions.py` | Decorate with `@analytic_function(...)`; it is immediately available to playbooks |

See [docs/architecture.md](docs/architecture.md) for the full design.
