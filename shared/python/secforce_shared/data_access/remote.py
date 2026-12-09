"""The data service as a data provider: the agent's queries run there, not on a connection of its own.

The agent's governed executor (QueryExecutor on an agent session) validates a query as before, then hands it to this
provider, which sends it to the data service (POST /v1/sql/execute). The data service validates it again against its own
allowlist and runs it on its read-only analytics connection. Table listings for the allowlist come from there too
(GET /v1/sql/tables). Bound parameters keep their types on the way (dates, timestamps, decimals: see data_service_client).
"""
from __future__ import annotations

from typing import Any

from secforce_shared.data_access.providers import DataProvider, QueryResult
from secforce_shared.data_access.sql_validator import SQLValidationError


class DataServiceProvider(DataProvider):
    name = "data-service"
    dialect = "postgres"

    def __init__(self, provider: str = "postgres") -> None:
        self.provider = provider

    def execute(self, sql: str, params: dict[str, Any] | None = None, max_rows: int = 1000, timeout_ms: int = 15000) -> QueryResult:
        from secforce_shared import data_service_client as ds

        try:
            r = ds.execute_sql(sql, params or {}, max_rows=max_rows, timeout_ms=timeout_ms, provider=self.provider)
        except ds.DataServiceRefused as e:
            if e.kind == "rejected":
                raise SQLValidationError(str(e)) from None
            raise RuntimeError(str(e)) from None
        except ds.DataServiceUnavailable as e:
            raise RuntimeError(f"data service unavailable: {e}") from None
        return QueryResult(sql=r["sql"], columns=r["columns"], rows=r["rows"], row_count=r["row_count"], truncated=r["truncated"],
                           duration_ms=r["duration_ms"], provider=r.get("provider") or self.provider, params=r.get("params") or {})

    def list_tables(self, schema: str) -> dict[str, list[dict[str, str]]]:
        from secforce_shared import data_service_client as ds

        try:
            return ds.list_tables(schema, provider=self.provider)
        except (ds.DataServiceRefused, ds.DataServiceUnavailable) as e:
            raise RuntimeError(f"data service could not list tables: {e}") from None


_remote: dict[str, DataServiceProvider] = {}


def remote_provider(name: str = "postgres") -> DataServiceProvider:
    if name not in _remote:
        _remote[name] = DataServiceProvider(name)
    return _remote[name]
