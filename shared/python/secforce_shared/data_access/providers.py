"""Data provider abstraction.

Analytical execution never talks to a database driver directly. It goes through a
`DataProvider`, so the platform can later read from Starburst/Trino, Snowflake, Elastic, etc.
"""
from __future__ import annotations

import datetime as dt
import decimal
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from secforce_shared.core.config import get_settings


@dataclass
class QueryResult:
    sql: str
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    duration_ms: int
    provider: str
    params: dict[str, Any] = field(default_factory=dict)

    def to_frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows, columns=self.columns)


def to_jsonable(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, float) and v != v:  # NaN
        return None
    return v


class DataProvider(ABC):
    name: str
    dialect: str = "postgres"

    @abstractmethod
    def execute(self, sql: str, params: dict[str, Any] | None = None, max_rows: int = 1000,
                timeout_ms: int = 15000) -> QueryResult: ...

    @abstractmethod
    def list_tables(self, schema: str) -> dict[str, list[dict[str, str]]]:
        """Return {schema.table: [{name, data_type}]} for the given schema."""


class PostgresProvider(DataProvider):
    name = "postgres"
    dialect = "postgres"

    def __init__(self, url: str) -> None:
        self.engine: Engine = create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)

    def execute(self, sql: str, params: dict[str, Any] | None = None, max_rows: int = 1000,
                timeout_ms: int = 15000) -> QueryResult:
        params = params or {}
        wrapped = f"SELECT * FROM (\n{sql.strip().rstrip(';')}\n) AS _secforce_q LIMIT {int(max_rows) + 1}"
        t0 = time.perf_counter()
        with self.engine.connect() as conn:
            with conn.begin():
                conn.execute(text("SET TRANSACTION READ ONLY"))
                conn.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))
                result = conn.execute(text(wrapped), params)
                cols = list(result.keys())
                raw = result.fetchall()
        truncated = len(raw) > max_rows
        raw = raw[:max_rows]
        rows = [{c: to_jsonable(v) for c, v in zip(cols, r)} for r in raw]
        return QueryResult(sql=sql, columns=cols, rows=rows, row_count=len(rows), truncated=truncated,
                           duration_ms=int((time.perf_counter() - t0) * 1000), provider=self.name,
                           params={k: to_jsonable(v) if not isinstance(v, (list, tuple)) else list(v)[:50] for k, v in params.items()})

    def list_tables(self, schema: str) -> dict[str, list[dict[str, str]]]:
        q = text("""SELECT table_name, column_name, data_type FROM information_schema.columns
                    WHERE table_schema = :s ORDER BY table_name, ordinal_position""")
        out: dict[str, list[dict[str, str]]] = {}
        with self.engine.connect() as conn:
            for t, c, d in conn.execute(q, {"s": schema}):
                out.setdefault(f"{schema}.{t}", []).append({"name": c, "data_type": d})
        return out


class UnconfiguredProvider(DataProvider):
    """Placeholder for enterprise platforms (Starburst, Snowflake, Elastic).

    Implement `execute` and `list_tables` with the platform's client and register it in
    `get_provider` to enable it. Kept here so the integration point is explicit.
    """

    def __init__(self, name: str, dialect: str) -> None:
        self.name, self.dialect = name, dialect

    def execute(self, sql, params=None, max_rows=1000, timeout_ms=15000) -> QueryResult:
        raise NotImplementedError(f"Data provider '{self.name}' is not configured in this deployment")

    def list_tables(self, schema: str):
        return {}


_providers: dict[str, DataProvider] = {}


def get_provider(name: str = "postgres") -> DataProvider:
    if name not in _providers:
        if name == "postgres":
            _providers[name] = PostgresProvider(get_settings().analytics_url)
        elif name in ("starburst", "trino"):
            _providers[name] = UnconfiguredProvider(name, "trino")
        elif name == "snowflake":
            _providers[name] = UnconfiguredProvider(name, "snowflake")
        elif name == "elastic":
            _providers[name] = UnconfiguredProvider(name, "elasticsearch")
        else:
            raise KeyError(f"Unknown data provider: {name}")
    return _providers[name]


AVAILABLE_PROVIDERS = [
    {"name": "postgres", "label": "PostgreSQL", "configured": True},
    {"name": "starburst", "label": "Starburst / Trino", "configured": False},
    {"name": "snowflake", "label": "Snowflake", "configured": False},
    {"name": "elastic", "label": "Elastic", "configured": False},
]
