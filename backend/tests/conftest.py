"""Test configuration.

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

AS_OF = date(2026, 12, 3)
BACKEND_DIR = Path(__file__).resolve().parents[1]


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

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    command.upgrade(cfg, "head")

    from app.seed.generate_sample_data import generate, load

    load(generate(42, AS_OF), os.environ["DATABASE_URL"])

    from app.core.db import SessionLocal
    from app.data_access.executor import invalidate_allowlist
    from app.seed.load_domains import load_all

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
def db(database):
    from app.core.db import SessionLocal

    s = SessionLocal()
    try:
        yield s
    finally:
        s.rollback()
        s.close()


@pytest.fixture(scope="session")
def client(database):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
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
