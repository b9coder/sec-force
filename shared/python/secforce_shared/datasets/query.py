"""Validate, compile and run a dataset query.

Request (JSON):
  dataset     ontology entity key, e.g. "vulnerability"
  output      table | count | aggregate | pivot (default table)
  filters     [{field, op, value}] or the short form {field: value} (a list means `in`); a field is the dataset's own
              ("severity") or one of a directly referenced dataset ("application.criticality")
  related     [{dataset, filters?, ids?}]: keep records linked to matching records of another dataset, following the
              ontology's relationships (e.g. vulnerabilities on servers in datacenter "dc-east")
  conditions  named conditions the dataset supports ("overdue", "recurring", ...)
  ids         restrict to these record ids (a drill-down's record selection)
  fields      table: the columns to return (default all the caller may read)
  group_by    aggregate: ["severity", {"field": "detected_at", "bucket": "month"}, "application.business_unit"]
  measures    aggregate: [{"fn": "count"}, {"fn": "avg", "field": "cvss_score"},
                          {"fn": "median", "field": "remediated_at", "since": "detected_at", "as": "median_days_to_fix"},
                          {"fn": "count", "filters": [{"field": "status", "op": "eq", "value": "open"}], "as": "open"}]
  rows, columns, measure   pivot: group fields down the side, one field across the top, one measure in the cells
  sort        ["-count", "severity"] or [{"field", "descending"}]: fields for table, output columns for aggregate
  limit       aggregate / pivot rows (default 100, max 1000)
  page, page_size          table paging (default 1 / 50, max 500)

Every query is compiled from the ontology (no caller text reaches the SQL except as bound parameters), restricted by the
caller's effective policy, built on secforce_shared.datasets.selection.select (the record selection of data requests and drill-downs)
and run by the governed QueryExecutor, which validates and logs it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from secforce_shared.datasets import selection as dr
from secforce_shared.datasets import catalog
from secforce_shared.datasets.ops import FilterError, compile_filter, field_type, needs_as_of
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.ontology.service import OntologyService

OUTPUT_KINDS = ("table", "count", "aggregate", "pivot")
DEFAULT_LIMIT, MAX_LIMIT = 100, 1000
DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE = 50, 500
MAX_PIVOT_COLUMNS = 40
ALIAS = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
SQL_FUNCS = {"count": "COUNT", "count_distinct": "COUNT", "sum": "SUM", "avg": "AVG", "min": "MIN", "max": "MAX", "median": None}


class DatasetQueryError(ValueError):
    """The request does not fit the dataset's definition or the caller's policy; the message says how."""


@dataclass
class Field:
    name: str          # as the caller wrote it ("application.criticality")
    dataset: str       # the entity the column belongs to
    column: str
    type: str
    ref: str | None    # the referenced dataset key when not the queried dataset's own column

    @property
    def expr(self) -> str:  # over the selection (q) and the joins to referenced datasets (r_<key>)
        return f"r_{self.ref}.{self.column}" if self.ref else f"q.{self.column}"

    @property
    def alias(self) -> str:
        return f"{self.ref}_{self.column}" if self.ref else self.column


class _Ctx:
    def __init__(self, onto: OntologyService, policy: dict[str, Any], dataset: str):
        self.onto, self.policy = onto, policy
        self.entity = catalog.visible(onto, policy, dataset)
        if self.entity is None:
            known = [d["dataset"] for d in catalog.list_datasets(onto, policy)]
            raise DatasetQueryError(f"unknown dataset '{dataset}' (or this role may not read it); datasets: {', '.join(known)}")
        self.refs = catalog.references(onto, policy, self.entity)
        self.joins: dict[str, str] = {}

    def field(self, name: Any, *, what: str = "field") -> Field:
        if not isinstance(name, str) or not name.strip():
            raise DatasetQueryError(f"{what} must be a field name, got {name!r}")
        name = name.strip()
        prefix, _, col = name.rpartition(".")
        e, ref = self.entity, None
        if prefix and prefix != self.entity.key:
            if prefix not in self.refs:
                raise DatasetQueryError(f"'{name}': {self.entity.key} does not reference dataset '{prefix}'"
                                        + (f"; referenced datasets: {', '.join(sorted(self.refs))}" if self.refs else "")
                                        + ". Use `related` for datasets linked through relationships.")
            e, ref = self.refs[prefix][0], prefix
        attrs = {a.column_name or a.name: a for a in e.attributes}
        if col not in attrs:
            raise DatasetQueryError(f"{e.key} has no field '{col}'; fields: {', '.join(sorted(attrs))}")
        if col in catalog.denied_attributes(self.policy, e.key):
            raise DatasetQueryError(f"policy restricts {e.key}.{col}; it cannot be read, filtered or grouped")
        if ref:
            r = self.refs[ref][0]
            self.joins[ref] = f"LEFT JOIN {r.source_table} r_{ref} ON r_{ref}.{r.primary_key} = q.{self.refs[ref][1]}"
        return Field(name, e.key, col, field_type(attrs[col].data_type), ref)


# ----------------------------------------------------------------------------- request parsing
def _filters(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        return [{"field": k, "op": "in" if isinstance(v, (list, tuple)) else "eq", "value": v} for k, v in raw.items()]
    if not isinstance(raw, list):
        raise DatasetQueryError("filters must be a list of {field, op, value} or an object {field: value}")
    out = []
    for f in raw:
        if not isinstance(f, dict) or "field" not in f:
            raise DatasetQueryError(f"each filter needs a field: {f!r}")
        out.append({"field": f["field"], "op": (f.get("op") or ("in" if isinstance(f.get("value"), list) else "eq")).lower(),
                    "value": f.get("value", f.get("values"))})
    return out


def _sorts(raw: Any) -> list[tuple[str, bool]]:
    if raw is None:
        return []
    items = raw if isinstance(raw, list) else [raw]
    out = []
    for s in items:
        if isinstance(s, str):
            out.append((s.lstrip("-+").strip(), s.strip().startswith("-")))
        elif isinstance(s, dict) and s.get("field"):
            out.append((str(s["field"]), bool(s.get("descending"))))
        else:
            raise DatasetQueryError(f"sort items are 'field', '-field' or {{field, descending}}: {s!r}")
    return out


def _int(v: Any, default: int, lo: int, hi: int, name: str) -> int:
    if v is None:
        return default
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise DatasetQueryError(f"{name} must be a whole number") from None
    return max(lo, min(hi, n))


def _label(f: dict[str, Any]) -> str:
    v = f.get("value")
    v = ", ".join(map(str, v)) if isinstance(v, (list, tuple)) else v
    return f"{f['column'].replace('_', ' ')} {f['op']} {v}" if f["op"] not in ("eq", "in") else f"{f['column'].replace('_', ' ')} = {v}"


def selection_spec(ctx: _Ctx, req: dict[str, Any], as_of: date) -> dict[str, Any]:
    """The request's record selection, as a data_request spec (target, where, segments, conditions)."""
    t = ctx.entity
    spec: dict[str, Any] = {"target": t.key, "where": [], "segments": [], "conditions": []}
    by_ref: dict[str, list[dict[str, Any]]] = {}
    for f in _filters(req.get("filters")):
        fd = ctx.field(f["field"], what="filter field")
        cond = {"column": fd.column, "op": f["op"], "value": f["value"]}
        try:  # check operator and value now, so the caller hears about its own words
            compile_filter("x", fd.type, fd.name, f["op"], f["value"], "p")
        except FilterError as e:
            raise DatasetQueryError(str(e)) from None
        (by_ref.setdefault(fd.ref, []) if fd.ref else spec["where"]).append(cond)
    ctx.joins.clear()  # filters on referenced datasets become segments of the selection, not joins of the output
    for ref, where in by_ref.items():
        e = ctx.refs[ref][0]
        spec["segments"].append({"entity": ref, "where": where, "path": None,
                                 "label": f"{dr._plural(e.name)} ({'; '.join(_label(w) for w in where)})"})
    graph = None
    for r in req.get("related") or []:
        if not isinstance(r, dict) or not r.get("dataset"):
            raise DatasetQueryError(f"each related item needs a dataset: {r!r}")
        rk = r["dataset"]
        re_ = catalog.visible(ctx.onto, ctx.policy, rk)
        if re_ is None or rk == t.key:
            raise DatasetQueryError(f"'{rk}' is not a dataset this role may relate {t.key} to")
        sub = _Ctx(ctx.onto, ctx.policy, rk)
        where = []
        for f in _filters(r.get("filters")):
            fd = sub.field(f["field"], what=f"{rk} filter field")
            if fd.ref:
                raise DatasetQueryError(f"related filters use {rk}'s own fields: '{f['field']}'")
            try:
                compile_filter("x", fd.type, fd.name, f["op"], f["value"], "p")
            except FilterError as e:
                raise DatasetQueryError(str(e)) from None
            where.append({"column": fd.column, "op": f["op"], "value": f["value"]})
        if r.get("ids"):
            ids = r["ids"] if isinstance(r["ids"], list) else [r["ids"]]
            where.append({"column": re_.primary_key, "op": "in", "value": [str(i) for i in ids][:dr.MAX_IDS]})
        if not where:
            raise DatasetQueryError(f"related '{rk}' needs filters or ids")
        graph = graph or dr._graph(ctx.onto)
        path = dr._path(graph, rk, t.key)
        if path is None and re_.primary_key not in {a.column_name or a.name for a in t.attributes}:
            raise DatasetQueryError(f"no executable relationship path links {rk} to {t.key} within {dr.MAX_HOPS} hops")
        spec["segments"].append({"entity": rk, "where": where,
                                 "path": [{"relationship": rel.key, "forward": fwd} for rel, fwd in path] if path else None,
                                 "label": f"{dr._plural(re_.name)} ({'; '.join(_label(w) for w in where)})"})
    cols = {a.column_name or a.name for a in t.attributes}
    for c in req.get("conditions") or []:
        if c not in dr.CONDITIONS or not set(dr.CONDITIONS[c][1]) <= cols:
            ok = [k for k, v in dr.CONDITIONS.items() if set(v[1]) <= cols]
            raise DatasetQueryError(f"condition '{c}' does not apply to {t.key}" + (f"; conditions: {', '.join(ok)}" if ok else ""))
        spec["conditions"].append(c)
    if req.get("ids"):
        ids = req["ids"] if isinstance(req["ids"], list) else [req["ids"]]
        spec["where"].append({"column": t.primary_key, "op": "in", "value": [str(i) for i in ids][:dr.MAX_IDS]})
    return spec


def _group(ctx: _Ctx, item: Any) -> tuple[str, str, Field]:
    """(expression, alias, field) of a group_by item."""
    bucket = None
    if isinstance(item, dict):
        bucket, item = item.get("bucket"), item.get("field")
    fd = ctx.field(item, what="group_by field")
    if bucket:
        if fd.type != "time" or bucket not in catalog.BUCKETS:
            raise DatasetQueryError(f"bucket applies to time fields and is one of {', '.join(catalog.BUCKETS)}: {fd.name} / {bucket}")
        return f"CAST(date_trunc('{bucket}', {fd.expr}) AS date)", f"{fd.alias}_{bucket}", fd
    return fd.expr, fd.alias, fd


def _measure(ctx: _Ctx, m: Any, i: int, params: dict[str, Any], as_of: date) -> tuple[str, str]:
    if isinstance(m, str):
        m = {"fn": m}
    if not isinstance(m, dict) or m.get("fn") not in SQL_FUNCS:
        raise DatasetQueryError(f"measure fn is one of {', '.join(SQL_FUNCS)}: {m!r}")
    fn = m["fn"]
    if fn == "count":
        x, alias = None, "count"
    else:
        if not m.get("field"):
            raise DatasetQueryError(f"measure '{fn}' needs a field")
        fd = ctx.field(m["field"], what=f"{fn} field")
        if m.get("since"):
            since = ctx.field(m["since"], what="duration start field")
            if fd.type != "time" or since.type != "time":
                raise DatasetQueryError("a duration measure needs two time fields (field and since)")
            if fn in ("sum", "count_distinct"):
                raise DatasetQueryError(f"'{fn}' of a duration is not supported; use avg, median, min or max")
            x = f"EXTRACT(EPOCH FROM ({fd.expr} - {since.expr})) / 86400.0"
            alias = f"{fn}_days_{since.alias}_to_{fd.alias}"
        else:
            if fn in ("sum", "avg", "median") and fd.type != "number":
                raise DatasetQueryError(f"'{fn}' needs a number field; {fd.name} is {fd.type} (for days between two times add `since`)")
            if fn in ("min", "max") and fd.type not in ("number", "time"):
                raise DatasetQueryError(f"'{fn}' needs a number or time field; {fd.name} is {fd.type}")
            x, alias = fd.expr, f"{fn}_{fd.alias}"
    flt = ""
    if m.get("filters"):
        conds = []
        for j, f in enumerate(_filters(m["filters"])):
            fd2 = ctx.field(f["field"], what="measure filter field")
            try:
                c, cp = compile_filter(fd2.expr, fd2.type, fd2.name, f["op"], f["value"], f"m{i}_{j}")
            except FilterError as e:
                raise DatasetQueryError(str(e)) from None
            conds.append(c)
            params.update(cp)
            if needs_as_of(f["op"]):
                params["as_of"] = as_of.isoformat()
        flt = f" FILTER (WHERE {' AND '.join(conds)})"
    if fn == "count":
        sql = f"COUNT(*){flt}"
    elif fn == "count_distinct":
        sql = f"COUNT(DISTINCT {x}){flt}"
    elif fn == "median":
        sql = f"ROUND(CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY {x}){flt} AS numeric), 2)"
    elif fn == "avg" or (m.get("since") and fn in ("min", "max")):
        sql = f"ROUND(CAST({SQL_FUNCS[fn]}({x}){flt} AS numeric), 2)"
    else:
        sql = f"{SQL_FUNCS[fn]}({x}){flt}"
    alias = m.get("as") or alias
    if not ALIAS.match(alias):
        raise DatasetQueryError(f"measure name '{alias}' must be lower-case letters, digits and _")
    return sql, alias


def _default_order(cols: set[str], pk: str) -> list[str]:
    order = []
    if "severity" in cols:
        order.append(dr.SEVERITY_ORDER.format(c="severity").replace("lower(t.", "lower(q."))
    ts = next((c for c in ("detected_at", "created_at", "opened_at", "first_seen", "occurred_at", "assessed_at", "start_date") if c in cols), None)
    if ts:
        order.append(f"q.{ts} DESC NULLS LAST")
    return order + [f"q.{pk}"]


def _strip_order(sql: str) -> str:
    head, sep, _tail = sql.rpartition("\nORDER BY ")
    return head if sep else sql


# ----------------------------------------------------------------------------- run
def run(onto: OntologyService, ex: QueryExecutor, request: dict[str, Any], *, policy: dict[str, Any], as_of: date | None = None) -> dict[str, Any]:
    if not isinstance(request, dict) or not request.get("dataset"):
        raise DatasetQueryError("a dataset query needs `dataset`")
    output = (request.get("output") or "table").lower()
    if output not in OUTPUT_KINDS:
        raise DatasetQueryError(f"output is one of {', '.join(OUTPUT_KINDS)}")
    as_of = as_of or datetime.now(timezone.utc).date()
    ctx = _Ctx(onto, policy, request["dataset"])
    t = ctx.entity
    spec = selection_spec(ctx, request, as_of)
    q0 = len(ex.log)
    try:
        sel = dr.select(onto, ex, spec, policy=policy, as_of=as_of)
    except (LookupError, PermissionError) as e:
        raise DatasetQueryError(str(e)) from None
    base, params = _strip_order(sel["sql"]), dict(sel["params"])
    cols_t = {a.column_name or a.name for a in t.attributes}
    out: dict[str, Any] = {"dataset": t.key, "dataset_name": t.name, "output": output}

    if output == "count":
        sql = f"SELECT COUNT(*) AS count\nFROM (\n{base}\n) AS q"
        n = 0 if sel["empty"] else int(ex.run(sql, params, purpose=f"Count {t.name} records (dataset query)", max_rows=1).rows[0]["count"])
        out.update(value=n, columns=["count"], rows=[{"count": n}], row_count=1)

    elif output == "table":
        denied = catalog.denied_attributes(policy, t.key)
        if request.get("fields"):
            fds = [ctx.field(f, what="field") for f in request["fields"]]
            select = [f"{fd.expr} AS {fd.alias}" for fd in fds]
        else:
            added = [c for c in sel["added_columns"]]
            select = [f"q.{a.column_name or a.name}" for a in sorted(t.attributes, key=lambda a: (a.position or 0, a.name))
                      if (a.column_name or a.name) not in denied] + [f"q.{c}" for c in added]
        valid_sort = {}
        order = []
        for name, desc in _sorts(request.get("sort")):
            fd = ctx.field(name, what="sort field")
            valid_sort[name] = fd
            order.append(f"{fd.expr} {'DESC' if desc else 'ASC'} NULLS LAST")
        order += _default_order(cols_t, t.primary_key)
        page = _int(request.get("page"), 1, 1, 100000, "page")
        size = _int(request.get("page_size"), DEFAULT_PAGE_SIZE, 1, min(MAX_PAGE_SIZE, int(policy.get("max_rows") or MAX_PAGE_SIZE)), "page_size")
        sql = (f"SELECT {', '.join(select)}\nFROM (\n{base}\n) AS q" + "".join(f"\n{j}" for j in ctx.joins.values())
               + f"\nORDER BY {', '.join(order)}\nLIMIT {size} OFFSET {(page - 1) * size}")
        if sel["empty"]:
            rows, columns, total = [], [], 0
        else:
            res = ex.run(sql, params, purpose=f"Read {t.name} records (dataset query)", max_rows=size)
            rows, columns = res.rows, res.columns
            total = int(ex.run(f"SELECT COUNT(*) AS n FROM (\n{base}\n) AS q", params, purpose=f"Count {t.name} records (dataset query)",
                               max_rows=1).rows[0]["n"])
        out.update(columns=columns, rows=rows, row_count=len(rows), total=total,
                   pagination={"page": page, "page_size": size, "total": total, "pages": -(-total // size) if total else 0,
                               "has_more": page * size < total},
                   record_ids=[str(r[t.primary_key]) for r in rows if r.get(t.primary_key) is not None])

    else:  # aggregate | pivot
        if output == "pivot":
            if not request.get("columns"):
                raise DatasetQueryError("a pivot needs `columns` (the field across the top) and `rows` (the fields down the side)")
            rows_in = request.get("rows") or request.get("group_by") or []
            rows_in = rows_in if isinstance(rows_in, list) else [rows_in]
            if not rows_in:
                raise DatasetQueryError("a pivot needs `rows`")
            group_in = rows_in + [request["columns"]]
            measures_in = [request.get("measure") or (request.get("measures") or [{"fn": "count"}])[0]]
        else:
            group_in = request.get("group_by") or []
            group_in = group_in if isinstance(group_in, list) else [group_in]
            measures_in = request.get("measures") or [{"fn": "count"}]
            measures_in = measures_in if isinstance(measures_in, list) else [measures_in]
        groups = [_group(ctx, g) for g in group_in]
        if len(groups) > 4:
            raise DatasetQueryError("group by at most 4 fields")
        measures = [_measure(ctx, m, i, params, as_of) for i, m in enumerate(measures_in)]
        aliases = [a for _e, a, _f in groups] + [a for _s, a in measures]
        if len(set(aliases)) != len(aliases):
            raise DatasetQueryError(f"output columns must have distinct names: {', '.join(aliases)} (name measures with `as`)")
        order = []
        for name, desc in _sorts(request.get("sort")):
            if name not in aliases:
                raise DatasetQueryError(f"sort by an output column: {', '.join(aliases)}")
            order.append(f"{name} {'DESC' if desc else 'ASC'} NULLS LAST")
        if not order and groups:
            by_time = isinstance(group_in[0], dict) and group_in[0].get("bucket")
            order = ([] if output == "pivot" or by_time else [f"{measures[0][1]} DESC NULLS LAST"]) + [f"{a} ASC NULLS LAST" for _e, a, _f in groups]
        limit = _int(request.get("limit"), DEFAULT_LIMIT if output == "aggregate" else MAX_LIMIT, 1, MAX_LIMIT, "limit")
        select = [f"{e} AS {a}" for e, a, _f in groups] + [f"{s} AS {a}" for s, a in measures]
        sql = (f"SELECT {', '.join(select)}\nFROM (\n{base}\n) AS q" + "".join(f"\n{j}" for j in ctx.joins.values())
               + (f"\nGROUP BY {', '.join(str(i + 1) for i in range(len(groups)))}" if groups else "")
               + (f"\nORDER BY {', '.join(order)}" if order else "") + f"\nLIMIT {limit + 1}")
        if sel["empty"]:
            rows, columns = ([] if groups else [{a: (0 if s.startswith("COUNT") else None) for s, a in measures}]), aliases
        else:
            res = ex.run(sql, params, purpose=f"Aggregate {t.name} records (dataset query)", max_rows=limit + 1)
            rows, columns = res.rows, res.columns
        truncated = len(rows) > limit
        rows = rows[:limit]
        out.update(columns=columns, rows=rows, row_count=len(rows), truncated=truncated)
        if output == "pivot":
            out["pivot"] = _pivot(rows, [a for _e, a, _f in groups[:-1]], groups[-1][1], measures[0][1])
            out.update(columns=out["pivot"]["columns"], rows=out["pivot"]["rows"], row_count=len(out["pivot"]["rows"]))
    lineage = ex.log[q0:]
    out.update({
        "selection": spec, "sql": sql, "params": _short(params),
        "explanation": _explain(t, request, sel, output),
        "hops": sel["hops"], "segments": [{k: s.get(k) for k in ("entity", "label", "matched")} for s in sel["segments"]],
        "data_sources": sorted({tb for q in lineage for tb in q.get("tables", [])}),
        "lineage": [{"purpose": q.get("purpose"), "rows": q.get("rows"), "status": q.get("status")} for q in lineage],
        "as_of": as_of.isoformat(),
    })
    return out


def _pivot(rows: list[dict[str, Any]], row_keys: list[str], col_key: str, measure: str) -> dict[str, Any]:
    heads = list(dict.fromkeys("" if r[col_key] is None else str(r[col_key]) for r in rows))
    if len(heads) > MAX_PIVOT_COLUMNS:
        raise DatasetQueryError(f"{col_key} has {len(heads)} values, too many to pivot across (max {MAX_PIVOT_COLUMNS}); "
                                "use an aggregate, a bucket or a filter")
    table: dict[tuple, dict[str, Any]] = {}
    for r in rows:
        k = tuple(r[c] for c in row_keys)
        row = table.setdefault(k, {**{c: r[c] for c in row_keys}, **{h: None for h in heads}})
        row["" if r[col_key] is None else str(r[col_key])] = r[measure]
    return {"row_fields": row_keys, "column_field": col_key, "measure": measure, "column_values": heads,
            "columns": row_keys + heads, "rows": list(table.values())}


def _short(params: dict[str, Any]) -> dict[str, Any]:
    return {k: (v[:25] + [f"… {len(v) - 25} more"] if isinstance(v, list) and len(v) > 25 else v) for k, v in params.items()}


def _explain(t, request: dict[str, Any], sel: dict[str, Any], output: str) -> str:
    what = {"table": f"Read {dr._plural(t.name)}", "count": f"Counted {dr._plural(t.name)}",
            "aggregate": f"Aggregated {dr._plural(t.name)}", "pivot": f"Pivoted {dr._plural(t.name)}"}[output]
    parts = [f"{what} from {t.source_table}"]
    flt = [_label({"column": f["field"], "op": f["op"], "value": f["value"]}) for f in _filters(request.get("filters")) if "." not in f["field"]]
    if flt:
        parts.append("where " + "; ".join(flt))
    if sel["segments"]:
        parts.append("on " + " and ".join(s["label"] for s in sel["segments"]))
    if sel["conditions"]:
        parts.append("that are " + ", ".join(dr.CONDITIONS[c][3] for c in sel["conditions"]))
    if sel["hops"]:
        parts.append("following " + " → ".join(h["relationship"] for h in sel["hops"]))
    return ", ".join(parts) + "."
