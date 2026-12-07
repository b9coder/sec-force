"""Runs a signal follow-up as its own audited investigation (mode "drilldown") inside the signal's branch.

`route` decides, before the normal analysis pipeline runs, whether a chat question is about a signal already in the
conversation. Each follow-up is stored like any investigation (question, steps, queries, Python runs, findings) and
linked to its branch and to the original analysis, so it shows in the investigation history and the audit trail.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy.orm import Session

from secforce_agent.investigation import catalog as cat
from secforce_agent.investigation import resolve as rs
from secforce_shared.models import Insight, Investigation, InvestigationBranch, SignalLink
from secforce_shared.ontology.service import OntologyService
from secforce_shared.serialize import safe

log = logging.getLogger(__name__)
Emit = Callable[[str, dict], None]


def route(db: Session, question: str, context: dict[str, Any] | None, conversation_id: str | None) -> dict[str, Any] | None:
    """The signal resolution for a question, or None when the question is not about a signal in this conversation."""
    ctx = dict(context or {})
    if not conversation_id and not ctx.get("signal_id"):
        return None
    ctx["conversation_id"] = conversation_id
    if (ctx.get("expand_domains")):
        return None
    onto = OntologyService(db)
    try:
        sigs = rs.conversation_signals(db, onto, conversation_id)
        if not sigs and not ctx.get("signal_id"):
            return None
        domains = {s["domain"] for s in sigs} or {None}
        keys: dict[str, dict[str, Any]] = {}
        for d in domains:
            keys.update(cat.entity_keys(onto, cat.metric_catalog(db, d)))
        return rs.resolve(db, onto, question, ctx, signals=sigs, target_keys=keys)
    except Exception:  # never block the normal pipeline because signal resolution failed
        log.exception("Signal resolution failed")
        return None


def run(db: Session, rt: dict[str, Any], *, question: str, resolution: dict[str, Any], conversation_id: str | None, context: dict[str, Any] | None,
        initiated_by: str = "analyst") -> dict[str, Any]:
    from secforce_agent.agents.runner import _persist_steps
    from secforce_agent.investigation.graph import compiled

    first = (resolution.get("signals") or [{}])[0]
    root_ins = db.get(Insight, first["id"]) if first.get("id") else None
    inv = Investigation(mode="drilldown", question=question, initiated_by=initiated_by, conversation_id=conversation_id, status="running",
                        llm_provider=f"{rt['llm'].provider}:{rt['llm'].model}",
                        parent_id=(root_ins.root_investigation_id or root_ins.investigation_id) if root_ins else None)
    db.add(inv)
    db.commit()
    emit = rt.get("emit")
    if emit:
        emit("investigation", {"id": inv.id, "mode": "drilldown", "llm": rt["llm"].describe()})
    rt = {**rt, "investigation_id": inv.id}
    state = {"question": question, "context": context or {}, "resolution": resolution, "conversation_id": conversation_id, "initiated_by": initiated_by,
             "trace": [], "errors": [], "queries": []}
    t0 = time.perf_counter()
    try:
        final = compiled().invoke(state, {"configurable": {"runtime": rt}, "recursion_limit": 30})
    except Exception as e:
        log.exception("Signal investigation %s failed", inv.id)
        inv.status, inv.errors = "failed", [f"{type(e).__name__}: {str(e)[:500]}"]
        inv.finished_at = datetime.now(timezone.utc)
        db.commit()
        if emit:
            emit("error", {"message": str(e)[:300]})
        return {"investigation_id": inv.id, "status": "failed", "errors": inv.errors, "insights": []}
    _persist_steps(db, inv, final)
    sig = final.get("signal") or {}
    branch = final.get("branch") or {}
    inv.branch_id = branch.get("id")
    inv.domains = [sig["domain"]] if sig.get("domain") else []
    inv.entities = [{"key": sig["entity"]["key"], "name": sig["entity"]["label"]}] if sig else []
    inv.queries = safe(final.get("queries") or [])
    inv.plan = safe({"kind": "signal_investigation", "mode": (final.get("ask") or {}).get("mode"), "steps": final.get("plan") or [],
                     "signal_id": sig.get("id"), "branch_id": branch.get("id")})
    inv.summary = final.get("narrative", "")
    inv.errors = list(final.get("errors") or [])
    inv.status = ("needs_clarification" if final.get("clarify") else "stopped" if final.get("stopped")
                  else "completed" if not inv.errors else "completed_with_errors")
    inv.finished_at = datetime.now(timezone.utc)
    inv.duration_ms = int((time.perf_counter() - t0) * 1000)
    db.commit()
    return result(db, inv, final)


def result(db: Session, inv: Investigation, final: dict[str, Any]) -> dict[str, Any]:
    """The run in the shape chat answers use, plus the `drilldown` view and the conversation's branches."""
    sig = final.get("signal") or {}
    res = final.get("results") or {}
    children = final.get("children") or []
    drill = None
    if final.get("clarify"):
        drill = {"clarify": final["clarify"]}
    elif sig:
        parent = db.get(Insight, sig["id"])
        pp = (parent.payload or {}).get("parent_signal") if parent else None
        drill = {"signal": {"id": sig["id"], "title": sig["title"], "severity": sig.get("severity"), "classification": sig.get("classification"),
                            "entity_key": sig["entity"]["key"], "entity_label": sig["entity"]["label"], "entity_count": len(sig["entity"]["ids"]),
                            "entities": [{"id": e["id"], "name": e["name"]} for e in (final.get("entities") or [])][:12],
                            "parent": pp, "investigation_id": sig.get("investigation_id")},
                 "others": [{"id": o["id"], "title": o["title"], "entity_label": o["entity"]["label"]} for o in final.get("others") or []],
                 "branch": final.get("branch"), "mode": (final.get("ask") or {}).get("mode"), "plan": final.get("plan") or [],
                 "revalidation": final.get("revalidation"), "sections": final.get("sections") or {}, "tables": res.get("tables") or [],
                 "records": res.get("records"), "children": [{"id": c["id"], "title": c["title"], "classification": c["classification"]} for c in children],
                 "links": final.get("links") or [], "validation": final.get("validation"), "policy": final.get("policy"),
                 "package_id": (final.get("package") or {}).get("id"), "time_window": (final.get("package") or {}).get("time_window"),
                 "detection": (final.get("package") or {}).get("detection"), "stopped": final.get("stopped")}
    focus = None
    if sig and sig["entity"]["key"] and "." not in sig["entity"]["key"]:
        focus = {"entity_type": sig["entity"]["key"], "ids": [e["id"] for e in final.get("entities") or []],
                 "names": [e["name"] for e in final.get("entities") or []], "view": "signal", "signal_id": sig["id"]}
    queries = final.get("queries") or []
    return {"investigation_id": inv.id, "status": inv.status, "narrative": final.get("narrative", ""), "insights": safe(children),
            "follow_ups": final.get("follow_ups") or [], "adhoc": None, "domains": [{"key": sig["domain"], "name": sig["domain"]}] if sig.get("domain") else [],
            "entities": [], "relationships": [], "capabilities": [], "blocked_capabilities": [], "plan": inv.plan, "errors": inv.errors,
            "duration_ms": inv.duration_ms, "data_sources": sorted({t for q in queries for t in q.get("tables") or []}), "query_count": len(queries),
            "views": [], "focus": focus, "analysis": None, "domain_scope": None, "cross_domain_suggestions": [], "question": final.get("question"),
            "basis_focus": None, "findings": [], "plan_view": None, "has_trail": False,
            "drilldown": safe(drill), "branches": branches(db, inv.conversation_id)}


def branches(db: Session, conversation_id: str | None) -> list[dict[str, Any]]:
    """The conversation's investigation branches, each with its signal and its runs, newest activity first."""
    if not conversation_id:
        return []
    out = []
    for b in db.query(InvestigationBranch).filter(InvestigationBranch.conversation_id == conversation_id).order_by(InvestigationBranch.updated_at.desc()):
        runs = db.query(Investigation).filter(Investigation.branch_id == b.id).order_by(Investigation.started_at).all()
        kids = db.query(Insight).filter(Insight.branch_id == b.id).count()
        out.append({"id": b.id, "signal_id": b.signal_id, "title": b.title, "entity_key": b.entity_key, "entity_count": len(b.entity_ids or []),
                    "turns": b.turns, "status": b.status, "last_question": b.last_question, "child_signals": kids, "root_investigation_id": b.root_investigation_id,
                    "updated_at": b.updated_at.isoformat() if b.updated_at else None,
                    "runs": [{"investigation_id": r.id, "question": r.question, "status": r.status, "at": r.started_at.isoformat() if r.started_at else None} for r in runs]})
    return out


def signal_detail(db: Session, signal_id: str) -> dict[str, Any] | None:
    from secforce_agent.investigation import evidence

    ins = db.get(Insight, signal_id)
    if ins is None:
        return None
    pkg = evidence.package_for(db, signal_id)
    links = db.query(SignalLink).filter((SignalLink.from_signal_id == signal_id) | (SignalLink.to_signal_id == signal_id)).all()
    titles = {i.id: i.title for i in db.query(Insight).filter(Insight.id.in_({l.from_signal_id for l in links} | {l.to_signal_id for l in links}))} if links else {}
    children = db.query(Insight).filter(Insight.parent_id == signal_id).order_by(Insight.created_at).all()
    parent = db.get(Insight, ins.parent_id) if ins.parent_id else None
    return {"signal": {"id": ins.id, "title": ins.title, "summary": ins.summary, "domain": ins.domain, "severity": ins.severity, "confidence": ins.confidence,
                       "classification": ins.classification, "capability_id": ins.capability_id, "investigation_id": ins.investigation_id,
                       "root_investigation_id": ins.root_investigation_id or ins.investigation_id, "branch_id": ins.branch_id,
                       "created_at": ins.created_at.isoformat() if ins.created_at else None, "payload": ins.payload},
            "evidence": evidence.to_dict(pkg) if pkg else None,
            "parent": {"id": parent.id, "title": parent.title} if parent else None,
            "children": [{"id": c.id, "title": c.title, "classification": c.classification, "severity": c.severity} for c in children],
            "links": [{"from": l.from_signal_id, "to": l.to_signal_id, "kind": l.kind, "basis": l.basis, "investigation_id": l.investigation_id,
                       "other_title": titles.get(l.to_signal_id if l.from_signal_id == signal_id else l.from_signal_id)} for l in links]}
