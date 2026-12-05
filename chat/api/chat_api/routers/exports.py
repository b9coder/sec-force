"""CSV export of the records an answer retrieved.

The client names an answer (investigation) and the view's position; the server looks up the export spec it stored with
that answer (SQL it generated itself, plus bound parameters) and never accepts SQL from the client. The query is
re-validated and re-executed by the governed executor under the *caller's* effective policy: the row cap applies,
denied entities are refused and denied attributes are masked, so a download never shows more than the caller may see.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared.core.db import get_db
from secforce_shared.data_access.executor import QueryExecutor, SQLValidationError
from secforce_shared.models import Message
from secforce_shared.ontology.service import OntologyService
from secforce_shared.studio import policies, registry
from secforce_shared.studio.identity import Actor, current_actor

router = APIRouter(prefix="/api", tags=["exports"])
SENS = ["public", "internal", "confidential", "restricted"]


def _views(db: Session, inv_id: str) -> tuple[Message, list[dict[str, Any]]]:
    m = db.scalar(select(Message).where(Message.investigation_id == inv_id, Message.role == "assistant").order_by(Message.created_at.desc()))
    if m is None:
        raise HTTPException(404, "Answer not found")
    return m, list(((m.meta or {}).get("analysis") or {}).get("views") or [])


def _cell(v: Any) -> Any:
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, (list, dict)):
        return str(v)
    return "" if v is None else v


@router.get("/investigations/{inv_id}/views/{index}/export.csv")
def export_view(inv_id: str, index: int, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    m, views = _views(db, inv_id)
    if index < 0 or index >= len(views) or not views[index].get("export"):
        raise HTTPException(404, "This table has no server-side export")
    v = views[index]
    spec = v["export"]
    onto = OntologyService(db)
    ent = onto.entity(spec["entity"])
    if ent is None:
        raise HTTPException(404, "The exported entity is no longer registered")
    doms = [d.get("key") for d in (m.meta or {}).get("domains") or [] if isinstance(d, dict) and d.get("key")]
    eff = policies.effective_policy(db, domains=doms or None, role=who.role)
    if ent.key in set(eff.get("denied_entities") or []):
        raise HTTPException(403, f"Your role may not export {ent.name} records")
    if SENS.index(ent.sensitivity or "internal") > SENS.index(eff.get("max_sensitivity") or "restricted"):
        raise HTTPException(403, f"{ent.name} records are classified '{ent.sensitivity}', above what your role may export")
    cap = int(eff.get("max_rows") or 5000)
    ex = QueryExecutor(db, max_rows=cap)
    try:
        res = ex.run(spec["sql"], spec.get("params") or {}, purpose=f"CSV export of {ent.name} records", max_rows=cap)
    except SQLValidationError as e:
        raise HTTPException(409, f"The stored query no longer validates: {e}") from e
    denied = {a.split(".", 1)[1] for a in eff.get("denied_attributes") or [] if "." in a}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(res.columns)
    for r in res.rows:
        w.writerow(["•••" if c in denied else _cell(r.get(c)) for c in res.columns])
    registry.audit(db, "export", "records", ent.key, actor=who.user, role=who.role, investigation_id=inv_id,
                   rows=res.row_count, truncated=res.truncated, masked=sorted(denied & set(res.columns)))
    db.commit()
    name = re.sub(r"[^a-z0-9]+", "-", (v.get("title") or ent.key).lower()).strip("-")[:80] or "records"
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{name}.csv"', "X-Row-Count": str(res.row_count),
                                      "X-Truncated": "true" if res.truncated else "false", "X-Row-Cap": str(cap),
                                      "Access-Control-Expose-Headers": "Content-Disposition, X-Row-Count, X-Truncated, X-Row-Cap"})
