# Metric service

Every metric in the Metric Registry can be retrieved through one call: the metric's key, a list of filters, and the
output wanted. The service resolves the published (or a named) version, checks the filters against the metric's typed
parameters, and fetches the value from wherever the metric lives: the warehouse (SQL), a REST API, or an MCP server.
The answer has the same shape whatever the source, and every call is recorded in the query log, so lineage and the
execution trail show it.

Agents use the same service: playbook `metric` steps and the intelligence layer call `compute_metric`, which hands a
metric with an API or MCP source to the service.

## Request

`POST /api/metrics/retrieve` (chat API) → `POST /v1/metrics/retrieve` (agent service)

| Field | Meaning |
|---|---|
| `metric` | Metric key, e.g. `mean_time_to_remediate` (required) |
| `version` | A specific published version; default the live one |
| `output` | `value` (one number), `breakdown` (one value per dimension member), `trend` (one value per period) or `raw` (the records behind the metric, one page at a time) |
| `filters` | `[{field, op, value}]`, or the short form `{field: value}` (a list means `in`) |
| `dimension` | One of the metric's dimensions; required for `breakdown`, optional for `trend` |
| `period` | `day`, `week`, `month` or `quarter` for `trend` (default month) |
| `window_days`, `as_of` | The time window; default the metric's own window ending now |
| `subject_ids` | Scope to specific entities (the metric's `subject_column`) |
| `page`, `page_size`, `sort`, `descending` | Paging and order for `raw`; `page_size` is capped by the metric's `raw.max_page_size` |

Operators: `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `between`, `contains`, `is_null`. A filter on a field
the metric does not declare, an operator the parameter does not allow, or a value of the wrong type is rejected with
HTTP 400 and a message that says which.

## Response

```jsonc
{"metric": {"key": "...", "version": 3, "name": "...", "unit": "days", "higher_is_better": false},
 "output": "raw",
 "value": 41.2, "sample_size": 812,                     // value output
 "rows": [...], "columns": [...], "row_count": 50,
 "pagination": {"page": 1, "page_size": 50, "total": 812, "pages": 17, "has_more": true},   // raw output
 "stats": {...},                                        // breakdown and trend: n, mean, best, worst
 "time_window": {"start": "...", "end": "...", "days": 180},
 "filters": [...],                                      // the filters as applied
 "source": {"type": "sql" | "api" | "mcp", "request": "..."},
 "lineage": [...],                                      // the query log entries of this call
 "validation": {"ok": true, "issues": []},
 "duration_ms": 37}
```

`GET /api/metrics/{key}` describes what can be asked: outputs, dimensions, periods, parameters (with type, operators
and allowed values), raw columns and page sizes.

## Defining a metric for the service

These fields sit next to the existing ones (`from`, `where`, `value`, `dimensions`, `time_column`, ...):

```yaml
parameters:          # typed filters; legacy `filters: {name: column}` still work as string parameters
  - {name: severity, type: enum, column: v.severity, values: [critical, high, medium, low], operators: [eq, in]}
  - {name: team, type: string, column: t.name, join: "JOIN secdata.teams t ON t.team_id = a.team_id"}
  - {name: cvss_score, type: number, column: v.cvss_score, operators: [gte, lte, between]}
raw:                 # the records behind the metric, for the raw output
  columns: [{name: vulnerability_id, select: v.vulnerability_id}, {name: cvss_score, select: v.cvss_score}]
  key: vulnerability_id        # unique column used as the tie-breaker (default the first column)
  order_by: v.detected_at DESC
  page_size: 50
  max_page_size: 500
outputs: [value, breakdown]    # optional: limit what callers may ask
```

### API and MCP sources

A metric whose numbers live in another system names a published `data_source` and maps each output it offers:

```yaml
source:
  type: api                          # or mcp
  data_source: intel-api
  outputs:
    value:
      path: /v2/metrics/exposure     # relative to the data source's base_url
      query: {bu: "{{filters.business_unit}}", since: "{{since}}"}
      mapping: {value: data.value, sample_size: data.n}
    raw:
      path: /v2/findings
      query: {page: "{{page}}", size: "{{page_size}}"}
      mapping: {rows: items, total: total}
```

For MCP, an output names a `tool` and its `arguments` instead of a path. Template placeholders: `{{filters.<name>}}`,
`{{dimension}}`, `{{period}}`, `{{since}}`, `{{until}}`, `{{as_of}}`, `{{window_days}}`, `{{page}}`, `{{page_size}}`,
`{{offset}}`, `{{sort}}`, `{{descending}}`, `{{subject_ids}}`. Mapping paths are dotted (`data.items`); for
breakdown and trend rows, `dimension`, `period`, `value` and `sample_size` name the fields of each row.

The data source (Studio, kind `data_source`):

| Field | Meaning |
|---|---|
| `provider` | `http` or `mcp` |
| `base_url` / `url` | The API's base URL, or the MCP server's Streamable HTTP endpoint |
| `auth` | `{type: none \| bearer \| header, env: ENV_VAR_NAME, header: X-API-Key}`; the secret is read from the environment, never stored |
| `timeout_seconds` | Default 10 |
| `allowed_methods` | HTTP methods allowed (default GET only) |
| `allowed_tools` | MCP tools allowed (default any) |
| `read_only` | Must not be false |

Calls stay on the source's own host (absolute paths and redirects are refused), responses are capped at 2 MB, and
each call is written to the query log with kind `api` or `mcp`. The execution trail labels these as API and MCP calls.

## Testing in the Studio

The metric's Test tab has a retrieval form built from its definition: pick an output, dimension, period, page and sort,
and add typed filters. Leave the output empty for the classic test, which compares the draft with the published version.
Validation checks the contract: known outputs and operators, parameter types, raw columns, and for API or MCP metrics
that the data source is published and each output has a path or tool.
