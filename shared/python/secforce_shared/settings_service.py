"""Non-secret application settings stored in `app_settings`. Secrets stay in environment variables."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from secforce_shared.core.config import get_settings
from secforce_shared.models import AppSetting

DEFAULT_SETTINGS: dict[str, dict[str, Any]] = {
    "llm": {"provider": "auto", "model": "", "temperature": 0.1, "enable_hypotheses": True, "enable_sql_generation": True},
    "limits": {"max_capabilities_per_run": 4, "max_complementary_per_run": 2, "discovery_max_capabilities": 12, "discovery_top_n": 10, "max_queries_per_run": 80,
               "max_rows_per_query": 5000, "statement_timeout_ms": 15000, "min_confidence": 0.3},
    "agent": {"require_plan_approval": False, "cross_domain_discovery": True, "max_relationship_hops": 3},
    "email": {"mode": "dev", "smtp_host": "localhost", "smtp_port": 1025, "smtp_use_tls": False, "smtp_username": "",
              "from_address": "SecForce Intelligence <intel@secforce.local>", "app_base_url": "http://localhost:5173"},
    "scheduler": {"enabled": True, "default_timezone": "UTC", "misfire_grace_seconds": 3600},
    "preferences": {"display_name": "Security Analyst", "default_domain": "all", "theme": "light"},
    # Agent Intelligence Studio governance. default_role applies when the caller sends no X-SecForce-Role header
    # (development without an identity provider); require_separate_approver enforces the four-eyes rule.
    "governance": {"default_role": "admin", "default_user": "local-admin", "require_separate_approver": False,
                   "enforce_publish_workflow": True},
    # Which kinds of managed knowledge the agent uses. Off: the agent ignores every item of that kind (the items stay in the
    # Studio, versioned and editable). Agent policies, output schemas and the ontology are guardrails and structure: always on.
    "knowledge": {"use_analytical_catalog": True, "use_business_glossary": True, "use_metric_registry": True,
                  "use_approved_queries": True, "use_security_context": True, "use_actions_catalog": True},
    # Prompt Library: how many featured prompts the landing page shows, and which tab a new conversation opens on.
    "prompts": {"featured_limit": 6, "default_tab": "featured"},
}

# registry kind -> its switch in the "knowledge" section
KNOWLEDGE_SWITCH = {"glossary_term": "use_business_glossary", "metric": "use_metric_registry", "query_template": "use_approved_queries",
                    "security_context": "use_security_context", "action": "use_actions_catalog"}


def knowledge_enabled(db: Session, kind: str) -> bool:
    """Whether the agent uses this kind of knowledge (registry kind, or "analytical_catalog")."""
    sec = get_section(db, "knowledge")
    return bool(sec.get("use_analytical_catalog" if kind == "analytical_catalog" else KNOWLEDGE_SWITCH.get(kind, ""), True))


SECRET_KEYS = {"api_key", "password", "smtp_password", "secret", "token"}


def get_section(db: Session, key: str) -> dict[str, Any]:
    from secforce_shared.metadata import source_of

    src = source_of(db)
    if src is not None:
        return {**DEFAULT_SETTINGS.get(key, {}), **(src.settings().get(key) or {})}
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
