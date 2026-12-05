"""Approved query registry (Capability E): parameterised, read-only SQL templates the agent may use for retrieval.

Spec:
  sql           parameterised SELECT (":name" binds; :as_of / :since are always provided)
  parameters    [{name, type: int|number|string|list|date, default, required, min, max, allowed}]
  max_rows      row cap for this query (never above the policy cap)
  intent        {patterns: [regex...], keywords: [...]}  how the planner recognises questions this query answers
  presentation  {type: table|bar, x, y, label}
  entities      ontology entities the query returns (for lineage / policy checks)
  output_schema output schema key (default data_table)
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from sqlalchemy.orm import Session

from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.studio import registry


class QueryError(ValueError):
    pass


def coerce_params(spec: dict[str, Any], given: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    declared = {p["name"]: p for p in spec.get("parameters") or []}
    unknown = set(given) - set(declared)
    if unknown:
        raise QueryError(f"unknown parameter(s): {', '.join(sorted(unknown))}")
    for name, p in declared.items():
        v = given.get(name, p.get("default"))
        if v is None:
            if p.get("required"):
                raise QueryError(f"parameter '{name}' is required")
            out[name] = None
            continue
        t = p.get("type", "string")
        try:
            if t == "int":
                v = int(v)
            elif t == "number":
                v = float(v)
            elif t == "list":
                v = [str(x) for x in (v if isinstance(v, (list, tuple)) else str(v).split(","))]
            elif t == "date":
                v = date.fromisoformat(str(v)[:10])
            else:
                v = str(v)
        except (TypeError, ValueError) as e:
            raise QueryError(f"parameter '{name}' must be {t}") from e
        if p.get("min") is not None and t in ("int", "number") and v < p["min"]:
            raise QueryError(f"parameter '{name}' must be ≥ {p['min']}")
        if p.get("max") is not None and t in ("int", "number") and v > p["max"]:
            raise QueryError(f"parameter '{name}' must be ≤ {p['max']}")
        allowed = p.get("allowed")
        if allowed and (v not in allowed if t != "list" else any(x not in allowed for x in v)):
            raise QueryError(f"parameter '{name}' must be one of {allowed}")
        out[name] = v
    return out


def run_query(db: Session, executor: QueryExecutor, key: str, params: dict[str, Any] | None = None, *, version: int | None = None,
              spec_override: dict[str, Any] | None = None, max_rows: int | None = None, purpose: str = "") -> dict[str, Any]:
    if spec_override is not None:
        spec, meta = spec_override, {"key": key, "version": version or 0, "name": key, "status": "draft"}
    else:
        art = registry.get_version(db, "query_template", key, version) if version else registry.published(db, "query_template", key)
        if art is None:
            raise QueryError(f"approved query '{key}' has no {'version ' + str(version) if version else 'published version'}")
        spec, meta = art.spec or {}, {"key": art.key, "version": art.version, "name": art.name, "status": art.status}
    from secforce_shared.data_access.asof import get_as_of

    bound = coerce_params(spec, params or {})
    as_of = get_as_of(executor)
    lookback = int(bound.get("lookback_days") or spec.get("default_lookback_days") or 90)
    bound.setdefault("as_of", as_of)
    bound.setdefault("since", as_of - timedelta(days=lookback))
    cap = min(int(spec.get("max_rows", 1000)), int(max_rows or 10**9))
    res = executor.run(spec["sql"], bound, purpose=purpose or f"approved query {meta['key']} v{meta['version']}", max_rows=cap)
    return {"query": meta, "params": {k: (str(v) if isinstance(v, date) else v) for k, v in bound.items()}, "columns": res.columns,
            "rows": res.rows, "row_count": res.row_count, "truncated": res.truncated, "sql": executor.log[-1]["sql"] if executor.log else spec["sql"],
            "duration_ms": res.duration_ms, "presentation": spec.get("presentation") or {"type": "table"},
            "as_of": str(as_of), "tables": executor.log[-1].get("tables", []) if executor.log else []}


def validate_spec(db: Session, spec: dict[str, Any]) -> tuple[list[str], list[str], dict[str, Any]]:
    errors, warnings = [], []
    if not spec.get("sql"):
        return ["'sql' is required"], warnings, {}
    v = QueryExecutor(db).validate(spec["sql"])
    if not v.ok:
        errors += v.errors
    binds = set(re.findall(r"(?<!:):([a-z_][a-z0-9_]*)", spec["sql"]))
    declared = {p.get("name") for p in spec.get("parameters") or []}
    missing = binds - declared - {"as_of", "since"}
    if missing:
        errors.append(f"SQL uses undeclared parameter(s): {', '.join(sorted(missing))}")
    unused = declared - binds - {"lookback_days"}
    if unused:
        warnings.append(f"declared but unused parameter(s): {', '.join(sorted(unused))}")
    for p in spec.get("parameters") or []:
        if p.get("type") not in (None, "int", "number", "string", "list", "date"):
            errors.append(f"parameter '{p.get('name')}' has unsupported type '{p.get('type')}'")
    for pat in (spec.get("intent") or {}).get("patterns") or []:
        try:
            re.compile(pat)
        except re.error as e:
            errors.append(f"intent pattern '{pat}' is not a valid regular expression: {e}")
    if not (spec.get("intent") or {}).get("patterns") and not (spec.get("intent") or {}).get("keywords"):
        warnings.append("no intent patterns or keywords: the planner will never select this query on its own")
    return errors, warnings, {"tables": v.tables if v.ok else []}
