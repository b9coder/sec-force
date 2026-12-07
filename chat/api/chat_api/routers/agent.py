"""Chat, autonomous discovery, investigations, insights and feedback."""
from __future__ import annotations

import json
import queue
import threading
from collections.abc import Iterator
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from secforce_shared import agent_client
from secforce_shared.agent_client import resume_investigation, start_investigation
from secforce_shared.serialize import safe as _safe
from secforce_shared.studio.identity import Actor, current_actor
from secforce_shared.core.db import SessionLocal, get_db
from secforce_shared.models import Conversation, Insight, InsightFeedback, Investigation, InvestigationStep, Message, utcnow
from secforce_shared.schemas import ApprovalIn, ChatIn, ConversationIn, DiscoveryIn, FeedbackIn

router = APIRouter(prefix="/api", tags=["agent"])


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(_safe(data), default=str)}\n\n"


def _stream(work: Callable[[Callable[[str, dict], None]], dict[str, Any]]) -> StreamingResponse:
    """Run `work(emit)` in a worker thread and relay its events as Server-Sent Events."""
    q: queue.Queue = queue.Queue()

    def emit(event: str, data: dict) -> None:
        q.put((event, data))

    def runner() -> None:
        try:
            result = work(emit)
            q.put(("result", result))
        except Exception as e:  # pragma: no cover - surfaced to client
            q.put(("error", {"message": f"{type(e).__name__}: {str(e)[:300]}"}))
        finally:
            q.put(None)

    threading.Thread(target=runner, daemon=True).start()

    def gen() -> Iterator[str]:
        yield _sse("open", {})
        while True:
            try:
                item = q.get(timeout=15)
            except queue.Empty:
                yield ": keep-alive\n\n"
                continue
            if item is None:
                yield _sse("done", {})
                break
            yield _sse(*item)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _message_meta(result: dict[str, Any]) -> dict[str, Any]:
    keys = ("investigation_id", "status", "insights", "follow_ups", "adhoc", "domains", "entities", "relationships", "capabilities",
            "blocked_capabilities", "data_sources", "plan", "errors", "duration_ms", "query_count", "views", "focus", "analysis",
            "domain_scope", "cross_domain_suggestions", "question", "basis_focus", "findings", "plan_view", "has_trail", "drilldown", "branches")
    return _safe({k: result.get(k) for k in keys})


# ----------------------------------------------------------------------------- conversations
def _conv_dict(c: Conversation, with_messages: bool = False) -> dict[str, Any]:
    d = {"id": c.id, "title": c.title, "domain_hint": c.domain_hint, "created_at": c.created_at.isoformat(),
         "updated_at": c.updated_at.isoformat() if c.updated_at else None}
    if with_messages:
        d["messages"] = [{"id": m.id, "role": m.role, "content": m.content, "investigation_id": m.investigation_id, "meta": m.meta or {},
                          "created_at": m.created_at.isoformat()} for m in c.messages]
    return d


@router.get("/chat/conversations")
def list_conversations(db: Session = Depends(get_db)):
    return [_conv_dict(c) for c in db.scalars(select(Conversation).order_by(Conversation.updated_at.desc()).limit(100))]


@router.post("/chat/conversations", status_code=201)
def create_conversation(body: ConversationIn, db: Session = Depends(get_db)):
    c = Conversation(title=body.title or "New conversation", domain_hint=body.domain_hint)
    db.add(c)
    db.commit()
    return _conv_dict(c, True)


@router.get("/chat/conversations/{cid}")
def get_conversation(cid: str, db: Session = Depends(get_db)):
    c = db.get(Conversation, cid)
    if not c:
        raise HTTPException(404, "Conversation not found")
    return _conv_dict(c, True)


@router.delete("/chat/conversations/{cid}", status_code=204)
def delete_conversation(cid: str, db: Session = Depends(get_db)):
    c = db.get(Conversation, cid)
    if c:
        db.delete(c)
        db.commit()


def _previous(c: Conversation) -> dict[str, Any] | None:
    """The latest answer's question, domain scope, findings and suggestions: follow-ups keep its scope, expansions re-run it."""
    for m in sorted(c.messages, key=lambda m: m.created_at, reverse=True):
        if m.role == "assistant" and (m.meta or {}).get("question"):
            meta = m.meta
            return {k: meta.get(k) for k in ("question", "domain_scope", "findings", "cross_domain_suggestions", "basis_focus", "focus")}
    return None


def _investigation_context(c: Conversation) -> dict[str, Any]:
    """Which signal the user is investigating (its branch) and what the latest answer showed, for resolving references."""
    latest, active = None, None
    for m in sorted(c.messages, key=lambda m: m.created_at, reverse=True):
        if m.role != "assistant":
            continue
        meta = m.meta or {}
        sig = ((meta.get("drilldown") or {}).get("signal") or {}).get("id")
        if latest is None:
            latest = ("drilldown" if meta.get("drilldown") else "views" if meta.get("views") else
                      "records" if (meta.get("focus") or {}).get("entity_type") == "records" else "analysis" if meta.get("insights") else "other")
        if sig:
            active = sig
            break
        if meta.get("insights") and not meta.get("drilldown"):
            break  # a newer analysis ends the previous branch as the default reference
    return {"active_signal_id": active, "latest": latest}


def _last_focus(c: Conversation) -> dict[str, Any] | None:
    """The entities the latest answer was about, so "these", "it" or "the second one" can refer to them."""
    latest = True
    for m in sorted(c.messages, key=lambda m: m.created_at, reverse=True):
        if m.role != "assistant":
            continue
        f = (m.meta or {}).get("focus")
        # a working set of records only carries over from the latest answer: a later unrelated answer ends it
        if f and (f.get("entity_type") != "records" or latest):
            return f
        latest = False
    return None


@router.post("/chat/conversations/{cid}/messages")
def send_message(cid: str, body: ChatIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    if not db.get(Conversation, cid):
        raise HTTPException(404, "Conversation not found")
    return chat_turn(db, cid, body.content, body.domain, who, fresh=body.fresh, signal_id=body.signal_id)


def chat_turn(db: Session, cid: str, content: str, domain: str | None, who: Actor, *, user_meta: dict[str, Any] | None = None,
              lookback_days: int | None = None, prelude: list[tuple[str, dict]] | None = None,
              on_finish: Callable[[Session, dict[str, Any] | None], None] | None = None, fresh: bool = False,
              signal_id: str | None = None) -> StreamingResponse:
    """One chat turn: store the user's message, run the LangGraph investigation, store and stream the answer.

    The only way questions reach the agent from the chat UI. Prompt Library executions call this too (with `user_meta`
    pointing at the prompt version and `on_finish` recording the outcome), so they get the same planning and governance.
    """
    c = db.get(Conversation, cid)
    user_msg = Message(conversation_id=cid, role="user", content=content, meta={**(user_meta or {}), **({"signal_id": signal_id} if signal_id else {})})
    db.add(user_msg)
    if c.title == "New conversation":
        c.title = content[:80]
    c.updated_at = utcnow()
    db.commit()
    domains = [domain] if domain and domain != "all" else None
    context = {"focus": None if fresh else _last_focus(c), "role": who.role, "user": who.user}  # fresh: the user cleared the working set
    if not fresh:
        context["investigation"] = _investigation_context(c)  # signals in the conversation can be investigated in any order
    if signal_id:
        context["signal_id"] = signal_id
    question = content
    previous = None if fresh else _previous(c)
    if previous:
        context["previous"] = previous
        # "Expand this analysis to Security Operations (SOC)": re-run the previous question with that domain added (cross-domain on approval)
        add = agent_client.domain_expansion(content, previous)
        if add:
            context["expand_domains"] = add
            question = previous["question"]
            context["focus"] = previous.get("basis_focus")  # the working set the previous answer itself was built on

    def work(emit):
        for ev in prelude or []:
            emit(*ev)
        result = None
        try:
            result = start_investigation(mode="interactive", question=question, initiated_by="analyst", conversation_id=cid,
                                         domains=domains, lookback_days=lookback_days, context=context, emit=emit)
            with SessionLocal() as s:
                text = result.get("narrative") or ("Awaiting plan approval." if result.get("status") == "awaiting_approval" else "")
                m = Message(conversation_id=cid, role="assistant", content=text, investigation_id=result.get("investigation_id"),
                            meta=_message_meta(result))
                s.add(m)
                conv = s.get(Conversation, cid)
                conv.updated_at = utcnow()
                s.commit()
                out = _message_meta(result)
                out["message_id"] = m.id
                out["narrative"] = text
                return out
        finally:
            if on_finish:
                with SessionLocal() as s:
                    on_finish(s, result)
                    s.commit()

    return _stream(work)


# ----------------------------------------------------------------------------- discovery & approval
@router.post("/investigations/discovery")
def run_discovery(body: DiscoveryIn):
    def work(emit):
        with SessionLocal() as s:
            from secforce_shared.models import Domain

            doms = [d.key for d in s.scalars(select(Domain).where(Domain.enabled.is_(True)))] if body.domain == "all" else [body.domain]
            prompt = body.prompt or f"Analyze all {body.domain.replace('_', ' ')} data available to you and identify the 10 most significant security intelligence signals."
            conv = s.get(Conversation, body.conversation_id) if body.conversation_id else None
            if conv:
                s.add(Message(conversation_id=conv.id, role="user", content=f"[Autonomous discovery] {prompt}"))
                if conv.title == "New conversation":
                    conv.title = f"Discovery: {body.domain.replace('_', ' ')}"
                s.commit()
            r = start_investigation(mode="discovery", question=prompt, initiated_by="analyst", domains=doms,
                                    lookback_days=body.lookback_days, conversation_id=conv.id if conv else None, emit=emit)
            out = _message_meta(r) | {"narrative": r.get("narrative")}
            if conv:
                m = Message(conversation_id=conv.id, role="assistant", content=r.get("narrative") or "", investigation_id=r.get("investigation_id"),
                            meta=_message_meta(r))
                s.add(m)
                conv.updated_at = utcnow()
                s.commit()
                out["message_id"] = m.id
            return out

    return _stream(work)


@router.post("/investigations/{inv_id}/resume")
def resume(inv_id: str, body: ApprovalIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    inv = db.get(Investigation, inv_id)
    if not inv or inv.status != "awaiting_approval":
        raise HTTPException(409, "Investigation is not awaiting approval")

    def work(emit):
        with SessionLocal() as s:
            r = resume_investigation(inv_id, body.approved, emit=emit, plan_id=body.plan_id, actor=who.user, note=body.note or "")
            m = s.scalar(select(Message).where(Message.investigation_id == inv_id, Message.role == "assistant"))
            if m:
                m.content = r.get("narrative") or ("Plan rejected." if not body.approved else "")
                m.meta = _message_meta(r)
                s.commit()
            return _message_meta(r) | {"narrative": r.get("narrative"), "message_id": m.id if m else None}

    return _stream(work)


# ----------------------------------------------------------------------------- investigations
def _inv_dict(i: Investigation, full: bool = False, db: Session | None = None) -> dict[str, Any]:
    d = {"id": i.id, "mode": i.mode, "question": i.question, "initiated_by": i.initiated_by, "conversation_id": i.conversation_id,
         "job_id": i.job_id, "domains": i.domains, "capabilities": i.capabilities, "status": i.status, "llm_provider": i.llm_provider,
         "started_at": i.started_at.isoformat() if i.started_at else None, "finished_at": i.finished_at.isoformat() if i.finished_at else None,
         "duration_ms": i.duration_ms, "error_count": len(i.errors or []), "query_count": len(i.queries or [])}
    if full and db is not None:
        d.update(entities=i.entities, relationships=i.relationships, queries=i.queries, plan=i.plan, summary=i.summary, errors=i.errors,
                 has_trail=i.trail is not None)
        d["steps"] = [{"seq": s.seq, "node": s.node, "title": s.title, "summary": s.summary, "details": s.details, "status": s.status,
                       "duration_ms": s.duration_ms} for s in db.scalars(select(InvestigationStep).where(InvestigationStep.investigation_id == i.id).order_by(InvestigationStep.seq))]
        d["insights"] = [_insight_dict(x, db) for x in db.scalars(select(Insight).where(Insight.investigation_id == i.id).order_by(Insight.priority_score.desc()))]
    else:
        d["insight_count"] = db.scalar(select(func.count()).select_from(Insight).where(Insight.investigation_id == i.id)) if db else None
    return d


@router.get("/investigations")
def list_investigations(mode: str | None = None, status: str | None = None, domain: str | None = None, limit: int = 100,
                        db: Session = Depends(get_db)):
    stmt = select(Investigation).order_by(Investigation.started_at.desc()).limit(min(limit, 500))
    if mode:
        stmt = stmt.where(Investigation.mode == mode)
    if status:
        stmt = stmt.where(Investigation.status == status)
    out = [_inv_dict(i, db=db) for i in db.scalars(stmt)]
    if domain:
        out = [i for i in out if domain in (i["domains"] or [])]
    return out


@router.get("/investigations/graph")
def graph_definition():
    return agent_client.describe_cached()["graph"]


@router.get("/investigations/{inv_id}")
def get_investigation(inv_id: str, db: Session = Depends(get_db)):
    i = db.get(Investigation, inv_id)
    if not i:
        raise HTTPException(404, "Investigation not found")
    return _inv_dict(i, full=True, db=db)


@router.get("/investigations/{inv_id}/trail")
def get_investigation_trail(inv_id: str, db: Session = Depends(get_db)):
    """The plan, its execution (every query and Python step) and its output as one ordered trail."""
    i = db.get(Investigation, inv_id)
    if not i:
        raise HTTPException(404, "Investigation not found")
    if not i.trail:
        raise HTTPException(404, "No execution trail was recorded for this investigation")
    return {"investigation_id": i.id, "question": i.question, "status": i.status, "llm_provider": i.llm_provider,
            "started_at": i.started_at.isoformat() if i.started_at else None, "duration_ms": i.duration_ms, **i.trail}


@router.delete("/investigations/{inv_id}", status_code=204)
def delete_investigation(inv_id: str, db: Session = Depends(get_db)):
    i = db.get(Investigation, inv_id)
    if i:
        db.delete(i)
        db.commit()


# ----------------------------------------------------------------------------- metric service
@router.post("/metrics/retrieve")
def retrieve_metric(body: dict[str, Any]):
    """Retrieve a published metric: {metric, output: value|breakdown|trend|raw, filters, dimension, period, page, page_size, ...}."""
    body = {k: v for k, v in body.items() if k != "spec"}  # drafts are tested from the admin Studio only
    return agent_client.retrieve_metric(body)


@router.get("/metrics/{key}")
def describe_metric(key: str):
    return agent_client.describe_metric(key)


# ----------------------------------------------------------------------------- signal investigation
@router.get("/signals/{signal_id}")
def get_signal(signal_id: str):
    """A signal, its evidence package, parent, child signals and links."""
    return agent_client.signal_detail(signal_id)


@router.get("/signals/{signal_id}/records")
def signal_records(signal_id: str, page: int = 1, page_size: int = 25, sort: str | None = None, descending: bool = False, ids: str | None = None):
    """The supporting records of a signal, a page at a time."""
    return agent_client.signal_records(signal_id, page=page, page_size=page_size, sort=sort, descending=descending, ids=ids)


@router.post("/signals/{signal_id}/revalidate")
def revalidate_signal(signal_id: str):
    return agent_client.revalidate_signal(signal_id)


@router.post("/signals/{signal_id}/investigate")
def investigate_signal(signal_id: str, body: dict[str, Any], db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Start or continue a signal's investigation branch in a conversation (a chat turn about that signal)."""
    cid = body.get("conversation_id")
    if not cid or not db.get(Conversation, cid):
        raise HTTPException(404, "Conversation not found")
    ins = db.get(Insight, signal_id)
    if ins is None:
        raise HTTPException(404, "Signal not found")
    question = (body.get("question") or "").strip() or f"Investigate this signal further: “{ins.title}”"
    return chat_turn(db, cid, question, None, who, signal_id=signal_id)


@router.get("/chat/conversations/{cid}/branches")
def conversation_branches(cid: str, db: Session = Depends(get_db)):
    """The conversation's investigation branches, one per investigated signal, with their runs."""
    if not db.get(Conversation, cid):
        raise HTTPException(404, "Conversation not found")
    return agent_client.conversation_branches(cid)


# ----------------------------------------------------------------------------- insights
def _insight_dict(x: Insight, db: Session) -> dict[str, Any]:
    fb = db.scalars(select(InsightFeedback).where(InsightFeedback.insight_id == x.id).order_by(InsightFeedback.created_at.desc())).all()
    return {**(x.payload or {}), "id": x.id, "investigation_id": x.investigation_id, "created_at": x.created_at.isoformat(),
            "feedback": [{"rating": f.rating, "comment": f.comment, "created_at": f.created_at.isoformat()} for f in fb]}


@router.get("/insights")
def list_insights(domain: str | None = None, severity: str | None = None, classification: str | None = None, limit: int = 100,
                  db: Session = Depends(get_db)):
    stmt = select(Insight).order_by(Insight.created_at.desc(), Insight.priority_score.desc()).limit(min(limit, 500))
    if domain:
        stmt = stmt.where(Insight.domain == domain)
    if severity:
        stmt = stmt.where(Insight.severity == severity)
    if classification:
        stmt = stmt.where(Insight.classification == classification)
    return [_insight_dict(x, db) for x in db.scalars(stmt)]


@router.get("/insights/{insight_id}")
def get_insight(insight_id: str, db: Session = Depends(get_db)):
    x = db.get(Insight, insight_id)
    if not x:
        raise HTTPException(404, "Insight not found")
    return _insight_dict(x, db)


@router.post("/insights/{insight_id}/feedback", status_code=201)
def add_feedback(insight_id: str, body: FeedbackIn, db: Session = Depends(get_db)):
    ins = db.get(Insight, insight_id)
    if not ins:
        raise HTTPException(404, "Insight not found")
    fb = InsightFeedback(insight_id=insight_id, rating=body.rating, comment=body.comment)
    db.add(fb)
    if body.rating != "useful":  # negative feedback is queued for SME review; it never changes a definition by itself
        from chat_api.feedback import record_feedback

        ob = record_feedback(db, investigation_id=ins.investigation_id, rating=body.rating, comment=body.comment or "")
        ob.target_kind, ob.target_key = ("capability", ins.capability_id) if ins.capability_id else (None, None)
        ob.details = {**ob.details, "insight_id": insight_id, "insight": ins.title[:300]}
    db.commit()
    return {"id": fb.id, "rating": fb.rating, "comment": fb.comment, "created_at": fb.created_at.isoformat()}
