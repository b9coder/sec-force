"""Run a catalog capability through its playbook. Independent of LangGraph: the agent,
scheduler and catalog "Test" button all call this."""
from __future__ import annotations

import time
from datetime import date
from typing import Any, Callable

from sqlalchemy.orm import Session

from secforce_agent.analytics.context import AnalysisContext
from secforce_shared.data_access.executor import QueryExecutor
from secforce_agent.metadata import meta
from secforce_shared.ontology.service import OntologyService
from secforce_agent.playbooks.engine import PlaybookError, get_as_of, merge_params, run_playbook


from secforce_shared.catalog import capability_to_dict, check_executable, playbook_to_dict  # noqa: E402,F401



def run_capability(db: Session, capability: Any, *, executor: QueryExecutor | None = None,
                   ontology: OntologyService | None = None, llm: Any = None, overrides: dict[str, Any] | None = None,
                   scope_ids: list[str] | None = None, as_of: date | None = None, population: dict[str, Any] | None = None,
                   emit: Callable[[str, dict], None] | None = None,
                   playbook_override: dict[str, Any] | None = None, actions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """`actions`: the action definitions to propose from (a draft under test); by default the published Actions Catalog."""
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
    pb = meta(db).playbook(cap.get("playbook_key")) if playbook_override is None else None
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
        s["analytics_type"] = cap.get("analytics_type") or "descriptive"
        s["analytics_perspectives"] = cap.get("analytics_perspectives") or [s["analytics_type"]]
    if out["signals"]:
        # KEV and EPSS enrich the signals; they are not signals of their own
        from secforce_agent.analytics.threat_intel import enrich_signals

        tq = enrich_signals(out["signals"], cap, executor, ctx.as_of, population if ctx.values.get("population_restricted") else None)
        if tq:
            out["queries"] = out["queries"] + tq
            ok = [q for q in tq if q.get("status") == "ok"]
            for s in out["signals"]:
                if s.get("threat_intel"):
                    s["sql"] = s["sql"] + ok
                    s["data_sources"] = sorted(set(s["data_sources"]) | {t for q in ok for t in q.get("tables", [])})
    if out["signals"]:
        # governed actions from the Actions Catalog for the outcomes the signals show (proposals only)
        from secforce_agent.analytics import actions as action_catalog

        action_catalog.propose(out["signals"], cap, actions if actions is not None else action_catalog.published_actions(db))
    out["duration_ms"] = int((time.perf_counter() - t0) * 1000)
    out["as_of"] = str(ctx.as_of)
    out["values"] = {k: v for k, v in ctx.values.items() if k in ("flagged_count", "population_size", "persistence", "completeness",
                                                                   "metric_versions", "query_versions", "sandbox_runs", "approvals",
                                                                   "prediction_validated", "prediction_meta", "covered_share")}
    out["playbook_version"] = pbd.get("version")
    return out
