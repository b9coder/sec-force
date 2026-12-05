"""AI Knowledge Manager API: conversational sessions, change sets and governed actions.

Authorization is enforced here and again in admin_api.knowledge.changes (role checks), never only in the UI:
  * any role may converse, search and review (read-only);
  * admin / sme may draft, edit, validate and submit;
  * admin / approver may approve, reject, publish and restore, and only through these endpoints, which a person
    triggers; the agent's own tool context refuses them (see knowledge/tools.py).
Every state change writes a StudioAudit row tagged with the Knowledge Manager's agent identity.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from secforce_shared.core.db import get_db
from secforce_shared.models import KmChangeSet
from secforce_shared.studio.identity import Actor, current_actor

from admin_api.knowledge import changes, service
from admin_api.knowledge.components import describe as describe_components
from admin_api.knowledge.index import KnowledgeIndex
from admin_api.knowledge.tools import AGENT_SCOPES, HUMAN_ONLY, ToolContext, catalogue

router = APIRouter(prefix="/api/knowledge-manager", tags=["knowledge manager"])


class NewSession(BaseModel):
    title: str | None = None


class Turn(BaseModel):
    message: str


class ItemPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    domain: str | None = None
    spec: dict[str, Any] | None = None
    reason: str | None = None
    depends_on: list[str] | None = None


class Note(BaseModel):
    note: str = ""


class Restore(BaseModel):
    kind: str
    key: str
    version: int


def _fail(e: Exception) -> HTTPException:
    return HTTPException(getattr(e, "status", 400), str(e))


def _cs(db: Session, cs_id: str):
    try:
        return changes.get(db, cs_id)
    except changes.ChangeError as e:
        raise _fail(e)


def _out(db: Session, cs) -> dict[str, Any]:
    return changes.to_dict(cs, KnowledgeIndex(db))


# ----------------------------------------------------------------------------- workspace
@router.get("/meta")
def meta(db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    llm = service.llm_for(db)
    return {"agent": changes.AGENT, "components": describe_components(), "tools": catalogue(), "starters": service.STARTERS,
            "llm": llm.describe(), "actor": {"user": who.user, "role": who.role, "can_author": who.can_author(), "can_approve": who.can_approve()},
            "agent_scopes": sorted(AGENT_SCOPES), "human_only": sorted(HUMAN_ONLY)}


@router.get("/sessions")
def sessions(archived: bool = False, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return [service.session_dict(s) for s in service.list_sessions(db, who, archived)]


@router.post("/sessions", status_code=201)
def new_session(body: NewSession, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    s = service.create_session(db, who, body.title)
    db.commit()
    return service.session_dict(s, with_messages=True)


@router.get("/sessions/{sid}")
def session(sid: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    try:
        s = service.get_session(db, sid, who)
    except service.SessionError as e:
        raise _fail(e)
    out = service.session_dict(s, with_messages=True)
    cs_id = (s.state or {}).get("change_set_id")
    out["change_set"] = _out(db, changes.get(db, cs_id)) if cs_id and db.get(KmChangeSet, cs_id) else None
    out["change_sets"] = [{"id": c.id, "title": c.title, "status": c.status} for c in changes.list_sets(db, session_id=sid, limit=20)]
    return out


@router.delete("/sessions/{sid}", status_code=204)
def archive(sid: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    try:
        service.archive_session(db, service.get_session(db, sid, who), who)
    except service.SessionError as e:
        raise _fail(e)
    db.commit()


@router.post("/sessions/{sid}/messages")
def converse(sid: str, body: Turn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    try:
        s = service.get_session(db, sid, who)
        out = service.run_turn(db, s, body.message, who)
    except service.SessionError as e:
        raise _fail(e)
    db.commit()
    return out


# ----------------------------------------------------------------------------- change sets
@router.get("/change-sets")
def change_sets(status: str | None = None, session_id: str | None = None, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return [{"id": c.id, "title": c.title, "status": c.status, "domain": c.domain, "created_by": c.created_by, "items": len(c.items),
             "session_id": c.session_id, "updated_at": c.updated_at.isoformat() if c.updated_at else None}
            for c in changes.list_sets(db, session_id=session_id, status=status, limit=100)]


@router.get("/change-sets/{cs_id}")
def change_set(cs_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _out(db, _cs(db, cs_id))


def _act(db: Session, cs_id: str, fn, *args) -> dict[str, Any]:
    cs = _cs(db, cs_id)
    try:
        res = fn(db, cs, *args)
    except changes.ChangeError as e:
        db.rollback()
        raise _fail(e)
    db.commit()
    db.refresh(cs)
    out = _out(db, cs)
    if isinstance(res, dict) and res is not None:
        out["result"] = res
    return out


@router.post("/change-sets/{cs_id}/validate")
def validate(cs_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _act(db, cs_id, lambda d, cs: changes.validate(d, cs, who, service.llm_for(d)))


@router.post("/change-sets/{cs_id}/draft")
def draft(cs_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _act(db, cs_id, lambda d, cs: changes.draft(d, cs, who, service.llm_for(d)))


@router.put("/change-sets/{cs_id}/items/{item_id}")
def edit_item(cs_id: str, item_id: int, body: ItemPatch, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    patch = body.model_dump(exclude_none=True)
    return _act(db, cs_id, lambda d, cs: changes.update_item(d, cs, item_id, patch, who, service.llm_for(d)))


@router.delete("/change-sets/{cs_id}/items/{item_id}")
def drop_item(cs_id: str, item_id: int, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _act(db, cs_id, lambda d, cs: changes.remove_item(d, cs, item_id, who))


@router.post("/change-sets/{cs_id}/submit")
def submit(cs_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _act(db, cs_id, lambda d, cs: changes.submit(d, cs, who, service.llm_for(d)))


@router.post("/change-sets/{cs_id}/approve")
def approve(cs_id: str, body: Note | None = None, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _act(db, cs_id, lambda d, cs: changes.approve(d, cs, who, (body or Note()).note))


@router.post("/change-sets/{cs_id}/reject")
def reject(cs_id: str, body: Note | None = None, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _act(db, cs_id, lambda d, cs: changes.reject(d, cs, who, (body or Note()).note))


@router.post("/change-sets/{cs_id}/publish")
def publish(cs_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _act(db, cs_id, lambda d, cs: changes.publish(d, cs, who))


@router.post("/change-sets/{cs_id}/discard")
def discard(cs_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _act(db, cs_id, lambda d, cs: changes.discard(d, cs, who))


# ----------------------------------------------------------------------------- registry (read-only views over the live registries)
def _ctx(db: Session, who: Actor, human: bool = False) -> ToolContext:
    return ToolContext(db=db, actor=who, llm=None, human=human)


@router.get("/records")
def search(q: str = "", kind: str | None = None, component: str | None = None, domain: str | None = None, limit: int = 25,
           db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _ctx(db, who).call("search_knowledge_registry", query=q, kinds=[kind] if kind else None, components=[component] if component else None,
                              domain=domain, limit=min(limit, 100))


@router.get("/records/{kind}/{key}")
def record(kind: str, key: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    ctx = _ctx(db, who)
    r = ctx.call("get_knowledge_record", kind=kind, key=key)
    if r is None:
        raise HTTPException(404, f"{kind} '{key}' not found")
    return {"record": r, "dependencies": ctx.call("get_record_dependencies", kind=kind, key=key),
            "history": ctx.call("retrieve_version_history", kind=kind, key=key)}


@router.post("/records/restore")
def restore(body: Restore, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Roll back to an earlier version (approver or admin; a person's action, audited)."""
    try:
        out = changes.restore_version(db, body.kind, body.key, body.version, who)
    except changes.ChangeError as e:
        db.rollback()
        raise _fail(e)
    db.commit()
    return out


@router.get("/review")
def review(domain: str | None = "vulnerability", focus: str | None = None, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _ctx(db, who).call("review_knowledge_health", domain=domain or None, focus=focus)
