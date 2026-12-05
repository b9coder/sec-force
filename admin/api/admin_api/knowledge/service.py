"""Conversation sessions for the AI Knowledge Manager: persist the chat, run one graph turn, keep working state.

A turn never publishes or approves: the graph's ToolContext is created with human=False, so the human-only tools
(approve_change_set, publish_approved_change, restore_version) refuse. Those run only from the API's buttons.
"""
from __future__ import annotations

import logging
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared import settings_service
from secforce_shared.models import KmChangeSet, KmMessage, KmSession
from secforce_shared.studio import registry
from secforce_shared.studio.identity import Actor

from admin_api.knowledge import changes
from admin_api.knowledge.graph import graph
from admin_api.knowledge.llm import KnowledgeLLM
from admin_api.knowledge.tools import ToolContext

log = logging.getLogger("secforce.knowledge")

STARTERS = [
    "Help me define what constitutes a critical application",
    "Add a metric to measure vulnerability remediation effectiveness",
    "Create an analytical capability to identify applications with recurring vulnerabilities",
    "Create a playbook for investigating deteriorating remediation trends",
    "Review all Vulnerability Management knowledge",
    "Identify duplicate or conflicting definitions across the system",
]


class SessionError(LookupError):
    def __init__(self, message: str, status: int = 404) -> None:
        super().__init__(message)
        self.status = status


def llm_for(db: Session) -> KnowledgeLLM:
    try:
        cfg = settings_service.get_section(db, "llm")
    except Exception:  # pragma: no cover
        cfg = {}
    return KnowledgeLLM(cfg)


def message_dict(m: KmMessage) -> dict[str, Any]:
    return {"id": m.id, "role": m.role, "content": m.content, "meta": m.meta or {}, "created_at": m.created_at.isoformat() if m.created_at else None}


def session_dict(s: KmSession, with_messages: bool = False) -> dict[str, Any]:
    out = {"id": s.id, "title": s.title, "owner": s.owner, "domain": s.domain, "status": s.status, "state": _public_state(s.state or {}),
           "created_at": s.created_at.isoformat() if s.created_at else None, "updated_at": s.updated_at.isoformat() if s.updated_at else None}
    if with_messages:
        out["messages"] = [message_dict(m) for m in s.messages]
    return out


def _public_state(st: dict[str, Any]) -> dict[str, Any]:
    return {"change_set_id": st.get("change_set_id"), "questions": st.get("questions") or [], "subject": st.get("subject"),
            "operation": st.get("operation")}


def list_sessions(db: Session, who: Actor, include_archived: bool = False) -> list[KmSession]:
    q = select(KmSession).order_by(KmSession.updated_at.desc()).limit(100)
    if who.role != "admin":
        q = q.where(KmSession.owner == who.user)
    if not include_archived:
        q = q.where(KmSession.status == "active")
    return list(db.scalars(q))


def get_session(db: Session, sid: str, who: Actor) -> KmSession:
    s = db.get(KmSession, sid)
    if s is None:
        raise SessionError(f"Session '{sid}' not found")
    if s.owner != who.user and who.role != "admin":
        raise SessionError("This session belongs to someone else", 403)
    return s


def create_session(db: Session, who: Actor, title: str | None = None) -> KmSession:
    s = KmSession(title=(title or "New knowledge session")[:300], owner=who.user, status="active", state={})
    db.add(s)
    db.flush()
    registry.audit(db, "km_session_start", "km_session", s.id, actor=who.user, role=who.role, agent=changes.AGENT)
    return s


def archive_session(db: Session, s: KmSession, who: Actor) -> None:
    s.status = "archived"
    registry.audit(db, "km_session_archive", "km_session", s.id, actor=who.user, role=who.role, agent=changes.AGENT)


def run_turn(db: Session, s: KmSession, message: str, who: Actor, llm: KnowledgeLLM | None = None) -> dict[str, Any]:
    """One conversational turn through the LangGraph workflow; returns the persisted assistant message and change set."""
    message = (message or "").strip()
    if not message:
        raise SessionError("Say what you want to define, change or review", 400)
    llm = llm or llm_for(db)
    t0 = time.perf_counter()
    user_msg = KmMessage(session_id=s.id, role="user", content=message[:8000], meta={"actor": who.user, "role": who.role})
    db.add(user_msg)
    if not s.messages and s.title == "New knowledge session":
        s.title = message[:120]
    ctx = ToolContext(db=db, actor=who, llm=llm)
    st = dict(s.state or {})
    pending = {**(st.get("pending") or {}), "change_set_id": st.get("change_set_id")}
    try:
        out = graph().invoke({"message": message, "session_id": s.id, "pending": pending, "steps": []}, config={"configurable": {"ctx": ctx}})
    except Exception as e:  # keep the conversation usable; the error is shown and audited
        log.exception("knowledge manager turn failed")
        db.rollback()
        db.add(KmMessage(session_id=s.id, role="user", content=message[:8000], meta={"actor": who.user, "role": who.role}))
        err = KmMessage(session_id=s.id, role="assistant", content=f"Something went wrong while I worked on that ({type(e).__name__}: {str(e)[:300]}). "
                        "Nothing was changed.", meta={"status": "error"})
        db.add(err)
        db.flush()
        return {"message": message_dict(err), "change_set": None, "session": session_dict(s)}

    it = out.get("intent") or {}
    status = out.get("status")
    cs_id = out.get("change_set_id") if "change_set_id" in out else st.get("change_set_id")
    # working memory for the next turn
    if status in ("questions", "needs_decision"):
        gen = out.get("generated") or {}
        st["pending"] = {"operation": it.get("operation"), "components": it.get("components"), "subject": (out.get("facts") or {}).get("subject") or it.get("subject"),
                         "domain": it.get("domain"), "entities": it.get("entities"), "target": it.get("target"),
                         "questions": out.get("questions") or [], "facts": out.get("facts") or {},
                         "awaiting_choice": bool(gen.get("awaiting_choice")) or status == "needs_decision",
                         "options": [s_["label"] for s_ in out.get("suggestions") or []]}
    elif status in ("drafted", "proposed", "review", "answered"):
        st["pending"] = {"operation": it.get("operation"), "subject": it.get("subject"), "domain": it.get("domain"), "facts": out.get("facts") or {}}
    st["change_set_id"] = cs_id
    st["questions"] = out.get("questions") if status == "questions" else []
    st["subject"], st["operation"] = it.get("subject"), it.get("operation")
    s.state = st
    s.domain = s.domain or it.get("domain")

    cs = db.get(KmChangeSet, cs_id) if cs_id else None
    meta = {"status": status, "intent": it, "questions": out.get("questions") or [], "recommendations": out.get("recommendations") or [],
            "suggestions": out.get("suggestions") or [], "change_set_id": cs_id, "steps": out.get("steps") or [], "trace": ctx.trace,
            "review": out.get("review"), "results": out.get("results"), "findings_count": len(out.get("findings") or []),
            "llm": llm.describe(), "ms": int((time.perf_counter() - t0) * 1000)}
    reply = KmMessage(session_id=s.id, role="assistant", content=out.get("reply") or "", meta=meta)
    db.add(reply)
    db.flush()
    registry.audit(db, "km_turn", "km_session", s.id, actor=who.user, role=who.role, agent=changes.AGENT, operation=it.get("operation"),
                   status=status, change_set=cs_id, tools=[t["tool"] for t in ctx.trace])
    return {"message": message_dict(reply), "change_set": changes.to_dict(cs, ctx.index) if cs else None, "session": session_dict(s)}
