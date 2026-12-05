# Agent workflows

The agent is a LangGraph `StateGraph` (`agent/secforce_agent/agents/graphs/investigation.py`) with a `MemorySaver` checkpointer. It runs in three modes: **interactive** (chat), **discovery** (autonomous) and **scheduled** (jobs). All three share one graph; the mode changes how capabilities are chosen and how results are ranked.

## The workflow

| # | Node | What it does |
|---|---|---|
| 1 | `understand` | Parse intent with structured output (`Understanding`: domains, entities, metrics, time window, intent). With no LLM key, deterministic keyword and catalog matching. |
| 2 | `identify_domain` | Pick domains from the request, an explicit filter, or domain keywords. |
| 3 | `resolve_entities` | Map terms to ontology entities (names, synonyms, attribute synonyms). |
| 4 | `discover_relationships` | Relationships among resolved entities, flagging cross-domain ones. |
| 5 | `select_capabilities` | Score active capabilities by keyword, entity and example-question overlap. Capabilities whose required entities or relationships are missing or inactive are listed as blocked, with the reason. Discovery mode selects the top N by priority per domain. |
| 6 | `retrieve_playbooks` | Load each capability's playbook and merge parameters (playbook, then capability, then run overrides). |
| 7 | `build_plan` | Steps, estimated query count versus budget, row limit, lookback. |
| 8 | `approve_plan` | **Human in the loop.** When `agent.require_plan_approval` is on and the mode is interactive, the graph calls `interrupt()`. The API persists the investigation as `awaiting_approval`, and `POST /api/investigations/{id}/resume` continues it with `Command(resume={"approved": bool})`. |
| 9 | `execute_playbooks` | Run each playbook through the playbook engine, streaming `capability_*` and `playbook_step` events. |
| 10 | `ad_hoc_query` | Only when no capability matched. With a live LLM, generate SQL from the ontology schema context; it is validated before execution, and rejected SQL is reported (never run). Without one, run the best matching relationship joined to both entity tables, plus an aggregate. |
| 11 | `compare_baselines` | Attach prior-window and peer baselines and the trend comparison to each signal. |
| 12 | `discover_patterns` | Cross-domain: follow ontology paths from flagged entities to other domains' signal endpoints and propose **hypotheses**, for example "applications flagged by VM-001 connect to 188 security incidents". |
| 13 | `validate_signals` | Drop signals without evidence rows or below `limits.min_confidence`. Classify each signal as **confirmed**, **potential** or **hypothesis**. |
| 14 | `score_and_prioritize` | Score business impact, security severity, trend deterioration, statistical deviation, persistence, confidence and data completeness, then combine them into a weighted priority. Severity and confidence stay separate. |
| 15 | `generate_findings` | Executive narrative (LLM, or a template without a key) and follow-up questions. Tokens stream to the UI. |
| 16 | `respond` | Assemble the structured result. |

Each node is wrapped by `@node`, which times it, emits `node_start` and `node_end`, records the number of governed queries it ran, and appends a UI-safe trace record. That record holds the summary and details, never prompts or credentials. Exceptions are caught per node and recorded, so one failing step degrades the investigation instead of aborting it.

### Exploration branch

When `understand` recognises a ranking, drill-down or comparison request (see [conversational-exploration.md](conversational-exploration.md)),
the graph takes a short branch instead: `understand → explore → generate_findings → respond`. `explore` runs governed SQL
and pandas scoring through `ApplicationRiskModel` and returns a structured **view** (ranked table, application profile or
comparison) plus a **focus**, the applications the answer is about. The chat API passes the previous answer's focus back
in as `context`, so "these", "it" and "the second one" resolve to it.

## Streaming events (SSE)

`POST /api/chat/conversations/{id}/messages`, `POST /api/investigations/discovery` and `POST /api/investigations/{id}/resume` return `text/event-stream`:

| Event | Payload |
|---|---|
| `open` | `{}` |
| `investigation` | `{id, mode, llm: {provider, model, live}}` |
| `node_start` / `node_end` | `{node, title}` / `{node, title, summary, details, status, duration_ms, queries}` |
| `capability_start` / `capability_end` | `{id, name}` / `{id, name, status, signals}` |
| `playbook_step` | `{capability_id, step, name, type}` |
| `token` | `{text}`: narrative streaming |
| `approval_required` | `{investigation_id, plan, capabilities}` |
| `result` | the structured result: insights, entities, relationships, capabilities, adhoc, follow_ups, … |
| `error` | `{message}` |
| `done` | `{}` |

## Playbook engine

`agent/secforce_agent/playbooks/engine.py` executes typed steps over an `AnalysisContext` that holds the datasets (`ctx.data`), scalar values (`ctx.values`) and the query executor.

| Type | Behaviour |
|---|---|
| `relationship` | Resolve and verify ontology relationships, returning row counts and samples. |
| `sql` | Run a validated query. `query` may be literal SQL or `$params.query`. Bind parameters are `:as_of`, `:since`, `:prior_since`, `:lookback_days` and any `params` (for example `{"ids": "$values.flagged_ids"}`). |
| `python` | A registered analysis function (`derive_columns`, `window_comparison`, `filter_criteria`). |
| `stats` | `population_stats`, `series_trend`, `group_trend`, `distribution_shift`, `baseline_validation`, `trend_gate`. |
| `condition` | A safe expression over values. If it is false, `else: stop` ends the playbook with no signal. |
| `validate` | Data-quality gates (`min_rows`, `min_completeness`). |
| `llm` | `llm_hypotheses`. The output is always labelled as needing validation. |
| `output` | `build_signal` assembles the evidence-backed signal. |

Expressions and text templates are evaluated by a restricted AST evaluator (`agent/secforce_agent/analytics/expressions.py`). Arithmetic, comparisons, boolean logic, `in`, and a small set of functions are allowed; attribute access, calls to arbitrary names, comprehensions and lambdas are not.

## LLM abstraction

`agent/secforce_agent/agents/llm.py` resolves the provider: `auto` tries Anthropic (`ANTHROPIC_API_KEY`, default model `claude-sonnet-5-5`), then OpenAI (`OPENAI_API_KEY`, default `gpt-4.1`), then OpenRouter (`OPENROUTER_API_KEY`, default `~anthropic/claude-sonnet-latest`, any OpenRouter model id via `LLM_MODEL` or Settings), then the local **mock**. OpenRouter uses `ChatOpenAI` pointed at `OPENROUTER_BASE_URL` (default `https://openrouter.ai/api/v1`). Structured outputs use LangChain `with_structured_output` with Pydantic models (`Understanding`, `GeneratedSQL`); on OpenRouter they use tool calling, which works across the models it routes to. The mock is deterministic (keyword and catalog matching, template narratives, rule-based hypotheses), so every flow works offline and in tests. To add a provider, implement it in `LLMClient.chat()` and add it to `DEFAULT_MODELS`.

## Persistence

`agents/runner.py` writes an `Investigation` (question, mode, domains, capabilities, entities, relationships, plan, queries, summary, errors, timing), one `InvestigationStep` per node, and one `Insight` per finding (full payload as JSONB). Chat messages store the result metadata so conversations re-render with their cards. Scheduled runs link `JobRun → Investigation → EmailMessage`.
