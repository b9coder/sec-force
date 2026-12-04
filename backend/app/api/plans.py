"""Persisted analysis plans: inspect, approve / reject (resumes the paused investigation), revise in natural language,
retry a failed step, resume a failed plan from its failed steps, cancel, and history."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import planning
from app.agents.llm import LLMClient
from app.agents.runner import _runtime, _safe, resume_investigation
from app.analytics.runner import capability_to_dict, run_capability
from app.core.db import get_db
from app.models import AnalysisPlan, Capability, Investigation, Message, PlanStep
from app.services import settings_service
from app.studio import metrics as metric_engine
from app.studio import queries
from app.studio.identity import Actor, current_actor

router = APIRouter(prefix="/api/plans", tags=["plans"])

TERMINAL = ("completed", "failed", "cancelled")


class DecisionIn(BaseModel):
    note: str = ""


class ReviseIn(BaseModel):
    instruction: str = Field(min_length=3, max_length=2000)


def _get(db: Session, plan_id: str) -> AnalysisPlan:
    p = db.get(AnalysisPlan, plan_id)
    if not p:
        raise HTTPException(404, "Plan not found")
    return p


@router.get("")
def list_plans(status: str | None = None, investigation_id: str | None = None, category: str | None = None, limit: int = 100,
               db: Session = Depends(get_db)):
    q = select(AnalysisPlan).order_by(AnalysisPlan.created_at.desc())
    if status:
        q = q.where(AnalysisPlan.status == status)
    if investigation_id:
        q = q.where(AnalysisPlan.investigation_id == investigation_id)
    if category:
        q = q.where(AnalysisPlan.category == category)
    out = []
    for p in db.scalars(q.limit(min(limit, 500))):
        d = planning.plan_to_dict(p, with_steps=False)
        d["step_counts"] = {}
        for s in p.steps:
            d["step_counts"][s.status] = d["step_counts"].get(s.status, 0) + 1
        out.append(d)
    return out


@router.get("/{plan_id}")
def get_plan(plan_id: str, db: Session = Depends(get_db)):
    p = _get(db, plan_id)
    d = planning.plan_to_dict(p)
    d["revisions"] = [planning.plan_to_dict(r, with_steps=False) for r in db.scalars(select(AnalysisPlan).where(AnalysisPlan.parent_id == p.id))]
    inv = db.get(Investigation, p.investigation_id) if p.investigation_id else None
    d["investigation"] = {"id": inv.id, "status": inv.status, "question": inv.question} if inv else None
    return _safe(d)


def _resume(db: Session, p: AnalysisPlan, approved: bool, who: Actor, note: str) -> dict[str, Any]:
    inv = db.get(Investigation, p.investigation_id) if p.investigation_id else None
    if inv is None or inv.status != "awaiting_approval":
        raise HTTPException(409, "The investigation of this plan is not waiting for approval")
    r = resume_investigation(db, inv.id, approved, plan_id=p.id, actor=who.user, note=note)
    m = db.scalar(select(Message).where(Message.investigation_id == inv.id, Message.role == "assistant"))
    if m:
        from app.api.agent import _message_meta

        m.content = r.get("narrative") or ("Plan rejected." if not approved else "")
        m.meta = _message_meta(r)
        db.commit()
    return _safe({"plan": planning.plan_to_dict(db.get(AnalysisPlan, p.id)), "result": {k: r.get(k) for k in ("investigation_id", "status", "narrative", "insights", "analysis")}})


@router.post("/{plan_id}/approve")
def approve(plan_id: str, body: DecisionIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    p = _get(db, plan_id)
    if p.status not in ("awaiting_approval", "draft"):
        raise HTTPException(409, f"Plan is {p.status}; only plans awaiting approval can be approved")
    return _resume(db, p, True, who, body.note)


@router.post("/{plan_id}/reject")
def reject(plan_id: str, body: DecisionIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    p = _get(db, plan_id)
    if p.status not in ("awaiting_approval", "draft"):
        raise HTTPException(409, f"Plan is {p.status}; only plans awaiting approval can be rejected")
    return _resume(db, p, False, who, body.note)


@router.post("/{plan_id}/revise", status_code=201)
def revise(plan_id: str, body: ReviseIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Turn a natural-language change ("also include VM-014", "only the last 30 days", "no Python") into a new plan revision.
    The revision is validated against the catalog and the effective policy; it still needs approval."""
    p = _get(db, plan_id)
    if p.status in TERMINAL:
        raise HTTPException(409, f"Plan is {p.status}; revise a plan before it runs")
    rev = planning.parse_revision(db, body.instruction, LLMClient(settings_service.get_section(db, "llm")))
    spec = dict(p.spec or {})
    caps = list(spec.get("capabilities") or [])
    issues: list[str] = []
    added: list[str] = []
    for cid in rev.remove_capabilities:
        caps = [c for c in caps if c["id"] != cid]
    allowed = (p.policy or {}).get("allowed_capabilities")
    denied = set((p.policy or {}).get("denied_capabilities") or [])
    for cid in rev.add_capabilities:
        c = db.get(Capability, cid)
        if c is None:
            issues.append(f"{cid} does not exist")
        elif c.status != "active" or (c.approval_status or "published") != "published":
            issues.append(f"{cid} is not an active, published capability")
        elif cid in denied or (allowed and cid not in allowed):
            issues.append(f"policy does not allow {cid}")
        elif cid not in {x["id"] for x in caps}:
            added.append(cid)
            caps.append({"id": c.id, "name": c.name, "version": c.version, "why": "added by the analyst's plan revision"})
    if rev.disable_python and (p.policy or {}).get("require_python_for"):
        issues.append("policy requires Python for this request type")
    if not (rev.add_capabilities or rev.remove_capabilities or rev.lookback_days or rev.disable_python or rev.add_metrics):
        raise HTTPException(422, "Could not turn the instruction into a plan change. Name capabilities (e.g. VM-014), a time window "
                                 "('last 30 days'), a registered metric to add, or 'no Python'.")
    max_caps = (p.policy or {}).get("max_capabilities")
    if max_caps and len(caps) > max_caps:
        issues.append(f"policy allows at most {max_caps} capabilities")
    if issues and not (added or rev.remove_capabilities or rev.lookback_days or rev.add_metrics or (rev.disable_python and "policy requires Python" not in " ".join(issues))):
        raise HTTPException(422, "Revision not applied: " + "; ".join(issues))
    spec["capabilities"] = caps
    if rev.lookback_days:
        spec["scope"] = {**(spec.get("scope") or {}), "time_window_days": rev.lookback_days}
    if rev.add_metrics:
        from app.studio import registry

        have = {m["key"] for m in spec.get("metrics") or []}
        spec["metrics"] = list(spec.get("metrics") or []) + [{"key": k, "version": registry.published(db, "metric", k).version}
                                                             for k in rev.add_metrics if k not in have]
    spec["revision"] = {"instruction": body.instruction, "parsed": rev.model_dump(), "issues": issues, "by": who.user}
    steps = []
    for s in p.steps:
        if s.kind == "capability" and (s.ref or {}).get("kind") == "capability" and (s.ref or {}).get("key") in rev.remove_capabilities:
            continue
        if rev.disable_python and s.kind == "python":
            continue
        steps.append({"step_id": s.step_id, "kind": s.kind, "title": s.title, "ref": dict(s.ref or {}), "depends_on": list(s.depends_on or []), "condition": s.condition})
    existing = {(s["ref"] or {}).get("key") for s in steps if s["kind"] == "capability"}
    n = len(steps)
    for c in caps:
        if c["id"] not in existing:
            n += 1
            steps.insert(max(0, len(steps) - 2), {"step_id": f"r{n}", "kind": "capability", "title": f"{c['id']} {c['name']}",
                                                  "ref": {"kind": "capability", "key": c["id"], "version": c.get("version")}, "depends_on": [], "condition": None})
    versions = dict(p.versions or {})
    versions["capabilities"] = {c["id"]: c.get("version") for c in caps}
    policy = dict(p.policy or {})
    if rev.disable_python:
        policy["allow_python"] = False
    new = planning.persist_plan(db, investigation_id=p.investigation_id, question=p.question,
                                classification={**(spec.get("classification") or {}), "category": p.category, "complexity": p.complexity},
                                steps=steps, spec=spec, versions=versions, policy=policy, requires_approval=True, parent=p)
    planning.transition(new, "awaiting_approval", actor=who.user, note=f"revision: {body.instruction[:200]}")
    planning.transition(p, p.status, actor=who.user, note=f"revised as {new.id}")
    db.commit()
    return _safe({"plan": planning.plan_to_dict(new), "parsed": rev.model_dump(), "issues": issues})


def _run_step(db: Session, p: AnalysisPlan, s: PlanStep) -> None:
    rt = _runtime(db, None)
    ex = rt["executor"]
    ref = s.ref or {}
    t0 = time.perf_counter()
    s.status, s.started_at, s.error = "running", datetime.now(timezone.utc), None
    try:
        if s.kind == "capability" and ref.get("kind") == "capability":
            c = db.get(Capability, ref["key"])
            if c is None:
                raise ValueError(f"capability {ref['key']} no longer exists")
            lb = ((p.spec or {}).get("scope") or {}).get("time_window_days")
            r = run_capability(db, capability_to_dict(c), executor=ex, ontology=rt["ontology"], overrides={"lookback_days": int(lb)} if lb else {},
                               scope_ids=((p.spec or {}).get("scope") or {}).get("subject_ids") or None)
            if r.get("status") == "error":
                raise ValueError(r.get("error") or "capability failed")
            s.output = _safe({"status": r["status"], "signals": [x["title"] for x in r.get("signals", [])][:10]})
        elif s.kind == "query":
            out = queries.run_query(db, ex, ref["key"], ref.get("params") or {}, version=ref.get("version"))
            s.output = _safe({"rows": out["row_count"], "query": out["query"]})
        elif s.kind == "metric":
            out = metric_engine.compute_metric(db, ex, ref["key"], version=ref.get("version"), dimension=ref.get("dimension"))
            s.output = _safe({"rows": out["row_count"], "metric": out["metric"], "validation": out["validation"]})
        else:
            s.output = {"note": f"'{s.kind}' steps are re-evaluated when the investigation is re-run"}
        s.status = "completed"
    except Exception as e:
        s.status, s.error = "failed", f"{type(e).__name__}: {str(e)[:400]}"
    s.attempts = (s.attempts or 0) + 1
    s.finished_at = datetime.now(timezone.utc)
    s.duration_ms = int((time.perf_counter() - t0) * 1000)


@router.post("/{plan_id}/steps/{step_id}/retry")
def retry_step(plan_id: str, step_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    p = _get(db, plan_id)
    s = next((x for x in p.steps if x.step_id == step_id), None)
    if s is None:
        raise HTTPException(404, "Step not found")
    if s.status not in ("failed", "skipped", "cancelled"):
        raise HTTPException(409, f"Step is {s.status}; only failed, skipped or cancelled steps can be retried")
    _run_step(db, p, s)
    planning.transition(p, p.status, actor=who.user, note=f"retried step {step_id}: {s.status}")
    if p.status == "failed" and all(x.status in ("completed", "skipped") for x in p.steps):
        planning.transition(p, "completed", actor=who.user, note="all steps completed after retry")
    db.commit()
    return _safe(planning.plan_to_dict(p))


@router.post("/{plan_id}/resume")
def resume_plan(plan_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Continue a failed plan from where it stopped: re-run its failed and pending executable steps in order, keeping completed ones."""
    p = _get(db, plan_id)
    if p.status not in ("failed", "running"):
        raise HTTPException(409, f"Plan is {p.status}; only failed or interrupted plans can be resumed")
    planning.transition(p, "running", actor=who.user, note="resumed")
    for s in p.steps:
        if s.status in ("failed", "pending"):
            _run_step(db, p, s)
    failed = [s.step_id for s in p.steps if s.status == "failed"]
    planning.transition(p, "failed" if failed else "completed", actor=who.user, note=f"still failing: {', '.join(failed)}" if failed else "resumed to completion")
    db.commit()
    return _safe(planning.plan_to_dict(p))


@router.post("/{plan_id}/cancel")
def cancel(plan_id: str, body: DecisionIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    p = _get(db, plan_id)
    if p.status in TERMINAL:
        raise HTTPException(409, f"Plan is already {p.status}")
    inv = db.get(Investigation, p.investigation_id) if p.investigation_id else None
    if inv is not None and inv.status == "awaiting_approval" and p.status == "awaiting_approval":
        return _resume(db, p, False, who, body.note or "cancelled")
    planning.transition(p, "cancelled", actor=who.user, note=body.note)
    for s in p.steps:
        if s.status in ("pending", "running"):
            s.status = "cancelled"
    db.commit()
    return _safe(planning.plan_to_dict(p))
