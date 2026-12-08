# Dataset queries and the MCP server

Every ontology dataset (an entity and its source table) can be queried with typed parameters instead of SQL: filters,
groupings, measures and the output shape wanted (a table of records, a count, an aggregate or a pivot). The same
interface is offered three ways:

- **MCP**: `POST /mcp` on the agent service (Streamable HTTP, JSON responses), one `query_<dataset>` tool per dataset;
- **REST**: `GET /v1/datasets`, `GET /v1/datasets/{key}`, `POST /v1/datasets/{key}/query` on the agent service;
- **inside the agent**: when no catalog capability answers a question, the model fills in a dataset query; generated
  SQL is used only when it says the question cannot be expressed as one, or its query is rejected twice.

Free-form SQL stays available, but as the last resort: the MCP `run_sql` tool needs a stated reason, and the agent labels
a generated query "last resort" with the reason a dataset query was not used.

## Why

- **Governed by construction.** A query is compiled from the ontology; caller text reaches the SQL only as bound
  parameters. The effective policy is applied before anything runs: denied datasets are not listed, restricted fields
  cannot be read, filtered, grouped or measured, and the role's sensitivity ceiling and row cap hold.
- **Easier for a model to get right.** Each tool's input schema enumerates the dataset's fields, referenced fields and
  conditions, and `describe_dataset` gives the values that exist. A wrong field or operator comes back as a precise error
  ("vulnerability has no field 'sevrity'; fields: …"), which the agent feeds back for one retry.
- **One record selection.** Queries are built on `agents/data_request.select`, the same selection data requests and
  drill-downs use, so related-dataset filters, named conditions (overdue, aged_90, …) and as-of windows mean the same
  thing everywhere, and every query is validated and logged by the `QueryExecutor`.

What it does not do: row-by-row comparisons across datasets, window functions, ratios between different datasets.
Those are what `run_sql` (or a registered metric or capability) is for.

## Request

| Field | Meaning |
|---|---|
| `dataset` | Entity key, e.g. `vulnerability` (in the URL for REST, implied by `query_<dataset>` in MCP) |
| `output` | `table` (default), `count`, `aggregate` or `pivot` |
| `filters` | `[{field, op, value}]` or `{field: value}` (a list means `in`). A field is the dataset's own (`severity`) or a directly referenced dataset's (`application.criticality`) |
| `related` | `[{dataset, filters?, ids?}]`: keep records linked to matching records of another dataset, following the ontology relationships (up to 3 hops) |
| `conditions` | Named conditions the dataset supports: `overdue`, `recurring`, `past_sla`, `aged_90`, `found_180d`, `found_365d`, `remediated_180d`, `breached_sla` |
| `ids` | Restrict to these record ids |
| `fields` | `table`: the columns to return (default every field the role may read, plus display names of referenced records) |
| `group_by` | `aggregate`: up to 4 items, `"severity"`, `"application.business_unit"` or `{"field": "detected_at", "bucket": "month"}` (`day`, `week`, `month`, `quarter`, `year`) |
| `measures` | `aggregate`: default `[{"fn": "count"}]`; see below |
| `rows`, `columns`, `measure` | `pivot`: fields down the side, one field across the top (at most 40 values), one measure in the cells |
| `sort` | `["-count", "severity"]`: fields for `table`, output columns for `aggregate` |
| `limit` | `aggregate` / `pivot` rows (default 100, max 1000) |
| `page`, `page_size` | `table` paging (default 1 and 50, max 500 and the role's row cap) |

Operators depend on the field type:

| Type | Operators |
|---|---|
| string | `eq`, `ne`, `in`, `not_in`, `contains`, `is_null` |
| number | `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `between`, `is_null` |
| time | `eq`, `gt`, `gte`, `lt`, `lte`, `between`, `last_days`, `older_than_days`, `is_null` |
| boolean | `eq`, `is_null` |

`last_days` and `older_than_days` count back from the data's as-of date, like the named conditions.

Measures: `count`, `count_distinct`, `sum`, `avg`, `min`, `max`, `median`, each with an optional `as` (output name) and
`filters` (measure a subset: `{"fn": "count", "filters": [{"field": "remediated_at", "op": "is_null", "value": true}], "as": "open"}`).
A **duration** in days is a measure over two time fields: `{"fn": "median", "field": "remediated_at", "since": "detected_at"}`.

## Response

```jsonc
{"dataset": "vulnerability", "output": "aggregate",
 "columns": ["application_business_unit", "count", "open", "median_days_to_fix"], "rows": [...], "row_count": 6,
 "truncated": false,
 "value": 94,                                   // count
 "pagination": {"page": 1, "page_size": 50, "total": 216, "pages": 5, "has_more": true}, "record_ids": [...],   // table
 "pivot": {"row_fields": [...], "column_field": "severity", "column_values": [...], "measure": "count", ...},  // pivot
 "sql": "...", "params": {...},                 // exactly what ran (parameterised)
 "explanation": "Aggregated vulnerabilities from secdata.vulnerabilities, where severity = critical, high.",
 "selection": {...},                            // the record selection, as a data request spec
 "hops": [...], "segments": [...], "data_sources": ["secdata.vulnerabilities", ...], "lineage": [...], "as_of": "2026-12-03"}
```

Requests that do not fit the dataset or the policy are refused with a message saying how (HTTP 400, or an MCP tool
result with `isError`).

## MCP server

`POST /mcp` on the agent service (`:8003`, internal), with the agent's `X-Internal-Token`. Send `X-SecForce-Role` to
query as a role; its effective policy applies (default: the baseline policy). Methods: `initialize`, `ping`,
`tools/list`, `tools/call` (single messages or batches; notifications get 202).

| Tool | What it does |
|---|---|
| `list_datasets` | The datasets the role can query |
| `describe_dataset` | Fields (type, operators, known values for low-cardinality text), referenced datasets, related datasets, conditions, outputs, measures |
| `query_<dataset>` | One per dataset; the request above, with the dataset's fields and conditions enumerated in the schema |
| `query_dataset` | The same with `dataset` as an argument |
| `list_metrics`, `describe_metric`, `retrieve_metric` | The [metric service](metric-service.md) |
| `run_sql` | Last resort: one validated read-only SELECT, `reason` required, 200 rows, restricted columns masked. Turned off with the `agent.mcp_sql_tool: false` setting |

Results come back as `structuredContent` and as JSON text (first 50 rows), so the platform's own MCP connector can use
this server as a metric `data_source`.

Example (Claude Code):

```bash
claude mcp add --transport http secforce-data http://localhost:8003/mcp --header "X-Internal-Token: $INTERNAL_API_TOKEN"
```

## In the agent

`ad_hoc_query` (and its grouped variant) first asks the model for a `DatasetQueryPlan` against a compact description of
the question's datasets (`datasets.catalog.prompt_context`). The plan is validated and run; if it is rejected, the error
goes back to the model once. Only when the model says the question is not expressible, or the retry fails, does the
step fall back to generated SQL, which the answer labels as the last resort. Settings: `llm.prefer_dataset_queries`
(default true), `llm.enable_sql_generation` (default true). The deterministic paths used without a live model are
unchanged.

## Code

- `agent/secforce_agent/datasets/` — `catalog.py` (descriptions, policy visibility), `ops.py` (typed operators), `query.py` (validate, compile, run)
- `agent/secforce_agent/agents/data_request.py` — `select()`: the shared record selection (now with typed `where` conditions)
- `agent/secforce_agent/mcp_server.py` — the MCP tools and JSON-RPC handling; routes in `service.py`
- `agent/tests/test_dataset_queries.py`
