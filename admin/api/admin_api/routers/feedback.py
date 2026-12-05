"""Analyst feedback on insights, summarised for the governance views."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from secforce_shared.core.db import get_db
from secforce_shared.models import InsightFeedback

router = APIRouter(prefix="/api", tags=["feedback"])


@router.get("/feedback/summary")
def feedback_summary(db: Session = Depends(get_db)):
    rows = db.execute(select(InsightFeedback.rating, func.count()).group_by(InsightFeedback.rating)).all()
    return {r: n for r, n in rows}
