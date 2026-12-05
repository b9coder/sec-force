"""Metric registry engine (Layer 2): compile a registered metric definition into governed SQL and compute it.

The agent never invents a calculation when a published metric exists: it calls `compute_metric`, which uses the
exact published (or pinned) version, validates the SQL through the standard read-only validator, applies the
metric's validation rules and returns the version it used for lineage.

Metric spec (stored in studio_artifacts.spec):
  definition, methodology, unit, format (pct|int|days|number), higher_is_better,
  from          FROM clause with joins (aliases a, v, ...), e.g. "secdata.vulnerabilities v JOIN secdata.applications a ON ..."
  where         default filter expression
  value         aggregate SQL expression producing the metric
  time_column   column the time window applies to
  time_window_days, min_sample
  subject_column  column identifying the subject entity (for scoping to one application, team, ...)
  dimensions    {key: {label, select, join?}}
  filters       {name: column}   allowed equality filters
  validation_rules [{check: range, min, max} | {check: min_rows, value}]
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from sqlalchemy.orm import Session

from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.studio import registry

_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


class MetricError(ValueError):
    pass


def compile_sql(spec: dict[str, Any], dimension: str | None = None, filters: dict[str, Any] | None = None, *,
                trend: str | None = None, subject: bool = False) -> tuple[str, dict[str, Any]]:
    """Return (sql, extra bind params). trend = 'month' | 'week' groups by period instead of / in addition to a dimension."""
    for req in ("from", "value") + (("time_column",) if spec.get("time_mode") != "none" else ()):
        if not spec.get(req):
            raise MetricError(f"metric spec is missing '{req}'")
    dims = spec.get("dimensions") or {}
    select_dim, join, group = "'All'", "", ""
    if dimension:
        d = dims.get(dimension)
        if d is None:
            raise MetricError(f"dimension '{dimension}' is not defined for this metric (available: {', '.join(dims) or 'none'})")
        select_dim, join = d["select"], d.get("join", "")
        group = "GROUP BY 1" if not trend else "GROUP BY 1, 2"
    where = [f"({spec['where']})"] if spec.get("where") else []
    if spec.get("time_mode") != "none":  # "none": the value expression applies :since / :until itself (point-in-time metrics)
        where += [f"{spec['time_column']} >= :since", f"{spec['time_column']} < :until"]
    elif trend:
        raise MetricError("this metric is point-in-time (time_mode: none) and cannot be trended by period")
    conds, binds, fjoins = filter_sql(spec, filters)
    where += conds
    join = " ".join(dict.fromkeys([join, *fjoins]).keys()).strip() if fjoins else join
    if subject:
        if not spec.get("subject_column"):
            raise MetricError("metric has no subject_column; it cannot be scoped to specific entities")
        where.append(f"{spec['subject_column']} = ANY(:subject_ids)")
    having = "HAVING COUNT(*) >= :min_sample"
    if trend:
        unit = "month" if trend not in ("week", "day", "quarter") else trend
        period = f"CAST(date_trunc('{unit}', {spec['time_column']}) AS date)"
        sql = (f"SELECT {period} AS period, {select_dim} AS dimension, {spec['value']} AS value, COUNT(*) AS sample_size "
               f"FROM {spec['from']} {join} WHERE {' AND '.join(where)} "
               f"GROUP BY {'1, 2' if dimension else '1'} {having} ORDER BY 1")
    else:
        sql = (f"SELECT {select_dim} AS dimension, {spec['value']} AS value, COUNT(*) AS sample_size "
               f"FROM {spec['from']} {join} WHERE {' AND '.join(where)} {group} {having} ORDER BY 2 DESC NULLS LAST")
    return re.sub(r"\s+", " ", sql).strip(), binds


# ----------------------------------------------------------------------------- filter parameters
OPERATORS = {"eq": "=", "ne": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<=", "in": "in", "not_in": "not in",
             "between": "between", "contains": "contains", "is_null": "is null"}
_DEFAULT_OPS = {"string": ["eq", "ne", "in", "not_in", "contains"], "enum": ["eq", "ne", "in", "not_in"],
                "number": ["eq", "ne", "gt", "gte", "lt", "lte", "between", "in"], "date": ["eq", "gt", "gte", "lt", "lte", "between"],
                "boolean": ["eq", "is_null"]}


def parameters(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The metric's filter parameters: `parameters` (typed, with operators) plus the older `filters` map (name -> column)."""
    out: dict[str, dict[str, Any]] = {}
    for name, col in (spec.get("filters") or {}).items():
        out[name] = {"name": name, "label": name.replace("_", " ").capitalize(), "type": "string", "column": col,
                     "operators": _DEFAULT_OPS["string"]}
    for p in spec.get("parameters") or []:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        t = p.get("type", "string")
        out[p["name"]] = {**out.get(p["name"], {}), **p, "type": t,
                          "operators": p.get("operators") or out.get(p["name"], {}).get("operators") or _DEFAULT_OPS.get(t, ["eq"])}
    return out


def normalize_filters(filters: Any) -> list[dict[str, Any]]:
    """Accepts {name: value} (a list value means `in`) or [{field|name, op, value}]; drops empty values."""
    items: list[dict[str, Any]] = []
    if isinstance(filters, dict):
        for k, v in filters.items():
            items.append({"field": k, "op": "in" if isinstance(v, (list, tuple)) else "eq", "value": v})
    elif isinstance(filters, (list, tuple)):
        for f in filters:
            if isinstance(f, dict):
                items.append({"field": f.get("field") or f.get("name"), "op": (f.get("op") or "eq").lower(), "value": f.get("value")})
    return [f for f in items if f["field"] and (f["op"] == "is_null" or f["value"] not in (None, "", []))]


def _coerce(p: dict[str, Any], v: Any) -> Any:
    t = p.get("type", "string")
    try:
        if t == "number":
            return float(v)
        if t == "date":
            return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])
        if t == "boolean":
            return v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes")
    except (TypeError, ValueError) as e:
        raise MetricError(f"filter '{p['name']}' expects a {t}, got {v!r}") from e
    if p.get("values") and str(v) not in [str(x) for x in p["values"]]:
        raise MetricError(f"filter '{p['name']}' must be one of {', '.join(map(str, p['values']))}")
    return str(v)


def check_filters(spec: dict[str, Any], filters: Any) -> list[dict[str, Any]]:
    """Validate filters against the metric's parameters: known names, allowed operators, typed values, required ones present."""
    params = parameters(spec)
    items = normalize_filters(filters)
    for f in items:
        p = params.get(f["field"])
        if p is None or not _IDENT.match(f["field"]):
            raise MetricError(f"filter '{f['field']}' is not allowed for this metric (allowed: {', '.join(params) or 'none'})")
        if f["op"] not in OPERATORS or f["op"] not in p["operators"]:
            raise MetricError(f"operator '{f['op']}' is not allowed for filter '{f['field']}' (allowed: {', '.join(p['operators'])})")
        if f["op"] in ("in", "not_in"):
            f["value"] = [_coerce(p, x) for x in (f["value"] if isinstance(f["value"], (list, tuple)) else [f["value"]])]
        elif f["op"] == "between":
            if not isinstance(f["value"], (list, tuple)) or len(f["value"]) != 2:
                raise MetricError(f"filter '{f['field']}' with 'between' needs [low, high]")
            f["value"] = [_coerce(p, x) for x in f["value"]]
        elif f["op"] == "is_null":
            f["value"] = f["value"] is not False
        else:
            f["value"] = _coerce(p, f["value"])
    present = {f["field"] for f in items}
    missing = [n for n, p in params.items() if p.get("required") and n not in present]
    if missing:
        raise MetricError(f"required filter(s) missing: {', '.join(missing)}")
    return items


def filter_sql(spec: dict[str, Any], filters: Any) -> tuple[list[str], dict[str, Any], list[str]]:
    """SQL conditions, bind values and extra joins for validated filters (SQL-sourced metrics)."""
    params = parameters(spec)
    where, binds, joins = [], {}, []
    for i, f in enumerate(check_filters(spec, filters)):
        p = params[f["field"]]
        col = p.get("column")
        if not col:
            raise MetricError(f"filter '{f['field']}' has no column for SQL")
        if p.get("join"):
            joins.append(p["join"])
        b = f"f_{f['field']}_{i}"
        op = f["op"]
        if op == "in":
            where.append(f"{col} = ANY(:{b})")
            binds[b] = f["value"]
        elif op == "not_in":
            where.append(f"NOT ({col} = ANY(:{b}))")
            binds[b] = f["value"]
        elif op == "between":
            where.append(f"{col} BETWEEN :{b}_lo AND :{b}_hi")
            binds[f"{b}_lo"], binds[f"{b}_hi"] = f["value"]
        elif op == "contains":
            where.append(f"CAST({col} AS text) ILIKE :{b}")
            binds[b] = f"%{f['value']}%"
        elif op == "is_null":
            where.append(f"{col} IS {'' if f['value'] else 'NOT '}NULL")
        else:
            where.append(f"{col} {OPERATORS[op]} :{b}")
            binds[b] = f["value"]
    return where, binds, joins


def compile_raw_sql(spec: dict[str, Any], filters: Any = None, *, subject: bool = False, sort: str | None = None,
                    descending: bool | None = None) -> tuple[str, str, dict[str, Any]]:
    """The records behind the metric, one page at a time: (page sql, count sql, binds). Needs `raw.columns` in the spec."""
    raw = spec.get("raw") or {}
    cols = raw.get("columns") or []
    if not cols:
        raise MetricError("this metric does not define raw data columns (raw.columns)")
    names = []
    for c in cols:
        if not _IDENT.match(str(c.get("name", ""))) or not c.get("select"):
            raise MetricError("each raw column needs a name (lower_case) and a select expression")
        names.append(c["name"])
    conds, binds, fjoins = filter_sql(spec, filters)
    where = ([f"({spec['where']})"] if spec.get("where") else []) + conds
    if spec.get("time_mode") != "none" and spec.get("time_column"):
        where += [f"{spec['time_column']} >= :since", f"{spec['time_column']} < :until"]
    if subject:
        if not spec.get("subject_column"):
            raise MetricError("metric has no subject_column; it cannot be scoped to specific entities")
        where.append(f"{spec['subject_column']} = ANY(:subject_ids)")
    joins = " ".join(dict.fromkeys([raw.get("join") or "", *fjoins]).keys()).strip()
    base = f"FROM {spec['from']} {joins} WHERE {' AND '.join(where) or 'TRUE'}"
    if sort:
        if sort not in names:
            raise MetricError(f"cannot sort by '{sort}' (columns: {', '.join(names)})")
        order = f"{sort} {'DESC' if descending else 'ASC'} NULLS LAST"
    else:
        order = raw.get("order_by") or "1"
    key = raw.get("key") or names[0]  # a unique column last, so rows with equal sort values never repeat across pages
    if key not in names:
        raise MetricError(f"raw.key '{key}' is not one of the raw columns")
    order = f"{order}, {key}"
    select = ", ".join(f"{c['select']} AS {c['name']}" for c in cols)
    page = re.sub(r"\s+", " ", f"SELECT {select} {base} ORDER BY {order} LIMIT :limit OFFSET :offset").strip()
    count = re.sub(r"\s+", " ", f"SELECT COUNT(*) AS total {base}").strip()
    return page, count, binds


def source_type(spec: dict[str, Any]) -> str:
    return ((spec.get("source") or {}).get("type") or "sql").lower()


def _window(as_of: date, days: int) -> dict[str, Any]:
    return {"since": as_of - timedelta(days=days), "until": as_of + timedelta(days=1)}


def _apply_rules(spec: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
    issues = []
    for rule in spec.get("validation_rules") or []:
        chk = rule.get("check")
        if chk == "range":
            lo, hi = rule.get("min"), rule.get("max")
            bad = [r for r in rows if r.get("value") is not None and ((lo is not None and float(r["value"]) < lo) or (hi is not None and float(r["value"]) > hi))]
            if bad:
                issues.append(f"{len(bad)} value(s) outside [{lo}, {hi}]")
        elif chk == "min_rows" and len(rows) < int(rule.get("value", 1)):
            issues.append(f"only {len(rows)} group(s); at least {rule.get('value')} required")
        elif chk == "not_null" and any(r.get("value") is None for r in rows):
            issues.append("null metric values")
    return issues


def _stats(rows: list[dict[str, Any]], higher_is_better: bool) -> dict[str, Any]:
    vals = [float(r["value"]) for r in rows if r.get("value") is not None]
    if not vals:
        return {}
    n = len(vals)
    mean = sum(vals) / n
    sd = (sum((v - mean) ** 2 for v in vals) / (n - 1)) ** 0.5 if n > 1 else 0.0
    ranked = sorted((r for r in rows if r.get("value") is not None), key=lambda r: float(r["value"]), reverse=higher_is_better)
    outliers = [{"dimension": r["dimension"], "value": float(r["value"]), "z": round((float(r["value"]) - mean) / sd, 2)}
                for r in rows if r.get("value") is not None and sd > 0 and abs((float(r["value"]) - mean) / sd) >= 1.5]
    return {"n": n, "mean": round(mean, 4), "sd": round(sd, 4), "min": min(vals), "max": max(vals), "spread": round(max(vals) - min(vals), 4),
            "best": ranked[0]["dimension"] if ranked else None, "worst": ranked[-1]["dimension"] if ranked else None, "outliers": outliers}


def compute_metric(db: Session, executor: QueryExecutor, key: str, *, version: int | None = None, dimension: str | None = None,
                   filters: dict[str, Any] | None = None, window_days: int | None = None, subject_ids: list[str] | None = None,
                   trend: str | None = None, as_of: date | None = None, spec_override: dict[str, Any] | None = None,
                   purpose: str = "") -> dict[str, Any]:
    if spec_override is not None:
        art_meta = {"key": key, "version": version or 0, "name": spec_override.get("name", key), "status": "draft"}
        spec = spec_override
    else:
        art = registry.get_version(db, "metric", key, version) if version else registry.published(db, "metric", key)
        if art is None:
            raise MetricError(f"metric '{key}' has no {'version ' + str(version) if version else 'published version'}")
        spec = art.spec or {}
        art_meta = {"key": art.key, "version": art.version, "name": art.name, "status": art.status}
    if source_type(spec) != "sql":  # values from a REST API or an MCP server: the metric service maps them to the same shape
        from secforce_shared.studio.metric_service import compute_external

        return compute_external(db, executor, spec, art_meta, dimension=dimension, filters=filters, window_days=window_days,
                                subject_ids=subject_ids, trend=trend, as_of=as_of, purpose=purpose)
    from secforce_shared.data_access.asof import get_as_of

    as_of = as_of or get_as_of(executor)
    days = int(window_days or spec.get("time_window_days") or 180)
    sql, binds = compile_sql(spec, dimension, filters, trend=trend, subject=bool(subject_ids))
    params = {**_window(as_of, days), "min_sample": int(spec.get("min_sample", 1)), **binds}
    if spec.get("time_mode") == "none":
        params["as_of"] = as_of
    if subject_ids:
        params["subject_ids"] = list(subject_ids)
    res = executor.run(sql, params, purpose=purpose or f"metric {art_meta['key']} v{art_meta['version']}" + (f" by {dimension}" if dimension else ""))
    rows = [{k: (float(v) if k in ("value",) and v is not None else v) for k, v in r.items()} for r in res.rows]
    issues = _apply_rules(spec, rows)
    dim_label = ((spec.get("dimensions") or {}).get(dimension) or {}).get("label", dimension) if dimension else None
    return {"metric": {**art_meta, "unit": spec.get("unit"), "format": spec.get("format", "number"), "definition": spec.get("definition", ""),
                       "higher_is_better": bool(spec.get("higher_is_better", True))},
            "dimension": dimension, "dimension_label": dim_label, "filters": filters or {}, "rows": rows, "row_count": len(rows),
            "sql": res_sql(executor), "time_window": {"start": str(params["since"]), "end": str(as_of), "days": days},
            "validation": {"ok": not issues, "issues": issues},
            "stats": _stats(rows, bool(spec.get("higher_is_better", True))) if not trend else {}, "trend": trend}


def res_sql(executor: QueryExecutor) -> str:
    return executor.log[-1]["sql"] if executor.log else ""


def validate_spec(db: Session, spec: dict[str, Any]) -> tuple[list[str], list[str], dict[str, Any]]:
    """Static validation: required fields, every dimension compiles to SQL the read-only validator accepts."""
    errors, warnings = [], []
    for f in ("definition", "from", "value", "unit") + (("time_column",) if spec.get("time_mode") != "none" else ()):
        if not spec.get(f):
            errors.append(f"'{f}' is required")
    if errors:
        return errors, warnings, {}
    ex = QueryExecutor(db)
    checked = {}
    for dim in [None, *list((spec.get("dimensions") or {}).keys())]:
        try:
            sql, _ = compile_sql(spec, dim)
        except MetricError as e:
            errors.append(str(e))
            continue
        v = ex.validate(sql)
        checked[dim or "overall"] = v.ok
        if not v.ok:
            errors.append(f"{'overall' if dim is None else 'dimension ' + dim}: {'; '.join(v.errors)}")
    if not spec.get("validation_rules"):
        warnings.append("no validation rules defined (e.g. a value range)")
    if not spec.get("methodology"):
        warnings.append("no calculation methodology documented")
    return errors, warnings, {"compiled": checked}
