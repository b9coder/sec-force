"""Metric service: one governed way to retrieve any registered metric, wherever its values live.

Request (what a caller asks for):
  metric        metric key (published version unless `version` pins one)
  output        value | breakdown | trend | raw
                value      one number for the whole population (with its sample size)
                breakdown  the value per `dimension` (e.g. per team), with spread and outliers
                trend      the value per `period` (day | week | month | quarter), optionally per `dimension`
                raw        the records behind the metric, paginated (`page`, `page_size`, `sort`, `descending`)
  filters       [{field, op, value}] or {field: value}; fields and operators are the metric's declared `parameters`
  dimension, period, window_days, as_of, subject_ids

Where values come from is the metric's `source` (default SQL over the warehouse):
  source:
    type: sql                                   # compiled from from / where / value / dimensions / raw
  source:
    type: api | mcp
    data_source: <published data_source key>    # provider http (base_url) or mcp (url), credentials from env
    outputs:
      value:  {path: /metrics/mttr, method: GET, query: {team: "{{filters.team}}"}, mapping: {value: "data.value", sample_size: "data.n"}}
      trend:  {tool: get_metric_series, arguments: {metric: mttr, period: "{{period}}"}, mapping: {rows: "series", period: "month", value: "mttr"}}
      raw:    {path: /findings, query: {page: "{{page}}", size: "{{page_size}}"}, mapping: {rows: "items", total: "total"}}

Templates take {{filters.<name>}}, {{filters_list}}, {{dimension}}, {{period}}, {{since}}, {{until}}, {{as_of}},
{{window_days}}, {{page}}, {{page_size}}, {{offset}}, {{subject_ids}} and {{metric}}. A value that is exactly one
placeholder keeps its type (a list stays a list). Mappings are dotted paths into the JSON response ("data.items",
"result.0.value"). Every SQL statement, API request and MCP tool call is recorded in the query log for lineage.
"""
from __future__ import annotations

import math
import re
import time
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.studio import registry
from secforce_shared.studio.metrics import (MetricError, _apply_rules, _stats, _window, check_filters, compile_raw_sql,
                                            compute_metric, parameters, source_type)

OUTPUTS = ("value", "breakdown", "trend", "raw")
PERIODS = ("day", "week", "month", "quarter")
DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE = 50, 1000
_PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z_][\w.]*)\s*\}\}")


# ----------------------------------------------------------------------------- helpers
def _resolve(db: Session, key: str, version: int | None, spec_override: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any]]:
    if spec_override is not None:
        return spec_override, {"key": key, "version": version or 0, "name": spec_override.get("name", key), "status": "draft"}
    art = registry.get_version(db, "metric", key, version) if version else registry.published(db, "metric", key)
    if art is None:
        raise MetricError(f"metric '{key}' has no {'version ' + str(version) if version else 'published version'}")
    return art.spec or {}, {"key": art.key, "version": art.version, "name": art.name, "status": art.status}


def _data_source(db: Session, key: str | None, override: dict[str, Any] | None) -> dict[str, Any]:
    if override is not None:
        return {"key": key, **override}
    if not key:
        raise MetricError("the metric's source names no data_source")
    art = registry.published(db, "data_source", key)
    if art is None:
        raise MetricError(f"data source '{key}' has no published version")
    return {"key": art.key, **(art.spec or {})}


def _path(data: Any, path: str | None) -> Any:
    if not path:
        return data
    cur = data
    for part in path.removeprefix("$.").replace("[", ".").replace("]", "").split("."):
        if part == "":
            continue
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _render(tpl: Any, ctx: dict[str, Any]) -> Any:
    if isinstance(tpl, dict):
        return {k: _render(v, ctx) for k, v in tpl.items()}
    if isinstance(tpl, list):
        return [_render(v, ctx) for v in tpl]
    if not isinstance(tpl, str):
        return tpl
    whole = _PLACEHOLDER.fullmatch(tpl.strip())
    if whole:
        return _path(ctx, whole.group(1))
    return _PLACEHOLDER.sub(lambda m: "" if _path(ctx, m.group(1)) is None else str(_path(ctx, m.group(1))), tpl)


def _jsonable(v: Any) -> Any:
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    return v


def _num(v: Any) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _log(executor: QueryExecutor, purpose: str, record: dict[str, Any], status: str, rows: int, error: str | None = None) -> None:
    if executor.max_queries is not None and len(executor.log) >= executor.max_queries:
        raise MetricError(f"Query budget exhausted ({executor.max_queries} queries)")
    executor.log.append({"purpose": purpose, "kind": record.get("kind"), "sql": record.get("request", ""), "tables": [record.get("source")],
                         "params": _jsonable(record.get("params") or {}), "status": status, "rows": rows,
                         "duration_ms": record.get("duration_ms", 0), "truncated": False, **({"errors": [error]} if error else {})})


# ----------------------------------------------------------------------------- external sources (REST API, MCP)
def _call_external(db: Session, executor: QueryExecutor, spec: dict[str, Any], output: str, ctx: dict[str, Any], purpose: str,
                   data_source_override: dict[str, Any] | None = None) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    from secforce_shared.data_access.connectors import ConnectorError, http_call, mcp_call

    src = spec.get("source") or {}
    out_spec = (src.get("outputs") or {}).get(output)
    if not out_spec:
        raise MetricError(f"this metric's {src.get('type')} source does not provide the '{output}' output "
                          f"(available: {', '.join((src.get('outputs') or {}).keys()) or 'none'})")
    ds = _data_source(db, src.get("data_source"), data_source_override)
    try:
        if src.get("type") == "api":
            data, rec = http_call(ds, method=out_spec.get("method", "GET"), path=_render(out_spec.get("path", ""), ctx),
                                  query=_render(out_spec.get("query") or {}, ctx), body=_render(out_spec.get("body"), ctx))
        elif src.get("type") == "mcp":
            data, rec = mcp_call(ds, tool=out_spec.get("tool", ""), arguments=_render(out_spec.get("arguments") or {}, ctx))
        else:
            raise MetricError(f"unknown metric source type '{src.get('type')}'")
    except ConnectorError as e:
        _log(executor, purpose, {"kind": src.get("type"), "source": ds.get("key"), "request": f"{src.get('type')} call"}, "error", 0, str(e))
        raise MetricError(str(e)) from e
    return data, rec, out_spec.get("mapping") or {}


def _rows_from(data: Any, mapping: dict[str, Any], fields: dict[str, str]) -> list[dict[str, Any]]:
    rows = _path(data, mapping.get("rows"))
    if not isinstance(rows, list):
        raise MetricError(f"the response has no list at '{mapping.get('rows') or '(root)'}'")
    out = []
    for r in rows:
        out.append({name: _path(r, mapping.get(name) or default) for name, default in fields.items()})
    return out


def compute_external(db: Session, executor: QueryExecutor, spec: dict[str, Any], art_meta: dict[str, Any], *, dimension: str | None,
                     filters: Any, window_days: int | None, subject_ids: list[str] | None, trend: str | None, as_of: date | None,
                     purpose: str = "", data_source_override: dict[str, Any] | None = None) -> dict[str, Any]:
    """compute_metric for API and MCP sources: the same result shape as SQL metrics (rows of dimension/period, value, sample_size)."""
    output = "trend" if trend else ("breakdown" if dimension else "value")
    res = retrieve(db, executor, {"metric": art_meta["key"], "output": output, "dimension": dimension, "period": trend, "filters": filters,
                                  "window_days": window_days, "subject_ids": subject_ids, "as_of": as_of},
                   spec=spec, art_meta=art_meta, purpose=purpose, data_source_override=data_source_override)
    rows = res["rows"] if output != "value" else [{"dimension": "All", "value": res["value"], "sample_size": res.get("sample_size")}]
    if output == "trend":
        rows = [{"period": r.get("period"), "dimension": r.get("dimension") or "All", "value": r.get("value"), "sample_size": r.get("sample_size")} for r in rows]
    return {"metric": res["metric"], "dimension": dimension, "dimension_label": dimension, "filters": filters or {}, "rows": rows,
            "row_count": len(rows), "sql": res["source"].get("request", ""), "time_window": res["time_window"], "validation": res["validation"],
            "stats": res.get("stats", {}), "trend": trend}


# ----------------------------------------------------------------------------- the service
def retrieve(db: Session, executor: QueryExecutor, request: dict[str, Any], *, spec_override: dict[str, Any] | None = None,
             spec: dict[str, Any] | None = None, art_meta: dict[str, Any] | None = None, purpose: str = "",
             data_source_override: dict[str, Any] | None = None) -> dict[str, Any]:
    """Retrieve a metric's value, breakdown, trend or raw records. Raises MetricError for anything the metric does not allow."""
    key = request.get("metric") or request.get("metric_key") or ""
    if spec is None:
        spec, art_meta = _resolve(db, key, request.get("version"), spec_override)
    output = (request.get("output") or "value").lower()
    if output not in OUTPUTS:
        raise MetricError(f"output must be one of {', '.join(OUTPUTS)}")
    offered = spec.get("outputs")
    if offered and output not in offered:
        raise MetricError(f"this metric offers {', '.join(offered)}, not '{output}'")
    dimension = request.get("dimension") or None
    period = request.get("period") or ("month" if output == "trend" else None)
    if output == "breakdown" and not dimension:
        raise MetricError("a breakdown needs a dimension")
    if period and period not in PERIODS:
        raise MetricError(f"period must be one of {', '.join(PERIODS)}")
    filters = check_filters(spec, request.get("filters"))
    from secforce_shared.data_access.asof import get_as_of

    as_of = request.get("as_of")
    as_of = date.fromisoformat(str(as_of)[:10]) if as_of else get_as_of(executor)
    days = int(request.get("window_days") or spec.get("time_window_days") or 180)
    window = _window(as_of, days)
    page = max(1, int(request.get("page") or 1))
    page_size = min(int(request.get("page_size") or (spec.get("raw") or {}).get("page_size") or DEFAULT_PAGE_SIZE),
                    int((spec.get("raw") or {}).get("max_page_size") or MAX_PAGE_SIZE))
    page_size = max(1, page_size)
    subject_ids = list(request.get("subject_ids") or []) or None
    stype = source_type(spec)
    purpose = purpose or f"metric {art_meta['key']} v{art_meta['version']} {output}" + (f" by {dimension}" if dimension else "") + (f" per {period}" if output == "trend" else "")
    q0 = len(executor.log)
    t0 = time.perf_counter()
    base = {"metric": {**art_meta, "unit": spec.get("unit"), "format": spec.get("format", "number"), "definition": spec.get("definition", ""),
                       "higher_is_better": bool(spec.get("higher_is_better", True))},
            "output": output, "dimension": dimension, "period": period if output == "trend" else None, "filters": _jsonable(filters),
            "time_window": {"start": str(window["since"]), "end": str(as_of), "days": days}}

    if stype == "sql":
        if output == "raw":
            page_sql, count_sql, binds = compile_raw_sql(spec, filters, subject=bool(subject_ids), sort=request.get("sort"),
                                                         descending=request.get("descending"))
            params = {**window, **binds, **({"subject_ids": subject_ids} if subject_ids else {}), **({"as_of": as_of} if spec.get("time_mode") == "none" else {})}
            total = int(executor.run(count_sql, params, purpose=f"{purpose} (count)").rows[0]["total"])
            res = executor.run(page_sql, {**params, "limit": page_size, "offset": (page - 1) * page_size}, purpose=purpose, max_rows=page_size)
            rows, columns = res.rows, res.columns
            result = {**base, "rows": rows, "columns": columns, "pagination": _pages(page, page_size, total, len(rows))}
        else:
            m = compute_metric(db, executor, art_meta["key"], version=art_meta["version"] or None, dimension=dimension,
                               filters=filters, window_days=days, subject_ids=subject_ids, trend=period if output == "trend" else None,
                               as_of=as_of, spec_override=spec if spec_override is not None or art_meta.get("status") == "draft" else None,
                               purpose=purpose)
            result = {**base, "rows": m["rows"], "validation": m["validation"], "stats": m.get("stats") or {}}
            if output == "value":
                r = m["rows"][0] if m["rows"] else {}
                result.update(value=r.get("value"), sample_size=r.get("sample_size"))
        result["source"] = {"type": "sql", "request": executor.log[-1]["sql"] if executor.log else ""}
    else:
        ctx = {"metric": art_meta["key"], "filters": {f["field"]: f["value"] for f in filters}, "filters_list": filters,
               "dimension": dimension, "period": period, "since": window["since"], "until": window["until"], "as_of": as_of,
               "window_days": days, "page": page, "page_size": page_size, "offset": (page - 1) * page_size, "subject_ids": subject_ids or [],
               "sort": request.get("sort"), "descending": bool(request.get("descending"))}
        data, rec, mapping = _call_external(db, executor, spec, output, _jsonable(ctx), purpose, data_source_override)
        if output == "value":
            value = _num(_path(data, mapping.get("value") or "value"))
            ss = _path(data, mapping.get("sample_size")) if mapping.get("sample_size") else None
            rows = [{"dimension": "All", "value": value, "sample_size": ss}]
            result = {**base, "value": value, "sample_size": ss, "rows": rows}
        elif output == "breakdown":
            rows = _rows_from(data, mapping, {"dimension": "dimension", "value": "value", "sample_size": "sample_size"})
            rows = [{**r, "value": _num(r["value"])} for r in rows]
            result = {**base, "rows": rows, "stats": _stats(rows, bool(spec.get("higher_is_better", True)))}
        elif output == "trend":
            rows = _rows_from(data, mapping, {"period": "period", "dimension": "dimension", "value": "value", "sample_size": "sample_size"})
            result = {**base, "rows": [{**r, "value": _num(r["value"])} for r in rows]}
        else:
            rows = _path(data, mapping.get("rows"))
            if not isinstance(rows, list):
                raise MetricError(f"the response has no list at '{mapping.get('rows') or '(root)'}'")
            total = _path(data, mapping["total"]) if mapping.get("total") else None
            columns = list(dict.fromkeys(k for r in rows if isinstance(r, dict) for k in r))
            result = {**base, "rows": rows, "columns": columns,
                      "pagination": _pages(page, page_size, int(total) if total is not None else None, len(rows))}
        _log(executor, purpose, rec, "ok", len(result.get("rows") or []))
        result["source"] = {"type": stype, "data_source": rec.get("source"), "request": rec.get("request")}
        if output != "raw":
            issues = _apply_rules(spec, [r for r in result["rows"] if r.get("value") is not None])
            result["validation"] = {"ok": not issues, "issues": issues}
    result.setdefault("validation", {"ok": True, "issues": []})
    result["row_count"] = len(result.get("rows") or [])
    result["lineage"] = executor.log[q0:]
    result["duration_ms"] = int((time.perf_counter() - t0) * 1000)
    return result


def _pages(page: int, size: int, total: int | None, got: int) -> dict[str, Any]:
    has_more = (page * size < total) if total is not None else got >= size
    return {"page": page, "page_size": size, "total": total, "pages": math.ceil(total / size) if total is not None else None,
            "has_more": has_more}


def describe(spec: dict[str, Any]) -> dict[str, Any]:
    """What a caller can ask of a metric: its outputs, dimensions, periods, filter parameters and source."""
    st = source_type(spec)
    if st == "sql":
        outputs = spec.get("outputs") or [o for o in OUTPUTS if o != "raw" or (spec.get("raw") or {}).get("columns")]
        if spec.get("time_mode") == "none":
            outputs = [o for o in outputs if o != "trend"]
    else:
        outputs = spec.get("outputs") or list(((spec.get("source") or {}).get("outputs") or {}).keys())
    return {"source": st, "data_source": (spec.get("source") or {}).get("data_source"), "outputs": outputs,
            "dimensions": {k: v.get("label", k) for k, v in (spec.get("dimensions") or {}).items()},
            "periods": list(PERIODS) if "trend" in outputs else [],
            "parameters": [{k: p.get(k) for k in ("name", "label", "type", "operators", "values", "required", "description")}
                           for p in parameters(spec).values()],
            "raw_columns": [c.get("name") for c in (spec.get("raw") or {}).get("columns") or []],
            "page_size": {"default": (spec.get("raw") or {}).get("page_size") or DEFAULT_PAGE_SIZE,
                          "max": (spec.get("raw") or {}).get("max_page_size") or MAX_PAGE_SIZE}}


def validate_contract(db: Session, spec: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Static checks of the retrieval contract: outputs, parameters, raw columns and the external source mapping."""
    errors, warnings = [], []
    for o in spec.get("outputs") or []:
        if o not in OUTPUTS:
            errors.append(f"unknown output '{o}' (allowed: {', '.join(OUTPUTS)})")
    for p in spec.get("parameters") or []:
        if not isinstance(p, dict) or not p.get("name"):
            errors.append("each parameter needs a name")
            continue
        if p.get("type", "string") not in ("string", "enum", "number", "date", "boolean"):
            errors.append(f"parameter '{p['name']}': unknown type '{p.get('type')}'")
        bad = [o for o in p.get("operators") or [] if o not in ("eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "between", "contains", "is_null")]
        if bad:
            errors.append(f"parameter '{p['name']}': unknown operator(s) {', '.join(bad)}")
        if source_type(spec) == "sql" and not p.get("column"):
            errors.append(f"parameter '{p['name']}' needs a column for a SQL metric")
        if p.get("type") == "enum" and not p.get("values"):
            warnings.append(f"parameter '{p['name']}' is an enum without values")
    st = source_type(spec)
    if st == "sql":
        if (spec.get("raw") or {}).get("columns"):
            try:
                ex = QueryExecutor(db)
                page_sql, count_sql, _ = compile_raw_sql(spec)
                for q in (page_sql, count_sql):
                    v = ex.validate(q)
                    if not v.ok:
                        errors.append("raw data: " + "; ".join(v.errors))
            except MetricError as e:
                errors.append(f"raw data: {e}")
    elif st in ("api", "mcp"):
        src = spec.get("source") or {}
        if not src.get("data_source"):
            errors.append("source.data_source is required for API and MCP metrics")
        else:
            ds = registry.published(db, "data_source", src["data_source"])
            want = "http" if st == "api" else "mcp"
            if ds is None:
                errors.append(f"data source '{src['data_source']}' has no published version")
            elif (ds.spec or {}).get("provider") != want:
                errors.append(f"data source '{src['data_source']}' is a {(ds.spec or {}).get('provider')} source; a {st} metric needs provider {want}")
        outs = src.get("outputs") or {}
        if not outs:
            errors.append("source.outputs must define at least one of value, breakdown, trend, raw")
        for name, o in outs.items():
            if name not in OUTPUTS:
                errors.append(f"source.outputs: unknown output '{name}'")
                continue
            if st == "api" and not o.get("path"):
                errors.append(f"source.outputs.{name}: 'path' is required")
            if st == "mcp" and not o.get("tool"):
                errors.append(f"source.outputs.{name}: 'tool' is required")
            m = o.get("mapping") or {}
            if name in ("breakdown", "trend", "raw") and not m.get("rows"):
                warnings.append(f"source.outputs.{name}: no mapping.rows; the response root must be the list")
    else:
        errors.append(f"unknown source type '{st}' (sql, api or mcp)")
    return errors, warnings
