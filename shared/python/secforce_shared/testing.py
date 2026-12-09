"""Shared pytest plugin for the SecForce projects (`pytest_plugins = ["secforce_shared.testing"]` in each conftest).

Unit tests need nothing. Integration tests (marked `integration`) run against a dedicated PostgreSQL
database (default `secforce_test`) that this file creates, migrates and seeds with the deterministic
sample data, so the development database is never touched.

Environment:
  TEST_PG_ADMIN_URL   admin connection used to (re)create the test DB
                      (default postgresql+psycopg://secforce:secforce@localhost:5432/postgres)
  TEST_DATABASE_NAME  default secforce_test
  TEST_REUSE_DB=1     keep an existing seeded test DB between runs (faster)
"""
from __future__ import annotations

import os
import tempfile
from datetime import date
from pathlib import Path

import pytest

ADMIN_URL = os.environ.get("TEST_PG_ADMIN_URL", "postgresql+psycopg://secforce:secforce@localhost:5432/postgres")
TEST_DB = os.environ.get("TEST_DATABASE_NAME", "secforce_test")
_base = ADMIN_URL.rsplit("/", 1)[0]
_host = _base.split("@", 1)[1]

# Must be set before the app (and its cached settings) is imported.
os.environ["DATABASE_URL"] = f"{_base}/{TEST_DB}"
os.environ["ANALYTICS_DATABASE_URL"] = os.environ.get("TEST_ANALYTICS_URL", f"postgresql+psycopg://secforce_reader:secforce_reader@{_host}/{TEST_DB}")
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["EMAIL_MODE"] = "dev"
os.environ["EMAIL_OUTBOX_DIR"] = tempfile.mkdtemp(prefix="secforce-outbox-")
os.environ["LLM_PROVIDER"] = "mock"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["OPENAI_API_KEY"] = ""
os.environ["OPENROUTER_API_KEY"] = ""
os.environ["INTERNAL_API_TOKEN"] = "test-internal-token"
os.environ["METADATA_CACHE_SECONDS"] = "0"  # tests change definitions and expect the agent to see them at once

AS_OF = date(2026, 12, 3)
SHARED_DIR = Path(__file__).resolve().parents[1]  # shared/python: alembic.ini and migrations


def _pg_available() -> bool:
    try:
        import psycopg

        with psycopg.connect(ADMIN_URL.replace("+psycopg", ""), connect_timeout=3):
            return True
    except Exception:
        return False


def _prepare_database() -> None:
    import psycopg
    from sqlalchemy import create_engine, text

    with psycopg.connect(ADMIN_URL.replace("+psycopg", ""), autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB,)).fetchone()
        if exists and os.environ.get("TEST_REUSE_DB") == "1":
            eng = create_engine(os.environ["DATABASE_URL"])
            with eng.connect() as c:
                seeded = c.execute(text("SELECT to_regclass('secdata.dataset_meta') IS NOT NULL")).scalar()
            eng.dispose()
            if seeded:
                return
        if exists:
            conn.execute(f'DROP DATABASE "{TEST_DB}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{TEST_DB}"')
        role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'secforce_reader'").fetchone()
        if not role:
            conn.execute("CREATE ROLE secforce_reader LOGIN PASSWORD 'secforce_reader'")
        conn.execute(f'GRANT CONNECT ON DATABASE "{TEST_DB}" TO secforce_reader')

    from alembic import command
    from alembic.config import Config

    cfg = Config(str(SHARED_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SHARED_DIR / "migrations"))
    command.upgrade(cfg, "head")

    from secforce_shared.seed.generate_sample_data import generate, load

    load(generate(42, AS_OF), os.environ["DATABASE_URL"])

    from secforce_shared.threat_intel.ingest import ingest

    ingest(os.environ["DATABASE_URL"], mode="snapshot")  # committed KEV/EPSS/NVD snapshot: deterministic

    from secforce_shared.core.db import SessionLocal
    from secforce_shared.data_access.executor import invalidate_allowlist
    from admin_api.seed.load_domains import load_all

    with SessionLocal() as s:
        load_all(s, force=True)
        s.commit()
    invalidate_allowlist()


@pytest.fixture(scope="session")
def database():
    if not _pg_available():
        pytest.skip("PostgreSQL is not reachable; integration tests skipped")
    _prepare_database()
    yield os.environ["DATABASE_URL"]


@pytest.fixture()
def admin_db(database):
    """A plain database session, as the admin and chat APIs use: metadata tables are readable and writable."""
    from secforce_shared.core.db import SessionLocal

    s = SessionLocal()
    try:
        yield s
    finally:
        s.rollback()
        s.close()


@pytest.fixture(scope="session")
def services(database):
    """The services wired in-process, as in production: the agent reads metadata from the admin API and records from the
    data service (mcp-server, when installed), and the chat and admin APIs call the agent service.
    Returns {"admin": app, "chat": app, "agent": app, "data": app or None}."""
    from fastapi.testclient import TestClient

    from admin_api.main import app as admin_app
    from chat_api.main import app as chat_app
    from secforce_agent.metadata import AdminApiMetadata, set_source
    from secforce_agent.service import app as agent_app
    from secforce_shared import agent_client

    admin_http = TestClient(admin_app)
    set_source(AdminApiMetadata(client=admin_http, ttl=0))
    agent_http = TestClient(agent_app)
    agent_client.use_client(agent_http)
    from secforce_shared import data_service_client

    try:
        from secforce_mcp.server import create_app as data_app_factory
    except ImportError:  # the data service project is not installed: the agent reads through a connection of its own
        data_app = None
        from secforce_shared.core.config import get_settings

        get_settings().agent_data_access = "direct"
    else:
        data_app = data_app_factory()
        data_service_client.use_client(TestClient(data_app))  # its REST API needs no lifespan (only /mcp does)
    yield {"admin": admin_app, "chat": chat_app, "agent": agent_app, "data": data_app}
    agent_client.use_client(None)
    data_service_client.use_client(None)


@pytest.fixture()
def agent_db(services):
    """A session of the agent service: metadata comes from the admin API and reading metadata tables directly fails."""
    from secforce_agent.metadata import AgentSessionLocal

    s = AgentSessionLocal()
    try:
        yield s
    finally:
        s.rollback()
        s.close()


# Paths the admin web server sends to the admin API; everything else under /api goes to the chat API.
# Keep in step with admin/web/nginx.conf and chat/web/nginx.conf.
ADMIN_PREFIXES = ("/api/domains", "/api/ontology", "/api/capabilities", "/api/playbooks", "/api/studio", "/api/knowledge-manager", "/api/evaluation",
                  "/api/explorer", "/api/settings", "/api/admin/", "/api/feedback", "/internal/metadata")


def gateway(chat_app, admin_app):
    """An ASGI app that routes like the web servers do, so one test client can drive both APIs."""

    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            return await chat_app(scope, receive, send)
        target = admin_app if scope.get("path", "").startswith(ADMIN_PREFIXES) else chat_app
        return await target(scope, receive, send)

    return app


@pytest.fixture(scope="session")
def client(services):
    from fastapi.testclient import TestClient

    with TestClient(gateway(services["chat"], services["admin"])) as c:
        yield c


def sse_events(response) -> list[tuple[str, object]]:
    """Parse a text/event-stream body into (event, data) tuples."""
    import json

    out = []
    for chunk in response.text.split("\n\n"):
        event, data = "message", []
        for line in chunk.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].strip())
        if data:
            try:
                out.append((event, json.loads("\n".join(data))))
            except json.JSONDecodeError:
                out.append((event, "\n".join(data)))
    return out
