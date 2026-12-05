"""SecForce Agent service: the investigation graph, analytics, playbooks and the Python sandbox behind one HTTP API.

Callers are the chat API (questions, plan approvals, scheduled jobs) and the admin API (capability, playbook and glossary
tests, evaluation runs). Every definition the agent uses (ontology, catalog, registry items, policies, settings) comes
from the admin API's metadata endpoints; the agent writes only its own run records to the shared database.

Long-running calls stream Server-Sent Events: every progress event of the run, then `result` (or `error`), then `done`.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
from collections.abc import Iterator
from typing import Any, Callable

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from secforce_agent.api import plans
from secforce_agent.api.deps import get_db, require_internal
from secforce_agent.metadata import AgentSessionLocal, MetadataUnavailable, get_source, meta
from secforce_shared.core.config import get_settings
from secforce_shared.core.db import get_db as shared_get_db
from secforce_shared.core.logging import configure_logging
from secforce_shared.metadata import MetaObj
from secforce_shared.serialize import safe

configure_logging()
log = logging.getLogger("secforce.agent")

app = FastAPI(title="SecForce Agent", version="1.0.0", description="Investigation graph, analytics, playbooks and sandbox",
              dependencies=[Depends(require_internal)])
# shared dependencies (e.g. the governance identity) read settings through the session: give them an agent session
app.dependency_overrides[shared_get_db] = get_db
app.include_router(plans.router)


@app.exception_handler(MetadataUnavailable)
async def metadata_down(request: Request, exc: MetadataUnavailable):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": f"Internal error: {type(exc).__name__}"})


# ----------------------------------------------------------------------------- streaming
def sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(safe(data), default=str)}\n\n"


def stream(work: Callable[[Callable[[str, dict], None]], dict[str, Any]]) -> StreamingResponse:
    """Run `work(emit)` in a worker thread and relay its events, then its result, as Server-Sent Events."""
    q: queue.Queue = queue.Queue()

    def runner() -> None:
        try:
            q.put(("result", work(lambda event, data: q.put((event, data)))))
        except Exception as e:
            log.exception("Agent run failed")
            q.put(("error", {"message": f"{type(e).__name__}: {str(e)[:300]}"}))
        finally:
            q.put(None)

    threading.Thread(target=runner, daemon=True).start()

    def gen() -> Iterator[str]:
        while True:
            try:
                item = q.get(timeout=15)
            except queue.Empty:
                yield ": keep-alive\n\n"
                continue
            if item is None:
                yield sse("done", {})
                break
            yield sse(*item)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ----------------------------------------------------------------------------- health & introspection
@app.get("/health")
def health():
    try:
        n = len(get_source().domains())
        return {"status": "ok", "metadata": "ok", "domains": n}
    except MetadataUnavailable as e:
        return JSONResponse(status_code=503, content={"status": "degraded", "metadata": str(e)[:200]})


@app.get("/v1/meta")
def describe():
    """What the agent supports: graph nodes, playbook step types, analytic functions, LLM providers, sensitivity levels."""
    from secforce_agent.agents.graphs.investigation import NODE_TITLES, mermaid
    from secforce_agent.agents.llm import DEFAULT_MODELS, PROVIDERS
    from secforce_agent.analytics.functions import list_functions
    from secforce_agent.playbooks.engine import STEP_TYPES
    from secforce_shared.studio.policies import SENSITIVITY

    return {"graph": {"nodes": [{"id": k, "title": v} for k, v in NODE_TITLES.items()], "mermaid": mermaid()},
            "step_types": STEP_TYPES, "functions": list_functions(), "sensitivity": SENSITIVITY,
            "llm": {"providers": PROVIDERS, "default_models": DEFAULT_MODELS}}


@app.get("/v1/llm")
def llm_status(db=Depends(get_db)):
    """The model the agent will use with the current settings, and which provider keys the agent has (never the keys)."""
    from secforce_agent.agents.llm import DEFAULT_MODELS, PROVIDERS, resolve_provider
    from secforce_shared import settings_service

    provider, model = resolve_provider(settings_service.get_section(db, "llm"))
    s = get_settings()
    return {"resolved": {"provider": provider, "model": model, "live": provider != "mock"},
            "options": {"providers": PROVIDERS, "default_models": DEFAULT_MODELS},
            "keys": {"anthropic_api_key_configured": bool(s.anthropic_api_key), "openai_api_key_configured": bool(s.openai_api_key),
                     "openrouter_api_key_configured": bool(s.openrouter_api_key)}}


# ----------------------------------------------------------------------------- investigations
class StartIn(BaseModel):
    mode: str = "interactive"
    question: str = ""
    initiated_by: str = "user"
    conversation_id: str | None = None
    job_id: int | None = None
    domains: list[str] | None = None
    capability_ids: list[str] | None = None
    lookback_days: int | None = None
    scope_ids: list[str] | None = None
    context: dict[str, Any] | None = None


class ResumeIn(BaseModel):
    approved: bool
    plan_id: str | None = None
    actor: str = "analyst"
    note: str = ""


@app.post("/v1/investigations")
def start(body: StartIn):
    from secforce_agent.agents.runner import start_investigation

    def work(emit):
        with AgentSessionLocal() as s:
            return start_investigation(s, emit=emit, **body.model_dump())

    return stream(work)


@app.post("/v1/investigations/{inv_id}/resume")
def resume(inv_id: str, body: ResumeIn):
    from secforce_agent.agents.runner import resume_investigation

    def work(emit):
        with AgentSessionLocal() as s:
            return resume_investigation(s, inv_id, body.approved, emit, plan_id=body.plan_id, actor=body.actor, note=body.note)

    return stream(work)


class ExpansionIn(BaseModel):
    content: str
    previous: dict[str, Any] | None = None


@app.post("/v1/domain-scope/expansion")
def expansion(body: ExpansionIn, db=Depends(get_db)):
    """Domains a follow-up message asks to add to the previous answer ("Expand this analysis to SOC")."""
    from secforce_agent.agents import domain_scope
    from secforce_shared.ontology.service import OntologyService

    doms = [{"key": d.key, "name": d.name} for d in meta(db).enabled_domains()]
    return {"add": domain_scope.expansion(OntologyService(db), doms, body.content, body.previous)}


# ----------------------------------------------------------------------------- capability / playbook / glossary tests
class RunCapabilityIn(BaseModel):
    capability_id: str | None = None
    capability: dict[str, Any] | None = Field(default=None, description="A capability definition (e.g. a draft revision) instead of an id")
    overrides: dict[str, Any] | None = None
    playbook_override: dict[str, Any] | None = None
    use_llm: bool = False
    scope_ids: list[str] | None = None
    max_queries: int | None = None


@app.post("/v1/capabilities/run")
def run_capability(body: RunCapabilityIn, db=Depends(get_db)):
    """Run one capability through its playbook against the sample data (catalog and Studio "Test" buttons)."""
    from secforce_agent.agents.llm import LLMClient
    from secforce_agent.analytics.runner import capability_to_dict, run_capability as run
    from secforce_shared import settings_service
    from secforce_shared.data_access.executor import QueryExecutor

    if body.capability is not None:
        cap = body.capability
    else:
        c = meta(db).capability(body.capability_id)
        if c is None:
            return JSONResponse(status_code=404, content={"detail": f"Capability '{body.capability_id}' not found"})
        cap = capability_to_dict(c)
    llm = LLMClient(settings_service.get_section(db, "llm")) if body.use_llm else None
    ex = QueryExecutor(db, max_queries=body.max_queries) if body.max_queries else None
    return safe(run(db, cap, executor=ex, llm=llm, overrides=body.overrides or None, scope_ids=body.scope_ids,
                    playbook_override=body.playbook_override))


class ResolveTermsIn(BaseModel):
    text: str
    extra: list[dict[str, Any]] = []


@app.post("/v1/glossary/resolve")
def resolve_terms(body: ResolveTermsIn, db=Depends(get_db)):
    """Glossary terms the planner recognises in a text; `extra` adds unpublished terms (a draft under test)."""
    from secforce_agent.agents.planning import resolve_terms as resolve

    return safe(resolve(db, body.text, extra=[MetaObj(x) for x in body.extra]))


class CodeIn(BaseModel):
    code: str
    allowed_modules: list[str] | None = None


@app.post("/v1/sandbox/validate")
def validate_code(body: CodeIn):
    from secforce_agent.sandbox import validate_code as check

    return {"issues": check(body.code, body.allowed_modules)}
