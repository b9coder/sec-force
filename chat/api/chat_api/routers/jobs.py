from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared.core.db import get_db
from chat_api.email.service import EmailService, render_report
from secforce_shared.models import Capability, Domain, EmailMessage, JobRun, ScheduledJob
from chat_api.scheduler import service as sched
from secforce_shared.schemas import JobIn, TestEmailIn
from secforce_shared import settings_service

router = APIRouter(prefix="/api", tags=["jobs", "email"])


def _run_dict(r: JobRun) -> dict[str, Any]:
    return {"id": r.id, "job_id": r.job_id, "trigger": r.trigger, "status": r.status, "investigation_id": r.investigation_id,
            "email_id": r.email_id, "signals_found": r.signals_found, "logs": r.logs or [], "error": r.error, "retry_of": r.retry_of,
            "started_at": r.started_at.isoformat() if r.started_at else None, "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            "duration_ms": r.duration_ms}


def _job_dict(j: ScheduledJob, db: Session) -> dict[str, Any]:
    last = db.scalar(select(JobRun).where(JobRun.job_id == j.id).order_by(JobRun.started_at.desc()))
    return {"id": j.id, "name": j.name, "description": j.description, "domain": j.domain, "capability_ids": j.capability_ids or [],
            "scope": j.scope or {}, "lookback_days": j.lookback_days, "frequency": j.frequency, "schedule": j.schedule or {},
            "timezone": j.timezone, "recipients": j.recipients or [], "output_format": j.output_format, "enabled": j.enabled,
            "schedule_description": sched.describe_schedule(j),
            "next_run_at": j.next_run_at.isoformat() if j.next_run_at else None, "last_run_at": j.last_run_at.isoformat() if j.last_run_at else None,
            "last_status": j.last_status, "last_run": _run_dict(last) if last else None,
            "created_at": j.created_at.isoformat() if j.created_at else None}


def _validate(body: JobIn, db: Session) -> None:
    if body.domain != "all" and not db.get(Domain, body.domain):
        raise HTTPException(422, "Unknown domain")
    for cid in body.capability_ids:
        c = db.get(Capability, cid)
        if not c:
            raise HTTPException(422, f"Unknown capability {cid}")
        if body.domain != "all" and c.domain != body.domain:
            raise HTTPException(422, f"Capability {cid} belongs to domain {c.domain}")
    if body.frequency == "once" and not body.schedule.get("run_at"):
        raise HTTPException(422, "A one-time job needs schedule.run_at")
    t = body.schedule.get("time", "08:00")
    try:
        hh, mm = t.split(":")[:2]
        assert 0 <= int(hh) < 24 and 0 <= int(mm) < 60
    except Exception:
        raise HTTPException(422, "schedule.time must be HH:MM")


def _apply(j: ScheduledJob, body: JobIn) -> None:
    for f in ("name", "description", "domain", "capability_ids", "scope", "lookback_days", "frequency", "schedule", "timezone",
              "output_format", "enabled"):
        setattr(j, f, getattr(body, f))
    j.recipients = [str(r) for r in body.recipients]


@router.get("/jobs")
def list_jobs(db: Session = Depends(get_db)):
    return [_job_dict(j, db) for j in db.scalars(select(ScheduledJob).order_by(ScheduledJob.created_at.desc()))]


@router.post("/jobs", status_code=201)
def create_job(body: JobIn, db: Session = Depends(get_db)):
    _validate(body, db)
    j = ScheduledJob()
    _apply(j, body)
    db.add(j)
    db.flush()
    sched.sync_job(j)
    db.commit()
    return _job_dict(j, db)


@router.get("/jobs/{job_id}")
def get_job(job_id: int, db: Session = Depends(get_db)):
    j = db.get(ScheduledJob, job_id)
    if not j:
        raise HTTPException(404, "Job not found")
    d = _job_dict(j, db)
    d["runs"] = [_run_dict(r) for r in db.scalars(select(JobRun).where(JobRun.job_id == job_id).order_by(JobRun.started_at.desc()).limit(50))]
    return d


@router.put("/jobs/{job_id}")
def update_job(job_id: int, body: JobIn, db: Session = Depends(get_db)):
    j = db.get(ScheduledJob, job_id)
    if not j:
        raise HTTPException(404, "Job not found")
    _validate(body, db)
    _apply(j, body)
    sched.sync_job(j)
    db.commit()
    return _job_dict(j, db)


@router.post("/jobs/{job_id}/toggle")
def toggle_job(job_id: int, db: Session = Depends(get_db)):
    j = db.get(ScheduledJob, job_id)
    if not j:
        raise HTTPException(404, "Job not found")
    j.enabled = not j.enabled
    sched.sync_job(j)
    db.commit()
    return _job_dict(j, db)


@router.delete("/jobs/{job_id}", status_code=204)
def delete_job(job_id: int, db: Session = Depends(get_db)):
    j = db.get(ScheduledJob, job_id)
    if j:
        sched.remove_job(job_id)
        db.delete(j)
        db.commit()


@router.post("/jobs/{job_id}/run", status_code=202)
def run_job_now(job_id: int, db: Session = Depends(get_db)):
    if not db.get(ScheduledJob, job_id):
        raise HTTPException(404, "Job not found")
    return {"run_id": sched.submit_run(job_id, trigger="manual")}


@router.get("/jobs/runs/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db)):
    r = db.get(JobRun, run_id)
    if not r:
        raise HTTPException(404, "Run not found")
    return _run_dict(r)


@router.post("/jobs/runs/{run_id}/retry", status_code=202)
def retry_run(run_id: int, db: Session = Depends(get_db)):
    r = db.get(JobRun, run_id)
    if not r:
        raise HTTPException(404, "Run not found")
    if r.status not in ("failed",):
        raise HTTPException(409, "Only failed runs can be retried")
    return {"run_id": sched.submit_run(r.job_id, trigger="retry", retry_of=run_id)}


# ----------------------------------------------------------------------------- email
def _email_dict(m: EmailMessage, body: bool = False) -> dict[str, Any]:
    d = {"id": m.id, "subject": m.subject, "recipients": m.recipients, "mode": m.mode, "status": m.status, "error": m.error,
         "job_id": m.job_id, "run_id": m.run_id, "investigation_id": m.investigation_id, "is_test": m.is_test,
         "created_at": m.created_at.isoformat()}
    if body:
        d.update(html_body=m.html_body, text_body=m.text_body)
    return d


@router.get("/email/outbox")
def outbox(limit: int = 100, db: Session = Depends(get_db)):
    return [_email_dict(m) for m in db.scalars(select(EmailMessage).order_by(EmailMessage.created_at.desc()).limit(min(limit, 500)))]


@router.get("/email/{email_id}")
def get_email(email_id: int, db: Session = Depends(get_db)):
    m = db.get(EmailMessage, email_id)
    if not m:
        raise HTTPException(404, "Email not found")
    return _email_dict(m, body=True)


@router.get("/email/{email_id}/preview", response_class=HTMLResponse)
def preview_email(email_id: int, db: Session = Depends(get_db)):
    m = db.get(EmailMessage, email_id)
    if not m:
        raise HTTPException(404, "Email not found")
    return HTMLResponse(m.html_body, headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:"})


@router.post("/email/test", status_code=201)
def send_test_email(body: TestEmailIn, db: Session = Depends(get_db)):
    sample = {"investigation_id": "test", "narrative": "**This is a test email** from SecForce. If you can read this, email delivery is configured correctly.",
              "insights": [{"rank": 1, "title": "Sample signal: email delivery check", "summary": "No analysis was run; this message verifies formatting and delivery.",
                            "severity": "low", "classification": "confirmed", "confidence": 1.0, "domain": "platform", "domain_name": "Platform",
                            "metrics": [{"label": "Recipients", "value": len(body.recipients), "format": "int"}], "evidence": {"row_count": 0},
                            "recommended_action": "No action required."}]}
    cfg = settings_service.get_section(db, "email")
    html, text = render_report(title="SecForce test email", job=None, result=sample, base_url=cfg.get("app_base_url", "http://localhost:5173"))
    m = EmailService(db).send(subject="[Security Intelligence] Test email", recipients=[str(r) for r in body.recipients], html=html,
                              text=text, is_test=True)
    return _email_dict(m)


@router.post("/jobs/{job_id}/preview-email")
def preview_job_email(job_id: int, db: Session = Depends(get_db)):
    """Render the email the job would send from its latest successful investigation (no sending)."""
    from chat_api.routers.agent import _insight_dict
    from secforce_shared.models import Insight, Investigation

    j = db.get(ScheduledJob, job_id)
    if not j:
        raise HTTPException(404, "Job not found")
    inv = db.scalar(select(Investigation).where(Investigation.job_id == job_id, Investigation.status.like("completed%")).order_by(Investigation.started_at.desc()))
    if not inv:
        raise HTTPException(409, "Run the job once to generate a preview")
    insights = [_insight_dict(x, db) for x in db.scalars(select(Insight).where(Insight.investigation_id == inv.id).order_by(Insight.priority_score.desc()))]
    cfg = settings_service.get_section(db, "email")
    html, _ = render_report(title=j.name, job={"name": j.name, "lookback_days": j.lookback_days},
                            result={"investigation_id": inv.id, "narrative": inv.summary, "insights": insights},
                            base_url=cfg.get("app_base_url", "http://localhost:5173"))
    return {"subject": f"[Security Intelligence] {j.name}", "html": html, "investigation_id": inv.id}
