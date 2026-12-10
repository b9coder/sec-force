from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from secforce_shared.core.db import get_db
from secforce_shared.studio import registry
from secforce_shared.studio.identity import Actor, current_actor, require_author
from secforce_shared.data_access.executor import QueryExecutor, get_allowlist, invalidate_allowlist, physical_columns
from secforce_shared.data_access.providers import AVAILABLE_PROVIDERS
from secforce_shared.data_access.sql_validator import SQLValidationError
from secforce_shared.models import Capability, DataTable, Domain, OntologyAttribute, OntologyEntity, OntologyRelationship, RelationshipImplementation
from secforce_shared.ontology.service import OntologyService, RelationshipError, entity_to_dict, relationship_key, relationship_to_dict
from secforce_shared.schemas import EntityIn, RelationshipExecuteIn, RelationshipIn
from admin_api.seed.load_domains import PG_TYPE_MAP

def _audit(db: Session, who: Actor, action: str, kind: str, key: str) -> None:
    from secforce_shared.studio.registry import audit

    require_author(who)
    audit(db, action, kind, key, actor=who.user, role=who.role)


router = APIRouter(prefix="/api", tags=["ontology"])


@router.get("/domains")
def list_domains(db: Session = Depends(get_db)):
    doms = db.scalars(select(Domain).order_by(Domain.sort_order)).all()
    out = []
    for d in doms:
        out.append({"key": d.key, "name": d.name, "description": d.description, "color": d.color, "icon": d.icon,
                    "keywords": d.keywords, "enabled": d.enabled,
                    "entity_count": db.query(OntologyEntity).filter(OntologyEntity.domain == d.key).count(),
                    "capability_count": db.query(Capability).filter(Capability.domain == d.key).count()})
    return out


class DomainEnabledIn(BaseModel):
    enabled: bool


@router.post("/domains/{key}/enabled")
def set_domain_enabled(key: str, body: DomainEnabledIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Disable a domain (the agent neither scopes questions to it nor runs its capabilities) or enable it again."""
    require_author(who)
    d = db.get(Domain, key)
    if d is None:
        raise HTTPException(404, "Domain not found")
    if not body.enabled and not any(x.enabled for x in db.scalars(select(Domain)) if x.key != key):
        raise HTTPException(409, "At least one domain must stay enabled")
    d.enabled = body.enabled
    registry.audit(db, "activate" if body.enabled else "deactivate", "domain", key, None, actor=who.user, role=who.role, enabled=body.enabled)
    db.commit()
    return {"key": d.key, "name": d.name, "enabled": d.enabled}


@router.get("/ontology/entities")
def list_entities(q: str | None = None, domain: str | None = None, db: Session = Depends(get_db)):
    stmt = select(OntologyEntity).options(selectinload(OntologyEntity.attributes)).order_by(OntologyEntity.domain, OntologyEntity.name)
    ents = db.scalars(stmt).all()
    out = []
    for e in ents:
        if domain and e.domain != domain and domain not in (e.secondary_domains or []):
            continue
        if q:
            hay = " ".join([e.name, e.key, e.description or "", " ".join(e.synonyms or [])]).lower()
            if q.lower() not in hay:
                continue
        out.append(entity_to_dict(e))
    return out


@router.get("/ontology/entities/{key}")
def get_entity(key: str, db: Session = Depends(get_db)):
    onto = OntologyService(db)
    e = onto.entity(key)
    if not e:
        raise HTTPException(404, "Entity not found")
    d = entity_to_dict(e)
    d["relationships"] = [relationship_to_dict(r) for r in onto.relationships() if key in (r.source_entity, r.target_entity)]
    d["capabilities"] = [{"id": c.id, "name": c.name, "domain": c.domain} for c in db.scalars(select(Capability)) if key in (c.required_entities or [])]
    return d


def _apply_entity(db: Session, ent: OntologyEntity, body: EntityIn) -> None:
    table = body.source_table.lower()
    if "." not in table:
        table = f"secdata.{table}"
    cols = physical_columns(body.provider).get(table)
    if cols is None:
        raise HTTPException(422, f"Table '{table}' was not found in data provider '{body.provider}'")
    colnames = [c["name"] for c in cols]
    if body.primary_key not in colnames:
        raise HTTPException(422, f"Primary key '{body.primary_key}' is not a column of {table}")
    if not db.get(Domain, body.domain):
        raise HTTPException(422, f"Unknown domain '{body.domain}'")
    ent.name, ent.domain, ent.secondary_domains = body.name, body.domain, body.secondary_domains
    for f in ("sensitivity", "source_systems", "data_quality", "owner"):
        if getattr(body, f) is not None:
            setattr(ent, f, getattr(body, f))
    ent.description, ent.business_definition, ent.synonyms = body.description, body.business_definition, body.synonyms
    ent.provider, ent.source_table, ent.primary_key = body.provider, table, body.primary_key
    ent.display_attribute = body.display_attribute if body.display_attribute in colnames else None
    given = {a.column_name or a.name: a for a in (body.attributes or [])}
    existing = {a.column_name: a for a in ent.attributes}
    for pos, c in enumerate(cols):
        a = existing.get(c["name"]) or OntologyAttribute(name=c["name"], column_name=c["name"])
        g = given.get(c["name"])
        a.data_type = (g.data_type if g else None) or PG_TYPE_MAP.get(c["data_type"], c["data_type"])
        if g:
            a.name, a.description, a.synonyms, a.is_important = g.name, g.description, g.synonyms, g.is_important
        elif not a.description:
            a.description = c["name"].replace("_", " ").capitalize()
        a.is_primary_key = c["name"] == body.primary_key
        a.is_important = a.is_important or a.is_primary_key
        a.position = pos
        if a not in ent.attributes:
            ent.attributes.append(a)
    # register table in the analytical allowlist
    if not db.scalar(select(DataTable).where(DataTable.table_name == table)):
        db.add(DataTable(table_name=table, provider=body.provider, domain=body.domain, kind="entity",
                         description=f"Registered via ontology entity {body.name}"))
    invalidate_allowlist()


@router.post("/ontology/entities", status_code=201)
def create_entity(body: EntityIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    key = body.key or re.sub(r"[^a-z0-9]+", "_", body.name.lower()).strip("_")
    if db.scalar(select(OntologyEntity).where(OntologyEntity.key == key)):
        raise HTTPException(409, f"Entity '{key}' already exists")
    ent = OntologyEntity(key=key, is_custom=True, attributes=[])
    _apply_entity(db, ent, body)
    db.add(ent)
    _audit(db, who, "create", "ontology_entity", key)
    db.commit()
    return entity_to_dict(ent)


@router.put("/ontology/entities/{key}")
def update_entity(key: str, body: EntityIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    ent = db.scalar(select(OntologyEntity).where(OntologyEntity.key == key).options(selectinload(OntologyEntity.attributes)))
    if not ent:
        raise HTTPException(404, "Entity not found")
    _apply_entity(db, ent, body)
    ent.is_custom = True
    _audit(db, who, "update", "ontology_entity", key)
    db.commit()
    return entity_to_dict(ent)


@router.delete("/ontology/entities/{key}", status_code=204)
def delete_entity(key: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    ent = db.scalar(select(OntologyEntity).where(OntologyEntity.key == key))
    if not ent:
        raise HTTPException(404, "Entity not found")
    users = [c.id for c in db.scalars(select(Capability)) if key in (c.required_entities or [])]
    if users:
        raise HTTPException(409, f"Entity is required by capabilities {', '.join(users)}; remove it from them first")
    db.delete(ent)
    _audit(db, who, "delete", "ontology_entity", key)
    db.commit()


@router.get("/ontology/relationships")
def list_relationships(domain: str | None = None, entity: str | None = None, db: Session = Depends(get_db)):
    rels = OntologyService(db).relationships()
    return [relationship_to_dict(r) for r in rels
            if (not domain or r.domain == domain) and (not entity or entity in (r.source_entity, r.target_entity))]


def _validate_impl(db: Session, impl_sql: str, source_key: str, target_key: str) -> dict:
    ex = QueryExecutor(db, max_rows=5)
    v = ex.validate(impl_sql)
    if not v.ok:
        raise HTTPException(422, {"message": "Query failed validation", "errors": v.errors})
    try:
        res = ex.run(impl_sql, {}, purpose="Validate relationship implementation", max_rows=5)
    except Exception as e:
        raise HTTPException(422, {"message": "Query failed to execute", "errors": [str(e).splitlines()[0][:300]]})
    missing = [k for k in (source_key, target_key) if k not in res.columns]
    if missing:
        raise HTTPException(422, {"message": "Output columns missing", "errors": [f"Query must return column '{m}'" for m in missing]})
    return {"columns": res.columns, "sample": res.rows, "tables": v.tables}


def _apply_rel(db: Session, rel: OntologyRelationship, body: RelationshipIn) -> None:
    onto = OntologyService(db)
    for k in (body.source_entity, body.target_entity):
        if not onto.entity(k):
            raise HTTPException(422, f"Unknown entity '{k}'")
    rel.name, rel.source_entity, rel.target_entity = body.name, body.source_entity, body.target_entity
    rel.description, rel.cardinality, rel.domain, rel.active = body.description, body.cardinality, body.domain, body.active
    for f in ("business_meaning", "directionality", "retrieval_strategy", "validation_rules"):
        if getattr(body, f) is not None:
            setattr(rel, f, getattr(body, f))
    if body.implementation:
        impl_in = body.implementation
        _validate_impl(db, impl_in.query_template, impl_in.source_key, impl_in.target_key)
        current = next((i for i in rel.implementations if i.active), None)
        if current and current.query_template.strip() == impl_in.query_template.strip() and current.source_key == impl_in.source_key \
                and current.target_key == impl_in.target_key:
            current.join_keys = impl_in.join_keys
            current.provider = impl_in.provider
        else:
            for i in rel.implementations:
                i.active = False
            version = max([i.version for i in rel.implementations] or [0]) + 1
            rel.implementations.append(RelationshipImplementation(provider=impl_in.provider, query_template=impl_in.query_template.strip(),
                                                                  source_key=impl_in.source_key, target_key=impl_in.target_key,
                                                                  join_keys=impl_in.join_keys, version=version, active=True))


@router.post("/ontology/relationships", status_code=201)
def create_relationship(body: RelationshipIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    key = relationship_key(body.source_entity, body.name, body.target_entity)
    if db.scalar(select(OntologyRelationship).where(OntologyRelationship.key == key)):
        raise HTTPException(409, f"Relationship '{key}' already exists")
    rel = OntologyRelationship(key=key, is_custom=True, implementations=[])
    _apply_rel(db, rel, body)
    db.add(rel)
    _audit(db, who, "create", "ontology_relationship", key)
    db.commit()
    db.refresh(rel)
    return relationship_to_dict(rel)


@router.put("/ontology/relationships/{rel_id}")
def update_relationship(rel_id: int, body: RelationshipIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    rel = db.get(OntologyRelationship, rel_id)
    if not rel:
        raise HTTPException(404, "Relationship not found")
    new_key = relationship_key(body.source_entity, body.name, body.target_entity)
    if new_key != rel.key and db.scalar(select(OntologyRelationship).where(OntologyRelationship.key == new_key)):
        raise HTTPException(409, f"Relationship '{new_key}' already exists")
    _apply_rel(db, rel, body)
    rel.key = new_key
    rel.is_custom = True
    _audit(db, who, "update", "ontology_relationship", rel.key)
    db.commit()
    db.refresh(rel)
    return relationship_to_dict(rel)


@router.delete("/ontology/relationships/{rel_id}", status_code=204)
def delete_relationship(rel_id: int, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    rel = db.get(OntologyRelationship, rel_id)
    if not rel:
        raise HTTPException(404, "Relationship not found")
    users = [c.id for c in db.scalars(select(Capability)) if rel.key in (c.required_relationships or [])]
    if users:
        raise HTTPException(409, f"Relationship is required by capabilities {', '.join(users)}; deactivate it instead")
    db.delete(rel)
    _audit(db, who, "delete", "ontology_relationship", str(rel_id))
    db.commit()


@router.post("/ontology/relationships/{rel_id}/execute")
def execute_relationship(rel_id: int, body: RelationshipExecuteIn, db: Session = Depends(get_db)):
    onto = OntologyService(db)
    ex = QueryExecutor(db)
    try:
        return onto.execute_relationship(ex, rel_id, source_ids=body.source_ids, limit=body.limit)
    except (RelationshipError, SQLValidationError) as e:
        raise HTTPException(422, str(e))


@router.post("/ontology/relationships/validate")
def validate_relationship_sql(body: dict, db: Session = Depends(get_db)):
    sql = body.get("query_template", "")
    ex = QueryExecutor(db, max_rows=5)
    v = ex.validate(sql)
    out = {"ok": v.ok, "errors": v.errors, "tables": v.tables, "columns": [], "sample": []}
    if v.ok:
        try:
            res = ex.run(sql, {}, purpose="Preview relationship implementation", max_rows=5)
            out.update(columns=res.columns, sample=res.rows)
            for k in ("source_key", "target_key"):
                if body.get(k) and body[k] not in res.columns:
                    out["ok"] = False
                    out["errors"].append(f"Query must return column '{body[k]}'")
        except Exception as e:
            out.update(ok=False, errors=[str(e).splitlines()[0][:300]])
    return out


@router.get("/ontology/graph")
def ontology_graph(domain: str | None = None, db: Session = Depends(get_db)):
    onto = OntologyService(db)
    nodes = [{"id": e.key, "name": e.name, "domain": e.domain, "secondary_domains": e.secondary_domains or [], "table": e.source_table,
              "attributes": len(e.attributes), "is_custom": e.is_custom}
             for e in onto.entities() if not domain or e.domain == domain or domain in (e.secondary_domains or [])]
    ids = {n["id"] for n in nodes}
    edges = [{"id": str(r.id), "key": r.key, "source": r.source_entity, "target": r.target_entity, "name": r.name, "domain": r.domain,
              "cardinality": r.cardinality, "active": r.active, "has_implementation": onto.active_implementation(r) is not None,
              "is_custom": r.is_custom}
             for r in onto.relationships() if r.source_entity in ids and r.target_entity in ids]
    return {"nodes": nodes, "edges": edges}


@router.get("/ontology/tables")
def available_tables(db: Session = Depends(get_db)):
    cols = physical_columns()
    registered = {t.table_name: t for t in db.scalars(select(DataTable))}
    mapped = {e.source_table: e.key for e in db.scalars(select(OntologyEntity))}
    return [{"table": t, "columns": c, "registered": t in registered, "kind": registered[t].kind if t in registered else None,
             "domain": registered[t].domain if t in registered else None, "entity": mapped.get(t)} for t, c in sorted(cols.items())]


@router.get("/ontology/providers")
def providers():
    return AVAILABLE_PROVIDERS


@router.get("/ontology/allowlist")
def allowlist(db: Session = Depends(get_db)):
    return {t: sorted(c) for t, c in get_allowlist(db).items()}
