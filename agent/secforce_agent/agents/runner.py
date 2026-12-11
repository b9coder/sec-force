"""Runs the investigation graph and persists everything needed for traceability.

Used by the chat API (streaming), the discovery API, the scheduler and tests.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable

from langgraph.types import Command
from sqlalchemy.orm import Session

from secforce_agent.agents.graphs.investigation import compiled_graph
from secforce_agent.agents.llm import LLMClient
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.models import Insight, Investigation, InvestigationStep
from secforce_shared.ontology.service import OntologyService
from secforce_shared import settings_service

from secforce_shared.serialize import safe as _safe  # noqa: E402,F401  (re-exported)

log = logging.getLogger(__name__)
Emit = Callable[[str, dict], None]


def _runtime(db: Session, emit: Emit | None) -> dict[str, Any]:
    limits = settings_service.get_section(db, "limits")
    llm_cfg = settings_service.get_section(db, "llm")
    return {
        "db": db,
        "executor": QueryExecutor(db, max_rows=int(limits.get("max_rows_per_query", 5000)),
                                  timeout_ms=int(limits.get("statement_timeout_ms", 15000)),
                                  max_queries=int(limits.get("max_queries_per_run", 80))),
        "ontology": OntologyService(db),
        "llm": LLMClient(llm_cfg),
        "llm_cfg": llm_cfg,
        "limits": limits,
        "agent_cfg": settings_service.get_section(db, "agent"),
        "emit": emit,
    }


def start_investigation(db: Session, *, mode: str, question: str = "", initiated_by: str = "user",
                        conversation_id: str | None = None, job_id: int | None = None, domains: list[str] | None = None,
                        capability_ids: list[str] | None = None, lookback_days: int | None = None,
                        scope_ids: list[str] | None = None, context: dict[str, Any] | None = None,
                        emit: Emit | None = None) -> dict[str, Any]:
    rt = _runtime(db, emit)
    pre_understanding = None
    if mode == "interactive" and not capability_ids:
        # a follow-up about a signal already in the conversation: a targeted, evidence-backed investigation in its branch
        from secforce_agent.investigation import runner as signal_investigation

        resolution = signal_investigation.route(db, question, context, conversation_id)
        if resolution:
            # naming something from a signal does not make the question about it: records and new analyses take the normal path
            from secforce_agent.investigation import follow_up

            try:
                decision = follow_up.decide(db, rt, question, resolution)
            except Exception:  # deciding must never block the question: the rules' resolution stands
                log.exception("Follow-up decision failed")
                decision = {"path": "signal", "resolution": resolution}
            if decision["path"] == "signal":
                return signal_investigation.run(db, rt, question=question, resolution=decision["resolution"], conversation_id=conversation_id,
                                                context=context, initiated_by=initiated_by)
            pre_understanding = decision.get("understanding")
            context = {**(context or {}), "follow_up": {k: decision.get(k) for k in ("kind", "why", "decided_by")},
                       "records_hint": decision.get("records_hint") or ""}
    inv = Investigation(mode=mode, question=question, initiated_by=initiated_by, conversation_id=conversation_id, job_id=job_id,
                        status="running", llm_provider=f"{rt['llm'].provider}:{rt['llm'].model}")
    db.add(inv)
    db.commit()
    if emit:
        emit("investigation", {"id": inv.id, "mode": mode, "llm": rt["llm"].describe()})
    state = {"mode": mode, "question": question, "requested_domains": domains or [], "requested_capabilities": capability_ids or [],
             "lookback_days": lookback_days, "scope_ids": scope_ids or None, "context": context or {}, "trace": [], "errors": [], "queries": []}
    if pre_understanding:
        state["pre_understanding"] = pre_understanding
    return _drive(db, inv, rt, state)


def resume_investigation(db: Session, investigation_id: str, approved: bool, emit: Emit | None = None, *, plan_id: str | None = None,
                         actor: str = "analyst", note: str = "") -> dict[str, Any]:
    """Continue an investigation paused at plan review. `plan_id` approves a revised plan instead of the original."""
    inv = db.get(Investigation, investigation_id)
    if inv is None or inv.status != "awaiting_approval":
        raise ValueError("Investigation is not awaiting approval")
    rt = _runtime(db, emit)
    inv.status = "running"
    db.commit()
    return _drive(db, inv, rt, Command(resume={"approved": approved, "plan_id": plan_id, "actor": actor, "note": note}))


def _drive(db: Session, inv: Investigation, rt: dict[str, Any], graph_input: Any) -> dict[str, Any]:
    graph = compiled_graph()
    config = {"configurable": {"thread_id": inv.id, "runtime": rt}, "recursion_limit": 50}
    t0 = time.perf_counter()
    interrupted = None
    try:
        for update in graph.stream(graph_input, config, stream_mode="updates"):
            if "__interrupt__" in update:
                intr = update["__interrupt__"]
                interrupted = intr[0].value if intr else {}
    except Exception as e:  # unexpected graph failure: persist what we know
        log.exception("Investigation %s failed", inv.id)
        inv.status = "failed"
        inv.errors = (inv.errors or []) + [f"{type(e).__name__}: {str(e)[:500]}"]
        inv.finished_at = datetime.now(timezone.utc)
        try:
            _fail_plans(db, inv.id, f"{type(e).__name__}: {str(e)[:300]}")
        except Exception:  # pragma: no cover - never mask the original failure
            log.exception("Could not mark plans of %s failed", inv.id)
        db.commit()
        if rt.get("emit"):
            rt["emit"]("error", {"message": str(e)[:300]})
        return {"investigation_id": inv.id, "status": "failed", "errors": inv.errors, "insights": []}
    state = graph.get_state(config).values
    _persist_steps(db, inv, state)
    if interrupted is not None:
        inv.status = "awaiting_approval"
        inv.plan = state.get("plan") or {}
        db.commit()
        if rt.get("emit"):
            rt["emit"]("approval_required", {"investigation_id": inv.id, **(interrupted or {})})
        return {"investigation_id": inv.id, "status": "awaiting_approval", "plan": state.get("plan"),
                "capabilities": [{"id": c["id"], "name": c["name"]} for c in state.get("capabilities", [])]}
    return _finalise(db, inv, state, int((time.perf_counter() - t0) * 1000))


def _fail_plans(db: Session, inv_id: str, error: str) -> None:
    from secforce_agent.agents import planning
    from secforce_shared.models import AnalysisPlan

    for p in db.query(AnalysisPlan).filter(AnalysisPlan.investigation_id == inv_id, AnalysisPlan.status.in_(("running", "approved"))):
        planning.transition(p, "failed", note=error)
        for st in p.steps:
            if st.status in ("pending", "running"):
                st.status = "failed" if st.status == "running" else "skipped"
                st.error = error if st.status == "failed" else None


def _persist_steps(db: Session, inv: Investigation, state: dict[str, Any]) -> None:
    db.query(InvestigationStep).filter(InvestigationStep.investigation_id == inv.id).delete()
    for i, rec in enumerate(state.get("trace", []), 1):
        db.add(InvestigationStep(investigation_id=inv.id, seq=i, node=rec["node"], title=rec["title"], summary=rec.get("summary", ""),
                                 details=_safe(rec.get("details", {})), status=rec.get("status", "ok"), duration_ms=rec.get("duration_ms", 0)))
    db.flush()


def _finalise(db: Session, inv: Investigation, state: dict[str, Any], ms: int) -> dict[str, Any]:
    insights_out = []
    for s in state.get("insights", []):
        row = Insight(investigation_id=inv.id, capability_id=s.get("capability_id"), domain=s.get("domain") or "unknown",
                      title=s["title"][:2000], summary=s.get("summary", ""), severity=s.get("severity", "medium"),
                      confidence=float(s.get("confidence", 0.5)), classification=s.get("classification", "potential"),
                      priority_score=float(s.get("priority", 0)), trend_direction=_trend_dir(s), payload=_safe(s),
                      root_investigation_id=inv.id)
        db.add(row)
        db.flush()
        insights_out.append({**s, "id": row.id, "investigation_id": inv.id})
    _evidence_packages(db, inv, state, insights_out)
    inv.domains = [d["key"] for d in state.get("domains", [])]
    inv.capabilities = [{"id": c["id"], "name": c["name"]} for c in state.get("capabilities", [])]
    inv.entities = [{"key": e["key"], "name": e["name"]} for e in state.get("entities", [])]
    inv.relationships = [r["key"] for r in state.get("relationships", [])]
    inv.queries = _safe(state.get("queries", []))
    inv.plan = _safe(state.get("plan") or {})
    inv.summary = state.get("narrative", "")
    inv.errors = list(inv.errors or []) + list(state.get("errors", []))
    inv.status = "completed" if not state.get("errors") else "completed_with_errors"
    if state.get("approved") is False:
        inv.status = "rejected"
    inv.finished_at = datetime.now(timezone.utc)
    inv.duration_ms = int((inv.finished_at - inv.started_at).total_seconds() * 1000) if inv.started_at else ms
    try:
        from secforce_agent.agents.trail import build_trail

        inv.trail = build_trail(state, insights=insights_out, db=db, investigation_id=inv.id)
    except Exception:  # the trail is a record of the run; never fail the answer because of it
        log.exception("Could not build the execution trail of %s", inv.id)
    db.commit()
    return {"investigation_id": inv.id, "status": inv.status, "narrative": state.get("narrative", ""), "insights": insights_out,
            "follow_ups": state.get("follow_ups", []), "adhoc": _safe(state.get("adhoc")),
            "domains": state.get("domains", []), "entities": state.get("entities", []), "relationships": state.get("relationships", []),
            "capabilities": [{"id": c["id"], "name": c["name"], "domain": c["domain"], "why": c.get("selection_reason"),
                              "complementary": bool(c.get("complementary"))} for c in state.get("capabilities", [])],
            "blocked_capabilities": state.get("blocked_capabilities", []), "plan": state.get("plan"), "errors": inv.errors,
            "duration_ms": inv.duration_ms, "data_sources": sorted({t for q in state.get("queries", []) for t in q.get("tables", [])}),
            "query_count": len(state.get("queries", [])), "views": _safe(state.get("views") or []), "focus": _safe(state.get("focus")),
            "analysis": _safe(state.get("analysis")),
            # domain-first context the next turn builds on: what was asked, in which domain scope, what was found
            "domain_scope": _safe(state.get("domain_scope")), "cross_domain_suggestions": _safe(state.get("cross_domain_suggestions") or []),
            "question": state.get("question"), "basis_focus": _safe((state.get("context") or {}).get("focus")),
            "findings": _safe([{"capability_id": i.get("capability_id"), "capability_name": i.get("capability_name"), "title": i.get("title"),
                                "domain": i.get("domain"), "entity_type": i.get("entity_type"),
                                "ids": [str(e["id"]) for e in i.get("affected_entities") or [] if e.get("id")][:50]}
                               for i in insights_out if i.get("classification") != "hypothesis"][:8]),
            "plan_view": _safe(_plan_view(db, state)), "has_trail": inv.trail is not None}


def _evidence_packages(db: Session, inv: Investigation, state: dict[str, Any], insights: list[dict[str, Any]]) -> None:
    """Every signal gets an evidence package, so it can be investigated, explained and re-checked later."""
    if not insights:
        return
    from secforce_agent.investigation import catalog, evidence

    onto = OntologyService(db)
    catalogs: dict[str, list[dict[str, Any]]] = {}
    for s in insights:
        try:
            with db.begin_nested():
                cat = catalogs.setdefault(s.get("domain") or "", catalog.metric_catalog(db, s.get("domain")))
                evidence.build_package(db, onto, s, investigation_id=inv.id, state=state, catalog=cat)
        except Exception:  # an evidence package is additive: never fail the answer because of it
            log.exception("Could not build the evidence package of signal %s", s.get("id"))
    db.flush()


def _plan_view(db: Session, state: dict[str, Any]) -> dict[str, Any] | None:
    """The analytical plan as the user sees it: domain scope, data sources, ordered steps with their status, and where Python ran."""
    from secforce_agent.agents import domain_scope
    from secforce_shared.models import AnalysisPlan

    scope = state.get("domain_scope") or (state.get("plan") or {}).get("domain_scope")
    plan_id = (state.get("analysis_plan") or {}).get("id")
    p = db.get(AnalysisPlan, plan_id) if plan_id else None
    pbs = {x["capability_id"]: x for x in state.get("playbooks") or []}
    steps = []
    if p is not None:
        for st in sorted(p.steps, key=lambda x: x.seq):
            ref = st.ref or {}
            sub = []
            if ref.get("kind") == "capability" and ref.get("key") in pbs:
                sub = [{"name": x["name"], "type": x["type"], "python": x["type"] in ("python", "stats", "sandbox")} for x in pbs[ref["key"]]["steps"]]
            steps.append({"id": st.step_id, "kind": st.kind, "title": st.title, "status": st.status, "duration_ms": st.duration_ms,
                          "python": st.kind == "python" or bool(ref.get("uses_python")) or any(x["python"] for x in sub), "steps": sub})
    elif (state.get("plan") or {}).get("kind") == "exploration":
        steps = [{"id": f"e{i}", "kind": "python" if x["type"] == "python" else x["type"], "title": x["name"], "status": "completed",
                  "python": x["type"] == "python", "steps": []} for i, x in enumerate(state["plan"].get("steps") or [], 1)]
    if not steps and not scope:
        return None
    sources = sorted({t for q in state.get("queries", []) for t in q.get("tables", [])})
    planned = sorted({e.get("source_table") for e in state.get("entities") or [] if e.get("source_table")})
    return {"plan_id": plan_id, "status": p.status if p is not None else None, "category": (state.get("request_class") or {}).get("category"),
            "domain_scope": scope, "scope_text": domain_scope.describe(scope), "data_sources": sources or planned,
            "steps": steps, "uses_python": any(x["python"] for x in steps),
            "python_note": "Python (pandas) runs inside the governed playbook engine and the secure sandbox; it only sees the query results above."}


def _trend_dir(s: dict[str, Any]) -> str | None:
    t = s.get("trend") or {}
    d = t.get("deterioration_pct")
    if d is None:
        return None
    return "worsening" if d > 0.05 else ("improving" if d < -0.05 else "stable")
