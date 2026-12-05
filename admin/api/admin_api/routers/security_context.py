"""Security Context Management: what the module needs beyond the generic Studio registry endpoints.

Definitions themselves are Studio registry items of kind `security_context`, so creating, editing, validating,
testing, submitting, approving, publishing, versioning, retiring and restoring them use `/api/studio/security_context/...`
(see routers/studio.py). This router adds the vocabulary for the structured condition editor, an overview by
category and lifecycle state, and a preview of which published definitions the agent would retrieve for a question.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared import agent_client
from secforce_shared import security_context as sc
from secforce_shared.core.db import get_db
from secforce_shared.models import Domain, StudioArtifact
from secforce_shared.ontology.service import OntologyService
from secforce_shared.studio import registry

router = APIRouter(prefix="/api/studio/context", tags=["security context"])


@router.get("/meta")
def vocabulary(db: Session = Depends(get_db)):
    """Categories, operators, effects and the ontology entities (with attributes and neighbours) for the editor."""
    onto = OntologyService(db)
    neighbours: dict[str, set[str]] = {}
    for r in onto.relationships(active_only=True):
        neighbours.setdefault(r.source_entity, set()).add(r.target_entity)
        neighbours.setdefault(r.target_entity, set()).add(r.source_entity)
    entities = [{"key": e.key, "name": e.name, "domain": e.domain,
                 "attributes": [{"name": a.name, "type": a.data_type, "description": a.description} for a in sorted(e.attributes, key=lambda x: x.position)],
                 "related": sorted(neighbours.get(e.key, set()))} for e in onto.entities()]
    labels = []
    for a in db.scalars(select(StudioArtifact).where(StudioArtifact.kind == sc.KIND, StudioArtifact.status.notin_(("superseded", "rejected")))
                        .order_by(StudioArtifact.key, StudioArtifact.version.desc())):
        lab = (a.spec or {}).get("classification") or {}
        if lab.get("label") and lab["label"] not in {x["label"] for x in labels}:
            labels.append({"label": lab["label"], "term": lab.get("term") or a.name, "entity": ((a.spec or {}).get("applies_to") or {}).get("entity"),
                           "key": a.key, "status": a.status})
    return {"categories": [{"key": k, "label": v, "help": sc.CATEGORY_HELP[k]} for k, v in sc.CATEGORIES.items()],
            "operators": [{"key": k, "label": v, "needs_value": k not in sc.NO_VALUE} for k, v in sc.OPERATORS.items()],
            "effects": [{"key": k, "label": v} for k, v in sc.EFFECTS.items()],
            "metric_refs": sorted(sc.METRIC_REFS), "entities": entities, "classifications": labels,
            "domains": [{"key": d.key, "name": d.name} for d in db.scalars(select(Domain).order_by(Domain.name))]}


@router.get("/overview")
def overview(db: Session = Depends(get_db)):
    """Latest version of every definition, counted by category and lifecycle state, plus what agents use today."""
    rows = registry.listing(db, sc.KIND)
    today = date.today()
    by_cat = {k: {"label": v, "total": 0, "statuses": {}} for k, v in sc.CATEGORIES.items()}
    live = 0
    for r in rows:
        c = by_cat.setdefault((r["spec"] or {}).get("category") or "uncategorised", {"label": "Uncategorised", "total": 0, "statuses": {}})
        c["total"] += 1
        c["statuses"][r["status"]] = c["statuses"].get(r["status"], 0) + 1
    for a in db.scalars(select(StudioArtifact).where(StudioArtifact.kind == sc.KIND, StudioArtifact.status == registry.LIVE)):
        live += sc.is_effective(a, today)
    return {"categories": [{"key": k, **v} for k, v in by_cat.items()], "total": len(rows), "in_use_by_agents": live,
            "pending_approval": sum(r["status"] in ("in_review", "approved") for r in rows),
            "samples": sum(bool((r["spec"] or {}).get("sample")) for r in rows)}


class PreviewIn(BaseModel):
    question: str
    domains: list[str] | None = None


@router.post("/preview")
def preview(body: PreviewIn):
    """Which published, effective definitions the agent would retrieve for this question, and why (nothing is run)."""
    return agent_client.retrieve_context(body.question, domains=body.domains)
