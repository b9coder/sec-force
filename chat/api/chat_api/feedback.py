"""Analyst feedback on an answer becomes an agent observation for SME review in the Admin portal."""
from __future__ import annotations

from sqlalchemy.orm import Session

from secforce_shared.models import AgentObservation


def record_feedback(db: Session, *, investigation_id: str, rating: str, comment: str = "", actor: str = "analyst") -> AgentObservation:
    """Human feedback on an answer becomes an observation for SME review (never an automatic definition change)."""
    kind = {"incorrect": "incorrect_metric", "not_useful": "wrong_capability", "needs_investigation": "bad_plan"}.get(rating, "human_feedback")
    ob = AgentObservation(kind=kind if rating != "useful" else "human_feedback", source="human", investigation_id=investigation_id,
                          details={"rating": rating, "comment": comment[:2000], "actor": actor})
    db.add(ob)
    db.flush()
    return ob
