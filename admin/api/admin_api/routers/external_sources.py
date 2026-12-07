"""External Data Sources: configuration, status, Refresh Now, sync history and audit trail of the external intelligence
feeds (CISA KEV, FIRST EPSS). Scheduled and manual runs use the same workflow (`secforce_shared.threat_intel.sync`)."""
from __future__ import annotations

import re
import threading
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from secforce_shared.core.db import engine, get_db
from secforce_shared.models import ExternalDataSource, ExternalSourceRun, StudioAudit
from secforce_shared.studio import registry
from secforce_shared.studio.identity import Actor, current_actor
from secforce_shared.threat_intel import sync
from secforce_shared.threat_intel.sources import SOURCES

router = APIRouter(prefix="/api/admin/external-sources", tags=["external-sources"])
AUDIT_KIND = "external_source"
RUN_AT = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _iso(v):
    return v.isoformat() if v else None


def _source_dict(db: Session, src: ExternalDataSource) -> dict[str, Any]:
    now = sync.utcnow()
    stale = bool(src.enabled and (src.last_success_at is None or now - src.last_success_at > timedelta(hours=src.stale_after_hours or 48)))
    last = db.scalars(select(ExternalSourceRun).where(ExternalSourceRun.source_key == src.key)
                      .order_by(ExternalSourceRun.started_at.desc(), ExternalSourceRun.id.desc()).limit(1)).first()
    running = sync.is_running(engine, src.key)
    with engine.connect() as c:
        try:
            records = SOURCES[src.key].record_count(c)
        except Exception:
            records = 0
    return {"key": src.key, "name": src.name, "description": src.description, "provider": src.provider, "url": src.url, "homepage": src.homepage,
            "data_elements": src.data_elements or [], "enabled": src.enabled, "interval_hours": src.interval_hours, "run_at": src.run_at,
            "stale_after_hours": src.stale_after_hours, "full_sync_every_days": src.full_sync_every_days,
            "status": "syncing" if running else src.status, "running": running, "stale": stale,
            "last_success_at": _iso(src.last_success_at), "last_attempt_at": _iso(src.last_attempt_at), "last_full_sync_at": _iso(src.last_full_sync_at),
            "next_run_at": _iso(src.next_run_at), "last_counts": src.last_counts or {}, "last_error": src.last_error,
            "source_version": src.source_version, "published_at": _iso(src.published_at), "records": records,
            "updated_by": src.updated_by, "updated_at": _iso(src.updated_at), "last_run": sync._run_dict(last) if last else None}


def _get(db: Session, key: str) -> ExternalDataSource:
    src = db.get(ExternalDataSource, key)
    if src is None:
        if key in SOURCES:  # first use on a database the bootstrap has not prepared yet
            sync.seed_sources(engine)
            db.expire_all()
            src = db.get(ExternalDataSource, key)
        if src is None:
            raise HTTPException(404, f"Unknown external source '{key}'")
    return src


def _require_admin(who: Actor) -> None:
    if who.role != "admin":
        raise HTTPException(403, f"Role '{who.role}' cannot configure or refresh external data sources (needs admin)")


@router.get("")
def list_sources(db: Session = Depends(get_db)):
    if db.scalar(select(ExternalDataSource.key).limit(1)) is None:
        sync.seed_sources(engine)
    return [_source_dict(db, s) for s in db.scalars(select(ExternalDataSource).order_by(ExternalDataSource.key))]


@router.get("/audit")
def audit_trail(key: str | None = None, limit: int = Query(50, ge=1, le=500), db: Session = Depends(get_db)):
    q = select(StudioAudit).where(StudioAudit.kind == AUDIT_KIND)
    if key:
        q = q.where(StudioAudit.key == key)
    rows = db.scalars(q.order_by(StudioAudit.at.desc(), StudioAudit.id.desc()).limit(limit))
    return [{"id": r.id, "at": _iso(r.at), "actor": r.actor, "role": r.role, "action": r.action, "key": r.key, "details": r.details or {}} for r in rows]


@router.get("/{key}")
def get_source(key: str, db: Session = Depends(get_db)):
    return _source_dict(db, _get(db, key))


class SourceConfigIn(BaseModel):
    enabled: bool | None = None
    interval_hours: int | None = Field(None, ge=1, le=24 * 7)
    run_at: str | None = None
    stale_after_hours: int | None = Field(None, ge=1, le=24 * 30)
    full_sync_every_days: int | None = Field(None, ge=1, le=90)


@router.patch("/{key}")
def update_source(key: str, body: SourceConfigIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    _require_admin(who)
    src = _get(db, key)
    if body.run_at is not None and not RUN_AT.match(body.run_at):
        raise HTTPException(422, "run_at must be a UTC time of day as HH:MM")
    changes: dict[str, dict[str, Any]] = {}
    for field in ("enabled", "interval_hours", "run_at", "stale_after_hours", "full_sync_every_days"):
        new = getattr(body, field)
        if new is not None and new != getattr(src, field):
            changes[field] = {"from": getattr(src, field), "to": new}
            setattr(src, field, new)
    if not changes:
        return _source_dict(db, src)
    if "enabled" in changes:
        if not src.enabled:
            src.status = "disabled"
        elif src.status == "disabled":
            src.status = "active" if src.last_success_at else ("failed" if src.last_error else "active")
    src.next_run_at = sync.next_run(src)
    src.updated_by = who.user
    registry.audit(db, "update_config", AUDIT_KIND, key, actor=who.user, role=who.role, changes=changes, next_run_at=_iso(src.next_run_at))
    db.commit()
    sync.publish_config(engine, key)  # agents see a disabled source at once
    return _source_dict(db, src)


@router.post("/{key}/refresh", status_code=202)
def refresh_now(key: str, full: bool = False, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Start a sync now, in the background, through the same workflow as scheduled runs. 409 while one is running."""
    _require_admin(who)
    src = _get(db, key)
    if not src.enabled:
        raise HTTPException(409, f"{src.name} is disabled. Enable it before refreshing.")
    if sync.is_running(engine, key):
        raise HTTPException(409, f"A sync of {src.name} is already in progress")
    started = threading.Event()
    state: dict[str, Any] = {}

    def work():
        try:
            sync.run_sync(engine, key, trigger="manual", actor=who.user, mode="full" if full else None,
                          on_start=lambda run_id: (state.update(run_id=run_id), started.set()))
        except sync.AlreadyRunning:
            state["busy"] = True
        except Exception as e:  # recorded on the run; keep the thread quiet
            state["error"] = f"{type(e).__name__}: {e}"
        finally:
            started.set()

    threading.Thread(target=work, name=f"external-source-{key}", daemon=True).start()
    started.wait(timeout=30)
    if state.get("busy"):
        raise HTTPException(409, f"A sync of {src.name} is already in progress")
    if "run_id" not in state:
        raise HTTPException(500, state.get("error") or "The sync did not start")
    registry.audit(db, "manual_refresh", AUDIT_KIND, key, actor=who.user, role=who.role, run_id=state["run_id"], mode="full" if full else "auto")
    db.commit()
    return {"run_id": state["run_id"], "status": "running"}


@router.get("/{key}/runs")
def list_runs(key: str, limit: int = Query(25, ge=1, le=200), db: Session = Depends(get_db)):
    _get(db, key)
    rows = db.scalars(select(ExternalSourceRun).where(ExternalSourceRun.source_key == key)
                      .order_by(ExternalSourceRun.started_at.desc(), ExternalSourceRun.id.desc()).limit(limit))
    return [sync._run_dict(r) for r in rows]


@router.get("/{key}/runs/{run_id}")
def get_run(key: str, run_id: int, db: Session = Depends(get_db)):
    db.expire_all()
    r = db.get(ExternalSourceRun, run_id)
    if r is None or r.source_key != key:
        raise HTTPException(404, "Run not found")
    return sync._run_dict(r)


# ----------------------------------------------------------------------------- scheduler
class DueSourceRunner:
    """Runs each enabled source when its next_run_at has passed. The database holds the schedule (next_run_at), and the
    per-source advisory lock in run_sync keeps runs from overlapping even with several admin API processes."""

    def __init__(self, poll_seconds: int = 60):
        self.poll_seconds = poll_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="external-sources-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        import logging

        log = logging.getLogger("secforce.admin.external_sources")
        try:
            sync.seed_sources(engine)
            sync.recover_interrupted(engine)
        except Exception:
            log.exception("External sources: startup failed")
        while not self._stop.wait(self.poll_seconds if self._thread else 0):
            try:
                self.tick()
            except Exception:
                log.exception("External sources: scheduler tick failed")

    def tick(self) -> list[str]:
        now = sync.utcnow()
        with Session(engine) as db:
            due = [s.key for s in db.scalars(select(ExternalDataSource).where(ExternalDataSource.enabled.is_(True)))
                   if s.key in SOURCES and (s.next_run_at is None or s.next_run_at <= now)]
        ran = []
        for key in due:
            try:
                sync.run_sync(engine, key, trigger="scheduled", actor="scheduler")
                ran.append(key)
            except sync.AlreadyRunning:
                continue
        return ran


scheduler = DueSourceRunner()


def scheduler_status() -> dict[str, Any]:
    with engine.connect() as c:
        rows = c.execute(text("SELECT key, enabled, next_run_at FROM external_data_sources ORDER BY key")).mappings().all()
    return {"running": bool(scheduler._thread and scheduler._thread.is_alive()), "sources": [dict(r) for r in rows]}
