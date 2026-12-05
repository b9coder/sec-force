from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared.core.db import get_db
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.data_access.sql_validator import SQLValidationError
from secforce_shared.models import Capability, DataTable
from secforce_shared.ontology.service import OntologyService, RelationshipError
from secforce_shared.schemas import SQLIn

router = APIRouter(prefix="/api/explorer", tags=["explorer"])

OPS = {"eq": "=", "neq": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<=", "contains": "ILIKE", "is_null": "IS NULL", "not_null": "IS NOT NULL"}


@router.get("/entities")
def entities(db: Session = Depends(get_db)):
    onto = OntologyService(db)
    ex = QueryExecutor(db)
    out = []
    for e in onto.entities():
        try:
            n = ex.run(f"SELECT COUNT(*) AS n FROM {e.source_table}", {}, purpose="Count records", max_rows=1).rows[0]["n"]
        except Exception:
            n = None
        out.append({"key": e.key, "name": e.name, "domain": e.domain, "table": e.source_table, "records": n, "primary_key": e.primary_key,
                    "display_attribute": e.display_attribute, "is_custom": e.is_custom})
    return out


@router.get("/entities/{key}/records")
def records(key: str, filters: str = Query(default="[]", description='JSON list of {"attribute","op","value"}'),
            order_by: str | None = None, desc: bool = False, limit: int = Query(default=50, le=500), offset: int = Query(default=0, ge=0),
            db: Session = Depends(get_db)) -> dict[str, Any]:
    onto = OntologyService(db)
    e = onto.entity(key)
    if not e:
        raise HTTPException(404, "Entity not found")
    cols = {a.column_name: a for a in e.attributes}
    try:
        flt = json.loads(filters)
    except json.JSONDecodeError:
        raise HTTPException(422, "filters must be JSON")
    where, params = [], {}
    for i, f in enumerate(flt):
        col, op = f.get("attribute"), f.get("op", "eq")
        if col not in cols or op not in OPS:
            raise HTTPException(422, f"Invalid filter on '{col}' ({op})")
        if op in ("is_null", "not_null"):
            where.append(f"t.{col} {OPS[op]}")
        elif op == "contains":
            where.append(f"CAST(t.{col} AS text) ILIKE :p{i}")
            params[f"p{i}"] = f"%{f.get('value', '')}%"
        else:
            where.append(f"t.{col} {OPS[op]} :p{i}")
            params[f"p{i}"] = _coerce(f.get("value"), cols[col].data_type)
    order = order_by if order_by in cols else e.primary_key
    base = f"FROM {e.source_table} t" + (" WHERE " + " AND ".join(where) if where else "")
    sql = f"SELECT t.* {base} ORDER BY t.{order} {'DESC' if desc else 'ASC'} LIMIT {int(limit)} OFFSET {int(offset)}"
    ex = QueryExecutor(db)
    try:
        res = ex.run(sql, params, purpose=f"Browse {e.name}", max_rows=limit)
        total = ex.run(f"SELECT COUNT(*) AS n {base}", params, purpose="Count", max_rows=1).rows[0]["n"]
    except SQLValidationError as err:
        raise HTTPException(422, str(err))
    except Exception as err:
        raise HTTPException(422, str(err).splitlines()[0][:300])
    return {"entity": key, "table": e.source_table, "columns": res.columns, "rows": res.rows, "total": total, "sql": sql,
            "attributes": [{"name": a.name, "column": a.column_name, "type": a.data_type, "important": a.is_important} for a in e.attributes]}


def _coerce(v: Any, t: str) -> Any:
    try:
        if t == "integer":
            return int(v)
        if t == "decimal":
            return float(v)
        if t == "boolean":
            return str(v).lower() in ("1", "true", "yes")
    except (TypeError, ValueError):
        pass
    return v


@router.get("/entities/{key}/records/{record_id}/relationships")
def record_relationships(key: str, record_id: str, db: Session = Depends(get_db)):
    onto = OntologyService(db)
    e = onto.entity(key)
    if not e:
        raise HTTPException(404, "Entity not found")
    ex = QueryExecutor(db)
    out = []
    for r in onto.relationships(active_only=True):
        if key not in (r.source_entity, r.target_entity) or not onto.active_implementation(r):
            continue
        fwd = r.source_entity == key
        impl = onto.active_implementation(r)
        try:
            res = onto.execute_relationship(ex, r.key, source_ids=[record_id] if fwd else None, target_ids=None if fwd else [record_id], limit=50)
        except (RelationshipError, SQLValidationError) as err:
            out.append({"relationship": r.key, "error": str(err)})
            continue
        other_key = r.target_entity if fwd else r.source_entity
        other = onto.entity(other_key)
        ids = [str(row[impl.target_key if fwd else impl.source_key]) for row in res["rows"]]
        names = {}
        if ids and other and other.display_attribute:
            try:
                q = ex.run(f"SELECT t.{other.primary_key} AS id, t.{other.display_attribute} AS name FROM {other.source_table} t WHERE CAST(t.{other.primary_key} AS text) = ANY(:ids)",
                           {"ids": ids[:50]}, purpose="Resolve names", max_rows=50)
                names = {str(x["id"]): x["name"] for x in q.rows}
            except Exception:
                pass
        out.append({"relationship": r.key, "name": r.name, "direction": "outgoing" if fwd else "incoming", "other_entity": other_key,
                    "other_entity_name": other.name if other else other_key, "count": res["row_count"],
                    "items": [{"id": i, "name": names.get(i, i)} for i in ids[:20]], "sql": res["sql"]})
    return out


@router.post("/query")
def preview_query(body: SQLIn, db: Session = Depends(get_db)):
    ex = QueryExecutor(db)
    v = ex.validate(body.sql)
    if not v.ok:
        return {"ok": False, "errors": v.errors, "tables": v.tables}
    try:
        res = ex.run(body.sql, {}, purpose="Data Explorer preview", max_rows=body.limit)
    except Exception as e:
        return {"ok": False, "errors": [str(e).splitlines()[0][:300]], "tables": v.tables}
    return {"ok": True, "columns": res.columns, "rows": res.rows, "row_count": res.row_count, "truncated": res.truncated,
            "duration_ms": res.duration_ms, "tables": v.tables}


@router.get("/coverage")
def coverage(db: Session = Depends(get_db)):
    """Which datasets support which analytical capabilities."""
    onto = OntologyService(db)
    ex = QueryExecutor(db)
    tables = {t.table_name: {"table": t.table_name, "kind": t.kind, "domain": t.domain, "description": t.description,
                             "entity": None, "capabilities": []} for t in db.scalars(select(DataTable))}
    for e in onto.entities():
        if e.source_table in tables:
            tables[e.source_table]["entity"] = e.name
    caps = []
    for c in db.scalars(select(Capability).order_by(Capability.id)):
        used = set()
        for k in ("query", "trend_query"):
            q = (c.parameters or {}).get(k)
            if q:
                used |= set(ex.validate(q).tables)
        for ek in c.required_entities or []:
            ent = onto.entity(ek)
            if ent:
                used.add(ent.source_table)
        for t in used:
            if t in tables:
                tables[t]["capabilities"].append(c.id)
        caps.append({"id": c.id, "name": c.name, "domain": c.domain, "status": c.status, "tables": sorted(used)})
    from secforce_shared.data_access.executor import physical_columns

    unregistered = sorted(t for t in physical_columns() if t not in tables and not t.endswith("dataset_meta"))
    return {"tables": sorted(tables.values(), key=lambda x: x["table"]), "capabilities": caps, "unregistered": unregistered}
