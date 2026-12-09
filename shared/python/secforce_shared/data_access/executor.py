"""Governed query execution: allowlist resolution + validation + provider execution.

On an agent session (one whose metadata comes from the admin API) the provider is the data service: the agent validates
and logs as before, but the query runs there (data_access.remote). AGENT_DATA_ACCESS=direct restores a connection of its own.
"""
from __future__ import annotations

import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared.core.config import get_settings
from secforce_shared.data_access.providers import QueryResult, get_provider
from secforce_shared.data_access.sql_validator import SQLValidationError, ValidationResult, validate_sql
from secforce_shared.metadata import source_of
from secforce_shared.models import DataTable

_cache: dict[str, Any] = {"at": 0.0, "allowlist": None, "columns": None}
_remote_cache: dict[str, Any] = {"at": 0.0, "allowlist": None, "columns": None}
CACHE_SECONDS = 30


def invalidate_allowlist() -> None:
    _cache["at"] = 0.0
    _remote_cache["at"] = 0.0


def through_data_service(db: Any) -> bool:
    """Whether queries of this session run in the data service: agent sessions do, unless AGENT_DATA_ACCESS=direct."""
    return source_of(db) is not None and get_settings().agent_data_access != "direct"


def _provider(name: str, remote: bool) -> Any:
    if remote:
        from secforce_shared.data_access.remote import remote_provider

        return remote_provider(name)
    return get_provider(name)


def physical_columns(provider: str = "postgres", remote: bool = False) -> dict[str, list[dict[str, str]]]:
    s = get_settings()
    cache = _remote_cache if remote else _cache
    now = time.time()
    if cache["columns"] is None or now - cache["at"] > CACHE_SECONDS:
        cache["columns"] = _provider(provider, remote).list_tables(s.sample_data_schema)
    return cache["columns"]


def get_allowlist(db: Session) -> dict[str, set[str]]:
    remote = through_data_service(db)
    cache = _remote_cache if remote else _cache
    now = time.time()
    if cache["allowlist"] is not None and now - cache["at"] <= CACHE_SECONDS:
        return cache["allowlist"]
    cols = physical_columns(remote=remote)
    src = source_of(db)
    if src is not None:
        registered = [t for t in src.data_tables() if t.enabled]
    else:
        registered = db.scalars(select(DataTable).where(DataTable.enabled.is_(True))).all()
    allow = {}
    for t in registered:
        name = t.table_name.lower()
        if name in cols:
            allow[name] = {c["name"].lower() for c in cols[name]}
    cache["allowlist"] = allow
    cache["at"] = now
    return allow


class QueryExecutor:
    """Validates and executes analytical SQL; keeps a log of what ran for evidence/trace."""

    def __init__(self, db: Session, max_rows: int | None = None, timeout_ms: int | None = None,
                 max_queries: int | None = None) -> None:
        s = get_settings()
        self.db = db
        self.max_rows = max_rows or s.max_query_rows
        self.timeout_ms = timeout_ms or s.statement_timeout_ms
        self.max_queries = max_queries
        self.remote = through_data_service(db)
        self.log: list[dict[str, Any]] = []

    def validate(self, sql: str) -> ValidationResult:
        return validate_sql(sql, get_allowlist(self.db), get_settings().sample_data_schema)

    def run(self, sql: str, params: dict[str, Any] | None = None, *, purpose: str = "", provider: str = "postgres",
            max_rows: int | None = None) -> QueryResult:
        if self.max_queries is not None and len(self.log) >= self.max_queries:
            raise SQLValidationError(f"Query budget exhausted ({self.max_queries} queries)")
        v = self.validate(sql)
        entry: dict[str, Any] = {"purpose": purpose, "sql": v.sql, "tables": v.tables, "params": _short(params)}
        if self.remote:
            entry["via"] = "data service"
        if not v.ok:
            entry.update(status="rejected", errors=v.errors)
            self.log.append(entry)
            raise SQLValidationError("; ".join(v.errors))
        try:
            res = _provider(provider, self.remote).execute(v.sql, params, max_rows=max_rows or self.max_rows, timeout_ms=self.timeout_ms)
        except Exception as e:  # surface DB errors as structured log entries
            entry.update(status="error", errors=[str(e).splitlines()[0][:300]])
            self.log.append(entry)
            raise
        entry.update(status="ok", rows=res.row_count, duration_ms=res.duration_ms, truncated=res.truncated)
        self.log.append(entry)
        return res


def _short(params: dict[str, Any] | None) -> dict[str, Any]:
    out = {}
    for k, v in (params or {}).items():
        if isinstance(v, (list, tuple)):
            out[k] = list(v)[:20] + (["…"] if len(v) > 20 else [])
        else:
            out[k] = str(v) if not isinstance(v, (int, float, bool, type(None))) else v
    return out
