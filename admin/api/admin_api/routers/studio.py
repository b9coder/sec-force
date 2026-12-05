"""Agent Intelligence Studio: governed registries (glossary, metrics, queries, data sources, policies, output schemas,
evaluation cases, capability and playbook revisions), their lifecycle, audit trail, ontology impact analysis,
capability gaps and agent observations.

Lifecycle of every item: draft -> (validate) -> in_review -> approved -> published (previous version superseded),
plus rejected / inactive. Agents only read published versions. Authoring needs the admin or sme role; approving and
publishing needs admin or approver (see secforce_shared.studio.identity).
"""
from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared.serialize import safe as _safe
from secforce_shared.core.db import get_db
from secforce_shared.models import AgentObservation, Capability, CapabilityGap, OntologyEntity, OntologyRelationship, Playbook, SandboxExecution, StudioArtifact, StudioAudit
from secforce_shared import settings_service
from admin_api.studio import kinds
from secforce_shared.studio import policies, registry
from secforce_shared.studio.identity import ROLES, Actor, current_actor, require_approver, require_author

router = APIRouter(prefix="/api/studio", tags=["studio"])


class ArtifactIn(BaseModel):
    key: str = Field(min_length=2, max_length=150)
    name: str = Field(min_length=2, max_length=300)
    domain: str | None = None
    description: str = ""
    spec: dict[str, Any] = {}
    owner: str = ""
    change_note: str = ""
    effective_from: date | None = None
    effective_to: date | None = None


class ArtifactUpdate(BaseModel):
    name: str | None = None
    domain: str | None = None
    description: str | None = None
    spec: dict[str, Any] | None = None
    owner: str | None = None
    change_note: str | None = None
    effective_from: date | None = None  # send null to clear; leave out to keep
    effective_to: date | None = None


class NoteIn(BaseModel):
    note: str = ""


class TestIn(BaseModel):
    params: dict[str, Any] = {}


class ReviewIn(BaseModel):
    status: str
    note: str = ""


def _err(e: registry.RegistryError):
    raise HTTPException(e.status, str(e))


def _version(db: Session, kind: str, key: str, version: int) -> StudioArtifact:
    if kind not in registry.KINDS:
        raise HTTPException(404, f"Unknown registry kind '{kind}'")
    a = registry.get_version(db, kind, key, version)
    if a is None:
        raise HTTPException(404, f"{registry.KINDS[kind]} '{key}' v{version} not found")
    return a


def _detail(db: Session, kind: str, key: str) -> dict[str, Any]:
    vs = registry.versions(db, kind, key)
    if not vs:
        raise HTTPException(404, f"{registry.KINDS.get(kind, kind)} '{key}' not found")
    pub = next((v for v in vs if v.status == registry.LIVE), None)
    return {"kind": kind, "key": key, "label": registry.KINDS[kind], "published": registry.to_dict(pub) if pub else None,
            "latest": registry.to_dict(vs[0], pub.version if pub else None), "versions": [registry.to_dict(v) for v in vs],
            "dependencies": dependencies(db, kind, key, vs[0]), "audit": _audit_rows(db, kind=kind, key=key, limit=50)}


# ----------------------------------------------------------------------------- overview
@router.get("/overview")
def overview(db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    counts = registry.counts(db)
    queue = list(db.scalars(select(StudioArtifact).where(StudioArtifact.status.in_(("in_review", "approved"))).order_by(StudioArtifact.updated_at.desc())))
    return {"identity": {"user": who.user, "role": who.role, "can_author": who.can_author(), "can_approve": who.can_approve(), "roles": list(ROLES)},
            "kinds": [{"kind": k, "label": v, "counts": counts.get(k, {})} for k, v in registry.KINDS.items()],
            "ontology": {"entities": db.query(OntologyEntity).count(), "relationships": db.query(OntologyRelationship).count()},
            "capabilities": {"total": db.query(Capability).count(), "draft": db.query(Capability).filter(Capability.approval_status != "published").count()},
            "playbooks": {"total": db.query(Playbook).count(), "draft": db.query(Playbook).filter(Playbook.status != "published").count()},
            "review_queue": [registry.to_dict(a) for a in queue],
            "open_gaps": db.query(CapabilityGap).filter(CapabilityGap.status == "open").count(),
            "open_observations": db.query(AgentObservation).filter(AgentObservation.status == "open").count(),
            "governance": settings_service.get_section(db, "governance"),
            "recent_activity": _audit_rows(db, limit=15)}


@router.get("/kinds")
def list_kinds():
    return [{"kind": k, "label": v} for k, v in registry.KINDS.items()]


# ----------------------------------------------------------------------------- audit / governance
def _audit_rows(db: Session, kind: str | None = None, key: str | None = None, action: str | None = None, investigation_id: str | None = None,
                limit: int = 100) -> list[dict[str, Any]]:
    q = select(StudioAudit)
    if kind:
        q = q.where(StudioAudit.kind == kind)
    if key:
        q = q.where(StudioAudit.key == key)
    if action:
        q = q.where(StudioAudit.action == action)
    if investigation_id:
        q = q.where(StudioAudit.investigation_id == investigation_id)
    return [{"id": r.id, "at": r.at.isoformat(), "actor": r.actor, "role": r.role, "action": r.action, "kind": r.kind, "key": r.key,
             "version": r.version, "investigation_id": r.investigation_id, "details": r.details or {}}
            for r in db.scalars(q.order_by(StudioAudit.id.desc()).limit(min(limit, 500)))]


@router.get("/audit")
def audit_log(kind: str | None = None, key: str | None = None, action: str | None = None, investigation_id: str | None = None, limit: int = 100,
              db: Session = Depends(get_db)):
    return _audit_rows(db, kind, key, action, investigation_id, limit)


@router.get("/governance/queue")
def review_queue(db: Session = Depends(get_db)):
    rows = db.scalars(select(StudioArtifact).where(StudioArtifact.status.in_(("in_review", "approved"))).order_by(StudioArtifact.updated_at.desc()))
    out = []
    for a in rows:
        pub = registry.published(db, a.kind, a.key)
        out.append({**registry.to_dict(a, pub.version if pub else None), "label": registry.KINDS[a.kind],
                    "changes": registry.diff((pub.spec if pub else {}) or {}, a.spec or {})[:40]})
    return out


# ----------------------------------------------------------------------------- policies (effective view)
@router.get("/policies/effective")
def effective(domains: str | None = None, capability_ids: str | None = None, role: str | None = None, db: Session = Depends(get_db)):
    eff = policies.effective_policy(db, domains=[d for d in (domains or "").split(",") if d] or None,
                                    capability_ids=[c for c in (capability_ids or "").split(",") if c] or None, role=role)
    return _safe(eff)


# ----------------------------------------------------------------------------- gaps and observations
@router.get("/gaps")
def list_gaps(status: str | None = None, db: Session = Depends(get_db)):
    q = select(CapabilityGap).order_by(CapabilityGap.updated_at.desc())
    if status:
        q = q.where(CapabilityGap.status == status)
    return [{"id": g.id, "question": g.question, "investigation_id": g.investigation_id, "category": g.category, "missing": g.missing,
             "resolution": g.resolution, "status": g.status, "review_note": g.review_note, "occurrences": g.occurrences,
             "created_at": g.created_at.isoformat() if g.created_at else None, "updated_at": g.updated_at.isoformat() if g.updated_at else None}
            for g in db.scalars(q.limit(300))]


@router.post("/gaps/{gap_id}/review")
def review_gap(gap_id: int, body: ReviewIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    if body.status not in ("open", "accepted", "rejected", "resolved"):
        raise HTTPException(422, "status must be open, accepted, rejected or resolved")
    g = db.get(CapabilityGap, gap_id)
    if not g:
        raise HTTPException(404, "Gap not found")
    g.status, g.review_note = body.status, body.note
    registry.audit(db, "review_gap", "capability_gap", str(gap_id), actor=who.user, role=who.role, status=body.status)
    db.commit()
    return {"id": g.id, "status": g.status}


@router.get("/observations")
def list_observations(status: str | None = None, kind: str | None = None, db: Session = Depends(get_db)):
    q = select(AgentObservation).order_by(AgentObservation.id.desc())
    if status:
        q = q.where(AgentObservation.status == status)
    if kind:
        q = q.where(AgentObservation.kind == kind)
    return [{"id": o.id, "kind": o.kind, "source": o.source, "investigation_id": o.investigation_id, "eval_run_id": o.eval_run_id,
             "target_kind": o.target_kind, "target_key": o.target_key, "details": o.details or {}, "status": o.status, "review_note": o.review_note,
             "created_at": o.created_at.isoformat()} for o in db.scalars(q.limit(300))]


@router.post("/observations/{obs_id}/review")
def review_observation(obs_id: int, body: ReviewIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """SMEs triage what evaluation and feedback surfaced. Acting on it means editing a definition through the normal review flow."""
    require_author(who)
    if body.status not in ("open", "reviewed", "actioned", "dismissed"):
        raise HTTPException(422, "status must be open, reviewed, actioned or dismissed")
    o = db.get(AgentObservation, obs_id)
    if not o:
        raise HTTPException(404, "Observation not found")
    o.status, o.review_note = body.status, body.note
    registry.audit(db, "review_observation", "agent_observation", str(obs_id), actor=who.user, role=who.role, status=body.status)
    db.commit()
    return {"id": o.id, "status": o.status}


@router.get("/sandbox/executions")
def sandbox_executions(investigation_id: str | None = None, limit: int = 50, db: Session = Depends(get_db)):
    q = select(SandboxExecution).order_by(SandboxExecution.created_at.desc())
    if investigation_id:
        q = q.where(SandboxExecution.investigation_id == investigation_id)
    return [{"id": x.id, "investigation_id": x.investigation_id, "plan_id": x.plan_id, "purpose": x.purpose, "code_origin": x.code_origin,
             "code_sha256": x.code_sha256, "backend": x.backend, "limits": x.limits, "status": x.status, "error": x.error, "duration_ms": x.duration_ms,
             "created_at": x.created_at.isoformat(), "code": x.code} for x in db.scalars(q.limit(min(limit, 200)))]


# ----------------------------------------------------------------------------- ontology impact analysis
@router.get("/ontology/impact")
def ontology_impact(entity: str | None = None, relationship: str | None = None, db: Session = Depends(get_db)):
    """What would be affected by changing an entity or relationship: capabilities, playbooks, metrics, queries, relationships."""
    if not entity and not relationship:
        raise HTTPException(422, "Give an entity or a relationship key")
    out: dict[str, Any] = {"entity": entity, "relationship": relationship}
    table = None
    if entity:
        ent = db.scalar(select(OntologyEntity).where(OntologyEntity.key == entity))
        if not ent:
            raise HTTPException(404, "Entity not found")
        table = ent.source_table
        out["relationships"] = [r.key for r in db.scalars(select(OntologyRelationship).where(
            (OntologyRelationship.source_entity == entity) | (OntologyRelationship.target_entity == entity)))]
    caps = list(db.scalars(select(Capability)))
    rel_keys = set(out.get("relationships") or []) | ({relationship} if relationship else set())
    out["capabilities"] = [{"id": c.id, "name": c.name, "status": c.status, "via": "entity" if entity in (c.required_entities or []) else "relationship"}
                           for c in caps if (entity and entity in (c.required_entities or [])) or (rel_keys & set(c.required_relationships or []))]
    pbs = list(db.scalars(select(Playbook)))
    out["playbooks"] = [{"key": p.key, "name": p.name} for p in pbs
                        if any((s.get("relationship") in rel_keys) or (entity and s.get("entity") == entity) or (table and table in str(s.get("sql", "")))
                               for s in p.steps or [])]
    items = []
    for a in db.scalars(select(StudioArtifact).where(StudioArtifact.status.in_(("published", "draft", "in_review", "approved")))):
        blob = str(a.spec or {})
        if (table and table in blob) or (entity and f"'{entity}'" in blob) or any(rk in blob for rk in rel_keys):
            items.append({"kind": a.kind, "key": a.key, "version": a.version, "status": a.status})
    out["registry_items"] = items
    out["total"] = len(out["capabilities"]) + len(out["playbooks"]) + len(items)
    return out


# ----------------------------------------------------------------------------- dependencies
def dependencies(db: Session, kind: str, key: str, a: StudioArtifact | None = None) -> dict[str, Any]:
    """What this item uses, and what uses it."""
    a = a or (registry.versions(db, kind, key) or [None])[0]
    spec = (a.spec if a else {}) or {}
    uses: dict[str, Any] = {}
    used_by: dict[str, Any] = {}
    caps = list(db.scalars(select(Capability)))
    if kind == "metric":
        used_by["capabilities"] = [c.id for c in caps if key in (c.required_metrics or [])]
        used_by["glossary_terms"] = [t.key for t in registry.published_all(db, "glossary_term") if key in ((t.spec or {}).get("related_metrics") or [])]
        used_by["playbooks"] = [p.key for p in db.scalars(select(Playbook)) if any(s.get("type") == "metric" and s.get("metric_key") == key for s in p.steps or [])]
        uses["from"] = spec.get("from")
        uses["entities"] = spec.get("required_entities") or []
    elif kind == "query_template":
        used_by["playbooks"] = [p.key for p in db.scalars(select(Playbook)) if any(s.get("type") == "query" and s.get("query_key") == key for s in p.steps or [])]
    elif kind == "glossary_term":
        uses["metrics"] = spec.get("related_metrics") or []
        uses["entities"] = spec.get("related_entities") or []
    elif kind == "output_schema":
        used_by["capabilities"] = [c.id for c in caps if c.output_schema == key]
    elif kind == "capability_revision":
        uses = {k: spec.get(k) for k in ("playbook_key", "required_entities", "required_relationships", "required_metrics", "output_schema", "follow_ups")}
        used_by["follow_up_of"] = [c.id for c in caps if key in (c.follow_ups or [])]
    elif kind == "playbook_revision":
        uses["steps"] = [{"id": s.get("id"), "type": s.get("type"), "ref": s.get("query_key") or s.get("metric_key") or s.get("function") or s.get("relationship")}
                         for s in spec.get("steps") or []]
        used_by["capabilities"] = [c.id for c in caps if c.playbook_key == key]
    elif kind == "policy":
        uses["scope"] = spec.get("scope") or {}
    elif kind == "data_source":
        uses["tables"] = spec.get("tables") or []
    return {"uses": uses, "used_by": used_by}


# ----------------------------------------------------------------------------- generic registry CRUD + lifecycle
@router.get("/{kind}")
def list_items(kind: str, domain: str | None = None, status: str | None = None, q: str | None = None, db: Session = Depends(get_db)):
    if kind not in registry.KINDS:
        raise HTTPException(404, f"Unknown registry kind '{kind}'")
    return registry.listing(db, kind, domain=domain, status=status, q=q)


@router.post("/{kind}", status_code=201)
def create_item(kind: str, body: ArtifactIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    if not kinds.SLUG.match(body.key) and kind not in ("capability_revision",):
        raise HTTPException(422, "key must be lower case letters, digits, '.', '_' or '-'")
    try:
        a = registry.create(db, kind, body.key, name=body.name, spec=body.spec, domain=body.domain, description=body.description,
                            owner=body.owner, actor=who.user, role=who.role, change_note=body.change_note,
                            effective_from=body.effective_from, effective_to=body.effective_to)
    except registry.RegistryError as e:
        _err(e)
    db.commit()
    return registry.to_dict(a)


@router.get("/{kind}/{key}")
def get_item(kind: str, key: str, db: Session = Depends(get_db)):
    if kind not in registry.KINDS:
        raise HTTPException(404, f"Unknown registry kind '{kind}'")
    return _detail(db, kind, key)


@router.get("/{kind}/{key}/diff")
def diff_versions(kind: str, key: str, a: int, b: int, db: Session = Depends(get_db)):
    va, vb = _version(db, kind, key, a), _version(db, kind, key, b)
    return {"a": a, "b": b, "changes": registry.diff(va.spec or {}, vb.spec or {})}


@router.post("/{kind}/{key}/draft", status_code=201)
def new_draft(kind: str, key: str, body: NoteIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    try:
        a = registry.new_draft_from(db, kind, key, actor=who.user, role=who.role, change_note=body.note)
    except registry.RegistryError as e:
        _err(e)
    db.commit()
    return registry.to_dict(a)


@router.post("/{kind}/{key}/deactivate")
def deactivate(kind: str, key: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_approver(who)
    try:
        a = registry.deactivate(db, kind, key, actor=who.user, role=who.role)
    except registry.RegistryError as e:
        _err(e)
    db.commit()
    return registry.to_dict(a)


@router.post("/{kind}/{key}/retire")
def retire(kind: str, key: str, body: NoteIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Retire the live version: agents stop using it; it stays in the history and can be restored."""
    require_approver(who)
    try:
        a = registry.retire(db, kind, key, actor=who.user, role=who.role, note=body.note)
    except registry.RegistryError as e:
        _err(e)
    db.commit()
    return registry.to_dict(a)


@router.get("/{kind}/{key}/versions/{version}")
def get_version(kind: str, key: str, version: int, db: Session = Depends(get_db)):
    return registry.to_dict(_version(db, kind, key, version))


@router.put("/{kind}/{key}/versions/{version}")
def update_item(kind: str, key: str, version: int, body: ArtifactUpdate, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    a = _version(db, kind, key, version)
    try:
        registry.update(db, a, actor=who.user, role=who.role, **body.model_dump(exclude_unset=True))
    except registry.RegistryError as e:
        _err(e)
    db.commit()
    return registry.to_dict(a)


@router.post("/{kind}/{key}/versions/{version}/validate")
def validate_item(kind: str, key: str, version: int, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    a = _version(db, kind, key, version)
    errors, warnings, details = kinds.validate(db, a)
    res = registry.record_validation(db, a, errors, warnings, details, actor=who.user, role=who.role)
    db.commit()
    return _safe(res)


@router.post("/{kind}/{key}/versions/{version}/test")
def test_item(kind: str, key: str, version: int, body: TestIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Run the version against sample data without publishing it (drafts can be tested; agents never see them)."""
    a = _version(db, kind, key, version)
    try:
        res = kinds.test(db, a, body.params)
    except registry.RegistryError as e:
        _err(e)
    except Exception as e:  # a failing test is a result, not a server error
        res = {"ok": False, "summary": f"{type(e).__name__}: {str(e)[:300]}", "output": {}}
    out = registry.record_test(db, a, _safe(res), actor=who.user, role=who.role)
    db.commit()
    return out


@router.post("/{kind}/{key}/versions/{version}/submit")
def submit_item(kind: str, key: str, version: int, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    a = _version(db, kind, key, version)
    try:
        registry.submit(db, a, actor=who.user, role=who.role)
    except registry.RegistryError as e:
        _err(e)
    db.commit()
    return registry.to_dict(a)


@router.post("/{kind}/{key}/versions/{version}/approve")
def approve_item(kind: str, key: str, version: int, body: NoteIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_approver(who)
    a = _version(db, kind, key, version)
    sep = bool(settings_service.get_section(db, "governance").get("require_separate_approver"))
    try:
        registry.approve(db, a, actor=who.user, role=who.role, note=body.note, require_separate=sep)
    except registry.RegistryError as e:
        _err(e)
    db.commit()
    return registry.to_dict(a)


@router.post("/{kind}/{key}/versions/{version}/reject")
def reject_item(kind: str, key: str, version: int, body: NoteIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_approver(who)
    a = _version(db, kind, key, version)
    try:
        registry.reject(db, a, actor=who.user, role=who.role, note=body.note)
    except registry.RegistryError as e:
        _err(e)
    db.commit()
    return registry.to_dict(a)


@router.post("/{kind}/{key}/versions/{version}/publish")
def publish_item(kind: str, key: str, version: int, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_approver(who)
    a = _version(db, kind, key, version)
    try:
        registry.publish(db, a, actor=who.user, role=who.role)
    except registry.RegistryError as e:
        db.rollback()
        _err(e)
    db.commit()
    return registry.to_dict(a)


@router.post("/{kind}/{key}/versions/{version}/restore")
def restore_item(kind: str, key: str, version: int, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Roll back: re-publish an earlier (superseded or inactive) version."""
    require_approver(who)
    a = _version(db, kind, key, version)
    try:
        registry.reactivate(db, a, actor=who.user, role=who.role)
    except registry.RegistryError as e:
        db.rollback()
        _err(e)
    db.commit()
    return registry.to_dict(a)
