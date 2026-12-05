from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

import httpx

from secforce_shared import agent_client
from secforce_shared.agent_client import AgentError
from secforce_shared.core.config import get_settings
from secforce_shared.core.db import get_db
from secforce_shared.data_access.providers import AVAILABLE_PROVIDERS
from secforce_shared.schemas import SettingsIn
from secforce_shared import settings_service

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
def get_settings_all(db: Session = Depends(get_db)):
    sections = settings_service.get_all(db)
    env = settings_service.environment_status()
    try:  # the agent service holds the LLM keys and resolves the provider
        llm = agent_client.call("GET", "/v1/llm", timeout=10)
        env.update(llm["keys"])
        llm_resolved, llm_options = llm["resolved"], llm["options"]
    except AgentError as e:
        llm_resolved, llm_options = {"provider": "unknown", "model": "", "live": False, "error": str(e)[:200]}, {"providers": [], "default_models": {}}
    return {
        "sections": sections,
        "environment": env,
        "llm_resolved": llm_resolved,
        "llm_options": llm_options,
        "data_providers": AVAILABLE_PROVIDERS,
        "scheduler": _scheduler_status(),
    }


def _scheduler_status() -> dict:
    """The scheduler runs in the chat API (scheduled jobs are a chat feature)."""
    s = get_settings()
    try:
        r = httpx.get(f"{s.chat_api_url}/internal/scheduler", headers={"X-Internal-Token": s.internal_api_token}, timeout=3)
        return r.json() if r.status_code == 200 else {"running": False, "triggers": 0, "error": f"chat API returned {r.status_code}"}
    except httpx.HTTPError as e:
        return {"running": False, "triggers": 0, "error": f"chat API unreachable: {type(e).__name__}"}


@router.put("/{section}")
def update_section(section: str, body: SettingsIn, db: Session = Depends(get_db)):
    try:
        return settings_service.update_section(db, section, body.values)
    except KeyError:
        raise HTTPException(404, f"Unknown settings section '{section}'")
