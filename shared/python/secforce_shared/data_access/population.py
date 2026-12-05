"""Restrict a capability's queries to the conversation's working set.

When an analysis runs over "these vulnerabilities" (the records a data request retrieved), every metric, peer
comparison and trend must be computed over those records only, not over the whole estate with only the ranked ids
filtered afterwards. The working set's own selection SQL (the records view's export SQL, the one shown to the analyst)
becomes a sub-select, and every read of the working set's table in a capability query is replaced by

    (SELECT * FROM <table> WHERE <pk> IN (SELECT w_t.<pk> FROM <table> w_t WHERE <the set's conditions>)) <alias>

Entities the set constrains directly ("internet-facing applications", "on pro-db-0077") are restricted the same way,
so "hosted applications" or "applications affected" count only the set's applications.
Aliases and bind parameters of the set's SQL are prefixed (w_, ws_) so they cannot collide with the capability's.
"""
from __future__ import annotations

import re
from typing import Any

import sqlglot
from sqlglot import exp


def _selection(sql: str, params: dict[str, Any], primary_key: str, prefix: str) -> tuple[exp.Select, dict[str, Any]]:
    """`sql` reduced to `SELECT <alias>.<primary_key> FROM … WHERE …`, aliases and parameters prefixed."""
    sel = sqlglot.parse_one(sql, read="postgres")
    sel.set("joins", None)  # display-name joins only
    sel.set("order", None)
    aliases = {a.this.name for a in sel.find_all(exp.TableAlias) if a.this}
    for a in sel.find_all(exp.TableAlias):
        if a.this and a.this.name in aliases:
            a.set("this", exp.to_identifier(f"{prefix}_{a.this.name}"))
    for c in sel.find_all(exp.Column):
        if c.table in aliases:
            c.set("table", exp.to_identifier(f"{prefix}_{c.table}"))
    for p in sel.find_all(exp.Placeholder):
        p.set("this", f"{prefix}s_{p.name}")
    base = (sel.args.get("from_") or sel.args.get("from")).this.alias_or_name
    sel.set("expressions", [exp.column(primary_key, table=base)])
    return sel, {f"{prefix}s_{k}": v for k, v in (params or {}).items()}


def from_records(view: dict[str, Any] | None, ontology: Any) -> dict[str, Any] | None:
    """The population for a records view: the set's own table plus the entities it constrains directly."""
    export = (view or {}).get("export") or {}
    ent = ontology.entity(view["entity"]) if export.get("sql") and ontology else None
    if not ent or not ent.source_table or not ent.primary_key:
        return None
    sel, params = _selection(export["sql"], export.get("params") or {}, ent.primary_key, "w")
    tables = {ent.source_table.lower(): (ent.primary_key, sel)}
    for i, r in enumerate(export.get("related") or []):
        if r["table"].lower() in tables:
            continue
        rs, rp = _selection(r["sql"], r.get("params") or {}, r["primary_key"], f"w{i}")
        tables[r["table"].lower()] = (r["primary_key"], rs)
        params.update(rp)
    label = view.get("working_set_label") or f"the {(view.get('entity_name') or view['entity']).lower()} records in '{view.get('title')}'"
    return {"table": ent.source_table.lower(), "tables": tables, "params": params, "row_count": view.get("row_count"), "label": label}


def restrict(sql: str, population: dict[str, Any] | None) -> tuple[str, dict[str, Any], bool]:
    """(sql, extra params, changed): `sql` with every read of the population's tables limited to the population."""
    if not population or not sql:
        return sql, {}, False
    tree = sqlglot.parse_one(sql, read="postgres")
    changed = False
    for t in list(tree.find_all(exp.Table)):
        name = ".".join(p for p in (t.db, t.name) if p).lower()
        if name not in population["tables"]:
            continue
        pk, sel = population["tables"][name]
        inner = exp.select("*").from_(exp.to_table(name)).where(exp.column(pk).isin(query=sel.copy()))
        t.replace(exp.Subquery(this=inner, alias=exp.TableAlias(this=exp.to_identifier(t.alias_or_name))))
        changed = True
    if not changed:
        return sql, {}, False
    out = re.sub(r"%\((\w+)\)s", r":\1", tree.sql(dialect="postgres", pretty=True))  # sqlglot renders :name as %(name)s
    return out, dict(population["params"]), True
