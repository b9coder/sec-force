"""Scheduled analysis. Job definitions persist in `scheduled_jobs`; APScheduler only holds triggers
derived from them, so the database stays the source of truth across restarts."""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from sqlalchemy import select

from secforce_shared.core.db import SessionLocal
from secforce_shared.models import Domain, JobRun, ScheduledJob

log = logging.getLogger(__name__)
_scheduler: BackgroundScheduler | None = None
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="secforce-job")
_lock = threading.Lock()

DOW = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}


def build_trigger(job: ScheduledJob):
    sch = job.schedule or {}
    tz = ZoneInfo(job.timezone or "UTC")
    hh, mm = (sch.get("time") or "08:00").split(":")[:2]
    hour, minute = int(hh), int(mm)
    f = job.frequency
    if f == "once":
        run_at = sch.get("run_at")
        if not run_at:
            return None
        dt = datetime.fromisoformat(run_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        if dt < datetime.now(timezone.utc):
            return None
        return DateTrigger(run_date=dt)
    if f == "hourly":
        return CronTrigger(minute=int(sch.get("minute", minute)), timezone=tz)
    if f == "daily":
        return CronTrigger(hour=hour, minute=minute, timezone=tz)
    if f == "weekly":
        dow = str(sch.get("day_of_week", "mon")).lower()[:3]
        return CronTrigger(day_of_week=dow if dow in DOW else "mon", hour=hour, minute=minute, timezone=tz)
    if f == "monthly":
        return CronTrigger(day=int(sch.get("day_of_month", 1)), hour=hour, minute=minute, timezone=tz)
    raise ValueError(f"Unsupported frequency '{f}'")


def describe_schedule(job: ScheduledJob) -> str:
    sch = job.schedule or {}
    t = sch.get("time", "08:00")
    return {
        "once": f"Once at {sch.get('run_at', 'unscheduled')}",
        "hourly": f"Every hour at :{int(sch.get('minute', 0)):02d}",
        "daily": f"Every day at {t}",
        "weekly": f"Every {str(sch.get('day_of_week', 'mon')).capitalize()} at {t}",
        "monthly": f"Day {sch.get('day_of_month', 1)} of every month at {t}",
    }.get(job.frequency, job.frequency) + f" ({job.timezone})"


def get_scheduler() -> BackgroundScheduler | None:
    return _scheduler


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    _scheduler = BackgroundScheduler(job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 3600})
    _scheduler.start()
    with SessionLocal() as db:
        for job in db.scalars(select(ScheduledJob)):
            sync_job(job, db)
        db.commit()
    log.info("Scheduler started with %d triggers", len(_scheduler.get_jobs()))


def shutdown_scheduler() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def sync_job(job: ScheduledJob, db=None) -> None:
    """Create/replace/remove the APScheduler trigger for a persisted job and refresh next_run_at."""
    if _scheduler is None:
        # Scheduler disabled in this process (e.g. tests, API-only replica): still report the next fire time.
        job.next_run_at = None
        if job.enabled:
            try:
                trig = build_trigger(job)
                job.next_run_at = trig.get_next_fire_time(None, datetime.now(timezone.utc)) if trig else None
            except Exception as e:
                log.warning("Invalid schedule for job %s: %s", job.id, e)
        return
    jid = f"job-{job.id}"
    if _scheduler.get_job(jid):
        _scheduler.remove_job(jid)
    job.next_run_at = None
    if not job.enabled:
        return
    try:
        trig = build_trigger(job)
    except Exception as e:
        log.warning("Invalid schedule for job %s: %s", job.id, e)
        return
    if trig is None:
        return
    aps = _scheduler.add_job(execute_job, trig, id=jid, args=[job.id], kwargs={"trigger": "schedule"}, replace_existing=True)
    job.next_run_at = aps.next_run_time


def remove_job(job_id: int) -> None:
    if _scheduler and _scheduler.get_job(f"job-{job_id}"):
        _scheduler.remove_job(f"job-{job_id}")


def submit_run(job_id: int, trigger: str = "manual", retry_of: int | None = None) -> int:
    """Create a queued run record and execute it in the background. Returns the run id."""
    with SessionLocal() as db:
        run = JobRun(job_id=job_id, trigger=trigger, status="queued", retry_of=retry_of,
                     logs=[_log_line(f"Queued ({trigger})")])
        db.add(run)
        db.commit()
        run_id = run.id
    _pool.submit(execute_job, job_id, trigger=trigger, run_id=run_id)
    return run_id


def _log_line(msg: str) -> dict[str, str]:
    return {"at": datetime.now(timezone.utc).isoformat(), "message": msg}


def execute_job(job_id: int, trigger: str = "schedule", run_id: int | None = None) -> dict[str, Any]:
    """Scheduled execution flow: load config → LangGraph workflow → persist → email → status."""
    from secforce_shared.agent_client import start_investigation
    from chat_api.email.service import EmailService, render_report
    from secforce_shared import settings_service

    with SessionLocal() as db:
        job = db.get(ScheduledJob, job_id)
        if job is None:
            return {"status": "missing"}
        run = db.get(JobRun, run_id) if run_id else None
        if run is None:
            run = JobRun(job_id=job_id, trigger=trigger, status="queued", logs=[])
            db.add(run)
            db.flush()
        logs = list(run.logs or [])

        def note(msg: str) -> None:
            logs.append(_log_line(msg))
            run.logs = list(logs)
            db.commit()

        run.status, run.started_at = "running", datetime.now(timezone.utc)
        note(f"Loaded job configuration '{job.name}' (domain {job.domain}, {len(job.capability_ids or [])} capabilities, lookback {job.lookback_days}d)")
        try:
            domains = [d.key for d in db.scalars(select(Domain).where(Domain.enabled.is_(True)))] if job.domain == "all" else [job.domain]
            note("Starting LangGraph analytical workflow")
            scope = (job.scope or {}).get("entity_ids") or None
            result = start_investigation(mode="scheduled", question=f"Scheduled job: {job.name}", initiated_by=f"job:{job.id}",
                                         job_id=job.id, domains=domains, capability_ids=job.capability_ids or None,
                                         lookback_days=job.lookback_days, scope_ids=scope)
            run.investigation_id = result.get("investigation_id")
            if result.get("status") == "failed":
                raise RuntimeError("; ".join(result.get("errors") or ["investigation failed"]))
            insights = result.get("insights", [])
            run.signals_found = len(insights)
            note(f"Investigation {run.investigation_id} completed: {len(insights)} signal(s) persisted")
            for err in result.get("errors") or []:
                note(f"Warning: {err}")
            email_cfg = settings_service.get_section(db, "email")
            if job.enabled and job.recipients:
                title = job.name
                html, text = render_report(title=title, job={"name": job.name, "lookback_days": job.lookback_days}, result=result,
                                           base_url=email_cfg.get("app_base_url", "http://localhost:5173"))
                subject = f"[Security Intelligence] {job.name}"
                msg = EmailService(db).send(subject=subject, recipients=job.recipients, html=html, text=text, job_id=job.id,
                                            run_id=run.id, investigation_id=run.investigation_id)
                run.email_id = msg.id
                note(f"Email report {msg.status} ({msg.mode} mode) to {len(job.recipients)} recipient(s)" + (f": {msg.error}" if msg.error else ""))
            else:
                note("Email skipped: job disabled or no recipients configured")
            run.status = "succeeded"
        except Exception as e:  # record failure for retry
            log.exception("Job %s failed", job_id)
            run.status, run.error = "failed", f"{type(e).__name__}: {str(e)[:500]}"
            note(f"Failed: {run.error}")
        run.finished_at = datetime.now(timezone.utc)
        run.duration_ms = int((run.finished_at - run.started_at).total_seconds() * 1000)
        job.last_run_at, job.last_status = run.finished_at, run.status
        if job.frequency == "once" and trigger == "schedule":
            job.enabled = False
        sync_job(job)
        note(f"Run {run.status} in {run.duration_ms} ms")
        db.commit()
        return {"run_id": run.id, "status": run.status}
