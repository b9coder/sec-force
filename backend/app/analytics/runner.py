"""Run a catalog capability through its playbook. Independent of LangGraph: the agent,
scheduler and catalog "Test" button all call this."""
from __future__ import annotations

import time
from datetime import date
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.analytics.context import AnalysisContext
from app.data_access.executor import QueryExecutor
from app.models import Capability, Playbook
from app.ontology.service import OntologyService
from app.playbooks.engine import PlaybookError, get_as_of, merge_params, run_playbook


def capability_to_dict(c: Capability) -> dict[str, Any]:
    return {
        "id": c.id, "name": c.name, "domain": c.domain, "description": c.description, "business_objective": c.business_objective,
        "required_entities": c.required_entities or [], "required_relationships": c.required_relationships or [],
        "required_attributes": c.required_attributes or [], "methodology": c.methodology, "time_windows": c.time_windows or [],
        "dimensions": c.dimensions or [], "detection_criteria": c.detection_criteria, "playbook_key": c.playbook_key,
        "parameters": c.parameters or {}, "expected_output": c.expected_output or {}, "recommended_actions": c.recommended_actions or [],
        "keywords": c.keywords or [], "example_questions": c.example_questions or [], "priority": c.priority, "status": c.status,
        "version": c.version, "default_severity": (c.parameters or {}).get("default_severity", "medium"),
        "last_test_status": c.last_test_status, "last_test_at": c.last_test_at.isoformat() if c.last_test_at else None,
        "last_test_summary": c.last_test_summary,
        "category": c.category, "required_metrics": c.required_metrics or [], "python_requirements": c.python_requirements or {},
        "evidence_requirements": c.evidence_requirements or [], "validation_criteria": c.validation_criteria or [],
        "follow_ups": c.follow_ups or [], "output_schema": c.output_schema, "owner": c.owner or "", "approval_status": c.approval_status,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


def playbook_to_dict(p: Playbook) -> dict[str, Any]:
    return {"key": p.key, "name": p.name, "domain": p.domain, "description": p.description, "instructions": p.instructions,
            "steps": p.steps or [], "parameters": p.parameters or {}, "version": p.version, "is_template": p.is_template,
            "owner": getattr(p, "owner", "") or "", "status": getattr(p, "status", "published") or "published",
            "updated_at": p.updated_at.isoformat() if p.updated_at else None}


def check_executable(cap: dict[str, Any], onto: OntologyService) -> list[str]:
    """Ontology-aware readiness check: inactive/missing relationships or entities block execution."""
    problems = []
    for ek in cap.get("required_entities") or []:
        if onto.entity(ek) is None:
            problems.append(f"required entity '{ek}' is not defined")
    for rk in cap.get("required_relationships") or []:
        rel = onto.relationship(rk)
        if rel is None:
            problems.append(f"required relationship '{rk}' is not defined")
        elif not rel.active:
            problems.append(f"required relationship '{rel.key}' is inactive")
        elif onto.active_implementation(rel) is None:
            problems.append(f"required relationship '{rel.key}' has no active implementation")
    return problems


def run_capability(db: Session, capability: Capability | dict[str, Any], *, executor: QueryExecutor | None = None,
                   ontology: OntologyService | None = None, llm: Any = None, overrides: dict[str, Any] | None = None,
                   scope_ids: list[str] | None = None, as_of: date | None = None, population: dict[str, Any] | None = None,
                   emit: Callable[[str, dict], None] | None = None,
                   playbook_override: dict[str, Any] | None = None) -> dict[str, Any]:
    cap = capability if isinstance(capability, dict) else capability_to_dict(capability)
    executor = executor or QueryExecutor(db)
    ontology = ontology or OntologyService(db)
    t0 = time.perf_counter()
    out: dict[str, Any] = {"capability_id": cap["id"], "capability_name": cap["name"], "domain": cap["domain"],
                           "status": "ok", "signals": [], "steps": [], "error": None, "message": None}
    problems = check_executable(cap, ontology)
    if problems:
        out.update(status="blocked", error="; ".join(problems))
        return out
    pb = db.get(Playbook, cap.get("playbook_key") or "") if playbook_override is None else None
    if pb is None and playbook_override is None:
        out.update(status="error", error=f"Playbook '{cap.get('playbook_key')}' not found")
        return out
    pbd = playbook_to_dict(pb) if pb is not None else {"parameters": {}, "steps": [], "name": playbook_override.get("name", "draft"), **playbook_override}
    params = merge_params(pbd, cap, overrides)
    ctx = AnalysisContext(capability=cap, params=params, as_of=as_of or get_as_of(executor), executor=executor,
                          ontology=ontology, llm=llm, scope_ids=scope_ids, emit=emit, population=population)
    ctx.values["subject_count"] = len(scope_ids or [])
    q0 = len(executor.log)
    try:
        run_playbook(pbd, ctx)
    except PlaybookError as e:
        out.update(status="error", error=str(e))
    out["steps"] = ctx.steps
    out["signals"] = ctx.signals
    out["message"] = ctx.stopped if not ctx.signals else None
    out["queries"] = executor.log[q0:]
    for s in out["signals"]:
        s["sql"] = [q for q in out["queries"] if q.get("status") == "ok"]
        s["data_sources"] = sorted({t for q in out["queries"] for t in q.get("tables", [])})
        s["playbook"] = {"key": pbd["key"], "name": pbd["name"], "steps": [{"name": st["name"], "type": st["type"], "status": st["status"]} for st in ctx.steps]}
        s["how_discovered"] = (f"Ran capability {cap['id']} '{cap['name']}' using playbook '{pbd['name']}' over "
                               f"{ctx.values.get('population_size', 'n/a')} {params.get('entity', 'entities')}; "
                               f"{ctx.values.get('flagged_count', 0)} met the detection criteria ({cap.get('detection_criteria')}).")
        if population and ctx.values.get("population_restricted"):
            n = population.get("row_count")
            s["how_discovered"] += (f" Every query was restricted to {population['label']}{f' ({n} records)' if n else ''},"
                                    " so counts, peer comparisons and trends are within that set only.")
            s["population"] = {"label": population["label"], "row_count": population.get("row_count"), "tables": sorted(population["tables"])}
        elif population:  # e.g. a posture diagnosis: needs the whole history and peers, so it is context for the set, not about it
            s["how_discovered"] += f" This analysis covers the full history and peers, not only {population['label']}; read it as context for that set."
            s["population"] = None
        s["as_of"] = str(ctx.as_of)
    out["duration_ms"] = int((time.perf_counter() - t0) * 1000)
    out["as_of"] = str(ctx.as_of)
    out["values"] = {k: v for k, v in ctx.values.items() if k in ("flagged_count", "population_size", "persistence", "completeness",
                                                                   "metric_versions", "query_versions", "sandbox_runs", "approvals")}
    out["playbook_version"] = pbd.get("version")
    return out
