from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.agents.llm import DEFAULT_MODELS, PROVIDERS, resolve_provider
from app.core.db import get_db
from app.data_access.providers import AVAILABLE_PROVIDERS
from app.scheduler.service import get_scheduler
from app.schemas import SettingsIn
from app.services import settings_service

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
def get_settings_all(db: Session = Depends(get_db)):
    sections = settings_service.get_all(db)
    provider, model = resolve_provider(sections["llm"])
    sch = get_scheduler()
    return {
        "sections": sections,
        "environment": settings_service.environment_status(),
        "llm_resolved": {"provider": provider, "model": model, "live": provider != "mock"},
        "llm_options": {"providers": PROVIDERS, "default_models": DEFAULT_MODELS},
        "data_providers": AVAILABLE_PROVIDERS,
        "scheduler": {"running": sch is not None and sch.running, "triggers": len(sch.get_jobs()) if sch else 0},
    }


@router.put("/{section}")
def update_section(section: str, body: SettingsIn, db: Session = Depends(get_db)):
    try:
        return settings_service.update_section(db, section, body.values)
    except KeyError:
        raise HTTPException(404, f"Unknown settings section '{section}'")
