"""HTTP client of the data service (the mcp-server project), used by the agent for everything that reads records.

The data service owns the query engine: the agent asks it, over its internal REST API, for dataset descriptions and
queries (as MCP clients do through its tools) and for its data requests and drill-downs (record selections, named records
in a question, relationship hops). A 400/404 answer is a refusal with a
reason (unknown field, policy restriction, ...); anything else means the service is unavailable.
"""
from __future__ import annotations

import datetime as dt
import decimal
import uuid
from typing import Any

import httpx

from secforce_shared.core.config import get_settings


class DataServiceRefused(ValueError):
    """kind: "permission" (the policy forbids it), "lookup" (something named does not exist) or None."""

    def __init__(self, message: str, kind: str | None = None) -> None:
        super().__init__(message)
        self.kind = kind


class DataServiceUnavailable(RuntimeError):
    pass


_override: Any = None


def use_client(client: Any) -> None:
    """Send calls through this client (tests pass a TestClient of the data service app); None restores the default."""
    global _override
    _override = client


def _request(method: str, path: str, *, role: str | None = None, params: dict[str, Any] | None = None, json: Any = None) -> Any:
    s = get_settings()
    headers = {"X-Internal-Token": s.internal_api_token}
    q = {k: v for k, v in {"role": role, **(params or {})}.items() if v is not None}
    try:
        if _override is not None:
            r = _override.request(method, path, params=q, json=json, headers=headers)
        else:
            with httpx.Client(base_url=s.data_service_url, timeout=s.data_service_timeout_seconds) as c:
                r = c.request(method, path, params=q, json=json, headers=headers)
    except httpx.HTTPError as e:
        raise DataServiceUnavailable(f"data service unreachable: {type(e).__name__}") from e
    if r.status_code in (400, 404):
        try:
            body = r.json()
            detail, kind = body.get("detail"), body.get("kind")
        except ValueError:
            detail, kind = r.text[:300], None
        raise DataServiceRefused(str(detail or f"HTTP {r.status_code}"), kind or ("lookup" if r.status_code == 404 else None))
    if r.status_code >= 400:
        raise DataServiceUnavailable(f"data service answered HTTP {r.status_code}")
    return r.json()


def describe_dataset(key: str, role: str | None = None, values: bool = True) -> dict[str, Any]:
    return _request("GET", f"/v1/datasets/{key}", role=role, params={"values": "true" if values else "false"})


def query_dataset(key: str, request: dict[str, Any], role: str | None = None) -> dict[str, Any]:
    return _request("POST", f"/v1/datasets/{key}/query", role=role, json={k: v for k, v in request.items() if k != "dataset"})


def select_records(spec: dict[str, Any], *, policy: dict[str, Any] | None = None, as_of: Any = None, role: str | None = None) -> dict[str, Any]:
    """Run a record selection. `policy` (the caller's effective policy) can only narrow what the role may read."""
    body = {"spec": spec, "policy": {k: v for k, v in (policy or {}).items() if k != "sources"},
            "as_of": as_of.isoformat() if hasattr(as_of, "isoformat") else as_of}
    return _request("POST", "/v1/records/select", role=role, json=body)


def find_anchors(text: str, candidates: dict[str, int]) -> dict[str, Any]:
    return _request("POST", "/v1/records/anchors", json={"text": text, "candidates": candidates})


def hop_ids(path: list[dict[str, Any]], ids: list[str]) -> dict[str, Any]:
    return _request("POST", "/v1/records/hops", json={"path": path, "ids": ids})


# ----------------------------------------------------------------------------- the agent's queries (data_access.remote)
def encode_params(params: dict[str, Any] | None) -> dict[str, Any]:
    """Bound parameters as JSON that keeps their types: a date stays a date for the database, not a string."""
    def enc(v: Any) -> Any:
        if isinstance(v, dt.datetime):
            return {"$type": "datetime", "value": v.isoformat()}
        if isinstance(v, dt.date):
            return {"$type": "date", "value": v.isoformat()}
        if isinstance(v, dt.time):
            return {"$type": "time", "value": v.isoformat()}
        if isinstance(v, dt.timedelta):
            return {"$type": "timedelta", "value": v.total_seconds()}
        if isinstance(v, decimal.Decimal):
            return {"$type": "decimal", "value": str(v)}
        if isinstance(v, uuid.UUID):
            return str(v)
        if isinstance(v, (list, tuple, set, frozenset)):
            return [enc(x) for x in v]
        return v
    return {str(k): enc(v) for k, v in (params or {}).items()}


def decode_params(params: dict[str, Any] | None) -> dict[str, Any]:
    def dec(v: Any) -> Any:
        if isinstance(v, dict) and "$type" in v:
            t, x = v["$type"], v.get("value")
            if t == "datetime":
                return dt.datetime.fromisoformat(x)
            if t == "date":
                return dt.date.fromisoformat(x)
            if t == "time":
                return dt.time.fromisoformat(x)
            if t == "timedelta":
                return dt.timedelta(seconds=float(x))
            if t == "decimal":
                return decimal.Decimal(x)
            raise ValueError(f"unknown parameter type {t!r}")
        if isinstance(v, list):
            return [dec(x) for x in v]
        return v
    return {k: dec(v) for k, v in (params or {}).items()}


def execute_sql(sql: str, params: dict[str, Any] | None = None, *, max_rows: int = 1000, timeout_ms: int = 15000,
                provider: str = "postgres", purpose: str = "") -> dict[str, Any]:
    """Run one validated read-only query in the data service (the agent's governed executor, remote)."""
    return _request("POST", "/v1/sql/execute", json={"sql": sql, "params": encode_params(params), "max_rows": int(max_rows),
                                                     "timeout_ms": int(timeout_ms), "provider": provider, "purpose": purpose})


def list_tables(schema: str, provider: str = "postgres") -> dict[str, list[dict[str, str]]]:
    return _request("GET", "/v1/sql/tables", params={"schema": schema, "provider": provider})["tables"]
