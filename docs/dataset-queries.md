# Dataset queries and the data service (MCP)

Every ontology dataset (an entity and its source table) can be queried with typed parameters instead of SQL: filters,
groupings, measures and the output shape wanted (a table of records, a count, an aggregate or a pivot).

These data tools live in their own service, the **data service** (`mcp-server/`, port 8004), which connects to the
database itself. It offers them two ways:

- **MCP** at `/mcp` for any client: one `query_<dataset>` tool per dataset, metric tools and last-resort SQL;
- **internal REST** at `/v1/...` for the platform's services: `GET /v1/datasets[?detail=true]`, `GET /v1/datasets/{key}`,
  `POST /v1/datasets/{key}/query`, `GET /v1/metrics`, `GET /v1/metrics/{key}`, `POST /v1/metrics/retrieve`,
  `POST /v1/sql/run` (`X-Internal-Token`, `?role=`).

The agent is one of those services: when no catalog capability answers a question, the model fills in a dataset query
and the agent runs it through the data service. Generated SQL is used only when the model says the question cannot be
expressed as one, or its query is rejected twice.

Free-form SQL stays available, but as the last resort: `POST /v1/sql/run` and the MCP `run_sql` tool need a stated reason
(and a role whose policy allows ad-hoc SQL), and the agent labels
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

## The data service

A project of its own: `mcp-server/` (package `secforce_mcp`, the official MCP Python SDK, Starlette). It reads the
ontology, policies and metric definitions from the metadata tables and the security data through the read-only analytics
connection of the governed `QueryExecutor`. The query engine lives in this project (`secforce_mcp.engine`). The agent
reads every record through it: dataset queries, and also its record lists and drill-downs, which call
`POST /v1/records/select` (a record selection spec, run under the role's policy narrowed by the agent's), `POST
/v1/records/anchors` (named records in a question) and `POST /v1/records/hops` (ids reached through a relationship path).
The queries the data service ran come back with each answer and join the agent's evidence trail. Only ontology metadata
the agent plans with stays shared: the relationship graph and named conditions (`secforce_shared.ontology.graph`) and
glossary matching (`secforce_shared.studio.glossary`). See
[mcp-server/README.md](../mcp-server/README.md) for tools, settings and how to connect a client.

### Ontology tools (read-only)

Five tools help a caller find its way before it queries: `list_relationships`, `find_path`, `resolve_terms`,
`find_records` and `related_records` (REST: `GET /v1/ontology/relationships`, `GET /v1/ontology/path`,
`POST /v1/ontology/resolve`, `POST /v1/ontology/records`, `POST /v1/ontology/related`). A typical sequence:
`resolve_terms` maps "internet facing apps" to `application.internet_facing`, `find_records` turns "Advisor API" into
`APP024`, `find_path` confirms how incidents reach vulnerabilities, and `related_records` (a dataset query of the target
with a `related` filter on the ids) returns the linked records. They follow the caller's policy and never write.

## In the agent

`ad_hoc_query` (and its grouped variant) first asks the model for a `DatasetQueryPlan` against a compact description of
the question's datasets, which it reads from the data service (`secforce_shared.data_service_client`). The data service
validates and runs the plan; if it refuses it, the error goes back to the model once. If the data service is down, the step
falls back as if the question were not expressible, and says why. Only when the model says the question is not expressible, or the retry fails, does the
step fall back to generated SQL, which the answer labels as the last resort. Settings: `llm.prefer_dataset_queries`
(default true), `llm.enable_sql_generation` (default true). The deterministic paths used without a live model are
unchanged.

Every query the agent runs reaches the database through the data service, not only dataset queries: its governed
`QueryExecutor` validates and logs as before, then sends the query to `POST /v1/sql/execute` (bound parameters keep their
types), where it is validated again and run on the read-only analytics role (`secforce_shared.data_access.remote`). The
agent's container has no analytics connection (`AGENT_DATA_ACCESS=service`).

## Code

- `mcp-server/secforce_mcp/engine/` — `selection.py` (the record selection behind `/v1/records/*` and dataset queries),
  `catalog.py` (descriptions, policy visibility), `ops.py` (typed operators), `query.py` (validate, compile, run), `sql.py` (last resort),
  `explore.py` (the read-only ontology tools)
- Shared metadata: `secforce_shared/ontology/graph.py` (relationship graph, named conditions), `secforce_shared/studio/glossary.py` (glossary matching)
- `mcp-server/secforce_mcp/` — the data service: `data.py` (operations on the database), `rest.py`, `tools.py`, `server.py`
- `shared/python/secforce_shared/data_service_client.py` — the agent's client; `agent/secforce_agent/agents/nodes/core.py` `_dataset_adhoc`,
  `agent/secforce_agent/agents/data_request.py` (`find_anchors`, `_hop_ids`, `execute` call the data service)
- Tests: `mcp-server/tests/` (engine, REST, MCP), `agent/tests/test_dataset_queries.py` (the agent through the data service)
