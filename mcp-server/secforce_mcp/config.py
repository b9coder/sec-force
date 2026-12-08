"""Settings, read from the environment once."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _flag(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None or v == "" else v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    agent_url: str = field(default_factory=lambda: os.environ.get("AGENT_API_URL", "http://localhost:8003").rstrip("/"))
    # the agent service is internal: this server sends the shared internal token
    internal_token: str = field(default_factory=lambda: os.environ.get("INTERNAL_API_TOKEN", ""))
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
    timeout_seconds: float = field(default_factory=lambda: float(os.environ.get("MCP_AGENT_TIMEOUT_SECONDS", "60")))
    catalog_ttl_seconds: float = field(default_factory=lambda: float(os.environ.get("MCP_CATALOG_TTL_SECONDS", "60")))


@lru_cache
def get_settings() -> Settings:
    return Settings()
