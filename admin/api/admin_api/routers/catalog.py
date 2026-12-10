from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared.serialize import safe as _safe
from secforce_shared import agent_client
from secforce_shared.catalog import capability_to_dict, check_executable, playbook_to_dict
from secforce_shared.core.db import get_db
from admin_api.studio import kinds as studio_kinds
from secforce_shared.studio import registry
from secforce_shared.studio.identity import Actor, current_actor, require_author
from secforce_shared.models import Capability, CapabilityVersion, Domain, Investigation, Playbook, PlaybookVersion
from secforce_shared.ontology.service import OntologyService
from secforce_shared.schemas import CapabilityIn, CapabilityTestIn, PlaybookIn
from admin_api.seed.load_domains import CAP_FIELDS, capability_snapshot
from secforce_shared import settings_service

router = APIRouter(prefix="/api", tags=["catalog"])


@router.get("/capabilities")
def list_capabilities(domain: str | None = None, status: str | None = None, q: str | None = None, analytics_type: str | None = None,
                      db: Session = Depends(get_db)):
    onto = OntologyService(db)
    out = []
    for c in db.scalars(select(Capability).order_by(Capability.id)):
        if domain and c.domain != domain:
            continue
        if status and c.status != status:
            continue
        d = capability_to_dict(c)
        if analytics_type and analytics_type not in d["analytics_perspectives"]:  # a capability is listed under every perspective it supports
            continue
        if q and q.lower() not in " ".join([c.id, c.name, c.description or "", " ".join(c.keywords or [])]).lower():
            continue
        d["readiness"] = check_executable(d, onto)
        out.append(d)
    return out


@router.get("/capabilities/{cap_id}")
def get_capability(cap_id: str, db: Session = Depends(get_db)):
    c = db.get(Capability, cap_id)
    if not c:
        raise HTTPException(404, "Capability not found")
    d = capability_to_dict(c)
    d["readiness"] = check_executable(d, OntologyService(db))
    pb = db.get(Playbook, c.playbook_key or "")
    d["playbook"] = playbook_to_dict(pb) if pb else None
    d["versions"] = [{"version": v.version, "change_note": v.change_note, "created_at": v.created_at.isoformat()}
                     for v in db.scalars(select(CapabilityVersion).where(CapabilityVersion.capability_id == cap_id).order_by(CapabilityVersion.version.desc()))]
    return d


def _next_id(db: Session, domain: str) -> str:
    prefix = {"vulnerability": "VM", "soc": "SOC", "third_party": "TPR"}.get(domain, re.sub(r"[^A-Z]", "", domain.upper())[:4] or "CAP")
    nums = [int(c.id.split("-")[1]) for c in db.scalars(select(Capability))
            if c.id.startswith(prefix + "-") and c.id.split("-")[1].isdigit()]  # skip e.g. VM-D01
    return f"{prefix}-{(max(nums) if nums else 0) + 1:03d}"


def _apply(cap: Capability, body: CapabilityIn) -> None:
    for f in CAP_FIELDS + ["domain", "playbook_key", "status"] + CAP_GOVERNED:
        if getattr(body, f, None) is not None:
            setattr(cap, f, getattr(body, f))


CAP_GOVERNED = ["category", "required_metrics", "python_requirements", "evidence_requirements", "validation_criteria", "follow_ups",
                "output_schema", "owner", "analytics_type", "analytics_perspectives", "business_questions", "history_requirements", "limitations", "confidence_requirements"]


def _governed(db: Session) -> bool:
    return bool(settings_service.get_section(db, "governance").get("enforce_publish_workflow", True))


def _revision(db: Session, kind: str, key: str, spec: dict, *, name: str, domain: str | None, who: Actor, note: str) -> dict:
    """Changes to a published capability/playbook become a draft revision in the Studio; the live definition is untouched
    until the revision is validated, approved and published."""
    open_v = next((v for v in registry.versions(db, kind, key) if v.status in ("draft", "rejected")), None)
    if open_v is not None:
        registry.update(db, open_v, actor=who.user, role=who.role, name=name, spec=spec, domain=domain, change_note=note)
        a = open_v
    else:
        try:
            a = registry.create(db, kind, key, name=name, spec=spec, domain=domain, actor=who.user, role=who.role, change_note=note)
        except registry.RegistryError as e:
            raise HTTPException(e.status, str(e))
    errors, warnings, details = studio_kinds.validate(db, a)
    registry.record_validation(db, a, errors, warnings, details, actor=who.user, role=who.role)
    db.commit()
    return {"governed": True, "message": f"Saved as draft revision v{a.version}. Validate, submit and publish it in the Agent Intelligence Studio "
                                         "to make it live.", "revision": registry.to_dict(a)}


@router.post("/capabilities", status_code=201)
def create_capability(body: CapabilityIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    if not db.get(Domain, body.domain):
        raise HTTPException(422, "Unknown domain")
    cid = body.id or _next_id(db, body.domain)
    if db.get(Capability, cid):
        raise HTTPException(409, f"Capability {cid} already exists")
    if body.playbook_key and not db.get(Playbook, body.playbook_key):
        raise HTTPException(422, f"Playbook '{body.playbook_key}' not found")
    cap = Capability(id=cid, version=1, approval_status="draft" if _governed(db) else "published", owner=body.owner or who.user)
    _apply(cap, body)
    db.add(cap)
    db.flush()
    db.add(CapabilityVersion(capability_id=cid, version=1, snapshot=capability_snapshot(cap), change_note=body.change_note or "Created"))
    registry.audit(db, "create", "capability", cid, 1, actor=who.user, role=who.role)
    db.commit()
    return capability_to_dict(cap)


@router.put("/capabilities/{cap_id}")
def update_capability(cap_id: str, body: CapabilityIn, response: Response, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    cap = db.get(Capability, cap_id)
    if not cap:
        raise HTTPException(404, "Capability not found")
    if body.playbook_key and not db.get(Playbook, body.playbook_key):
        raise HTTPException(422, f"Playbook '{body.playbook_key}' not found")
    if _governed(db) and (cap.approval_status or "published") == "published":
        spec = studio_kinds.capability_spec(cap) | {f: getattr(body, f) for f in CAP_FIELDS + ["domain", "playbook_key", "status"] + CAP_GOVERNED
                                                     if getattr(body, f, None) is not None}
        response.status_code = 202
        return _revision(db, "capability_revision", cap_id, spec, name=spec["name"], domain=spec["domain"], who=who,
                         note=body.change_note or "Edited in the catalog")
    _apply(cap, body)
    cap.version = (cap.version or 1) + 1
    db.add(CapabilityVersion(capability_id=cap_id, version=cap.version, snapshot=capability_snapshot(cap), change_note=body.change_note or "Updated"))
    registry.audit(db, "update", "capability", cap_id, cap.version, actor=who.user, role=who.role, approval_status=cap.approval_status)
    db.commit()
    return capability_to_dict(cap)


@router.post("/capabilities/{cap_id}/status/{status}")
def set_status(cap_id: str, status: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    if status not in ("active", "inactive", "draft"):
        raise HTTPException(422, "Invalid status")
    cap = db.get(Capability, cap_id)
    if not cap:
        raise HTTPException(404, "Capability not found")
    cap.status = status
    registry.audit(db, "deactivate" if status == "inactive" else "status", "capability", cap_id, cap.version, actor=who.user, role=who.role, status=status)
    db.commit()
    return capability_to_dict(cap)


@router.post("/capabilities/{cap_id}/versions/{version}/restore")
def restore_version(cap_id: str, version: int, response: Response, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    cap = db.get(Capability, cap_id)
    v = db.scalar(select(CapabilityVersion).where(CapabilityVersion.capability_id == cap_id, CapabilityVersion.version == version))
    if not cap or not v:
        raise HTTPException(404, "Version not found")
    if _governed(db) and (cap.approval_status or "published") == "published":
        spec = studio_kinds.capability_spec(cap) | dict(v.snapshot)
        response.status_code = 202
        return _revision(db, "capability_revision", cap_id, spec, name=spec["name"], domain=spec["domain"], who=who, note=f"Restore v{version}")
    for k, val in v.snapshot.items():
        setattr(cap, k, val)
    cap.version += 1
    db.add(CapabilityVersion(capability_id=cap_id, version=cap.version, snapshot=capability_snapshot(cap), change_note=f"Restored v{version}"))
    db.commit()
    return capability_to_dict(cap)


@router.delete("/capabilities/{cap_id}", status_code=204)
def delete_capability(cap_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    cap = db.get(Capability, cap_id)
    if not cap:
        raise HTTPException(404, "Capability not found")
    db.delete(cap)
    registry.audit(db, "delete", "capability", cap_id, cap.version, actor=who.user, role=who.role)
    db.commit()


@router.post("/capabilities/{cap_id}/test")
def test_capability(cap_id: str, body: CapabilityTestIn, db: Session = Depends(get_db)):
    cap = db.get(Capability, cap_id)
    if not cap:
        raise HTTPException(404, "Capability not found")
    d = capability_to_dict(cap)
    overrides = dict(body.parameters or {})
    if body.lookback_days:
        overrides["lookback_days"] = body.lookback_days
    res = agent_client.run_capability(capability=d, overrides=overrides or None, use_llm=True)
    cap.last_test_status = res["status"]
    cap.last_test_at = datetime.now(timezone.utc)
    cap.last_test_summary = (res["signals"][0]["title"] if res["signals"] else (res.get("error") or res.get("message") or "No signal"))[:500]
    db.commit()
    return _safe(res)


@router.post("/capabilities/{cap_id}/clone", status_code=201)
def clone_capability(cap_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Copy a capability into a new draft (new id) that an SME can adapt; it is unpublished until it goes through review."""
    require_author(who)
    src = db.get(Capability, cap_id)
    if not src:
        raise HTTPException(404, "Capability not found")
    cid = _next_id(db, src.domain)
    cap = Capability(id=cid, version=1, approval_status="draft", status="draft", owner=who.user)
    for f, v in studio_kinds.capability_spec(src).items():
        if f not in ("status", "owner"):
            setattr(cap, f, v)
    cap.name = f"{src.name} (copy)"
    db.add(cap)
    db.flush()
    db.add(CapabilityVersion(capability_id=cid, version=1, snapshot=capability_snapshot(cap), change_note=f"Cloned from {cap_id} v{src.version}"))
    registry.audit(db, "clone", "capability", cid, 1, actor=who.user, role=who.role, source=cap_id)
    db.commit()
    return capability_to_dict(cap)


@router.post("/capabilities/{cap_id}/submit")
def submit_capability(cap_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Send a draft capability (or its pending changes) to review as a Studio revision."""
    require_author(who)
    cap = db.get(Capability, cap_id)
    if not cap:
        raise HTTPException(404, "Capability not found")
    res = _revision(db, "capability_revision", cap_id, studio_kinds.capability_spec(cap), name=cap.name, domain=cap.domain, who=who,
                    note="Submitted from the catalog")
    a = registry.versions(db, "capability_revision", cap_id)[0]
    if (a.validation or {}).get("ok"):
        registry.submit(db, a, actor=who.user, role=who.role)
        db.commit()
        res["revision"] = registry.to_dict(a)
        res["message"] = f"Revision v{a.version} is waiting for approval."
    return res


@router.get("/capabilities/{cap_id}/usage")
def capability_usage(cap_id: str, limit: int = 20, db: Session = Depends(get_db)):
    """Usage history and dependencies: investigations and jobs that ran it, what it depends on and what depends on it."""
    from sqlalchemy import cast, func
    from sqlalchemy.dialects.postgresql import JSONB

    from secforce_shared.models import Insight, ScheduledJob

    cap = db.get(Capability, cap_id)
    if not cap:
        raise HTTPException(404, "Capability not found")
    contains = Investigation.capabilities.op("@>")(cast([{"id": cap_id}], JSONB))
    runs = db.scalars(select(Investigation).where(contains).order_by(Investigation.started_at.desc()).limit(limit)).all()
    total = db.scalar(select(func.count()).select_from(Investigation).where(contains))
    insights = db.scalar(select(func.count()).select_from(Insight).where(Insight.capability_id == cap_id))
    jobs = [{"id": j.id, "name": j.name} for j in db.scalars(select(ScheduledJob)) if cap_id in (j.capability_ids or [])]
    used_as_follow_up = [c.id for c in db.scalars(select(Capability)) if cap_id in (c.follow_ups or [])]
    metric_keys = cap.required_metrics or []
    return {"capability": cap_id, "runs": total, "insights": insights,
            "recent": [{"investigation_id": i.id, "question": i.question, "mode": i.mode, "status": i.status,
                        "started_at": i.started_at.isoformat() if i.started_at else None} for i in runs],
            "depends_on": {"playbook": cap.playbook_key, "entities": cap.required_entities or [], "relationships": cap.required_relationships or [],
                           "metrics": [{"key": k, "published_version": (registry.published(db, "metric", k).version if registry.published(db, "metric", k) else None)}
                                       for k in metric_keys],
                           "output_schema": cap.output_schema, "follow_ups": cap.follow_ups or []},
            "used_by": {"jobs": jobs, "follow_up_of": used_as_follow_up},
            "revisions": [registry.to_dict(a) for a in registry.versions(db, "capability_revision", cap_id)][:10]}


# ----------------------------------------------------------------------------- playbooks
@router.get("/playbooks")
def list_playbooks(db: Session = Depends(get_db)):
    caps = list(db.scalars(select(Capability)))
    out = []
    for p in db.scalars(select(Playbook).order_by(Playbook.domain, Playbook.name)):
        d = playbook_to_dict(p)
        d["used_by"] = [{"id": c.id, "name": c.name} for c in caps if c.playbook_key == p.key]
        out.append(d)
    return out


@router.get("/playbooks/meta")
def playbook_meta():
    m = agent_client.describe_cached()
    return {"step_types": m["step_types"], "functions": m["functions"]}


@router.get("/playbooks/{key}")
def get_playbook(key: str, db: Session = Depends(get_db)):
    p = db.get(Playbook, key)
    if not p:
        raise HTTPException(404, "Playbook not found")
    d = playbook_to_dict(p)
    d["used_by"] = [{"id": c.id, "name": c.name} for c in db.scalars(select(Capability).where(Capability.playbook_key == key))]
    d["versions"] = [{"version": v.version, "change_note": v.change_note, "created_by": v.created_by, "created_at": v.created_at.isoformat() if v.created_at else None}
                     for v in db.scalars(select(PlaybookVersion).where(PlaybookVersion.playbook_key == key).order_by(PlaybookVersion.version.desc()))]
    d["revisions"] = [registry.to_dict(a) for a in registry.versions(db, "playbook_revision", key)][:10]
    return d


def _validate_steps(steps: list[dict]) -> None:
    m = agent_client.describe_cached()
    STEP_TYPES, FUNCTIONS = m["step_types"], {f["name"] for f in m["functions"]}

    ids = set()
    for i, s in enumerate(steps, 1):
        if s.get("type") not in STEP_TYPES:
            raise HTTPException(422, f"Step {i}: type must be one of {STEP_TYPES}")
        sid = s.get("id") or f"step{i}"
        if sid in ids:
            raise HTTPException(422, f"Step {i}: duplicate id '{sid}'")
        ids.add(sid)
        if s["type"] in ("python", "stats", "output") and s.get("function") and s["function"] not in FUNCTIONS:
            raise HTTPException(422, f"Step {i}: unknown function '{s['function']}'")
        if s["type"] == "condition" and not s.get("expression"):
            raise HTTPException(422, f"Step {i}: condition requires an expression")


@router.post("/playbooks", status_code=201)
def create_playbook(body: PlaybookIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    key = body.key or re.sub(r"[^a-z0-9]+", "_", body.name.lower()).strip("_")
    if db.get(Playbook, key):
        raise HTTPException(409, f"Playbook '{key}' already exists")
    _validate_steps(body.steps)
    p = Playbook(key=key, name=body.name, domain=body.domain, description=body.description, instructions=body.instructions,
                 steps=body.steps, parameters=body.parameters, is_template=body.is_template, version=1,
                 owner=who.user, status="draft" if _governed(db) else "published")
    db.add(p)
    db.flush()
    db.add(PlaybookVersion(playbook_key=key, version=1, snapshot=studio_kinds.playbook_spec(p), created_by=who.user, change_note="Created"))
    registry.audit(db, "create", "playbook", key, 1, actor=who.user, role=who.role)
    db.commit()
    return playbook_to_dict(p)


@router.put("/playbooks/{key}")
def update_playbook(key: str, body: PlaybookIn, response: Response, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    p = db.get(Playbook, key)
    if not p:
        raise HTTPException(404, "Playbook not found")
    _validate_steps(body.steps)
    if _governed(db) and (p.status or "published") == "published":
        spec = studio_kinds.playbook_spec(p) | {"name": body.name, "domain": body.domain, "description": body.description,
                                                "instructions": body.instructions, "steps": body.steps, "parameters": body.parameters,
                                                "is_template": body.is_template}
        response.status_code = 202
        return _revision(db, "playbook_revision", key, spec, name=body.name, domain=body.domain, who=who, note="Edited in Playbook Studio")
    p.name, p.domain, p.description, p.instructions = body.name, body.domain, body.description, body.instructions
    p.steps, p.parameters, p.is_template = body.steps, body.parameters, body.is_template
    p.version += 1
    db.add(PlaybookVersion(playbook_key=key, version=p.version, snapshot=studio_kinds.playbook_spec(p), created_by=who.user, change_note="Draft edit"))
    registry.audit(db, "update", "playbook", key, p.version, actor=who.user, role=who.role)
    db.commit()
    return playbook_to_dict(p)


@router.post("/playbooks/{key}/status/{status}")
def set_playbook_status(key: str, status: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Deactivate a playbook (its capabilities become unavailable to the agent, with the reason) or activate it again."""
    require_author(who)
    if status not in ("published", "inactive"):
        raise HTTPException(422, "status must be 'published' (active) or 'inactive'")
    p = db.get(Playbook, key)
    if not p:
        raise HTTPException(404, "Playbook not found")
    p.status = status
    registry.audit(db, "deactivate" if status == "inactive" else "activate", "playbook", key, p.version, actor=who.user, role=who.role, status=status)
    db.commit()
    d = playbook_to_dict(p)
    d["used_by"] = [{"id": c.id, "name": c.name} for c in db.scalars(select(Capability).where(Capability.playbook_key == key))]
    return d


@router.delete("/playbooks/{key}", status_code=204)
def delete_playbook(key: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    p = db.get(Playbook, key)
    if not p:
        raise HTTPException(404, "Playbook not found")
    if db.scalar(select(Capability).where(Capability.playbook_key == key)):
        raise HTTPException(409, "Playbook is used by capabilities")
    db.delete(p)
    db.commit()
