"""Synchronization of an external source: the one workflow behind scheduled runs, Refresh Now, bootstrap and snapshot loads.

1. Take a per-source PostgreSQL advisory lock, so two runs of the same source never overlap (across processes too).
2. Record the run (status running) and show the source as Syncing.
3. Fetch and validate everything first, with retries on network errors, rate limits and 5xx responses.
4. Write in one transaction: upsert the records (history kept), recompute the CVE-to-product mapping, publish freshness.
   If anything fails the transaction rolls back, so the last successfully ingested dataset stays exactly as it was.
5. Record the outcome on the run and the source (counts, version, error), and compute the next scheduled run.
"""
from __future__ import annotations

import json
import logging
import zlib
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from secforce_shared.models import ExternalDataSource, ExternalSourceRun
from secforce_shared.threat_intel import feeds, store
from secforce_shared.threat_intel.sources import SOURCES, Fetched, SyncContext, SyncError

log = logging.getLogger("secforce.threat_intel.sync")


class AlreadyRunning(Exception):
    """A sync of this source is in progress."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _lock_key(key: str) -> int:
    return zlib.crc32(f"external_source:{key}".encode()) & 0x7FFFFFFF


def next_run(src: ExternalDataSource, after: datetime | None = None) -> datetime | None:
    """The next scheduled time: every `interval_hours`, anchored at `run_at` (UTC). None when the source is disabled."""
    if not src.enabled:
        return None
    after = after or utcnow()
    hours = max(1, int(src.interval_hours or 24))
    hh, mm = (int(x) for x in (src.run_at or "00:00").split(":"))
    t = after.replace(hour=hh, minute=mm, second=0, microsecond=0)
    while t > after:
        t -= timedelta(hours=hours)
    while t <= after:
        t += timedelta(hours=hours)
    return t


def seed_sources(engine: Engine) -> None:
    """Create a configuration row for each registered source that has none. Existing configuration is never overwritten."""
    with Session(engine) as db:
        for key, s in SOURCES.items():
            src = db.get(ExternalDataSource, key)
            if src is None:
                d = s.defaults
                src = ExternalDataSource(key=key, name=d["name"], description=d["description"], provider=d["provider"], url=d["url"],
                                         homepage=d["homepage"], data_elements=d["data_elements"], enabled=True,
                                         interval_hours=d["interval_hours"], run_at=d["run_at"], stale_after_hours=d["stale_after_hours"],
                                         full_sync_every_days=d["full_sync_every_days"], settings=dict(d.get("settings") or {}),
                                         status="active", last_counts={}, updated_by="system")
                src.next_run_at = next_run(src)
                db.add(src)
            else:  # descriptive fields follow the code; configuration stays as the admin set it
                d = s.defaults
                src.name, src.description, src.provider, src.url, src.homepage, src.data_elements = (
                    d["name"], d["description"], d["provider"], d["url"], d["homepage"], d["data_elements"])
                src.settings = {**(d.get("settings") or {}), **(src.settings or {})}
        db.commit()


def recover_interrupted(engine: Engine) -> int:
    """Mark runs left 'running' by a stopped process as failed (only when no process holds the source's lock)."""
    n = 0
    with engine.connect() as lock_conn, Session(engine) as db:
        for run in db.query(ExternalSourceRun).filter(ExternalSourceRun.status.in_(["running", "queued"])).all():
            key = _lock_key(run.source_key)
            if lock_conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar():
                try:
                    run.status, run.finished_at = "failed", utcnow()
                    run.error = "Interrupted: the process running this sync stopped before it finished. No data was changed."
                    src = db.get(ExternalDataSource, run.source_key)
                    if src and src.status == "syncing":
                        src.status = "failed" if src.enabled else "disabled"
                        src.last_error = run.error
                    n += 1
                    db.commit()
                finally:
                    lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
        lock_conn.commit()
    return n


def is_running(engine: Engine, key: str) -> bool:
    with engine.connect() as c:
        k = _lock_key(key)
        got = c.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": k}).scalar()
        if got:
            c.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": k})
        c.commit()
        return not got


def _published(src: ExternalDataSource, mode: str, note: str | None, record_count: int | None, fetched_at: Any) -> dict[str, Any]:
    return {"source": src.key, "name": src.name, "url": src.homepage or src.url, "catalog_version": src.source_version,
            "released_at": src.published_at, "fetched_at": fetched_at, "record_count": record_count, "mode": mode, "note": note,
            "status": src.status, "enabled": src.enabled, "last_attempt_at": src.last_attempt_at, "stale_after_hours": src.stale_after_hours,
            "last_error": src.last_error}


def _publish_state(engine: Engine, src: ExternalDataSource) -> None:
    """Refresh what agents see about a source (status, enabled, error) without touching its data or last successful fetch."""
    with engine.begin() as conn:
        store.ensure_schema(conn)
        p = {"k": src.key, "n": src.name, "u": src.homepage or src.url, "status": src.status, "enabled": src.enabled, "a": src.last_attempt_at,
             "h": src.stale_after_hours, "e": src.last_error}
        conn.execute(text(f"""INSERT INTO {store.SCHEMA}.threat_intel_sources (source, name, url, status, enabled, last_attempt_at, stale_after_hours,
            last_error, record_count) VALUES (:k, :n, :u, :status, :enabled, :a, :h, :e, 0)
            ON CONFLICT (source) DO UPDATE SET status = EXCLUDED.status, enabled = EXCLUDED.enabled, last_attempt_at = EXCLUDED.last_attempt_at,
            stale_after_hours = EXCLUDED.stale_after_hours, last_error = EXCLUDED.last_error"""), p)


def publish_config(engine: Engine, key: str) -> None:
    with Session(engine) as db:
        src = db.get(ExternalDataSource, key)
        if src:
            _publish_state(engine, src)


def run_sync(engine: Engine, key: str, trigger: str = "scheduled", actor: str = "scheduler", mode: str | None = None,
             client_factory: Callable[[], httpx.Client] | None = None, snapshot: dict[str, Any] | None = None,
             sleep: Callable[[float], None] | None = None, on_start: Callable[[int], None] | None = None) -> dict[str, Any]:
    """Run one synchronization of `key`. Raises AlreadyRunning if one is in progress; returns the run as a dict.

    `trigger` is scheduled | manual | bootstrap | snapshot. With `snapshot` (or trigger 'snapshot') records come from the
    committed snapshot instead of the network, through the same validation and write path."""
    source = SOURCES.get(key)
    if source is None:
        raise KeyError(key)
    lock_key = _lock_key(key)
    lock_conn = engine.connect()
    try:
        if not lock_conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": lock_key}).scalar():
            raise AlreadyRunning(f"A sync of {key} is already in progress")
        lock_conn.commit()
        return _run_locked(engine, key, source, trigger, actor, mode, client_factory, snapshot, sleep, on_start)
    finally:
        try:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": lock_key})
            lock_conn.commit()
        finally:
            lock_conn.close()


def _run_locked(engine, key, source, trigger, actor, mode, client_factory, snapshot, sleep, on_start) -> dict[str, Any]:
    started = utcnow()
    if trigger == "snapshot" and snapshot is None:
        snapshot = feeds.load_snapshot()
    with Session(engine) as db:
        src = db.get(ExternalDataSource, key)
        if src is None:
            raise KeyError(key)
        if mode is None:
            due_full = (src.last_full_sync_at is None or src.full_sync_every_days <= 1
                        or started - src.last_full_sync_at >= timedelta(days=src.full_sync_every_days))
            mode = "snapshot" if snapshot is not None else ("full" if due_full else "incremental")
        run = ExternalSourceRun(source_key=key, trigger=trigger, mode=mode, status="running", triggered_by=actor, started_at=started,
                                logs=[{"at": started.isoformat(), "message": f"{trigger.capitalize()} {mode} sync started by {actor}"}])
        db.add(run)
        src.status, src.last_attempt_at = "syncing", started
        db.commit()
        run_id, settings, stale_h = run.id, dict(src.settings or {}), src.stale_after_hours
    if on_start:
        on_start(run_id)

    def note(message: str) -> None:
        log.info("%s run %s: %s", key, run_id, message)
        with engine.begin() as c:
            c.execute(text("UPDATE external_source_runs SET logs = logs || CAST(:e AS jsonb) WHERE id = :id"),
                      {"e": json.dumps([{"at": utcnow().isoformat(), "message": message}]), "id": run_id})

    ctx = SyncContext(mode="full" if mode == "snapshot" else mode, client_factory=client_factory, log=note, settings=settings,
                      **({"sleep": sleep} if sleep else {}))
    fetched: Fetched | None = None
    try:
        with engine.begin() as conn:  # read-only use: scope and validation against what is stored
            store.ensure_schema(conn)
        with engine.connect() as conn:
            fetched = source.from_snapshot(snapshot, conn) if snapshot is not None else source.fetch(ctx, conn)
        note(f"Retrieved {fetched.retrieved} records ({fetched.version or 'no version'}); validated {len(fetched.records)}")
        with engine.begin() as conn:  # all-or-nothing
            counts = source.write(conn, fetched, run_id, mode)
            mapping = store.refresh_mapping(conn)
            with Session(bind=conn) as db:
                src = db.get(ExternalDataSource, key)
                finished = utcnow()
                src.status = "active" if src.enabled else "disabled"
                src.last_success_at, src.last_error = finished, None
                if mode in ("full", "snapshot"):
                    src.last_full_sync_at = finished
                src.source_version = fetched.version
                src.published_at = _ts(fetched.published_at)
                src.last_counts = {"retrieved": fetched.retrieved, **counts, "mapping": mapping}
                src.next_run_at = next_run(src, finished)
                run = db.get(ExternalSourceRun, run_id)
                run.status, run.finished_at = "succeeded", finished
                run.duration_ms = int((finished - started).total_seconds() * 1000)
                run.retrieved, run.inserted, run.updated, run.unchanged, run.removed = (
                    fetched.retrieved, counts["inserted"], counts["updated"], counts["unchanged"], counts.get("removed", 0))
                run.attempts, run.source_version, run.published_at = ctx.attempts, fetched.version, src.published_at
                data_time = fetched.meta.get("fetched_at") if mode == "snapshot" else finished
                note_text = ("Loaded from the committed snapshot (the data is as of its fetch time)." if mode == "snapshot" else None)
                store.publish_source(conn, _published(src, "snapshot" if mode == "snapshot" else "live", note_text,
                                                      source.record_count(conn), data_time))
                db.flush()
                result = _run_dict(run)
        note(f"Inserted {counts['inserted']}, updated {counts['updated']}, unchanged {counts['unchanged']}"
             + (f", removed {counts['removed']}" if counts.get("removed") else ""))
        return result
    except Exception as e:  # nothing was written: the transaction above rolled back
        msg = str(e) if isinstance(e, SyncError) else f"{type(e).__name__}: {e}"
        log.warning("%s sync failed: %s", key, msg)
        finished = utcnow()
        with Session(engine) as db:
            src = db.get(ExternalDataSource, key)
            run = db.get(ExternalSourceRun, run_id)
            run.status, run.finished_at, run.error = "failed", finished, msg
            run.duration_ms = int((finished - started).total_seconds() * 1000)
            run.attempts = ctx.attempts
            if fetched is not None:
                run.retrieved = fetched.retrieved
            run.logs = [*(run.logs or []), {"at": finished.isoformat(), "message": f"Failed: {msg}. The last successfully ingested data is unchanged."}]
            src.status = "failed" if src.enabled else "disabled"
            src.last_error = msg
            src.next_run_at = next_run(src, finished)
            db.commit()
            _publish_state(engine, src)
            return _run_dict(run)


def _ts(v: Any) -> datetime | None:
    if not v:
        return None
    if isinstance(v, datetime):
        return v
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _run_dict(r: ExternalSourceRun) -> dict[str, Any]:
    return {"id": r.id, "source_key": r.source_key, "trigger": r.trigger, "mode": r.mode, "status": r.status, "triggered_by": r.triggered_by,
            "started_at": r.started_at.isoformat() if r.started_at else None, "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            "duration_ms": r.duration_ms, "retrieved": r.retrieved, "inserted": r.inserted, "updated": r.updated, "unchanged": r.unchanged,
            "removed": r.removed, "attempts": r.attempts, "source_version": r.source_version,
            "published_at": r.published_at.isoformat() if r.published_at else None, "error": r.error, "logs": r.logs or []}


def set_enabled(engine: Engine, key: str, enabled: bool) -> None:
    with Session(engine) as db:
        src = db.get(ExternalDataSource, key)
        src.enabled = enabled
        if not enabled:
            src.status = "disabled"
        elif src.status == "disabled":
            src.status = "failed" if src.last_error and not src.last_success_at else "active"
        src.next_run_at = next_run(src)
        db.commit()
        _publish_state(engine, src)
