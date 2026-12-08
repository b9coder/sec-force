"""The agent service's data API, as this server uses it. A 4xx answer is the agent refusing the request (its message
says why) and becomes a tool error; anything else is a failure of the service."""
from __future__ import annotations

from typing import Any

import httpx

from secforce_mcp.config import get_settings

_client: Any = None  # tests put an in-process client here


class Refused(Exception):
    """The agent refused the request: an unknown field, a policy restriction, SQL without a reason, ..."""


class Unavailable(Exception):
    pass


def use_client(client: Any) -> None:
    """Send requests through this client (an httpx.Client or a FastAPI TestClient); None restores the default."""
    global _client
    _client = client


def _http() -> Any:
    global _client
    if _client is None:
        s = get_settings()
        _client = httpx.Client(base_url=s.agent_url, timeout=s.timeout_seconds,
                               headers={"X-Internal-Token": s.internal_token} if s.internal_token else {})
    return _client


def _params(role: str | None, **extra: Any) -> dict[str, Any]:
    return {k: v for k, v in {"role": role, **extra}.items() if v is not None}


def _call(method: str, path: str, *, role: str | None = None, params: dict[str, Any] | None = None, json: Any = None) -> Any:
    try:
        r = _http().request(method, path, params=_params(role, **(params or {})), json=json)
    except httpx.HTTPError as e:
        raise Unavailable(f"the agent service is unreachable: {type(e).__name__}") from e
    if 400 <= r.status_code < 500 and r.status_code not in (401, 403):
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text[:300]
        raise Refused(str(detail or f"HTTP {r.status_code}"))
    if r.status_code >= 400:
        raise Unavailable(f"the agent service answered HTTP {r.status_code}")
    return r.json()


def datasets(role: str | None, detail: bool = False) -> list[dict[str, Any]]:
    return _call("GET", "/v1/datasets", role=role, params={"detail": "true" if detail else None})["datasets"]


def describe_dataset(key: str, role: str | None) -> dict[str, Any]:
    return _call("GET", f"/v1/datasets/{key}", role=role)


def query_dataset(key: str, request: dict[str, Any], role: str | None) -> dict[str, Any]:
    return _call("POST", f"/v1/datasets/{key}/query", role=role, json=request)


def metrics(domain: str | None = None) -> list[dict[str, Any]]:
    return _call("GET", "/v1/metrics", params={"domain": domain})["metrics"]


def describe_metric(key: str) -> dict[str, Any]:
    return _call("GET", f"/v1/metrics/{key}")


def retrieve_metric(request: dict[str, Any]) -> dict[str, Any]:
    return _call("POST", "/v1/metrics/retrieve", json=request)


def run_sql(sql: str, reason: str, role: str | None) -> dict[str, Any]:
    return _call("POST", "/v1/sql/run", role=role, json={"sql": sql, "reason": reason, "caller": "mcp"})
