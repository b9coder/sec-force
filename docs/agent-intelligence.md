# Agent Intelligence Framework (SME-governed)

This document describes the governed knowledge layers added on top of the existing SecForce agent: what was built, how it
fits the existing architecture, how SMEs use it, and what is still missing.

## 1. Design in one paragraph

The existing investigation graph (LangGraph), ontology, capability catalog, playbook engine, SQL validator and executor
are kept and extended, not replaced. A single **versioned registry** (`studio_artifacts`) stores every governed
definition that did not already have a home: business glossary terms, metrics, approved queries, data sources, agent
policies, output schemas, evaluation cases and proposed revisions of capabilities and playbooks. Every item moves through
`draft → in_review → approved → published` (older versions become `superseded`; `inactive` and `rejected` also exist).
**Agents only read published versions.** Every action is written to an append-only audit trail (`studio_audit`). New
graph nodes classify each request, resolve business terms and metrics, apply policies, persist a structured plan, run
approved queries, registered metrics and sandboxed Python, and record lineage. Unknown measures become capability gaps
instead of improvised SQL.

## 2. Layers

| Layer | Where it lives | Notes |
|---|---|---|
| Ontology | `ontology_entities` / `ontology_relationships` (extended) | Entities gain sensitivity, source systems, data-quality requirements and owner; relationships gain business meaning, directionality, retrieval strategy and validation rules. `GET /api/studio/ontology/impact` shows what a change would affect. |
| Business glossary | registry kind `glossary_term` | Definition, synonyms, context, related metrics and entities, example questions. `planning.resolve_terms` maps analyst wording onto published terms. |
| Metric registry | registry kind `metric`, engine `shared/python/secforce_shared/studio/metrics.py` | Calculation (`from`/`where`/`value`), time window, dimensions, filters, minimum sample and validation rules. SQL is compiled from the spec, with values bound and never interpolated, then validated by the existing SQL validator. Testing a draft compares it with the published version on the same data. |
| Query registry | registry kind `query_template`, `shared/python/secforce_shared/studio/queries.py` | Parameterised read-only SQL with typed, bounded parameters, a row cap and intent patterns that let retrieval questions use it directly. |
| Data sources | registry kind `data_source` | Provider, schema, read-only role, tables, freshness SLA and quality rules. Connection secrets are referenced by environment variable name only, and validation rejects inline credentials. |
| Capabilities | `capabilities` (extended) + kind `capability_revision` | New fields: category, required metrics, Python requirements, evidence requirements, validation criteria, follow-ups, output schema, owner and approval status. Editing a published capability creates a revision; publishing it updates the live row and writes a `capability_versions` entry. Clone, usage history and dependencies are available. |
| Playbooks | `playbooks` (extended) + `playbook_versions` + kind `playbook_revision` | New step types `query`, `metric`, `sandbox` and `approval`, plus `depends_on` (a step is skipped unless every step it depends on succeeded). Published playbooks are edited through revisions. |
| Security context | registry kind `security_context`, `shared/python/secforce_shared/security_context.py`, `agent/secforce_agent/context/` | SME-managed definitions, classification criteria, risk rules, interpretation guidance and policies with structured conditions and effective dates. The agent retrieves only the published definitions relevant to a question, applies them to the data with three-valued logic and cites them by name and version. See [security-context.md](security-context.md). |
| Agent policies | registry kind `policy`, `shared/python/secforce_shared/studio/policies.py` | Scopes are platform, domain, capability and role. Policies merge with "most restrictive wins": lower minimums, false over true for permissions, the lower sensitivity ceiling, and the union of denials. The question text never reaches this code, so the LLM cannot loosen a policy. |
| Output and evidence schemas | registry kind `output_schema`, `shared/python/secforce_shared/studio/schemas.py` | `data_table`, `metric_comparison`, `trend_analysis`, `distribution`, `security_signal`, `diagnostic_explanation` and `investigation_report`. Severity, confidence and completeness are separate fields, and findings and hypotheses are kept apart. Every answer is checked for conformance, and the result is recorded in lineage. |
| Python sandbox | `agent/secforce_agent/sandbox/` | See §5. |
| Plans | `analysis_plans`, `plan_steps` | Persisted for every interactive, discovery and scheduled run. |
| Actions Catalog | kind `action` | Governed actions proposed for matching signal outcomes; see `docs/actions-catalog.md`. |
| Evaluation | `eval_runs`, `eval_results`, `agent_observations`, kind `eval_case` | See §6. |

## 3. Request flow (LangGraph)

```
understand → classify_request ─┬→ explore → generate_findings …           (conversational ranking / drill-down / compare)
                               └→ identify_domain → resolve_business_context → resolve_entities → discover_relationships
   → select_capabilities → refine_capabilities → validate_policies → retrieve_playbooks → build_plan → plan_analysis
   → review_plan (interrupt when approval is required) → execute_playbooks → orchestrate_analysis
   → ad_hoc_query (guarded) → compare_baselines → discover_patterns → validate_signals → diagnose
   → investigate_further → score_and_prioritize → generate_findings → assemble_evidence → respond
```

* **classify_request**: retrieval, descriptive/comparative, diagnostic, discovery or unsupported, plus complexity and
  reasons. It overrides the conversational reading when an approved query answers the question (Scenario A), or when the
  question is diagnostic ("why is X deteriorating", Scenario C) or open discovery.
* **refine_capabilities**: retrieval answered by an approved query needs no capability. Diagnostic requests lead with
  diagnostic capabilities. Unsupported requests run nothing. Capabilities or playbooks that are not published are set
  aside with a reason.
* **validate_policies**: computes the effective policy for the domains, capabilities and role. It blocks capabilities
  above the role's sensitivity ceiling or explicitly denied, sets query, row and Python budgets on the executor, and
  audits every block.
* **plan_analysis**: persists an `AnalysisPlan` with typed steps (query, metric, capability, relationship, python,
  validate, llm, gap) with dependencies and conditions. The plan records the objective, scope, terms, entities,
  relationships, metrics, capabilities and playbooks, expected outputs, validation and budget. It **pins versions** of
  every capability, playbook, metric, query, glossary term, policy and output schema, plus an ontology fingerprint.
  Approval is required when policy names the request category, when *Settings → Agent behaviour → require plan
  approval* is on (except for retrieval answered by a pre-approved query), or when a playbook declares an approval step.
* **review_plan**: plan lifecycle `draft → awaiting_approval → approved → running → completed | failed | cancelled`.
  Approving a revision (`plan_id`) swaps in its capabilities and time window and cancels the superseded plan.
* **orchestrate_analysis**: runs the approved query (masked per policy) and registered metrics by dimension, building a
  `metric_comparison` view with best, worst, spread and z-score outliers. For diagnostic subjects it also explores
  relationships. Each plan step's status, attempts, timing and output are recorded.
* **ad_hoc_query (guarded)**: free-form SQL is skipped when an approved query or metric answered the question, when the
  request is unsupported, or when policy forbids it.
* **diagnose**: surfaces the playbook's diagnosis (supported versus ruled-out factors). For discovery, it runs a sandboxed
  cross-signal analysis that finds entities flagged by several analyses.
* **investigate_further**: dynamic plan revision. Within the remaining budget, it runs follow-up capabilities named by
  the capability or suggested by supported factors, and appends them to the plan as dynamic steps.
* **assemble_evidence**: lineage (finding → capability version → playbook → SQL → tables → sandbox runs), output-schema
  conformance, the investigation report for discovery requests, capability-gap recording, and plan finalisation. The
  summary is returned to the UI as `analysis`.

### 3a. Domain-first analysis (`agent/secforce_agent/agents/domain_scope.py`)

*Enterprise-wide does not mean cross-domain.* Every interactive request is answered within the narrowest relevant InfoSec
domain (the domain of the question's subject: Vulnerability Management, Security Operations, Third-Party Risk, IAM).
Within that domain the analysis is enterprise-wide: every application, team, vendor or detection rule is ranked, trended
and compared. Another domain is used only when:

| `requested_by` | When |
|---|---|
| `question` | the question asks for it (*cross-domain*, *across domains*, *correlate with…*) or names things from two domains (*incidents connected to vulnerable servers*, *security concern including incidents*). Shared entities (business services belong to VM and TPRM) and generic words (*signals*, *events*, *service*) do not count; the longest phrase wins (*remediation actions* is TPRM, not VM *remediation*). |
| `user_approval` | the user picks a recommendation (*Expand this analysis to Security Operations (SOC)*). The chat API re-runs the previous question, with its working set, and adds that domain. |
| `follow_up` | a follow-up that names nothing outside the previous answer's domains keeps that answer's scope. |
| `picker` / `job` | the chat domain picker, or a discovery/scheduled job's configured domains. |
| `default` | otherwise: one domain. |

How the scope is enforced:

* `identify_domain` decides the scope; `select_capabilities`, `refine_capabilities` and `investigate_further` drop
  capabilities and follow-ups from domains outside it (recorded in the trace as `outside_domain_scope`).
* `discover_patterns` runs no cross-domain queries for a single-domain answer. It lists, from the ontology alone, which
  other domains the findings connect to (`cross_domain_suggestions`) and the answer offers them as an explicit choice.
* Conversational exploration (rank / drill-down / compare) keeps to Vulnerability Management: linked incidents (SOC) and
  third parties (TPRM) are neither queried nor scored, and the security-concern lens is re-weighted over the remaining
  factors. Views carry `excluded_domains`.
* In cross-domain mode each domain in scope keeps at least one analysis (its domain agent), the plan gains a
  *Correlate findings across …* step, and every cross-domain link checks whether the linked records were also flagged by
  the other domain's own analyses. Corroborated links are classified `potential` (not a bare hypothesis) and name the
  corroborating capability and ids.
* The answer ends with a scope line, and each chat answer returns `domain_scope`, `cross_domain_suggestions` and
  `plan_view` (scope, data sources, ordered plan steps with status, each capability's playbook steps, and where Python ran).

Checkpoints use LangGraph's `MemorySaver` (see limitations). Plans, steps, lineage and versions are persisted in
PostgreSQL, so plan inspection, step retry and plan resume work from the database.

## 4. Governance

* **Identity and roles**: `X-SecForce-User` and `X-SecForce-Role` headers, defaulting to *Settings → governance*.
  `admin` and `sme` can author. `admin` and `approver` can approve and publish. `analyst` is read-only in the Studio. Role
  policies (for example `role-contractor`) tighten what the agent may do for that role.
* **Four-eyes**: set `governance.require_separate_approver` to stop authors from approving their own changes.
* **Publish workflow**: with `governance.enforce_publish_workflow` (the default), editing a *published* capability or
  playbook returns `202` with a draft revision instead of changing the live definition. New capabilities and playbooks
  start as drafts that agents ignore until they are published.
* **Rollback**: re-publish any superseded or inactive version (`…/versions/{v}/restore`).
* **Audit**: every create, update, validate, test, submit, approve, reject, publish, deactivate, clone, delete, policy
  block, gap and evaluation run is recorded with actor, role, version and details.
* **No auto-publishing from feedback**: evaluation failures and negative analyst feedback become `agent_observations`
  for SME triage. Nothing changes a definition except a human publishing it.

## 5. Python sandbox

`agent/secforce_agent/sandbox/executor.py` (parent) and `child.py` (child):

* **Ephemeral**: a fresh process per run in a temporary directory that is deleted afterwards. An optional Docker backend
  (`SANDBOX_BACKEND=docker`, image `SANDBOX_IMAGE`) runs with `--network none --read-only --cap-drop ALL`, memory and
  CPU limits, and `--pids-limit`.
* **No network, no secrets**: the child gets an empty environment (PATH, HOME and TMPDIR only) and runs with `python -I`.
  Socket creation is blocked in-process (and by Docker networking when that backend is used).
* **Static checks** before execution: an allow-list of imports (pandas, numpy, math, statistics, json, collections,
  itertools, datetime, functools, re); no dunder access, no `open`, `exec`, `eval`, `compile` or `__import__`, no
  file/IO methods such as `read_csv` or `to_csv`; the code must assign `result`.
* **Resource limits**: wall-clock timeout, CPU seconds, address space, file size and open files (rlimits); input-row and
  output-size caps.
* **Input/output validation**: inputs are passed as JSON-serialised frames and the output must be JSON-serialisable and
  within the size cap.
* **Audit**: every run, including rejected ones, is stored in `sandbox_executions` with the code, its SHA-256, origin
  (registered, LLM-generated or SME test), limits, input summary, status, result, stdout, error and duration.
  `GET /api/studio/sandbox/executions` lists them.
* **Policy**: `python.enabled`, `allow_llm_generated` (off by default), the timeout, memory and allowed libraries come
  from the effective policy.

## Follow-ups in a conversation

A follow-up that names something from an earlier signal is not necessarily about that signal. When signal resolution
finds a candidate (`investigation/resolve.py`), the follow-up decision (`investigation/follow_up.py`) picks the path:

| Path | Example |
|---|---|
| signal drill-down | "Tell me more about Risk Service", "why are these applications slow to fix?" |
| records | "show me all vulns for Risk Service", "list the vulnerabilities for these applications" (every entity of the signal) |
| new analysis | "show me apps which require immediate attention" |

The language model decides in the understanding call the investigation makes anyway (`Understanding.follow_up`, given
the conversation's signals numbered); that understanding is reused, so the model is still called once per question.
Rules check the answer (a signal it names must be in the conversation; low confidence is not used) and decide alone
when the model is unavailable: a records request without "investigate / tell me more / why" or a signal word goes to
records. Clicking a signal, quoting its title or "signal 2" never asks the model. Words that judge rather than filter
("require immediate attention", "riskiest", "most urgent") never produce a full record list.

`python -m secforce_agent.agents.follow_up_eval --llm both` runs the multi-turn cases (rules vs the configured model);
`needs_llm` cases are wording only the model is expected to handle.

## Switching knowledge off

| What | Where | Effect on the agent |
|---|---|---|
| A whole kind: business glossary, metrics, approved queries, security context, actions, analytical catalog (capabilities and playbooks) | Settings → *Knowledge the agent uses* (section `knowledge`) | Ignores every item of that kind. Capabilities whose playbooks compute registered metrics or run approved queries are switched off with their kind. The catalog off means questions are answered with data queries. |
| One registry item (glossary term, metric, query, policy, output schema, data source, evaluation case, security context, action) | Its Studio page → *Deactivate* (restore with *Reactivate*) | Stops using it. |
| One capability | Analytical Catalog → capability → *Deactivate* | Stops running it. |
| One playbook | Playbooks → playbook → *Deactivate* | Every capability using it stops running. |
| One domain | Settings → *Domains* | Does not scope questions to it and does not run its capabilities. At least one domain stays enabled. |
| One relationship | Ontology → relationship → *Deactivate* | Capabilities that need it are blocked. |
| A prompt, an external feed | Prompt Management, External Data Sources | Hidden from the library; not synced. |

Agent policies, output schemas (as a kind) and the ontology are guardrails and structure, so they cannot be switched off
as a whole. The internal metadata API (`admin_api/routers/metadata.py`) enforces the switches, so every agent read
honours them; a capability switched off by Settings, its domain or its playbook reads as `inactive` with an
`inactive_reason`, and the trail says so when no capability is available.

## 6. Evaluation

Evaluation cases (`eval_case`) hold a question and expected behaviour: category, approved query, metrics and
dimension, capabilities that must or must not be used, whether Python is used, approval, output schema, minimum
supported factors, mentions, finding count and ranking, gap recording, and "invents no metric". `POST /api/evaluation/runs`
runs them through the real graph using published definitions. It records pass/fail per check, latency, query count and
LLM calls (the cost driver), plus a snapshot of every published definition version, so `GET /api/evaluation/compare`
shows regressions, fixes and which definitions changed between runs. Failed checks become observations.

### Capability selection

The language model proposes capabilities and the rules check them (`agents/nodes/core.py`, `select_capabilities`):

* **What the model sees.** Each capability's id, domain, name, perspective (descriptive, diagnostic, predictive or
  prescriptive), what its results are grouped by, description, up to three questions it answers, and its main limit
  (`llm.catalog_text`).
* **What it returns.** Up to three picks, each with a confidence (high, medium, low) and a one-sentence reason, and
  whether the catalog fits the question (`fits`, `partial`, `none`) with the missing analysis when it does not.
  `llm.settle` keeps the high- and medium-confidence picks that exist in the catalog; low-confidence and unknown ones are
  set aside with the reason.
* **Nothing fits.** No capability is forced onto the question: the keyword fallbacks (best capability of the asked
  perspective, cross-domain candidates, grouping) are skipped, the question is answered with a data query, and a
  capability gap is recorded with resolution `general_purpose_path`, the missing analysis and the picks considered.
  Approved queries and record requests are not gaps.
* **Trail.** The *Understand* step records the picks, confidence, reasons, catalog fit, and who picked: the language
  model, or keyword rules (none configured, or its call failed, with the error type). Each selected capability's reason
  includes the model's reason.

Selection cases live in `domains/_shared/studio.selection.yaml` (32 questions across the four domains). Their `expected`
uses `capabilities_first`, `capabilities_any`, `capabilities_none` and `no_capability`; `needs_llm` marks a paraphrase or a
"nothing fits" judgement that keyword rules are not expected to pass, so it is scored only with a model. They run end to
end in the Studio's evaluation, and selection-only (seconds, no capability runs) with the model off, on, or both:

    docker compose exec agent python -m secforce_agent.agents.selection_eval --llm both

Add a question there whenever a real question picks the wrong capability.

## 7. Scenarios A–F (all covered by `agent/tests/test_intelligence.py` and the seeded evaluation cases)

| Scenario | Question | What happens |
|---|---|---|
| A retrieval | "Show me the top 10 applications with the most critical vulnerabilities." | Classified as retrieval; approved query `vm.top_apps_by_severity` (severity = critical, limit = 10); no capabilities, no Python, no approval; `data_table` output. |
| B comparative | "Compare remediation performance across application owners." | Glossary maps "remediation performance" to *Remediation effectiveness*; metrics remediation rate, MTTR and SLA compliance computed by owner (pinned versions); `metric_comparison` with outliers; VM-011 adds supporting signals. |
| C diagnostic | "Why is the vulnerability posture of Policy Engine deteriorating?" | Subject resolved (APP006); VM-D01 runs the *Posture Deterioration Diagnosis* playbook: approved queries, a registered metric, and an 8-factor sandboxed Python step. Supported factors (SLA breaches, faster inflow, remediation not keeping pace, more severe mix) are separated from ruled-out ones; relationships to servers, owner and team are explored; follow-ups VM-004 and VM-014 are added dynamically. |
| D discovery | "Analyze all vulnerability data and identify the 5 most important security signals." | Up to 12 capabilities within budget; sandboxed cross-signal pattern analysis; ranked to the requested count with hypotheses kept separate; `investigation_report` with objective, plan, methodology, findings, evidence, recommendations and limitations. |
| E metric change | SME edits `remediation_rate` | A draft is created, validated, tested against the live version (per-dimension deltas), submitted, approved and published, and the old version is superseded. A plan created before the change still uses the version it pinned; new requests use the new one. Rollback re-publishes the old version. |
| F unsupported | "What is the return on investment of our vulnerability remediation program?" | No registered metric or term defines "return": no capability, no ad-hoc SQL and no findings. The answer explains the limitation and suggests registered measures, and a capability gap is recorded for SME review. |

## 8. UI

* **Admin portal** (`/admin`): the overview and the sidebar are built from one list (`admin/web/src/pages/Admin/areas.ts`), so
  each area appears once under one name. **Agent Intelligence Studio** is the first group: Ontology, Business Glossary,
  Metric Registry, Analytical Catalog (governance and usage tab, clone and submit), Playbooks (step types and
  dependencies), Query Registry, Agent Policies and Output Schemas. **Quality & governance**: Evaluation & Testing and
  Governance (review queue with diffs, gaps, observations and the audit trail). Then Prompt Management, Data Explorer and
  Settings. The overview also shows what is waiting for review and recent activity; the former hub `/admin/studio`
  redirects to it. Registry items share one page with versions, lifecycle buttons, validation, test (with version
  comparison), diff, dependencies and history. An *Acting as* picker sets the user and role headers, because there is
  no login yet.
* **Analyst workspace → Analysis Plans** (`/plans`): inspect a plan, approve or reject it, revise it in plain language
  ("also include VM-014", "only the last 30 days", "no Python"), retry failed steps, resume, cancel and see history.
* **Chat**: each answer shows the governed details (request type, plan link, business terms, metric versions, metric
  comparison tables, approved-query tables with their SQL, diagnosis, gap notice, schema conformance and policy).

## 9. API summary

* `/api/studio/{kind}`: list and create. `/api/studio/{kind}/{key}`: detail, `diff`, `draft` and `deactivate`.
  `/api/studio/{kind}/{key}/versions/{v}`: update, `validate`, `test`, `submit`, `approve`, `reject`, `publish` and
  `restore`.
* `/api/studio/overview`, `/audit`, `/governance/queue`, `/policies/effective`, `/gaps`, `/observations`,
  `/sandbox/executions` and `/ontology/impact`.
* `/api/plans`: list, detail, `approve`, `reject`, `revise`, `steps/{id}/retry`, `resume` and `cancel`.
* `/api/evaluation/runs` (list and run), `/runs/{id}` and `/compare?a=&b=`.
* `/api/capabilities/{id}/clone`, `/submit` and `/usage`. The capability and playbook `PUT` returns `202` plus a
  revision for published items.

## 10. Limitations and what is not done

* **Authentication**: there is no login. Roles come from request headers, which is fine for a single-user or dev
  deployment. Production needs an authenticating proxy that sets these headers and strips client-supplied ones.
* **Checkpoint persistence**: LangGraph checkpoints use the in-memory saver, so a plan paused for approval cannot be
  resumed through the graph after an API restart. The persisted plan still allows inspection, step retry and step-level
  resume, but not a full graph resume. Switching to `langgraph-checkpoint-postgres` is the next step.
* **Sandbox isolation**: the default subprocess backend relies on static checks, rlimits and an in-process socket block.
  It is not a security boundary against a determined attacker. Use `SANDBOX_BACKEND=docker` (or gVisor or Firecracker)
  for untrusted code (no sandbox image is shipped; build one with Python, pandas and numpy and set `SANDBOX_IMAGE`).
  LLM-generated Python is disabled by policy by default, and the shipped code paths only run
  registered code.
* **Classification**: rule-based, using glossary, metric and query registries plus regexes. A live LLM is used only for
  natural-language plan revision fallback. Phrasings outside the patterns fall back to the existing pipeline.
* **Plan revision** understands capability ids, time windows, registered metric names and "no Python". Free-form
  restructuring is not supported.
* **Ontology edits** are audited and gated by role but applied immediately (they were already live-editable before this
  change). They do not go through the draft and publish workflow yet. Impact analysis is available before editing.
* **Domain coverage**: Vulnerability management has the full set (glossary, 8 metrics, 8 queries, diagnostic
  capability, evaluation cases). SOC, TPRM and IAM have starter metrics, queries and annotations only. IAM is a minimal
  new pack (one entity, one relationship and one capability).
* **UI**: definitions are edited as JSON with validation. There are no form builders per kind and no drag-and-drop
  playbook canvas (the existing step-list editor is extended instead).
