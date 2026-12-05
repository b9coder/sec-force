# SecForce — Architecture

SecForce is an agentic security intelligence platform. It turns Vulnerability Management,
SOC and Third-Party Risk data into evidence-backed intelligence through a metadata-driven
ontology, an analytical capability catalog, reusable playbooks and a LangGraph agent.

## 0. Starting point

There was no existing repository when this project started: the project had no repository
attached, so this codebase was created from scratch. All structure and dependency choices
below were made fresh.

## 1. System overview

Three services, each owned by one team, share one PostgreSQL database (see [project-split.md](project-split.md)).

```
┌──── chat-web :8080 (React) ────────────────┐   ┌──── admin-web :8081/admin (React) ─────────────────┐
│ Chat · Security Intelligence ·              │   │ Agent Intelligence Studio · Ontology · Catalog ·    │
│ Investigations · Analysis Plans · Jobs      │   │ Playbooks · Evaluation · Prompts · Explorer · Settings│
└────────────────────┬───────────────────────┘   └───────────────────────┬────────────────────────────┘
                     │ REST + SSE (/api/*), nginx routes admin paths to admin-api
┌────────────────────▼──────────────────┐        ┌────────────────────────▼──────────────────────────┐
│ chat-api :8001 (FastAPI)               │        │ admin-api :8002 (FastAPI)                          │
│  chat + SSE relay, investigations,     │        │  ontology, catalog, playbooks, Studio, evaluation, │
│  plans (approve/reject), Prompt        │        │  explorer, settings, prompt management, feedback,  │
│  Library, dashboard, exports           │        │  domain packs (YAML) + loader                      │
│  scheduler/ (APScheduler), email/      │        │  /internal/metadata/v1/* ── metadata API           │
└────────────────────┬──────────────────┘        └──────────▲─────────────────────────┬──────────────┘
                     │ /v1/investigations (SSE), /v1/plans    │ metadata (HTTP, cached) │ tests, eval runs
                     │                                        │                         │
                ┌────▼────────────────────────────────────────┴─────────────────────────▼────┐
                │ agent :8003 (FastAPI, internal)                                             │
                │  agents/ ── LangGraph graph, nodes ── LLM (Claude/OpenAI/OpenRouter/mock)   │
                │  playbooks/ ── typed step engine    analytics/ ── functions, scoring        │
                │  exploration/   sandbox/ ── isolated Python                                 │
                └───────────────────────────────┬─────────────────────────────────────────────┘
 shared/python (secforce_shared): models, migrations, data_access (SQL validator, providers,
 executor), ontology service, Studio registry and policies, settings, agent client
               │ app data (read/write role)                    │ analytical data (read-only role)
        ┌──────▼──────┐                                ┌──────▼───────┐
        │ public.*    │  metadata (admin-owned), jobs, │ secdata.*    │ synthetic VM / SOC /
        │             │  runs, investigations, plans,  │              │ TPRM datasets
        │             │  insights, chats, email outbox │              │
        └─────────────┘           PostgreSQL            └──────────────┘
```

The agent never reads metadata tables (domains, ontology, catalog, playbooks, Studio artifacts, settings, prompts)
from the database: it gets them from the admin API's metadata endpoints, and a guard on its database session
enforces that. It writes its own run data and reads `secdata` read-only.

## 2. Separation of concerns (the core principles)

| Layer | Owns | Does not know about |
|---|---|---|
| **Ontology** (`ontology_*` tables) | Entities, attributes, synonyms, domains, semantic relationships | SQL, capabilities, LangGraph |
| **Relationship implementations** (`relationship_implementations`) | Physical SQL / query template, join keys, provider | Business meaning |
| **Analytical Catalog** (`capabilities`) | *What* investigations exist: objective, required entities/relationships/attributes, criteria, time windows, versions | How the agent is wired |
| **Playbooks** (`playbooks`) | *How* an investigation runs: ordered typed steps and parameters | Who invoked it (chat vs scheduler) |
| **Agent** (`agents/`) | Orchestration: understand, resolve, select, plan, execute, validate, score, narrate | Business logic: every rule comes from catalog/playbook metadata |
| **Data providers** (`data_access/`) | Executing validated read-only SQL | Ontology semantics |

A relationship such as `Application HAS_VULNERABILITY Vulnerability` is one row in
`ontology_relationships`; its SQL lives in `relationship_implementations`, so the same semantic
relationship can later point at Snowflake or Starburst without changing the ontology.

## 3. Data model

Application metadata (schema `public`, managed by Alembic):

- `domains` — key, name, description, colour, enabled.
- `ontology_entities` — key, name, domain, description, business definition, synonyms[], physical source (provider + table), primary key, `is_custom`.
- `ontology_attributes` — entity, name, column, data type, description, synonyms, important flag.
- `ontology_relationships` — name, source/target entity, description, cardinality, domain, active.
- `relationship_implementations` — relationship, provider, query template, join keys, version, active.
- `capabilities` — capability id (`VM-001`…), name, domain, description, objective, required entities/relationships/attributes, methodology, time windows, dimensions, detection criteria, playbook key, expected output, recommended actions, status (draft/active/inactive), version, keywords; `capability_versions` keeps history.
- `playbooks` — key, name, domain, description, instructions, steps (JSON), parameters (JSON), version.
- `scheduled_jobs` / `job_runs` — persistent job definitions and execution history.
- `investigations` / `investigation_steps` / `insights` / `insight_feedback` — full trace of every agent run and the evidence behind every finding.
- `conversations` / `messages` — chat history.
- `email_messages` — outbox (dev mode stores here and renders previews; SMTP mode also records delivery status).
- `app_settings` — non-secret settings (provider, model, limits, SMTP host…). Secrets only come from environment variables.

Analytical data (schema `secdata`, generated by `scripts/generate_sample_data.py`, deterministic seed):
`applications, app_owners, teams, servers, application_servers, business_services, application_services,
vulnerabilities, vulnerability_snapshots, detection_rules, assets, users, security_alerts,
security_incidents, incident_alerts, threat_actors, iocs, vendors, vendor_services,
contracts, assessments, security_controls, vendor_findings, remediation_actions, vendor_risk_history`.

The analytical SQL runs through a dedicated **read-only Postgres role** (`secforce_reader`, SELECT on
`secdata` only) on top of the validator.

## 4. SQL safety

`data_access/sql_validator.py` parses every statement with sqlglot and rejects it unless:
1. it is exactly one `SELECT` (CTEs allowed), with no DML/DDL/`COPY`/`SET`/function blacklist (`pg_sleep`, `pg_read_file`, `dblink`…);
2. every table is in the allowlist derived from the ontology's physical sources (schema-qualified);
3. every qualified column belongs to that table's allowlisted columns;
4. a row `LIMIT` is applied (wrapped) and a statement timeout is set per execution.

## 5. Agent workflow (LangGraph)

```
understand → classify_request → identify_domain → resolve_business_context → resolve_entities
→ discover_relationships → select_capabilities → refine_capabilities → validate_policies
→ retrieve_playbooks → build_plan → plan_analysis (persisted, version-pinned plan)
→ [review_plan (HITL interrupt when policy/settings/playbook require it)] → execute_playbooks
→ orchestrate_analysis (approved queries, registered metrics, relationships) → ad_hoc_query (guarded)
→ compare_baselines → discover_patterns → validate_signals → diagnose → investigate_further
→ score_and_prioritize → generate_findings → assemble_evidence (lineage, schema conformance, gaps) → respond
```

The governed knowledge layers (glossary, metrics, approved queries, policies, output schemas, plans, sandbox,
evaluation) are described in [agent-intelligence.md](agent-intelligence.md).

- State is a typed dict; every node appends a trace record (summary, outputs, duration) that is
  persisted to `investigation_steps` and streamed to the UI.
- Nodes are generic. Domain logic lives in catalog + playbook metadata, so a new domain needs
  no graph change.
- **Execution budgets**: max capabilities per run, max queries, max rows, statement timeout.
- **Autonomous discovery** uses the same graph with `mode="discovery"`: capability selection
  ranks the active catalog for the domain (coverage of required entities, business priority,
  data availability) and runs the top N within budget.
- **LLM abstraction** (`agents/llm.py`): Anthropic Claude, OpenAI or OpenRouter through LangChain with
  structured outputs; a deterministic `mock` provider (keyword/ontology matching, template
  narratives) is used when no key is configured, so the full product works offline.
- **Human in the loop**: when `require_plan_approval` is on, a policy requires approval for the request category, or a
  playbook declares an approval step, the graph pauses via LangGraph `interrupt()` before execution. The chat shows the
  plan with Approve/Reject, and the Analysis Plans page allows natural-language revision first.

## 6. Signals, scoring and evidence

Analytic functions (`analytics/functions.py`) turn result frames into candidate signals.
Each signal gets component scores — business impact, security severity, trend deterioration,
statistical deviation, persistence, confidence, data completeness — and a priority score.
Severity and confidence stay separate fields. Each signal is classified as:

- **confirmed** — deterministic metric crosses the detection criterion and holds against the baseline;
- **potential** — criterion met but weak persistence/deviation or incomplete data;
- **hypothesis** — LLM- or correlation-derived explanation; never shown as a finding, always labelled.

Every insight stores the SQL executed, the evidence rows, the calculations, relationships used,
data sources, methodology and time window.

## 7. Scheduling and email

Jobs live in `scheduled_jobs` and belong to the chat API; on startup and on every change the scheduler syncs APScheduler
triggers (once / hourly / daily / weekly / monthly, with timezone). A run asks the agent service to run the same
LangGraph workflow in `scheduled` mode, persists the investigation and insights, renders the
HTML report and sends it only if the job is enabled and has recipients. `EMAIL_MODE=dev`
(default) stores emails in the outbox for in-app preview and writes `.eml` files;
`EMAIL_MODE=smtp` sends via configured SMTP (Mailpit is in docker-compose for local testing).

## 8. Extensibility

- **New domain**: add `admin/api/admin_api/domains/<name>/{ontology,capabilities,playbooks}.yaml`
  (the domain block lives at the top of `ontology.yaml`) and its tables; run `python -m admin_api.seed.load_domains`.
  No code change in the agent.
- **New data platform**: implement `DataProvider` (`execute`, `list_tables`, `dialect`) and register it.
- **New analytic function**: decorate with `@analytic_function("name")`; playbooks can use it at once.

## 9. Implementation plan (phases)

All phases are implemented.

1. Skeleton: FastAPI app, config, DB, Alembic, sample data generator, React shell and navigation.
2. Ontology: models, YAML packs, CRUD API, relationship execution, graph and table UI.
3. Catalog and playbooks: 40 capability definitions (20 VM, 10 SOC, 10 TPRM), playbook engine, analytic function library, UI.
4. Agent: LangGraph workflow, LLM abstraction, SSE chat, insight cards, discovery mode, plan approval, feedback.
5. Scheduling, email reports, investigation history and trace UI.
6. Dashboard, data explorer, settings, tests, docs, Docker Compose.

Related documents: [ontology-design.md](ontology-design.md), [agent-workflows.md](agent-workflows.md),
[analytical-capabilities.md](analytical-capabilities.md), [api-reference.md](api-reference.md).
