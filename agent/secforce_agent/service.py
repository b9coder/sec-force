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
from fastapi.responses import JSONResponse, Response, StreamingResponse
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


class MetricRequestIn(BaseModel):
    """One metric retrieval: the metric, the output wanted, filters and paging (shared/studio/metric_service.py)."""

    metric: str
    version: int | None = None
    output: str = "value"  # value | breakdown | trend | raw
    filters: list[dict[str, Any]] | dict[str, Any] | None = None  # [{field, op, value}] or {field: value}
    dimension: str | None = None
    period: str | None = None  # day | week | month | quarter (trend)
    window_days: int | None = None
    as_of: str | None = None
    subject_ids: list[str] | None = None
    page: int | None = None
    page_size: int | None = None
    sort: str | None = None
    descending: bool | None = None
    spec: dict[str, Any] | None = None  # a draft definition under test (admin Studio); never used by agents


@app.post("/v1/metrics/retrieve")
def retrieve_metric(body: MetricRequestIn, db=Depends(get_db)):
    """Value, breakdown, trend or paginated raw records of a registered metric, from SQL, a REST API or an MCP server."""
    from secforce_shared.data_access.executor import QueryExecutor
    from secforce_shared.studio.metric_service import retrieve
    from secforce_shared.studio.metrics import MetricError

    req = body.model_dump(exclude={"spec"})
    try:
        return safe(retrieve(db, QueryExecutor(db, max_queries=20), req, spec_override=body.spec))
    except MetricError as e:
        return JSONResponse(status_code=400, content={"detail": str(e)})


# ----------------------------------------------------------------------------- signal investigation
@app.get("/v1/signals/{signal_id}")
def signal_detail(signal_id: str, db=Depends(get_db)):
    """A signal with its evidence package, parent, child signals and links to other signals."""
    from secforce_agent.investigation.runner import signal_detail as detail

    out = detail(db, signal_id)
    if out is None:
        return JSONResponse(status_code=404, content={"detail": "signal not found"})
    return safe(out)


@app.get("/v1/signals/{signal_id}/records")
def signal_records(signal_id: str, page: int = 1, page_size: int = 25, sort: str | None = None, descending: bool = False, ids: str | None = None,
                   db=Depends(get_db)):
    """The records behind a signal, fetched again through the governed metric service, a page at a time."""
    from secforce_agent.investigation import evidence
    from secforce_shared.data_access.executor import QueryExecutor
    from secforce_shared.studio.metrics import MetricError

    pkg = evidence.package_for(db, signal_id)
    if pkg is None:
        return JSONResponse(status_code=404, content={"detail": "this signal has no evidence package"})
    try:
        return safe(evidence.records(db, QueryExecutor(db, max_queries=10), pkg, ids=[i for i in (ids or "").split(",") if i] or None,
                                     page=page, page_size=min(max(page_size, 1), 200), sort=sort, descending=descending))
    except MetricError as e:
        return JSONResponse(status_code=400, content={"detail": str(e)})


@app.post("/v1/signals/{signal_id}/revalidate")
def signal_revalidate(signal_id: str, db=Depends(get_db)):
    """Re-run the detection behind a signal on its original window: reproduced, changed or unavailable."""
    from secforce_agent.agents.runner import _runtime
    from secforce_agent.investigation import evidence
    from secforce_shared.models import Insight

    pkg, ins = evidence.package_for(db, signal_id), db.get(Insight, signal_id)
    if pkg is None or ins is None:
        return JSONResponse(status_code=404, content={"detail": "signal or evidence package not found"})
    out = evidence.revalidate(db, _runtime(db, None), pkg, ins)
    db.commit()
    return safe(out)


@app.get("/v1/conversations/{conversation_id}/branches")
def conversation_branches(conversation_id: str, db=Depends(get_db)):
    """The investigation branches of a conversation: one per investigated signal, with its runs."""
    from secforce_agent.investigation.runner import branches

    return safe(branches(db, conversation_id))


@app.get("/v1/metrics/{key}")
def describe_metric(key: str, db=Depends(get_db)):
    """What can be asked of a published metric: outputs, dimensions, periods, filter parameters and its source."""
    from secforce_shared.studio import registry
    from secforce_shared.studio.metric_service import describe

    art = registry.published(db, "metric", key)
    if art is None:
        return JSONResponse(status_code=404, content={"detail": f"metric '{key}' has no published version"})
    return safe({"key": art.key, "version": art.version, "name": art.name, "definition": (art.spec or {}).get("definition"),
                 "unit": (art.spec or {}).get("unit"), **describe(art.spec or {})})


# ----------------------------------------------------------------------------- datasets and the MCP server
@app.get("/v1/datasets")
def list_datasets(role: str | None = None, db=Depends(get_db)):
    """The datasets (ontology entities) a role can query through the dataset query interface."""
    from secforce_agent.datasets import catalog
    from secforce_shared.ontology.service import OntologyService
    from secforce_shared.studio import policies

    return safe({"datasets": catalog.list_datasets(OntologyService(db), policies.effective_policy(db, role=role))})


@app.get("/v1/datasets/{key}")
def describe_dataset(key: str, role: str | None = None, db=Depends(get_db)):
    """A dataset's fields, operators, known values, referenced and related datasets, conditions, outputs and measures."""
    from secforce_agent.datasets import catalog
    from secforce_shared.data_access.executor import QueryExecutor
    from secforce_shared.ontology.service import OntologyService
    from secforce_shared.studio import policies

    try:
        return safe(catalog.describe(OntologyService(db), policies.effective_policy(db, role=role), key, QueryExecutor(db, max_queries=5)))
    except LookupError as e:
        return JSONResponse(status_code=404, content={"detail": str(e)})


@app.post("/v1/datasets/{key}/query")
def query_dataset(key: str, body: dict[str, Any], role: str | None = None, db=Depends(get_db)):
    """Records, a count, an aggregate or a pivot of a dataset, from typed parameters (datasets.query documents the request)."""
    from secforce_agent.datasets import query as dq
    from secforce_shared.data_access.asof import get_as_of
    from secforce_shared.data_access.executor import QueryExecutor
    from secforce_shared.ontology.service import OntologyService
    from secforce_shared.studio import policies

    ex = QueryExecutor(db, max_queries=40)
    try:
        return safe(dq.run(OntologyService(db), ex, {**body, "dataset": key}, policy=policies.effective_policy(db, role=role), as_of=get_as_of(ex)))
    except dq.DatasetQueryError as e:
        return JSONResponse(status_code=400, content={"detail": str(e)})


@app.post("/mcp")
async def mcp_endpoint(request: Request):
    """MCP over Streamable HTTP (JSON responses): governed dataset, metric and last-resort SQL tools. See secforce_agent.mcp_server."""
    from starlette.concurrency import run_in_threadpool

    from secforce_agent import mcp_server

    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(status_code=400, content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
    role = request.headers.get("x-secforce-role") or None

    def work() -> Any:
        db = AgentSessionLocal()
        try:
            srv = None
            msgs = body if isinstance(body, list) else [body]
            replies = []
            for m in msgs:
                if not isinstance(m, dict):
                    replies.append({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}})
                    continue
                if m.get("method") in ("tools/list", "tools/call") and srv is None:
                    srv = mcp_server.Server(db, role)
                r = mcp_server.handle(db, m, role, srv)
                if r is not None:
                    replies.append(r)
            return replies if isinstance(body, list) else (replies[0] if replies else None)
        finally:
            db.close()

    out = await run_in_threadpool(work)
    if out is None or out == []:
        return Response(status_code=202)
    return JSONResponse(content=safe(out))


@app.get("/mcp")
def mcp_stream_not_offered():
    """This server sends no server-initiated messages, so it offers no SSE stream (as the transport allows)."""
    return JSONResponse(status_code=405, content={"detail": "this MCP server answers POST requests only"})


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


# ----------------------------------------------------------------------------- security context
class ContextEvaluateIn(BaseModel):
    item: dict[str, Any]
    question: str | None = None
    limit: int = 10


@app.post("/v1/context/evaluate")
def context_evaluate(body: ContextEvaluateIn, db=Depends(get_db)):
    """Evaluate one security context definition (a draft under test, or any version) against the data.

    Classifications it depends on come from published definitions, except the item itself. Nothing is published or
    persisted: this is the Studio "Test" for security context.
    """
    from secforce_agent.context.evaluate import TRUE, ContextEvaluator
    from secforce_agent.context.items import ContextItem, published_items
    from secforce_agent.context.retrieval import retrieve
    from secforce_agent.playbooks.engine import get_as_of
    from secforce_shared import security_context as scm
    from secforce_shared.data_access.executor import QueryExecutor
    from secforce_shared.ontology.service import OntologyService

    item = ContextItem.from_artifact(body.item)
    pub = [i for i in published_items(db) if i.key != item.key and (not item.label or i.label != item.label)]
    items = pub + [item]
    ex = QueryExecutor(db, max_queries=40)
    onto = OntologyService(db)
    as_of = get_as_of(ex)
    metrics = {}
    if any(scm.rule_kind(r) in ("metric", "estate") for r in scm.iter_rules(item.conditions)) and item.entity in (None, "application"):
        from secforce_agent.exploration.applications import ApplicationRiskModel

        metrics["application"] = ApplicationRiskModel(ex, cross_domain=False).metrics
    ev = ContextEvaluator(ex, onto, items, as_of, metrics=metrics)
    out: dict[str, Any] = {"as_of": str(as_of), "entity": item.entity, "classification": item.label}
    if body.question:
        r = retrieve(items, body.question, domains=[item.domain] if item.domain else None, entities=None)
        out["retrieval"] = {"selected": item.key in r["why"], "why": r["why"].get(item.key, [])}
    if not item.conditions:
        return safe({**out, "ok": True, "summary": "No structured conditions: the agent uses this definition as guidance text.", "counts": None})
    res = ev.evaluate(item)
    out.update(counts=res.counts(), unavailable=res.unavailable, potential=len(res.potential_ids()), estate=res.estate,
               rules=[{"rule": t, "evaluable": s is not None, "true": int((s == TRUE).sum()) if s is not None else None} for t, s in res.rules])
    if res.values is None:
        return safe({**out, "ok": False, "summary": "Cannot be evaluated: " + "; ".join(res.unavailable)})
    e = onto.entity(item.entity) if item.entity else None
    frame = ev.frame(item.entity) if item.entity else None
    disp = e.display_attribute if e is not None else None
    sample = []
    for rid in res.ids(TRUE)[: max(1, min(body.limit, 50))]:
        name = frame.loc[rid, disp] if frame is not None and disp in frame.columns and rid in frame.index else rid
        sample.append({"id": rid, "name": str(name), "because": "; ".join(res.basis(rid))})
    c = res.counts()
    noun = (item.entity or "record").replace("_", " ")
    summary = f"{c['true']} of {c['total']} {noun} records meet it, {c['false']} do not, {c['unknown']} not determined"
    if res.estate:
        summary = f"Estate measure: top {res.estate['top_n']} share {res.estate['share']:.0%} -> {'holds' if res.estate['holds'] else 'does not hold'}"
    if res.unavailable:
        summary += "; missing data: " + "; ".join(res.unavailable)
    return safe({**out, "ok": True, "summary": summary, "matches": sample})


class ContextRetrieveIn(BaseModel):
    question: str
    domains: list[str] | None = None
    entities: list[str] | None = None


@app.post("/v1/context/retrieve")
def context_retrieve(body: ContextRetrieveIn, db=Depends(get_db)):
    """Which published security context the agent would select for a question, and why (admin preview)."""
    from secforce_agent.context.items import published_items
    from secforce_agent.context.retrieval import retrieve
    from secforce_agent.exploration import intent as explore_intent
    from secforce_shared.ontology.service import OntologyService

    onto = OntologyService(db)
    entities = body.entities
    domains = body.domains
    req = explore_intent.detect(body.question, {}, [], None)
    if entities is None:
        if req:
            entities = ["application", "vulnerability"]
        else:
            entities = [m.key for m in onto.resolve_terms(body.question)]
    if domains is None:
        domains = list(dict.fromkeys(e.domain for e in (onto.entity(k) for k in entities) if e is not None))
    items = published_items(db)
    r = retrieve(items, body.question, domains=domains, entities=entities, intent=req.action if req else None)
    return safe({"question": body.question, "domains": r["domains"], "entities": r["entities"], "considered": r["considered"],
                 "excluded_by_domain": r["excluded_by_domain"],
                 "selected": [{**i.brief(), "why": r["why"].get(i.key, [])} for i in r["items"]]})
