"""Evaluation and regression testing: run SME-authored evaluation cases through the agent, compare runs, inspect failures."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared.core.db import get_db
from admin_api.evaluation.service import compare_runs, run_suite, run_to_dict
from secforce_shared.models import EvalRun
from secforce_shared.studio.identity import Actor, current_actor, require_author

router = APIRouter(prefix="/api/evaluation", tags=["evaluation"])


class RunIn(BaseModel):
    case_keys: list[str] | None = None
    label: str = ""


@router.get("/runs")
def list_runs(limit: int = 50, db: Session = Depends(get_db)):
    return [run_to_dict(r, with_results=False) for r in db.scalars(select(EvalRun).order_by(EvalRun.started_at.desc()).limit(min(limit, 200)))]


@router.post("/runs", status_code=201)
def start_run(body: RunIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Runs synchronously (a handful of cases takes seconds against the sample data)."""
    require_author(who)
    run = run_suite(db, body.case_keys, label=body.label, actor=who.user)
    if not run.case_keys:
        raise HTTPException(422, "No published evaluation cases match")
    return run_to_dict(run)


@router.get("/runs/{run_id}")
def get_run(run_id: str, db: Session = Depends(get_db)):
    r = db.get(EvalRun, run_id)
    if not r:
        raise HTTPException(404, "Run not found")
    return run_to_dict(r)


@router.get("/compare")
def compare(a: str, b: str, db: Session = Depends(get_db)):
    ra, rb = db.get(EvalRun, a), db.get(EvalRun, b)
    if not ra or not rb:
        raise HTTPException(404, "Run not found")
    return compare_runs(ra, rb)
