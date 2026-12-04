"""Non-secret application settings stored in `app_settings`. Secrets stay in environment variables."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import AppSetting
from app.seed.load_domains import DEFAULT_SETTINGS

SECRET_KEYS = {"api_key", "password", "smtp_password", "secret", "token"}


def get_section(db: Session, key: str) -> dict[str, Any]:
    row = db.get(AppSetting, key)
    return {**DEFAULT_SETTINGS.get(key, {}), **((row.value if row else None) or {})}


def get_all(db: Session) -> dict[str, Any]:
    return {k: get_section(db, k) for k in DEFAULT_SETTINGS}


def update_section(db: Session, key: str, values: dict[str, Any]) -> dict[str, Any]:
    if key not in DEFAULT_SETTINGS:
        raise KeyError(key)
    clean = {k: v for k, v in values.items() if k not in SECRET_KEYS and k in DEFAULT_SETTINGS[key]}
    row = db.get(AppSetting, key)
    if row is None:
        row = AppSetting(key=key, value={**DEFAULT_SETTINGS[key], **clean})
        db.add(row)
    else:
        row.value = {**DEFAULT_SETTINGS[key], **(row.value or {}), **clean}
    db.commit()
    return get_section(db, key)


def environment_status() -> dict[str, Any]:
    """What is configured via environment, without revealing any value."""
    s = get_settings()
    return {
        "anthropic_api_key_configured": bool(s.anthropic_api_key),
        "openai_api_key_configured": bool(s.openai_api_key),
        "openrouter_api_key_configured": bool(s.openrouter_api_key),
        "smtp_password_configured": bool(s.smtp_password),
        "email_mode_env": s.email_mode,
        "database": _mask_url(s.database_url),
        "analytics_database": _mask_url(s.analytics_url),
        "environment": s.environment,
    }


def _mask_url(url: str) -> str:
    if "@" in url and "://" in url:
        scheme, rest = url.split("://", 1)
        creds, host = rest.rsplit("@", 1)
        user = creds.split(":", 1)[0]
        return f"{scheme}://{user}:***@{host}"
    return url
