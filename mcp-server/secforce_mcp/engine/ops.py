"""Typed filter operators, compiled to bound SQL predicates (values are always parameters, never spliced into SQL)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

TYPES = {"string": "string", "text": "string", "varchar": "string",
         "integer": "number", "int": "number", "bigint": "number", "decimal": "number", "numeric": "number", "float": "number",
         "double": "number", "number": "number",
         "datetime": "time", "timestamp": "time", "date": "time", "time": "time",
         "boolean": "boolean", "bool": "boolean"}

OPERATORS = {
    "string": ["eq", "ne", "in", "not_in", "contains", "is_null"],
    "number": ["eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "between", "is_null"],
    "time": ["eq", "gt", "gte", "lt", "lte", "between", "last_days", "older_than_days", "is_null"],
    "boolean": ["eq", "is_null"],
}
OPERATOR_HELP = {
    "eq": "equals", "ne": "not equal", "gt": "greater than", "gte": "at least", "lt": "less than", "lte": "at most",
    "in": "one of a list", "not_in": "none of a list", "between": "[low, high] inclusive", "contains": "text contains (case-insensitive)",
    "is_null": "true: has no value; false: has a value",
    "last_days": "within the last N days up to the as-of date", "older_than_days": "more than N days before the as-of date",
}


class FilterError(ValueError):
    pass


def field_type(data_type: str | None) -> str:
    return TYPES.get((data_type or "string").lower(), "string")


def _coerce(ftype: str, v: Any, field: str) -> Any:
    if v is None:
        raise FilterError(f"filter on '{field}' needs a value")
    try:
        if ftype == "number":
            if isinstance(v, bool):
                raise ValueError
            f = float(v)
            return int(f) if f.is_integer() and not isinstance(v, float) else f
        if ftype == "boolean":
            if isinstance(v, bool):
                return v
            s = str(v).strip().lower()
            if s in ("true", "yes", "1", "y"):
                return True
            if s in ("false", "no", "0", "n"):
                return False
            raise ValueError
        if ftype == "time":
            if isinstance(v, (date, datetime)):
                return v.isoformat()
            s = str(v).strip()
            (datetime.fromisoformat(s) if "T" in s or " " in s else date.fromisoformat(s))
            return s
        return str(v)
    except (TypeError, ValueError):
        raise FilterError(f"'{field}' is a {ftype} field: {v!r} is not a valid value") from None


def compile_filter(expr: str, ftype: str, field: str, op: str, value: Any, pname: str) -> tuple[str, dict[str, Any]]:
    """One predicate over `expr` (a qualified column), e.g. ("t.severity = ANY(:w0)", {"w0": ["critical", "high"]})."""
    op = (op or "eq").lower()
    if op not in OPERATORS[ftype]:
        raise FilterError(f"operator '{op}' is not allowed on {ftype} field '{field}'; use one of {', '.join(OPERATORS[ftype])}")
    cast = {"time": "timestamp", "number": "numeric"}.get(ftype)

    def p(v: Any) -> str:
        return f"CAST(:{pname} AS {cast})" if cast else f":{pname}"

    if op == "is_null":
        flag = _coerce("boolean", True if value is None else value, field)
        return f"{expr} IS {'NULL' if flag else 'NOT NULL'}", {}
    if op in ("in", "not_in"):
        vals = value if isinstance(value, (list, tuple)) else [value]
        if not vals:
            raise FilterError(f"'{op}' on '{field}' needs at least one value")
        vals = [_coerce(ftype, v, field) for v in vals]
        arr = f"CAST(:{pname} AS numeric[])" if ftype == "number" else f"CAST(:{pname} AS text[])"
        lhs = expr if ftype == "number" else f"CAST({expr} AS text)"
        sql = f"{lhs} = ANY({arr})" if op == "in" else f"({expr} IS NULL OR {lhs} <> ALL({arr}))"
        return sql, {pname: vals}
    if op == "between":
        if not (isinstance(value, (list, tuple)) and len(value) == 2):
            raise FilterError(f"'between' on '{field}' needs [low, high]")
        lo, hi = (_coerce(ftype, v, field) for v in value)
        c = f" AS {cast}" if cast else ""
        return f"{expr} BETWEEN CAST(:{pname}_lo{c or ' AS text'}) AND CAST(:{pname}_hi{c or ' AS text'})", {f"{pname}_lo": lo, f"{pname}_hi": hi}
    if op in ("last_days", "older_than_days"):
        try:
            n = int(value)
        except (TypeError, ValueError):
            raise FilterError(f"'{op}' on '{field}' needs a whole number of days") from None
        if n < 0:
            raise FilterError(f"'{op}' on '{field}' needs a positive number of days")
        start = f"(CAST(:as_of AS date) + 1 - CAST(:{pname} AS integer))"
        if op == "last_days":
            return f"({expr} >= {start} AND {expr} < CAST(:as_of AS date) + 1)", {pname: n}
        return f"{expr} < {start}", {pname: n}
    if op == "contains":
        s = str(_coerce("string", value, field)).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return f"CAST({expr} AS text) ILIKE :{pname}", {pname: f"%{s}%"}
    v = _coerce(ftype, value, field)
    sym = {"eq": "=", "ne": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[op]
    if ftype == "string":
        sql = f"CAST({expr} AS text) {sym} :{pname}"
        return (f"({expr} IS NULL OR {sql})" if op == "ne" else sql), {pname: v}
    if ftype == "boolean":
        return f"{expr} IS {'TRUE' if v else 'NOT TRUE'}", {}
    return f"{expr} {sym} {p(v)}", {pname: v}


def needs_as_of(op: str) -> bool:
    return (op or "").lower() in ("last_days", "older_than_days")
