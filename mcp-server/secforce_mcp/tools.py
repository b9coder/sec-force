"""Tool definitions and dispatch.

Tools (as plain dicts; server.py turns them into MCP types):
  list_datasets, describe_dataset         what can be queried, with fields, operators, values, related datasets
  query_<dataset>                         one per dataset, its fields and conditions enumerated in the input schema
  query_dataset                           the same with `dataset` as an argument
  list_metrics, describe_metric, retrieve_metric      the metric service
  list_relationships, find_path, resolve_terms, find_records, related_records     the ontology, read-only
  run_sql                                 last resort, with a required reason (MCP_SQL_TOOL=false removes it)

The datasets come from the ontology for the caller's role, cached for MCP_CATALOG_TTL_SECONDS, so a dataset or field the
admin publishes appears without a restart.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any

from secforce_mcp import data
from secforce_mcp.config import get_settings

OUTPUTS = ("table", "count", "aggregate", "pivot")
OPERATORS = ("eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "between", "contains", "is_null", "last_days", "older_than_days")
MEASURES = ("count", "count_distinct", "sum", "avg", "min", "max", "median")
BUCKETS = ("day", "week", "month", "quarter", "year")
TEXT_ROWS = 50  # rows repeated in the text content; structured content carries them all
READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}

INSTRUCTIONS = (
    "Query SecForce security data without writing SQL. Prefer retrieve_metric when a registered metric answers the question "
    "(list_metrics), otherwise the query_<dataset> tools: call describe_dataset first for fields, known values, referenced "
    "datasets (<dataset>.<field>) and related datasets. Outputs: table (records, paged), count, aggregate (group_by + measures), "
    "pivot (rows x columns x measure). To map a question's wording, use resolve_terms (datasets, fields, glossary, metrics) and "
    "find_records (names to ids); find_path and list_relationships show how datasets connect; related_records follows links "
    "from given records. Use run_sql only when neither can express the question, and say why in `reason`."
)

FILTERS = {
    "description": "[{field, op, value}] or {field: value} (a list value means `in`). A field is the dataset's own or "
                   "<referenced dataset>.<field>. last_days / older_than_days take a number of days before the data's as-of date.",
    "anyOf": [
        {"type": "array", "items": {"type": "object", "required": ["field"], "properties": {
            "field": {"type": "string"}, "op": {"type": "string", "enum": list(OPERATORS)}, "value": {}}}},
        {"type": "object"},
    ],
}


def query_schema(fields: list[str] | None = None, conditions: list[str] | None = None, related: list[str] | None = None,
                 with_dataset: bool = False) -> dict[str, Any]:
    """The query tool's input schema. Shared parts sit in $defs once, so a dataset's field list is not repeated per property."""
    ref = lambda name: {"$ref": f"#/$defs/{name}"}  # noqa: E731
    defs: dict[str, Any] = {
        "field": {"type": "string", **({"enum": fields} if fields else {})},
        "filters": FILTERS,
        "group": {"anyOf": [ref("field"), {"type": "object", "required": ["field", "bucket"], "properties": {
            "field": ref("field"), "bucket": {"type": "string", "enum": list(BUCKETS)}}}]},
        "measure": {"type": "object", "required": ["fn"], "properties": {
            "fn": {"type": "string", "enum": list(MEASURES)},
            "field": {**ref("field"), "description": "the field measured (not for count)"},
            "since": {**ref("field"), "description": "a duration in days: the earlier time field (field is the later one)"},
            "filters": {**ref("filters"), "description": "measure only the matching records (e.g. the open ones)"},
            "as": {"type": "string", "description": "the output column name"}}},
    }
    props: dict[str, Any] = {
        "output": {"type": "string", "enum": list(OUTPUTS), "default": "table",
                   "description": "table: records, a page at a time; count; aggregate: one row per group_by combination with "
                                  "the measures; pivot: rows down the side, columns across the top, one measure in the cells"},
        "filters": ref("filters"),
        "related": {"type": "array", "description": "keep records linked, through ontology relationships, to matching records of another dataset",
                    "items": {"type": "object", "required": ["dataset"], "properties": {
                        "dataset": {"type": "string", **({"enum": related} if related else {})},
                        "filters": {"$ref": "#/$defs/filters", "description": "on that dataset's own fields"},
                        "ids": {"type": "array", "items": {"type": "string"}}}}},
        "conditions": {"type": "array", "items": {"type": "string", **({"enum": conditions} if conditions else {})},
                       "description": "named conditions, e.g. overdue"},
        "ids": {"type": "array", "items": {"type": "string"}, "description": "restrict to these record ids"},
        "fields": {"type": "array", "items": ref("field"), "description": "table: the columns to return"},
        "group_by": {"type": "array", "items": ref("group"), "maxItems": 4, "description": "aggregate: fields to group by; time fields may be bucketed"},
        "measures": {"type": "array", "items": ref("measure"), "description": "aggregate: default [{fn: count}]"},
        "rows": {"type": "array", "items": ref("group"), "description": "pivot: fields down the side"},
        "columns": {**ref("group"), "description": "pivot: the field across the top"},
        "measure": {**ref("measure"), "description": "pivot: the cell value (default count)"},
        "sort": {"type": "array", "items": {"type": "string"}, "description": "'field' or '-field' (descending); aggregate sorts by output columns"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
        "page": {"type": "integer", "minimum": 1},
        "page_size": {"type": "integer", "minimum": 1, "maximum": 500},
    }
    if with_dataset:
        props = {"dataset": {"type": "string", "description": "a dataset key from list_datasets"}, **props}
    return {"type": "object", "properties": props, "$defs": defs, **({"required": ["dataset"]} if with_dataset else {})}


# ----------------------------------------------------------------------------- catalog (per role, cached)
_cache: dict[str | None, tuple[float, list[dict[str, Any]]]] = {}
_lock = threading.Lock()


def catalog(role: str | None) -> list[dict[str, Any]]:
    ttl = get_settings().catalog_ttl_seconds
    with _lock:
        hit = _cache.get(role)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
    sets = data.datasets(role, detail=True)
    with _lock:
        _cache[role] = (time.monotonic(), sets)
    return sets


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def dataset_tool(d: dict[str, Any]) -> dict[str, Any]:
    own = [f["name"] for f in d["fields"] if not f.get("restricted")]
    refs = [f"{r['dataset']}.{f}" for r in d.get("references") or [] for f in r["fields"]]
    desc = (d.get("description") or "").strip().rstrip(".")
    return {
        "name": f"query_{d['dataset']}", "title": f"Query {d['name']} records",
        "description": (f"{desc + '. ' if desc else ''}Records, a count, an aggregate or a pivot of {d['name']}. "
                        f"Its fields are the `fields` enum below."
                        + (f" Referenced datasets: {', '.join(r['dataset'] for r in d['references'])} (as <dataset>.<field>)."
                           if d.get("references") else "")
                        + " describe_dataset gives the known values."),
        "inputSchema": query_schema(own + refs, [c["name"] for c in d.get("conditions") or []] or None,
                                    [r["dataset"] for r in d.get("related") or []] or None),
    }


def tools(role: str | None) -> list[dict[str, Any]]:
    s = get_settings()
    out = [
        {"name": "list_datasets", "title": "List datasets", "description": "The datasets (ontology entities) you can query.",
         "inputSchema": {"type": "object", "properties": {}}},
        {"name": "describe_dataset", "title": "Describe a dataset",
         "description": "A dataset's fields (type, operators, known values), referenced datasets usable as <dataset>.<field>, related "
                        "datasets usable in `related`, named conditions, outputs and measures.",
         "inputSchema": {"type": "object", "required": ["dataset"], "properties": {"dataset": {"type": "string"}}}},
        {"name": "query_dataset", "title": "Query any dataset",
         "description": "Records, a count, an aggregate or a pivot of any dataset, with typed filters. "
                        + ("Prefer the dataset's own query_<dataset> tool, which lists its fields." if s.per_dataset_tools else
                           "Call describe_dataset first for its fields."),
         "inputSchema": query_schema(with_dataset=True)},
    ]
    if s.per_dataset_tools:
        out += [dataset_tool(d) for d in catalog(role)]
    out += [
        {"name": "list_metrics", "title": "List metrics", "description": "The published metrics: governed measures such as MTTR or SLA compliance.",
         "inputSchema": {"type": "object", "properties": {"domain": {"type": "string"}}}},
        {"name": "describe_metric", "title": "Describe a metric",
         "description": "What can be asked of a metric: outputs, dimensions, periods and typed filter parameters.",
         "inputSchema": {"type": "object", "required": ["metric"], "properties": {"metric": {"type": "string"}}}},
        {"name": "retrieve_metric", "title": "Retrieve a metric",
         "description": "A metric's value, breakdown (per dimension), trend (per period) or raw records.",
         "inputSchema": {"type": "object", "required": ["metric"], "properties": {
             "metric": {"type": "string"}, "output": {"type": "string", "enum": ["value", "breakdown", "trend", "raw"]},
             "filters": FILTERS, "dimension": {"type": "string"}, "period": {"type": "string", "enum": ["day", "week", "month", "quarter"]},
             "window_days": {"type": "integer"}, "as_of": {"type": "string"}, "subject_ids": {"type": "array", "items": {"type": "string"}},
             "page": {"type": "integer"}, "page_size": {"type": "integer"}, "sort": {"type": "string"}, "descending": {"type": "boolean"}}}},
    ]
    names = [d["dataset"] for d in catalog(role)]
    ds = {"type": "string", **({"enum": names} if names else {})}
    rel = query_schema(with_dataset=True)
    rel["properties"].pop("dataset", None)
    rel["properties"].pop("ids", None)
    rel["properties"] = {"dataset": {**ds, "description": "the dataset of the starting records"},
                         "ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "description": "ids of the starting records"},
                         "target": {**ds, "description": "the dataset whose linked records are wanted"}, **rel["properties"]}
    rel["required"] = ["dataset", "ids", "target"]
    rel["properties"]["fields"]["description"] = "table: the target's columns to return"
    out += [
        {"name": "list_relationships", "title": "List relationships",
         "description": "How datasets relate: each relationship's meaning, cardinality, direction and join keys. Filter by a dataset or "
                        "name one relationship.",
         "inputSchema": {"type": "object", "properties": {"dataset": ds, "relationship": {"type": "string"}}}},
        {"name": "find_path", "title": "Find a path between datasets",
         "description": "The ways two datasets connect through relationships, shortest first (e.g. security_incident → asset → "
                        "server → vulnerability). Use before a `related` filter to check the link exists and what it means.",
         "inputSchema": {"type": "object", "required": ["source", "target"], "properties": {
             "source": ds, "target": ds, "max_hops": {"type": "integer", "minimum": 1, "maximum": 4, "default": 3}}}},
        {"name": "resolve_terms", "title": "Resolve business terms",
         "description": "What the words of a question refer to: the datasets, fields, glossary terms (with definitions), metrics and "
                        "named conditions it mentions. Use it to map a user's wording onto datasets and fields before querying.",
         "inputSchema": {"type": "object", "required": ["text"], "properties": {"text": {"type": "string", "minLength": 1}}}},
        {"name": "find_records", "title": "Find named records",
         "description": "Records a text names, by display name or id, e.g. 'Advisor API' → application APP024, 'pro-db-0077' → "
                        "server SRV0077. Gives the ids to use in `ids` or `related` filters.",
         "inputSchema": {"type": "object", "required": ["text"], "properties": {
             "text": {"type": "string", "minLength": 1}, "datasets": {"type": "array", "items": ds, "description": "only these datasets"},
             "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}}}},
        {"name": "related_records", "title": "Related records",
         "description": "Records of `target` linked to the given records of `dataset` through ontology relationships (up to 3 hops), "
                        "e.g. the servers of application APP024. Takes the target's query options: a table, count, aggregate or pivot.",
         "inputSchema": rel},
    ]
    if s.sql_tool:
        out.append({"name": "run_sql", "title": "Run SQL (last resort)",
                    "description": "LAST RESORT. One read-only PostgreSQL SELECT over the allowlisted tables, validated and capped at 200 "
                                   "rows. Only when no metric or dataset query can express the question (window functions, row-by-row "
                                   "comparison of two datasets, ratios across datasets); `reason` must say which.",
                    "inputSchema": {"type": "object", "required": ["sql", "reason"], "properties": {
                        "sql": {"type": "string"}, "reason": {"type": "string", "minLength": 10}}}})
    for t in out:
        t["annotations"] = {"title": t["title"], **READ_ONLY}
    return out


class ToolError(Exception):
    pass


def call(name: str, args: dict[str, Any] | None, role: str | None) -> dict[str, Any]:
    """Run one tool; raises ToolError with a message for the model when the request is refused."""
    args = dict(args or {})
    s = get_settings()
    try:
        if name == "list_datasets":
            return {"datasets": data.datasets(role)}
        if name == "describe_dataset":
            return data.describe_dataset(_key(args.get("dataset")), role)
        if name == "query_dataset":
            return data.query_dataset(_key(args.pop("dataset", None)), args, role)
        if name.startswith("query_") and s.per_dataset_tools:
            return data.query_dataset(_key(name.removeprefix("query_")), args, role)
        if name == "list_metrics":
            return {"metrics": data.metrics(args.get("domain"))}
        if name == "describe_metric":
            return data.describe_metric(_key(args.get("metric")))
        if name == "retrieve_metric":
            return data.retrieve_metric(args)
        if name == "list_relationships":
            return data.list_relationships(role, args.get("dataset") or None, args.get("relationship") or None)
        if name == "find_path":
            return data.find_path(role, _key(args.get("source")), _key(args.get("target")), args.get("max_hops"))
        if name == "resolve_terms":
            return data.resolve_terms(role, str(args.get("text") or ""))
        if name == "find_records":
            return data.find_records(role, str(args.get("text") or ""), args.get("datasets"), args.get("limit"))
        if name == "related_records":
            return data.related_records(role, args)
        if name == "run_sql" and s.sql_tool:
            return data.run_sql(str(args.get("sql") or ""), str(args.get("reason") or ""), role)
    except (data.Refused, data.NotFound) as e:
        raise ToolError(str(e)) from None
    raise ToolError(f"unknown tool '{name}'")


def _key(v: Any) -> str:
    k = str(v or "").strip()
    if not k or not all(c.isalnum() or c in "_-" for c in k):
        raise ToolError(f"not a valid name: {v!r}")
    return k


def text_of(result: dict[str, Any]) -> str:
    """The result as JSON text for clients that read only text content (first rows only; selection internals left out)."""
    r = {k: v for k, v in result.items() if k not in ("selection", "lineage")}
    if isinstance(r.get("rows"), list) and len(r["rows"]) > TEXT_ROWS:
        r["rows_in_text"] = f"first {TEXT_ROWS} of {len(r['rows'])}; the structured content has all"
        r["rows"] = r["rows"][:TEXT_ROWS]
    return json.dumps(r, default=str)
