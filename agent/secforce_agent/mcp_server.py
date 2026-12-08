"""The agent's MCP server: governed tools over every dataset and metric, with free-form SQL as the last resort.

Transport: MCP Streamable HTTP, JSON responses (POST /mcp on the agent service, behind its X-Internal-Token). Callers may
send X-SecForce-Role; the role's effective policy decides which datasets, fields and rows the tools can read.

Tools
  list_datasets                   the datasets (ontology entities) this role can query
  describe_dataset                fields, types, operators, known values, referenced and related datasets, conditions
  query_<dataset>                 one per dataset: its fields are enumerated in the input schema, so a model fills in
                                  parameters instead of writing SQL (outputs table | count | aggregate | pivot)
  query_dataset                   the same for any dataset named in the arguments
  list_metrics / describe_metric / retrieve_metric    the metric service (value, breakdown, trend, raw)
  run_sql                         last resort: one validated read-only SELECT, with a stated reason; logged as such

Ask a metric when a governed measure exists (MTTR, SLA compliance, ...), a dataset query for everything else, and SQL only
when neither can express the question (window functions, self-joins, set comparisons across datasets).
"""
from __future__ import annotations

import json
import logging
from typing import Any

from secforce_agent.datasets import catalog
from secforce_agent.datasets import query as dq
from secforce_agent.datasets.ops import OPERATORS
from secforce_shared.data_access.asof import get_as_of
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.data_access.sql_validator import SQLValidationError
from secforce_shared.ontology.service import OntologyService
from secforce_shared.serialize import safe

log = logging.getLogger(__name__)

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "secforce-data", "title": "SecForce governed data", "version": "1.0.0"}
SQL_ROW_CAP = 200
TEXT_ROWS = 50  # rows repeated in the text content; structuredContent carries them all
INSTRUCTIONS = ("Query SecForce security data without writing SQL. Prefer retrieve_metric when a registered metric answers the "
                "question, otherwise query_<dataset> (call describe_dataset first for fields, values and related datasets). "
                "Use run_sql only when no metric or dataset query can express the question, and say why in `reason`.")

FILTER_SCHEMA = {
    "description": "[{field, op, value}] or {field: value} (a list value means `in`). Fields may be <referenced dataset>.<field>.",
    "oneOf": [
        {"type": "array", "items": {"type": "object", "required": ["field"], "properties": {
            "field": {"type": "string"},
            "op": {"type": "string", "enum": sorted({o for ops in OPERATORS.values() for o in ops})},
            "value": {}}}},
        {"type": "object"},
    ],
}
GROUP_ITEM = {"oneOf": [{"type": "string"}, {"type": "object", "required": ["field", "bucket"], "properties": {
    "field": {"type": "string"}, "bucket": {"type": "string", "enum": list(catalog.BUCKETS)}}}]}
MEASURE = {"type": "object", "required": ["fn"], "properties": {
    "fn": {"type": "string", "enum": list(catalog.MEASURES)},
    "field": {"type": "string", "description": "the field measured (not for count)"},
    "since": {"type": "string", "description": "for a duration in days: the earlier time field (field is the later one)"},
    "filters": {"description": "count/aggregate only the records matching these filters (e.g. open ones)"},
    "as": {"type": "string", "description": "the output column name"}}}


def _query_schema(fields: list[str] | None = None, conditions: list[str] | None = None, related: list[str] | None = None,
                  with_dataset: bool = False) -> dict[str, Any]:
    field = {"type": "string", **({"enum": fields} if fields else {})}
    props: dict[str, Any] = {
        "output": {"type": "string", "enum": list(dq.OUTPUT_KINDS), "default": "table",
                   "description": "; ".join(f"{k}: {v}" for k, v in catalog.OUTPUTS.items())},
        "filters": FILTER_SCHEMA,
        "related": {"type": "array", "description": "keep records linked (through ontology relationships) to matching records of another dataset",
                    "items": {"type": "object", "required": ["dataset"], "properties": {
                        "dataset": {"type": "string", **({"enum": related} if related else {})},
                        "filters": FILTER_SCHEMA, "ids": {"type": "array", "items": {"type": "string"}}}}},
        "conditions": {"type": "array", "items": {"type": "string", **({"enum": conditions} if conditions else {})},
                       "description": "named conditions, e.g. overdue"},
        "ids": {"type": "array", "items": {"type": "string"}, "description": "restrict to these record ids"},
        "fields": {"type": "array", "items": field, "description": "table: columns to return"},
        "group_by": {"type": "array", "items": GROUP_ITEM, "description": "aggregate: up to 4 fields, time fields may be bucketed"},
        "measures": {"type": "array", "items": MEASURE, "description": "aggregate: default [{fn: count}]"},
        "rows": {"type": "array", "items": GROUP_ITEM, "description": "pivot: fields down the side"},
        "columns": {**GROUP_ITEM, "description": "pivot: the field across the top"},
        "measure": {**MEASURE, "description": "pivot: the cell value (default count)"},
        "sort": {"type": "array", "items": {"type": "string"}, "description": "'field' or '-field' (descending); aggregate sorts by output columns"},
        "limit": {"type": "integer", "minimum": 1, "maximum": dq.MAX_LIMIT},
        "page": {"type": "integer", "minimum": 1},
        "page_size": {"type": "integer", "minimum": 1, "maximum": dq.MAX_PAGE_SIZE},
    }
    if with_dataset:
        props = {"dataset": {"type": "string", "description": "dataset key from list_datasets"}, **props}
    return {"type": "object", "properties": props, "required": ["dataset"] if with_dataset else []}


class Server:
    """Tools bound to one database session and one role's policy (one per HTTP request)."""

    def __init__(self, db, role: str | None = None) -> None:
        from secforce_shared import settings_service
        from secforce_shared.studio import policies

        self.db, self.role = db, role
        self.onto = OntologyService(db)
        self.policy = policies.effective_policy(db, role=role)
        limits = settings_service.get_section(db, "limits")
        self.agent_cfg = settings_service.get_section(db, "agent")
        self.ex = QueryExecutor(db, max_rows=int(limits.get("max_rows_per_query", 5000)),
                                timeout_ms=int(limits.get("statement_timeout_ms", 15000)), max_queries=40)

    # ------------------------------------------------------------------ tools
    def tools(self) -> list[dict[str, Any]]:
        out = [
            {"name": "list_datasets", "title": "List datasets", "description": "The datasets (ontology entities) this role can query.",
             "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
            {"name": "describe_dataset", "title": "Describe a dataset",
             "description": "A dataset's fields (type, operators, known values), referenced datasets usable as <dataset>.<field>, "
                            "related datasets usable in `related`, named conditions, outputs and measures.",
             "inputSchema": {"type": "object", "required": ["dataset"], "properties": {"dataset": {"type": "string"}}},
             "annotations": {"readOnlyHint": True}},
            {"name": "query_dataset", "title": "Query any dataset",
             "description": "Records, a count, an aggregate or a pivot of any dataset, with typed filters. "
                            "Prefer the dataset's own query_<dataset> tool, whose fields are listed.",
             "inputSchema": _query_schema(with_dataset=True), "annotations": {"readOnlyHint": True}},
        ]
        for d in catalog.list_datasets(self.onto, self.policy):
            e = self.onto.entity(d["dataset"])
            denied = catalog.denied_attributes(self.policy, e.key)
            own = [f["name"] for f in catalog.fields(e, denied) if not f.get("restricted")]
            refs = catalog.references(self.onto, self.policy, e)
            ref_fields = [f"{k}.{f['name']}" for k, (r, _c) in sorted(refs.items())
                          for f in catalog.fields(r, catalog.denied_attributes(self.policy, k)) if not f.get("restricted")]
            cols = {a.column_name or a.name for a in e.attributes}
            from secforce_agent.agents.data_request import CONDITIONS

            conds = [k for k, v in CONDITIONS.items() if set(v[1]) <= cols]
            rel = list(catalog.linked(self.onto, self.policy, e))
            desc = (d.get("description") or "").strip().rstrip(".")
            out.append({
                "name": f"query_{e.key}", "title": f"Query {e.name} records",
                "description": (f"{desc + '. ' if desc else ''}Records, a count, an aggregate or a pivot of {e.name} ({e.source_table}). "
                                f"Fields: {', '.join(own)}." + (f" Referenced: {', '.join(sorted(refs))} (as <dataset>.<field>)." if refs else "")
                                + " describe_dataset lists the known values."),
                "inputSchema": _query_schema(own + ref_fields, conds or None, rel or None),
                "annotations": {"readOnlyHint": True},
            })
        out += [
            {"name": "list_metrics", "title": "List metrics", "description": "The published metrics (governed measures such as MTTR).",
             "inputSchema": {"type": "object", "properties": {"domain": {"type": "string"}}}, "annotations": {"readOnlyHint": True}},
            {"name": "describe_metric", "title": "Describe a metric",
             "description": "What can be asked of a metric: outputs, dimensions, periods and typed filter parameters.",
             "inputSchema": {"type": "object", "required": ["metric"], "properties": {"metric": {"type": "string"}}},
             "annotations": {"readOnlyHint": True}},
            {"name": "retrieve_metric", "title": "Retrieve a metric",
             "description": "A metric's value, breakdown (per dimension), trend (per period) or raw records, through the metric service.",
             "inputSchema": {"type": "object", "required": ["metric"], "properties": {
                 "metric": {"type": "string"}, "output": {"type": "string", "enum": ["value", "breakdown", "trend", "raw"]},
                 "filters": FILTER_SCHEMA, "dimension": {"type": "string"},
                 "period": {"type": "string", "enum": ["day", "week", "month", "quarter"]},
                 "window_days": {"type": "integer"}, "as_of": {"type": "string"}, "subject_ids": {"type": "array", "items": {"type": "string"}},
                 "page": {"type": "integer"}, "page_size": {"type": "integer"}, "sort": {"type": "string"}, "descending": {"type": "boolean"}}},
             "annotations": {"readOnlyHint": True}},
        ]
        if self.agent_cfg.get("mcp_sql_tool", True):
            out.append({"name": "run_sql", "title": "Run SQL (last resort)",
                        "description": "LAST RESORT. One read-only PostgreSQL SELECT over the allowlisted tables, validated and capped at "
                                       f"{SQL_ROW_CAP} rows. Only when no metric or dataset query can express the question; "
                                       "`reason` must say what the dataset tools could not do.",
                        "inputSchema": {"type": "object", "required": ["sql", "reason"], "properties": {
                            "sql": {"type": "string"}, "reason": {"type": "string", "minLength": 10}}},
                        "annotations": {"readOnlyHint": True}})
        return out

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        args = args or {}
        if name == "list_datasets":
            return {"datasets": catalog.list_datasets(self.onto, self.policy)}
        if name == "describe_dataset":
            try:
                return catalog.describe(self.onto, self.policy, str(args.get("dataset") or ""), self.ex)
            except LookupError as e:
                raise ToolError(str(e)) from None
        if name == "query_dataset" or name.startswith("query_"):
            req = dict(args)
            if name != "query_dataset":
                req["dataset"] = name.removeprefix("query_")
            try:
                return dq.run(self.onto, self.ex, req, policy=self.policy, as_of=get_as_of(self.ex))
            except dq.DatasetQueryError as e:
                raise ToolError(str(e)) from None
        if name == "list_metrics":
            from secforce_shared.studio import registry

            return {"metrics": [{"metric": a.key, "name": a.name, "domain": a.domain, "unit": (a.spec or {}).get("unit"),
                                 "definition": (a.spec or {}).get("definition") or a.description}
                                for a in registry.published_all(self.db, "metric", args.get("domain"))]}
        if name == "describe_metric":
            from secforce_shared.studio import registry
            from secforce_shared.studio.metric_service import describe

            art = registry.published(self.db, "metric", str(args.get("metric") or ""))
            if art is None:
                raise ToolError(f"metric '{args.get('metric')}' has no published version")
            return {"metric": art.key, "name": art.name, "unit": (art.spec or {}).get("unit"),
                    "definition": (art.spec or {}).get("definition"), **describe(art.spec or {})}
        if name == "retrieve_metric":
            from secforce_shared.studio.metric_service import retrieve
            from secforce_shared.studio.metrics import MetricError

            try:
                return retrieve(self.db, self.ex, {k: v for k, v in args.items() if k != "spec"})
            except MetricError as e:
                raise ToolError(str(e)) from None
        if name == "run_sql" and self.agent_cfg.get("mcp_sql_tool", True):
            return self.run_sql(str(args.get("sql") or ""), str(args.get("reason") or ""))
        raise ToolError(f"unknown tool '{name}'")

    def run_sql(self, sql: str, reason: str) -> dict[str, Any]:
        if len(reason.strip()) < 10:
            raise ToolError("run_sql needs a `reason`: what the dataset and metric tools could not express")
        v = self.ex.validate(sql)
        if not v.ok:
            raise ToolError("SQL rejected: " + "; ".join(v.errors))
        by_table = {e.source_table: e for e in self.onto.entities() if e.source_table}
        denied = [by_table[tb].key for tb in v.tables if tb in by_table and catalog.visible(self.onto, self.policy, by_table[tb].key) is None]
        if denied:
            raise ToolError(f"policy denies reading {', '.join(sorted(denied))}")
        try:
            res = self.ex.run(v.sql, {}, purpose=f"Last-resort SQL (MCP run_sql): {reason.strip()[:200]}", max_rows=SQL_ROW_CAP)
        except SQLValidationError as e:
            raise ToolError(str(e)) from None
        except Exception as e:
            raise ToolError(f"query failed: {str(getattr(e, 'orig', None) or e).splitlines()[0][:300]}") from None
        masked = set()
        for tb in v.tables:
            if tb in by_table:
                masked |= catalog.denied_attributes(self.policy, by_table[tb].key)
        rows = [{k: ("•••" if k in masked else val) for k, val in r.items()} for r in res.rows] if masked else res.rows
        log.info("MCP run_sql used (last resort): %s", reason.strip()[:200])
        return {"last_resort": True, "reason": reason.strip(), "sql": v.sql, "tables": v.tables, "columns": res.columns, "rows": rows,
                "row_count": res.row_count, "truncated": res.truncated, "masked_columns": sorted(masked & set(res.columns))}


class ToolError(Exception):
    pass


def _text(result: dict[str, Any]) -> str:
    r = dict(result)
    if isinstance(r.get("rows"), list) and len(r["rows"]) > TEXT_ROWS:
        r["rows"] = r["rows"][:TEXT_ROWS]
        r["rows_in_text"] = f"first {TEXT_ROWS} of {len(result['rows'])}; structuredContent has all"
    r.pop("selection", None)
    return json.dumps(safe(r), default=str)


def handle(db, message: dict[str, Any], role: str | None = None, server: Server | None = None) -> dict[str, Any] | None:
    """One JSON-RPC message; None for a notification (no reply)."""
    mid, method, params = message.get("id"), message.get("method"), message.get("params") or {}

    def ok(result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def err(code: int, text: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

    if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
        return err(-32600, "invalid JSON-RPC request") if mid is not None else None
    if mid is None:  # notifications/initialized, notifications/cancelled, ...
        return None
    if method == "initialize":
        want = params.get("protocolVersion")
        return ok({"protocolVersion": want if want in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                   "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS})
    if method == "ping":
        return ok({})
    srv = server or Server(db, role)
    if method == "tools/list":
        return ok({"tools": srv.tools()})
    if method == "tools/call":
        name = params.get("name")
        try:
            result = safe(srv.call(str(name or ""), params.get("arguments") or {}))
        except ToolError as e:
            return ok({"content": [{"type": "text", "text": str(e)}], "isError": True})
        except SQLValidationError as e:  # the executor's query budget, a rejected generated statement
            return ok({"content": [{"type": "text", "text": str(e)}], "isError": True})
        return ok({"content": [{"type": "text", "text": _text(result)}], "structuredContent": result})
    return err(-32601, f"method '{method}' is not supported")
