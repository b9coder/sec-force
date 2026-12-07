# API reference

Three FastAPI services each serve interactive documentation at **`/docs`** and the schema at **`/openapi.json`**:
the chat API (http://localhost:8001/docs), the admin API (http://localhost:8002/docs) and the internal agent service
(http://localhost:8003/docs). Both web servers (8080, 8081) proxy `/api`: `/api/domains`, `ontology`, `capabilities`,
`playbooks`, `studio`, `evaluation`, `explorer`, `settings`, `admin` and `feedback` go to the admin API, everything
else to the chat API. Public endpoints are under `/api` and use JSON, except the streaming endpoints, which return `text/event-stream` (see agent-workflows.md for the event types).

Conventions:

* Validation errors return `422` with `detail` as either a list of field errors or `{message, errors[]}`. SQL validation failures use the second form.
* `409` is returned for conflicts, such as a duplicate key, deleting an entity a capability requires, or resuming an investigation that is not awaiting approval.
* Secrets are never returned. `GET /api/settings` reports only whether keys are configured, and database URLs have their passwords masked.

## Key request bodies

```jsonc
// POST /api/ontology/entities
{"name": "Risk Exception", "domain": "vulnerability", "source_table": "secdata.risk_exceptions",
 "primary_key": "exception_id", "synonyms": ["exception", "waiver"], "attributes": null /* auto-discover */}

// POST /api/ontology/relationships
{"name": "HAS_EXCEPTION", "source_entity": "vulnerability", "target_entity": "risk_exception",
 "cardinality": "one-to-many", "domain": "vulnerability", "active": true,
 "implementation": {"provider": "postgres", "source_key": "vulnerability_id", "target_key": "exception_id",
   "query_template": "SELECT x.vulnerability_id, x.exception_id FROM secdata.risk_exceptions x"}}

// POST /api/chat/conversations/{id}/messages   → SSE
{"content": "Which applications are not remediating vulnerabilities effectively?", "domain": "all"}

// POST /api/investigations/discovery           → SSE
{"domain": "vulnerability", "lookback_days": 90, "conversation_id": "conv_…" /* optional */}

// POST /api/investigations/{id}/resume         → SSE
{"approved": true}

// POST /api/jobs
{"name": "Weekly Vulnerability Intelligence Report", "domain": "vulnerability",
 "capability_ids": ["VM-001", "VM-005"], "frequency": "weekly",
 "schedule": {"day_of_week": "mon", "time": "08:00"}, "timezone": "America/New_York",
 "recipients": ["ciso@example.com"], "lookback_days": 90, "enabled": true}

// POST /api/insights/{id}/feedback
{"rating": "useful" | "not_useful" | "incorrect" | "needs_investigation", "comment": ""}
```

### Chat answers with exploration views

The `result` event of `POST /api/chat/conversations/{cid}/messages` (and each assistant message's `meta`) includes
`views` (a list of `ranked_table`, `entity_profile` or `comparison` objects; empty for analytical answers) and `focus`
(`{entity_type, ids, names, view}`), which the next message in the conversation uses to resolve "these", "it" and
ordinals. See [conversational-exploration.md](conversational-exploration.md) for the view fields.

### Metric service

```jsonc
// POST /api/metrics/retrieve   (see metric-service.md)
{"metric": "mean_time_to_remediate", "output": "raw",            // value | breakdown | trend | raw
 "filters": [{"field": "severity", "op": "in", "value": ["critical", "high"]}, {"field": "cvss_score", "op": "gte", "value": 7}],
 "page": 1, "page_size": 50, "sort": "cvss_score", "descending": true}
```

## Endpoints

### ontology

| Method | Path | Summary |
|---|---|---|
| GET | `/api/domains` | List Domains |
| GET | `/api/ontology/entities` | List Entities |
| POST | `/api/ontology/entities` | Create Entity |
| GET | `/api/ontology/entities/{key}` | Get Entity |
| PUT | `/api/ontology/entities/{key}` | Update Entity |
| DELETE | `/api/ontology/entities/{key}` | Delete Entity |
| GET | `/api/ontology/relationships` | List Relationships |
| POST | `/api/ontology/relationships` | Create Relationship |
| PUT | `/api/ontology/relationships/{rel_id}` | Update Relationship |
| DELETE | `/api/ontology/relationships/{rel_id}` | Delete Relationship |
| POST | `/api/ontology/relationships/{rel_id}/execute` | Execute Relationship |
| POST | `/api/ontology/relationships/validate` | Validate Relationship Sql |
| GET | `/api/ontology/graph` | Ontology Graph |
| GET | `/api/ontology/tables` | Available Tables |
| GET | `/api/ontology/providers` | Providers |
| GET | `/api/ontology/allowlist` | Allowlist |

### catalog

| Method | Path | Summary |
|---|---|---|
| GET | `/api/capabilities` | List Capabilities |
| POST | `/api/capabilities` | Create Capability |
| GET | `/api/capabilities/{cap_id}` | Get Capability |
| PUT | `/api/capabilities/{cap_id}` | Update Capability |
| DELETE | `/api/capabilities/{cap_id}` | Delete Capability |
| POST | `/api/capabilities/{cap_id}/status/{status}` | Set Status |
| POST | `/api/capabilities/{cap_id}/versions/{version}/restore` | Restore Version |
| POST | `/api/capabilities/{cap_id}/test` | Test Capability |
| GET | `/api/playbooks` | List Playbooks |
| POST | `/api/playbooks` | Create Playbook |
| GET | `/api/playbooks/meta` | Playbook Meta |
| GET | `/api/playbooks/{key}` | Get Playbook |
| PUT | `/api/playbooks/{key}` | Update Playbook |
| DELETE | `/api/playbooks/{key}` | Delete Playbook |

### agent

| Method | Path | Summary |
|---|---|---|
| GET | `/api/chat/conversations` | List Conversations |
| POST | `/api/chat/conversations` | Create Conversation |
| GET | `/api/chat/conversations/{cid}` | Get Conversation |
| DELETE | `/api/chat/conversations/{cid}` | Delete Conversation |
| POST | `/api/chat/conversations/{cid}/messages` | Send Message. Optional `signal_id` names the signal a follow-up is about (the Investigate action, a selected branch) |
| GET | `/api/chat/conversations/{cid}/branches` | The conversation's investigation branches, one per investigated signal, with their runs (see signal-investigation.md) |
| GET | `/api/signals/{id}` | A signal with its evidence package, parent, child signals and links |
| GET | `/api/signals/{id}/records` | The supporting records behind a signal, paged (`page`, `page_size`, `sort`, `descending`), through governed data access |
| POST | `/api/signals/{id}/revalidate` | Re-run the detection on the original window and compare: reproduced, changed, not_reproduced or unavailable |
| POST | `/api/signals/{id}/investigate` | Start or continue a signal's investigation. Body: `conversation_id`, `question` (SSE) |
| POST | `/api/investigations/discovery` | Run Discovery |
| POST | `/api/investigations/{inv_id}/resume` | Resume |
| GET | `/api/investigations` | List Investigations |
| GET | `/api/investigations/graph` | Graph Definition |
| GET | `/api/investigations/{inv_id}` | Get Investigation |
| POST | `/api/metrics/retrieve` | Metric service: a published metric's value, breakdown, trend or paginated raw records, with typed filters, from SQL, a REST API or an MCP server |
| GET | `/api/metrics/{key}` | What a metric can be asked: outputs, dimensions, periods, filter parameters, raw columns and its source |
| GET | `/api/investigations/{inv_id}/trail` | Execution trail: the question, domain, context, capabilities, plan, every SQL query and Python step, signals and the answer, in order |
| DELETE | `/api/investigations/{inv_id}` | Delete Investigation |
| GET | `/api/insights` | List Insights |
| GET | `/api/insights/{insight_id}` | Get Insight |
| POST | `/api/insights/{insight_id}/feedback` | Add Feedback |
| GET | `/api/feedback/summary` | Feedback Summary |

### jobs

| Method | Path | Summary |
|---|---|---|
| GET | `/api/jobs` | List Jobs |
| POST | `/api/jobs` | Create Job |
| GET | `/api/jobs/{job_id}` | Get Job |
| PUT | `/api/jobs/{job_id}` | Update Job |
| DELETE | `/api/jobs/{job_id}` | Delete Job |
| POST | `/api/jobs/{job_id}/toggle` | Toggle Job |
| POST | `/api/jobs/{job_id}/run` | Run Job Now |
| GET | `/api/jobs/runs/{run_id}` | Get Run |
| POST | `/api/jobs/runs/{run_id}/retry` | Retry Run |
| GET | `/api/email/outbox` | Outbox |
| GET | `/api/email/{email_id}` | Get Email |
| GET | `/api/email/{email_id}/preview` | Preview Email |
| POST | `/api/email/test` | Send Test Email |
| POST | `/api/jobs/{job_id}/preview-email` | Preview Job Email |

### dashboard

| Method | Path | Summary |
|---|---|---|
| GET | `/api/dashboard` | Dashboard |

### explorer

| Method | Path | Summary |
|---|---|---|
| GET | `/api/explorer/entities` | Entities |
| GET | `/api/explorer/entities/{key}/records` | Records |
| GET | `/api/explorer/entities/{key}/records/{record_id}/relationships` | Record Relationships |
| POST | `/api/explorer/query` | Preview Query |
| GET | `/api/explorer/coverage` | Coverage |

### settings

| Method | Path | Summary |
|---|---|---|
| GET | `/api/settings` | Get Settings All |
| PUT | `/api/settings/{section}` | Update Section |

### prompts (Prompt Library, any role)

Favorites are scoped to the caller (`X-SecForce-User`). Only published, active prompts visible to the caller's role are returned.

| Method | Path | Summary |
|---|---|---|
| GET | `/api/prompts/featured` | Featured prompts in display order (up to the configured limit) and the default landing tab |
| GET | `/api/prompts/library` | Search (`q`: title, description, text, tags), filter (`domain`, `category`, `execution_type`; comma-separated), `sort` = recent, alpha or popular, `page`, `page_size` |
| GET | `/api/prompts/search` | Same as library |
| GET | `/api/prompts/favorites` | The caller's bookmarks (`q`, `domain`) |
| POST / DELETE | `/api/prompts/{id}/favorite` | Bookmark / remove (idempotent) |
| GET | `/api/prompts/domains`, `/api/prompts/categories`, `/api/prompts/execution-types` | Filter values derived from the published catalogue |
| GET | `/api/prompts/{id}` | One prompt |
| POST | `/api/prompts/{id}/resolve` | Validate input variables and preview the resolved text |
| POST | `/api/prompts/{id}/execute` | `{conversation_id?, variables, domain}`: records usage, then runs the normal chat turn (SSE stream, first event `prompt`) |

### prompts admin

Authoring: admin, sme (sme: own drafts only). Publish, unpublish, archive, reactivate, reject: admin, approver. Featured configuration and settings: admin. Analytics: admin and approver see all prompts, an sme its own.

| Method | Path | Summary |
|---|---|---|
| GET / POST | `/api/admin/prompts` | List (filters `q`, `domain`, `category`, `status`, `featured`, `owner`; `sort`; pagination; facets) / create a draft |
| GET / PUT / DELETE | `/api/admin/prompts/{id}` | Detail with versions, change history and recent executions / update (content changes create a new version) / delete a never-used draft |
| POST | `/api/admin/prompts/{id}/submit`, `/reject`, `/publish`, `/unpublish`, `/archive`, `/reactivate` | Lifecycle: draft, published, archived |
| POST | `/api/admin/prompts/{id}/feature` | `{is_featured, featured_order, is_active}` |
| PUT | `/api/admin/prompts/featured/order` | `{ids}`: the featured set in display order |
| GET / PUT | `/api/admin/prompts/settings` | `featured_limit`, `default_tab` |
| GET | `/api/admin/prompts/analytics` | `from`, `to`, `domain`: totals, most used, low usage, by domain, over time, success rates, bookmark counts |

### exports

| Method | Path | Description |
|---|---|---|
| GET | `/api/investigations/{investigation_id}/views/{index}/export.csv` | Every record behind a data-request answer (`analysis.views[index]`, `kind = "records"`). The server re-runs the SQL it stored with that answer (never SQL from the client): re-validated, read-only, capped at the caller's policy `max_rows`, denied attributes masked, denied or over-sensitive entities refused (403). Headers: `X-Row-Count`, `X-Truncated`, `X-Row-Cap`. Each export is written to the Studio audit log. |

Every chat answer also carries `domain_scope` (`mode` single|cross, `primary`, `domains`, `requested_by` default|question|user_approval|follow_up|picker|job, `reason`, `suggested`, `names`), `cross_domain_suggestions` (`domain`, `domain_name`, `why`, `path`, `question`), `plan_view` (`scope_text`, `data_sources`, `steps[]` with `kind`, `title`, `status`, `python` and the capability's playbook `steps`, `uses_python`, `plan_id`), `question` (the question the investigation answered) and `findings` (flagged entity ids per finding). A message such as *“Expand this analysis to Security Operations (SOC)”* re-runs the previous answer's question with that domain added (`domain_scope.requested_by = "user_approval"`); the user message is stored as typed.

`POST /api/chat/conversations/{id}/messages` accepts `fresh: true` to ignore the previous answer's focus. After a records answer the message's `focus` is the working set (`entity_type = "records"`, `spec`, `record_ids`, `scope`, `label`, `title`, `row_count`); the next question refines, analyses or pivots from it unless it names another segment.

A records view (`type = "data_table"`, `kind = "records"`) carries `entity`, `anchor` (`entity`, `ids`, `names`), `filters` (`{column: [values]}`), `columns`, `rows` (preview, up to 200), `row_count`, `truncated`, `row_cap`, `conditions` (`overdue`, `recurring`), `segments` (conditions on related entities: `entity`, `where` [`{column, op: bool|in, value|values}`], `label`, `matched`), `scope` (distinct ids per column, used to scope follow-up analyses), `follow_up`, `mode` (`records` or `analyze`), `profile` (`highlights`, `breakdowns`), `sql`, `hops` (relationship path), `data_sources` and `explanation`.

### security context (admin API)

Definitions are registry kind `security_context` and use the generic `/api/studio/security_context/...` endpoints,
plus `POST /api/studio/security_context/{key}/retire` (approver). See [security-context.md](security-context.md).

| Method | Path | Summary |
|---|---|---|
| GET | `/api/studio/context/meta` | Vocabulary for the condition editor: categories, operators, effects, entities with attributes, classifications, domains |
| GET | `/api/studio/context/overview` | Counts by category and status, in use by agents, pending approval, samples |
| POST | `/api/studio/context/preview` | Published definitions the agent would retrieve for `{question, domains?}`, and why |

### external data sources (admin API)

Threat intelligence feeds (CISA KEV, FIRST EPSS). See [threat-intelligence.md](threat-intelligence.md). Changes and refreshes need the admin role and are audited.

| Method | Path | Summary |
|---|---|---|
| GET | `/api/admin/external-sources` | Every source: configuration, status (active, syncing, failed, disabled), stale flag, last success, attempt and next run, last counts and error, last run |
| GET | `/api/admin/external-sources/{key}` | One source |
| PATCH | `/api/admin/external-sources/{key}` | `{enabled?, interval_hours?, run_at? "HH:MM" UTC, stale_after_hours?, full_sync_every_days?}` |
| POST | `/api/admin/external-sources/{key}/refresh?full=` | Start a sync now (202 `{run_id}`); 409 while one runs or when the source is disabled |
| GET | `/api/admin/external-sources/{key}/runs?limit=` | Sync history: trigger, mode, status, duration, counts, attempts, error, logs |
| GET | `/api/admin/external-sources/{key}/runs/{id}` | One run, for progress polling |
| GET | `/api/admin/external-sources/audit?key=&limit=` | Configuration changes and manual refreshes |

### misc

| Method | Path | Summary |
|---|---|---|
| GET | `/api/health` | Health |

### internal: agent service (agent :8003, `X-Internal-Token` required)

Called by the chat and admin APIs through `secforce_shared.agent_client`; never exposed by nginx. Streaming endpoints
send the run's progress events, then `result` (or `error`), then `done`.

| Method | Path | Summary |
|---|---|---|
| GET | `/health` | Health |
| GET | `/v1/meta` | Graph (nodes, mermaid), playbook step types and functions, sensitivity levels, LLM providers |
| GET | `/v1/llm` | Resolved LLM provider and model, options, which keys are configured |
| POST | `/v1/investigations` | Start an investigation (SSE). Body: `mode`, `question`, `initiated_by`, `conversation_id`, `job_id`, `domains`, `capability_ids`, `lookback_days`, `scope_ids`, `context` |
| POST | `/v1/investigations/{id}/resume` | Resume after plan approval or rejection (SSE). Body: `approved`, `plan_id`, `actor`, `note` |
| GET | `/v1/signals/{id}` | Signal detail and evidence package |
| GET | `/v1/signals/{id}/records` | Supporting records, paged |
| POST | `/v1/signals/{id}/revalidate` | Re-check a signal against the data |
| GET | `/v1/conversations/{cid}/branches` | Investigation branches of a conversation |
| POST | `/v1/domain-scope/expansion` | Domains to add when a follow-up asks to expand scope |
| POST | `/v1/capabilities/run` | Run a capability by id or from a draft definition (`overrides`, `playbook_override`, `use_llm`, `scope_ids`, `max_queries`) |
| POST | `/v1/glossary/resolve` | Resolve business terms in text (`extra`: draft glossary artifacts to include) |
| POST | `/v1/sandbox/validate` | Static checks of sandbox Python |
| POST | `/v1/context/evaluate` | Evaluate one security context definition on the data (the Studio test). Body: `item`, `question`, `limit` |
| POST | `/v1/context/retrieve` | Which published security context the agent would select for a question. Body: `question`, `domains`, `entities` |
| GET, POST | `/v1/plans…` | List, get, revise, retry a step, resume and cancel analysis plans (the chat API forwards `/api/plans`) |

### internal: metadata API (admin API :8002, `X-Internal-Token` required)

Everything managed in the admin portal, as the agent reads it. Rows carry every column (dates as ISO strings);
entities include `attributes`, relationships include `implementations`.

| Method | Path | Summary |
|---|---|---|
| GET | `/internal/metadata/v1/domains` | Domains |
| GET | `/internal/metadata/v1/data-tables` | Registered data tables (the SQL allowlist) |
| GET | `/internal/metadata/v1/ontology/entities` | Entities with attributes |
| GET | `/internal/metadata/v1/ontology/relationships` | Relationships with implementations |
| GET | `/internal/metadata/v1/capabilities` | Capabilities |
| GET | `/internal/metadata/v1/playbooks` | Playbooks |
| GET | `/internal/metadata/v1/registry/{kind}` | Studio artifacts of a kind (published by default, `?status=all` for every version) |
| GET | `/internal/metadata/v1/registry/{kind}/{key}/versions/{version}` | One artifact version |
| GET | `/internal/metadata/v1/settings` | All settings sections |

`GET /internal/scheduler` on the chat API reports scheduler status to the admin Settings page.
