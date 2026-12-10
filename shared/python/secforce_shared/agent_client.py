"""HTTP client of the agent service, used by the chat API and the admin API.

Runs stream Server-Sent Events. `start_investigation` / `resume_investigation` relay every progress event to `emit`
(when given) and return the final result, so callers keep the in-process signatures they had before the split.
"""
from __future__ import annotations

import json
from contextlib import nullcontext
from typing import Any, Callable, Iterator

import httpx

from secforce_shared.core.config import get_settings

Emit = Callable[[str, dict], None]


class AgentError(RuntimeError):
    def __init__(self, message: str, status: int = 502, detail: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail if detail is not None else message


_override: httpx.Client | None = None


def use_client(client: httpx.Client | None) -> None:
    """Send agent calls through this client (tests pass a TestClient of the agent app to run it in-process)."""
    global _override
    _override = client


def _client(timeout: float | None = None):
    s = get_settings()
    if _override is not None:
        _override.headers["X-Internal-Token"] = s.internal_api_token
        return nullcontext(_override)
    t = s.agent_timeout_seconds if timeout is None else timeout
    return httpx.Client(base_url=s.agent_api_url, timeout=httpx.Timeout(t, connect=10.0), headers={"X-Internal-Token": s.internal_api_token})


def _raise_for(r: httpx.Response) -> None:
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except Exception:
            detail = r.text[:300]
        raise AgentError(f"agent service: {detail}", r.status_code, detail)


def _events(lines: Iterator[str]) -> Iterator[tuple[str, Any]]:
    event, data = "message", []
    for line in lines:
        if line == "":
            if data:
                raw = "\n".join(data)
                try:
                    yield event, json.loads(raw)
                except json.JSONDecodeError:
                    yield event, raw
            event, data = "message", []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())


def _run(path: str, body: dict[str, Any], emit: Emit | None) -> dict[str, Any]:
    result: dict[str, Any] | None = None
    try:
        with _client() as c, c.stream("POST", path, json=body) as r:
            if r.status_code >= 400:
                r.read()
                _raise_for(r)
            for event, data in _events(r.iter_lines()):
                if event == "result":
                    result = data
                elif event == "error":
                    raise AgentError((data or {}).get("message", "agent run failed") if isinstance(data, dict) else str(data))
                elif event == "done":
                    break
                elif emit is not None:
                    emit(event, data)
    except httpx.HTTPError as e:
        raise AgentError(f"agent service unreachable: {type(e).__name__}: {e}", 503) from e
    if result is None:
        raise AgentError("agent run ended without a result")
    return result


# ----------------------------------------------------------------------------- runs
def start_investigation(*, mode: str, question: str = "", initiated_by: str = "user", conversation_id: str | None = None,
                        job_id: int | None = None, domains: list[str] | None = None, capability_ids: list[str] | None = None,
                        lookback_days: int | None = None, scope_ids: list[str] | None = None, context: dict[str, Any] | None = None,
                        emit: Emit | None = None) -> dict[str, Any]:
    body = {"mode": mode, "question": question, "initiated_by": initiated_by, "conversation_id": conversation_id, "job_id": job_id,
            "domains": domains, "capability_ids": capability_ids, "lookback_days": lookback_days, "scope_ids": scope_ids, "context": context}
    return _run("/v1/investigations", body, emit)


def resume_investigation(investigation_id: str, approved: bool, emit: Emit | None = None, *, plan_id: str | None = None,
                         actor: str = "analyst", note: str = "") -> dict[str, Any]:
    return _run(f"/v1/investigations/{investigation_id}/resume", {"approved": approved, "plan_id": plan_id, "actor": actor, "note": note}, emit)


# ----------------------------------------------------------------------------- request / response calls
def call(method: str, path: str, *, json_body: Any = None, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None,
         timeout: float | None = None) -> Any:
    try:
        with _client(timeout) as c:
            r = c.request(method, path, json=json_body, params=params, headers=headers)
    except httpx.HTTPError as e:
        raise AgentError(f"agent service unreachable: {type(e).__name__}: {e}", 503) from e
    _raise_for(r)
    return r.json() if r.content else None


def describe() -> dict[str, Any]:
    return call("GET", "/v1/meta", timeout=20)


_meta_cache: dict[str, Any] = {}


def describe_cached() -> dict[str, Any]:
    """Step types, functions and graph never change while the agent runs: fetch them once."""
    if not _meta_cache:
        _meta_cache.update(describe())
    return _meta_cache


def run_capability(*, capability_id: str | None = None, capability: dict[str, Any] | None = None, overrides: dict[str, Any] | None = None,
                   playbook_override: dict[str, Any] | None = None, use_llm: bool = False, max_queries: int | None = None,
                   actions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return call("POST", "/v1/capabilities/run", json_body={"capability_id": capability_id, "capability": capability, "overrides": overrides,
                                                         "playbook_override": playbook_override, "use_llm": use_llm, "max_queries": max_queries,
                                                         "actions": actions})


def resolve_terms(text: str, extra: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    return call("POST", "/v1/glossary/resolve", json_body={"text": text, "extra": extra or []}, timeout=60)


def validate_code(code: str) -> list[str]:
    return call("POST", "/v1/sandbox/validate", json_body={"code": code}, timeout=30)["issues"]


def domain_expansion(content: str, previous: dict[str, Any] | None) -> list[str] | None:
    return call("POST", "/v1/domain-scope/expansion", json_body={"content": content, "previous": previous}, timeout=60)["add"]


def evaluate_context(item: dict[str, Any], *, question: str | None = None, limit: int = 10) -> dict[str, Any]:
    """Evaluate one security context definition (any version, drafts included) against the data, without publishing it."""
    return call("POST", "/v1/context/evaluate", json_body={"item": item, "question": question, "limit": limit}, timeout=120)


def retrieve_context(question: str, *, domains: list[str] | None = None, entities: list[str] | None = None) -> dict[str, Any]:
    """Which published security context the agent would use for a question, and why."""
    return call("POST", "/v1/context/retrieve", json_body={"question": question, "domains": domains, "entities": entities}, timeout=60)


def retrieve_metric(request: dict[str, Any]) -> dict[str, Any]:
    """A metric's value, breakdown, trend or raw records through the metric service."""
    return call("POST", "/v1/metrics/retrieve", json_body=request, timeout=120)


def describe_metric(key: str) -> dict[str, Any]:
    return call("GET", f"/v1/metrics/{key}", timeout=30)


# ----------------------------------------------------------------------------- signal investigation
def signal_detail(signal_id: str) -> dict[str, Any]:
    return call("GET", f"/v1/signals/{signal_id}")


def signal_records(signal_id: str, **params: Any) -> dict[str, Any]:
    return call("GET", f"/v1/signals/{signal_id}/records", params={k: v for k, v in params.items() if v is not None}, timeout=60)


def revalidate_signal(signal_id: str) -> dict[str, Any]:
    return call("POST", f"/v1/signals/{signal_id}/revalidate", timeout=120)


def conversation_branches(conversation_id: str) -> list[dict[str, Any]]:
    return call("GET", f"/v1/conversations/{conversation_id}/branches")
