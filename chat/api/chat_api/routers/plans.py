"""Analysis plans as the chat UI sees them.

Plans belong to the agent service (`/v1/plans`): listing, history, natural-language revisions, step retries and resume
are forwarded there. Approving or rejecting a plan resumes the paused investigation and rewrites the assistant's chat
message, so that part happens here.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared import agent_client
from secforce_shared.core.db import get_db
from secforce_shared.models import AnalysisPlan, Investigation, Message
from secforce_shared.serialize import safe as _safe
from secforce_shared.studio.identity import Actor, current_actor

router = APIRouter(prefix="/api/plans", tags=["plans"])


class DecisionIn(BaseModel):
    note: str = ""


def _identity(request: Request) -> dict[str, str]:
    return {k: v for k, v in request.headers.items() if k.lower().startswith("x-secforce-")}


def _forward(request: Request, method: str, path: str, body: Any = None) -> Any:
    return agent_client.call(method, f"/v1/plans{path}", json_body=body, params=dict(request.query_params), headers=_identity(request))


@router.get("")
def list_plans(request: Request):
    return _forward(request, "GET", "")


@router.get("/{plan_id}")
def get_plan(plan_id: str, request: Request):
    return _forward(request, "GET", f"/{plan_id}")


@router.post("/{plan_id}/revise", status_code=201)
async def revise(plan_id: str, request: Request):
    return _forward(request, "POST", f"/{plan_id}/revise", await request.json())


@router.post("/{plan_id}/steps/{step_id}/retry")
def retry_step(plan_id: str, step_id: str, request: Request):
    return _forward(request, "POST", f"/{plan_id}/steps/{step_id}/retry")


@router.post("/{plan_id}/resume")
def resume_plan(plan_id: str, request: Request):
    return _forward(request, "POST", f"/{plan_id}/resume")


def _plan(db: Session, plan_id: str) -> AnalysisPlan:
    p = db.get(AnalysisPlan, plan_id)
    if not p:
        raise HTTPException(404, "Plan not found")
    return p


def _resume(db: Session, request: Request, p: AnalysisPlan, approved: bool, who: Actor, note: str) -> dict[str, Any]:
    inv = db.get(Investigation, p.investigation_id) if p.investigation_id else None
    if inv is None or inv.status != "awaiting_approval":
        raise HTTPException(409, "The investigation of this plan is not waiting for approval")
    r = agent_client.resume_investigation(inv.id, approved, plan_id=p.id, actor=who.user, note=note)
    db.expire_all()
    m = db.scalar(select(Message).where(Message.investigation_id == inv.id, Message.role == "assistant"))
    if m:
        from chat_api.routers.agent import _message_meta

        m.content = r.get("narrative") or ("Plan rejected." if not approved else "")
        m.meta = _message_meta(r)
        db.commit()
    plan = _forward(request, "GET", f"/{p.id}")
    return _safe({"plan": plan, "result": {k: r.get(k) for k in ("investigation_id", "status", "narrative", "insights", "analysis")}})


@router.post("/{plan_id}/approve")
def approve(plan_id: str, body: DecisionIn, request: Request, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    p = _plan(db, plan_id)
    if p.status not in ("awaiting_approval", "draft"):
        raise HTTPException(409, f"Plan is {p.status}; only plans awaiting approval can be approved")
    return _resume(db, request, p, True, who, body.note)


@router.post("/{plan_id}/reject")
def reject(plan_id: str, body: DecisionIn, request: Request, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    p = _plan(db, plan_id)
    if p.status not in ("awaiting_approval", "draft"):
        raise HTTPException(409, f"Plan is {p.status}; only plans awaiting approval can be rejected")
    return _resume(db, request, p, False, who, body.note)


@router.post("/{plan_id}/cancel")
def cancel(plan_id: str, body: DecisionIn, request: Request, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    p = _plan(db, plan_id)
    inv = db.get(Investigation, p.investigation_id) if p.investigation_id else None
    if inv is not None and inv.status == "awaiting_approval" and p.status == "awaiting_approval":
        return _resume(db, request, p, False, who, body.note or "cancelled")
    return _forward(request, "POST", f"/{plan_id}/cancel", body.model_dump())
