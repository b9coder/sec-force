"""FastAPI dependencies of the agent service."""
from __future__ import annotations

from collections.abc import Iterator

from fastapi import Header, HTTPException

from secforce_agent.metadata import AgentSession, AgentSessionLocal
from secforce_shared.core.config import get_settings


def get_db() -> Iterator[AgentSession]:
    db = AgentSessionLocal()
    try:
        yield db
    finally:
        db.close()


def require_internal(x_internal_token: str | None = Header(default=None)) -> None:
    """The agent service is internal: callers (chat API, admin API) send the shared token when one is configured."""
    token = get_settings().internal_api_token
    if token and x_internal_token != token:
        raise HTTPException(401, "missing or invalid X-Internal-Token")
