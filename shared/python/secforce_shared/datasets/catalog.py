"""What each dataset offers a caller: fields with their types and operators, related datasets, named conditions.

A dataset is an ontology entity (its source table). Its description is built from the ontology every time, so a new
entity, attribute or relationship is queryable as soon as the admin publishes it, and the caller's effective policy
decides what is listed: denied entities are left out, denied attributes are listed as restricted and cannot be used.
"""
from __future__ import annotations

import logging
from typing import Any

from secforce_shared.datasets import selection as dr
from secforce_shared.datasets.ops import OPERATOR_HELP, OPERATORS, field_type
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.ontology.service import OntologyService

log = logging.getLogger(__name__)

OUTPUTS = {
    "table": "the matching records, a page at a time (choose `fields`, `sort`, `page`, `page_size`)",
    "count": "how many records match",
    "aggregate": "one row per combination of `group_by` values with the `measures` (default count)",
    "pivot": "`rows` down the side, the values of `columns` across the top, one `measure` in the cells",
}
MEASURES = {
    "count": "number of records (no field)",
    "count_distinct": "number of distinct values of a field",
    "sum": "sum of a number field", "avg": "mean of a number field (or of a duration)",
    "min": "smallest value of a number or time field (or duration)", "max": "largest value of a number or time field (or duration)",
    "median": "median of a number field (or of a duration)",
}
BUCKETS = ("day", "week", "month", "quarter", "year")
MAX_VALUES = 15
SENS = ["public", "internal", "confidential", "restricted"]


def denied_attributes(policy: dict[str, Any], entity_key: str) -> set[str]:
    out = set()
    for a in policy.get("denied_attributes") or []:
        ent, _, col = str(a).partition(".")
        if col and ent in (entity_key, "*"):
            out.add(col)
    return out


def visible(onto: OntologyService, policy: dict[str, Any], key: str):
    """The entity when this policy may read it, else None."""
    e = onto.entity(key)
    if e is None or not e.source_table or e.key in set(policy.get("denied_entities") or []):
        return None
    if SENS.index(e.sensitivity or "internal") > SENS.index(policy.get("max_sensitivity") or "restricted"):
        return None
    return e


def references(onto: OntologyService, policy: dict[str, Any], entity) -> dict[str, tuple[Any, str]]:
    """Datasets this one references directly through a column holding their primary key: {dataset key: (entity, column)}."""
    cols = {a.column_name or a.name for a in entity.attributes}
    out: dict[str, tuple[Any, str]] = {}
    for e in onto.entities():
        if e.key == entity.key or e.primary_key not in cols or e.primary_key == entity.primary_key:
            continue
        if visible(onto, policy, e.key):
            out[e.key] = (e, e.primary_key)
    return out


def linked(onto: OntologyService, policy: dict[str, Any], entity) -> dict[str, int]:
    """Datasets reachable through executable ontology relationships (for `related` filters): {dataset key: hops}."""
    near = dr._neighbourhood(dr._graph(onto), entity.key)
    return {k: d for k, d in sorted(near.items(), key=lambda kv: (kv[1], kv[0])) if k != entity.key and d <= dr.MAX_HOPS and visible(onto, policy, k)}


def _values(ex: QueryExecutor | None, entity, cols: list[str]) -> dict[str, list[str]]:
    """Distinct values of low-cardinality text columns, so a caller filters with values that exist."""
    if ex is None or not cols:
        return {}
    sql = "\nUNION ALL\n".join(
        f"SELECT '{c}' AS col, CAST(v.{c} AS text) AS val FROM {entity.source_table} v GROUP BY v.{c}" for c in cols[:10])
    try:
        rows = ex.run(sql, {}, purpose=f"Read the filter values of {entity.name}", max_rows=4000).rows
    except Exception as e:  # pragma: no cover - a description without values is still useful
        log.warning("value lookup for %s failed: %s", entity.key, e)
        return {}
    vals: dict[str, list[str]] = {}
    for r in rows:
        if r["val"] is not None:
            vals.setdefault(r["col"], []).append(r["val"])
    return {c: sorted(v) for c, v in vals.items() if len(v) <= MAX_VALUES}


def fields(entity, denied: set[str]) -> list[dict[str, Any]]:
    out = []
    for a in sorted(entity.attributes, key=lambda a: (a.position or 0, a.name)):
        col = a.column_name or a.name
        ft = field_type(a.data_type)
        f = {"name": col, "type": ft, "description": a.description or None}
        if col in denied:
            f.update(restricted=True, operators=[])
        else:
            f["operators"] = OPERATORS[ft]
            f["measures"] = (["count_distinct", "sum", "avg", "min", "max", "median"] if ft == "number"
                             else ["count_distinct", "min", "max"] if ft == "time" else ["count_distinct"])
            if ft == "time":
                f["buckets"] = list(BUCKETS)
        if col == entity.primary_key:
            f["primary_key"] = True
        out.append({k: v for k, v in f.items() if v is not None})
    return out


def _filterable_text(entity, denied: set[str]) -> list[str]:
    return [a.column_name or a.name for a in entity.attributes
            if field_type(a.data_type) == "string" and (a.column_name or a.name) not in denied
            and (a.column_name or a.name) not in (entity.primary_key, entity.display_attribute)
            and not (a.column_name or a.name).endswith(("_id", "name", "title", "description", "hostname", "address", "email", "value"))]


def summary(onto: OntologyService, policy: dict[str, Any], entity) -> dict[str, Any]:
    return {"dataset": entity.key, "name": entity.name, "domain": entity.domain, "description": entity.description or entity.business_definition,
            "primary_key": entity.primary_key, "display_field": entity.display_attribute,
            "fields": len(entity.attributes), "sensitivity": entity.sensitivity or "internal"}


def list_datasets(onto: OntologyService, policy: dict[str, Any]) -> list[dict[str, Any]]:
    return [summary(onto, policy, e) for e in sorted(onto.entities(), key=lambda e: e.key) if visible(onto, policy, e.key)]


def describe(onto: OntologyService, policy: dict[str, Any], key: str, ex: QueryExecutor | None = None) -> dict[str, Any]:
    e = visible(onto, policy, key)
    if e is None:
        raise LookupError(f"dataset '{key}' does not exist or this role may not read it")
    denied = denied_attributes(policy, e.key)
    fs = fields(e, denied)
    vals = _values(ex, e, _filterable_text(e, denied))
    for f in fs:
        if f["name"] in vals:
            f["values"] = vals[f["name"]]
    cols = {a.column_name or a.name for a in e.attributes}
    refs = references(onto, policy, e)
    return {
        **summary(onto, policy, e),
        "fields": fs,
        "references": [{"dataset": k, "name": r.name, "via": col,
                        "fields": [f["name"] for f in fields(r, denied_attributes(policy, k)) if not f.get("restricted")]}
                       for k, (r, col) in sorted(refs.items())],
        "related": [{"dataset": k, "hops": h} for k, h in linked(onto, policy, e).items()],
        "conditions": [{"name": k, "description": label} for k, (_rx, need, _sql, label) in dr.CONDITIONS.items() if set(need) <= cols],
        "outputs": OUTPUTS,
        "measures": MEASURES,
        "operators": OPERATOR_HELP,
        "notes": ["A field of a referenced dataset is written <dataset>.<field> (e.g. application.criticality) in filters, group_by, "
                  "fields and sort.",
                  "`related` keeps records linked to records of another dataset through ontology relationships: "
                  "{dataset, filters} and/or {dataset, ids}.",
                  "A duration measure gives days between two time fields: {fn: median, field: remediated_at, since: detected_at}.",
                  "Time windows are relative to the data's as-of date (last_days, older_than_days and the named conditions)."],
    }


def prompt_context(onto: OntologyService, policy: dict[str, Any], keys: list[str], ex: QueryExecutor | None = None,
                   max_datasets: int = 4) -> str:
    """The datasets a question is about, described compactly for a model that fills in a dataset query."""
    out = []
    for key in list(dict.fromkeys(keys))[:max_datasets]:
        try:
            out.append(describe(onto, policy, key, ex))
        except LookupError:
            continue
    return prompt_text(out)


def prompt_text(described: list[dict[str, Any]]) -> str:
    """Dataset descriptions (describe's output, e.g. from the data service) as compact text for a model."""
    out = []
    for d in described:
        lines = [f"## {d['dataset']} ({d['name']}){': ' + d['description'] if d.get('description') else ''}"]
        for f in d["fields"]:
            if f.get("restricted"):
                continue
            vals = f" values: {', '.join(f['values'])}" if f.get("values") else ""
            lines.append(f"- {f['name']} [{f['type']}]{vals}")
        for r in d.get("references") or []:
            lines.append(f"- referenced {r['dataset']}.<field> via {r['via']}: {', '.join(r['fields'])}")
        if d.get("related"):
            lines.append("- related datasets: " + ", ".join(f"{r['dataset']} ({r['hops']} hop{'s' if r['hops'] > 1 else ''})" for r in d["related"]))
        if d.get("conditions"):
            lines.append("- conditions: " + ", ".join(f"{c['name']} ({c['description']})" for c in d["conditions"]))
        out.append("\n".join(lines))
    return "\n\n".join(out)
