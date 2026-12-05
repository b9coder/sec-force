# Security Knowledge Manager (AI Knowledge Manager)

A second, independent agent that helps admins and InfoSec SMEs create, maintain, validate, improve and govern the knowledge
the Data Analysis Agent uses. It is the **AI Knowledge Manager** entry in the Admin portal (`/admin/knowledge-manager`).

| | Data Analysis Agent | Security Knowledge Manager |
|---|---|---|
| Purpose | Answers security questions from data | Manages the knowledge, definitions, dependencies and governance |
| Runs in | `agent/` (agent service, :8003) | `admin/api/admin_api/knowledge/` (admin API, which owns all metadata) |
| Orchestration | `secforce_agent` investigation graph | its own LangGraph graph, `knowledge/graph.py` |
| Reads | published knowledge only, through `/internal/metadata/v1` | every version, through the registries themselves |
| Writes | nothing in the registries | drafts and change sets; never publishes |
| Language model | its own client | its own client (`knowledge/llm.py`), with deterministic fallbacks |
| Identity in audit | the agent service | `security-knowledge-manager` |

The Knowledge Manager never imports `secforce_agent`, never runs analysis against production data (it only parses and
validates SQL with `QueryExecutor.validate`), and keeps no copy of knowledge: the Studio registry (`studio_artifacts`),
the capability and playbook tables and the ontology tables stay the only sources of truth.

## The seven components

`knowledge/components.py` maps each component to the registry kinds behind it:

| Component | Kinds |
|---|---|
| Security Context | `security_context` |
| Ontology and semantic knowledge | ontology entities, attributes, relationships; `glossary_term` |
| Metrics and business rules | `metric` |
| Analytical Intelligence Catalog | `capability` (drafted as `capability_revision`) |
| Analytical Playbooks | `playbook` (drafted as `playbook_revision`) |
| Data access and query registry | `query_template`, `data_source` |
| Agent policies and output contracts | `policy`, `output_schema` |

Ontology edits are live in the existing portal, so the Knowledge Manager **stages** ontology changes inside a change set
and applies them only when an approver publishes the set.

## Workflow

```
understand_intent ─┬─ workflow (submit, status, discard) ─────────────────────────────┐
                   ├─ review / consistency / duplicates ── review_knowledge ───────────┤
                   ├─ explain ── discover_knowledge ── explain ────────────────────────┤
                   └─ create / update / improve ── discover_knowledge ── plan_changes  │
                          ├─ open questions ──────────────────────────────────────────┤
                          └─ validate_proposals ── stage_change_set ───────────────────┴─ respond
```

1. **Understand**: intent decomposition (`authoring.decompose`) finds the operation, the components (lead first),
   the subject, entities (via the ontology), the domain, and any choice the SME made (reuse, extend, revise, create a
   distinct record, make it a risk factor).
2. **Discover**: `search_knowledge_registry` over all seven components (TF-IDF with stemming and synonyms from the
   glossary, ontology and security context), `get_knowledge_record` and `get_record_dependencies`.
3. **Plan and generate**: a builder per component (`authoring.py`) asks focused questions when information is
   missing, prefers reuse and updates over new records, and emits a dependency-aware plan. Each field carries its
   provenance: `user`, `existing:<kind>:<key>` or `agent: <why>`. Criteria are only ever taken from the SME or an
   approved record, never invented.
4. **Validate**: `knowledge/validation.py` checks each proposal against the registry and its sibling items, across
   five dimensions:
   - **duplicates**: same name, identical formula, same source column, similar playbook steps, semantic similarity;
   - **semantic conflicts**: contradictory definitions of the same concept, label collisions, formula and
     threshold conflicts, relationship cardinality;
   - **dependencies**: referenced records exist, metric columns exist (parsed with sqlglot), output contracts match;
   - **schema and technical**: the registry's own per-kind validators (`admin_api/studio/kinds.py`), plus SQL
     executability checks;
   - **lifecycle and governance**: approved, published, retired or expired references; competing open versions; the
     actor's permissions.
   The rules are deterministic. When a language model is configured it adds **advisory** semantic judgements
   (warnings only); it never decides whether something blocks.
5. **Stage**: `create_change_set`, then, if nothing blocks and no question is open, `create_draft_record` writes real
   registry drafts (inert: agents use only published versions) and revalidates. Blocking conflicts are presented with
   options instead of being drafted.
6. **Respond**: the reply separates what the SME said, what existing approved records say, and what the agent
   recommends, and offers suggested next steps.

Session state (`km_sessions.state`) carries pending questions, collected facts and the active change set, so an answer
continues the same plan.

## Tools and permissions

`knowledge/tools.py` registers the agent's tools, each with a scope:

| Scope | Tools | Who |
|---|---|---|
| read | `search_knowledge_registry`, `get_knowledge_record`, `get_record_dependencies`, `analyze_semantic_duplicates`, `retrieve_version_history`, `review_knowledge_health` | agent |
| validate | `validate_security_context`, `validate_ontology`, `validate_metric`, `validate_analytical_capability`, `validate_playbook`, `validate_data_access`, `validate_agent_policy`, `validate_change_set` | agent |
| author | `generate_knowledge_record`, `create_change_set`, `create_draft_record`, `update_draft_record` | agent, on behalf of an admin or SME |
| submit | `submit_for_approval` | agent, on behalf of an admin or SME |
| approve, publish, rollback | `approve_change_set`, `publish_approved_change`, `restore_version` | **people only** |

The graph runs with a tool context that refuses human-only tools. Approve, publish and restore exist only as API
endpoints that a person calls from the Governance panel. `changes.py` checks roles again on every transition (admin or
SME to author and submit; admin or approver to approve, reject, publish and restore; the four-eyes rule when governance
requires a separate approver). Every transition writes a `StudioAudit` row tagged with the agent identity.

## Change sets

One request produces one change set (`km_change_sets` and `km_change_items`):

`proposed → drafted → valid | invalid → submitted → approved → published | partially_published | failed`, plus `rejected`
and `discarded`.

- Items depend on each other (`depends_on`); publishing follows a topological order and then the component order
  (ontology, data sources, glossary, security context, metrics, queries, output schemas, policies, playbooks, capabilities).
- Each item publishes inside its own savepoint. A failed item is reported with its error, items that depend on it are
  skipped, and the rest publish: the set ends `partially_published`.
- Approved production knowledge is never overwritten: updates are new registry versions, and the previous version
  stays in the history (restorable by an approver).

## API

`/api/knowledge-manager` (admin API; routed by nginx, Vite and the test gateway):

| | |
|---|---|
| `GET /meta` | components, tools and scopes, starters, the caller's permissions |
| `GET/POST /sessions`, `GET/DELETE /sessions/{id}` | conversations (private to their owner; admins see all) |
| `POST /sessions/{id}/messages` | one conversational turn through the graph |
| `GET /change-sets`, `GET /change-sets/{id}` | change sets with items, validation and dependency graph |
| `POST /change-sets/{id}/validate, /draft, /submit` | author actions |
| `PUT/DELETE /change-sets/{id}/items/{item}` | revise or drop an item (revalidates) |
| `POST /change-sets/{id}/approve, /reject, /publish` | approver actions |
| `POST /change-sets/{id}/discard` | withdraw the set and its drafts |
| `GET /records`, `GET /records/{kind}/{key}` | search; record with dependencies and version history |
| `POST /records/restore` | roll back to an earlier version (approver) |
| `GET /review` | knowledge health review (read-only) |

## Workspace

The Admin portal page has a conversation (history, clarifying questions, suggested actions, and a "how I worked this
out" trace of steps and tool calls) and four panels:

- **Change plan**: the items in publish order with component, record, reason, dependencies, validation status and
  new, updated or reused, plus a dependency graph and progress.
- **Preview**: each record's structured fields, editable before submission, with the existing record alongside and the
  provenance of every field.
- **Validation**: findings by dimension, with guidance, related records and one-click options.
- **Governance**: lifecycle, attribution, the change history, record versions with restore, and the human actions.
  Approvers also get an "Awaiting approval" queue.

## Extending to another domain

Nothing is specific to Vulnerability Management except data. A new domain (SOC, IAM, TPRM) needs its domain pack
(ontology, glossary, metrics, queries, capabilities, playbooks, security context), and optionally a key prefix in
`authoring.DOMAIN_PREFIX`. Domain detection uses each domain's keywords and the entities in the request.

## Tests

`tests/e2e/test_knowledge_manager.py` drives the API end to end for the six specified scenarios, plus permission
boundaries, edit and resubmit, publishing and rollback, and partial failure. `admin/web/src/__tests__/KnowledgeManager.test.tsx`
covers the workspace.

```bash
scripts/test.sh e2e
npm test -w @secforce/admin-web
```
