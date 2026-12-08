"""Settings of the MCP side, read from the environment once. Database URLs and INTERNAL_API_TOKEN come from
secforce_shared's settings (DATABASE_URL, ANALYTICS_DATABASE_URL), like every other service."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _flag(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None or v == "" else v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    # MCP clients authenticate with `Authorization: Bearer <MCP_API_TOKEN>`; empty turns the check off (local only)
    api_token: str = field(default_factory=lambda: os.environ.get("MCP_API_TOKEN", ""))
    host: str = field(default_factory=lambda: os.environ.get("MCP_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.environ.get("MCP_PORT", "8004")))
    # Host headers accepted (DNS rebinding protection); "*" accepts any
    allowed_hosts: tuple[str, ...] = field(default_factory=lambda: tuple(
        h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "localhost:*,127.0.0.1:*,[::1]:*,mcp-server:*").split(",") if h.strip()))
    sql_tool: bool = field(default_factory=lambda: _flag("MCP_SQL_TOOL", True))
    per_dataset_tools: bool = field(default_factory=lambda: _flag("MCP_PER_DATASET_TOOLS", True))
    default_role: str | None = field(default_factory=lambda: os.environ.get("MCP_DEFAULT_ROLE") or None)
    catalog_ttl_seconds: float = field(default_factory=lambda: float(os.environ.get("MCP_CATALOG_TTL_SECONDS", "60")))


@lru_cache
def get_settings() -> Settings:
    return Settings()
