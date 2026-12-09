"""Application configuration.

All secrets come from environment variables (or a local .env file that is never committed).
Non-secret, user-editable settings live in the `app_settings` table (see services/settings_service.py).
"""
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

SHARED_DIR = Path(__file__).resolve().parents[2]  # shared/python in a checkout
REPO_DIR = SHARED_DIR.parents[1] if (SHARED_DIR.parents[1] / "docker-compose.yml").exists() else Path.cwd()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(REPO_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "SecForce"
    environment: str = "development"
    app_base_url: str = "http://localhost:5173"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Application metadata database (read/write).
    database_url: str = "postgresql+psycopg://secforce:secforce@localhost:5432/secforce"
    # Analytical database connection. Point this at a read-only role in production.
    analytics_database_url: str | None = None
    sample_data_schema: str = "secdata"

    # LLM provider keys — never stored in the DB, never returned by the API.
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    openrouter_api_key: str | None = None
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str | None = None  # used for OpenRouter when LLM_MODEL is not set
    llm_provider: str = "auto"  # auto | anthropic | openai | openrouter | mock
    llm_model: str | None = None

    # Email
    email_mode: str = "dev"  # dev | smtp
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_use_tls: bool = False
    email_from: str = "SecForce Intelligence <intel@secforce.local>"
    email_outbox_dir: str = str(REPO_DIR / "data" / "email_outbox")

    # Service-to-service: the chat API and admin API call the agent service; the agent reads metadata from the admin API.
    agent_api_url: str = "http://localhost:8003"
    admin_api_url: str = "http://localhost:8002"
    chat_api_url: str = "http://localhost:8001"
    # The data service (mcp-server project): dataset queries, metrics and last-resort SQL, over REST and MCP.
    data_service_url: str = "http://localhost:8004"
    data_service_timeout_seconds: float = 60.0
    # How the agent reads security data: "service" (every query goes to the data service, which validates and runs it;
    # the agent opens no analytics connection) or "direct" (its own read-only connection, for tools and fallbacks).
    agent_data_access: str = "service"
    # Shared secret for /internal/* endpoints (sent as X-Internal-Token). Empty disables the check (local development only).
    internal_api_token: str = ""
    # How long the agent caches metadata read from the admin API.
    metadata_cache_seconds: float = 5.0
    agent_timeout_seconds: float = 900.0

    # Scheduler
    scheduler_enabled: bool = True
    default_timezone: str = "UTC"

    # Execution limits (safe defaults, can be lowered in Settings UI)
    max_query_rows: int = Field(default=5000, ge=1)
    statement_timeout_ms: int = Field(default=15000, ge=100)

    @property
    def analytics_url(self) -> str:
        return self.analytics_database_url or self.database_url

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
