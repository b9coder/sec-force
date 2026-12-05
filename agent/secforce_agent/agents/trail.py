"""The execution trail: one ordered record of how the agent answered a question.

It joins what the run already records (the node trace, every governed query, the playbook steps of each capability,
sandbox executions, signals and the final answer) into stages a person reads top to bottom:

    understand -> domain -> context -> capabilities -> plan -> execute -> signals -> output

Every SQL statement sits under the node or playbook step that ran it, every Python step names the registered function
it called with its resolved arguments, and the source of each function used is included once, so the trail shows the
code that actually ran. It is built once, when the investigation finishes, and stored on the investigation.
"""
from __future__ import annotations

import inspect
import textwrap
from typing import Any

from secforce_shared.serialize import safe

STAGES: list[tuple[str, str, str, list[str]]] = [
    ("understand", "Understand the question", "What was asked, the request type and its complexity.",
     ["understand", "classify_request"]),
    ("domain", "Identify the domain", "Which InfoSec domain the question belongs to, and why.", ["identify_domain"]),
    ("context", "Resolve business context", "Glossary terms, registered metrics, ontology entities, relationships and security context.",
     ["resolve_business_context", "resolve_entities", "discover_relationships", "resolve_security_context"]),
    ("capabilities", "Select analytical capabilities", "Which catalog capabilities and playbooks apply, which were set aside, and the policy limits.",
     ["select_capabilities", "refine_capabilities", "validate_policies", "retrieve_playbooks"]),
    ("plan", "Build and approve the plan", "The ordered analysis plan, its query budget and its approval.",
     ["build_plan", "plan_analysis", "review_plan", "approve_plan"]),
    ("execute", "Execute queries and Python", "Each capability's playbook steps, with the SQL and the Python that ran.",
     ["execute_playbooks", "orchestrate_analysis", "ad_hoc_query", "explore"]),
    ("signals", "Identify and validate signals", "Detection criteria applied, baseline comparison, validation and ranking.",
     ["compare_baselines", "discover_patterns", "validate_signals", "diagnose", "investigate_further", "score_and_prioritize"]),
    ("output", "Produce the answer", "The narrative, findings, evidence and lineage returned to the user.",
     ["generate_findings", "assemble_evidence", "respond"]),
]
_STAGE_OF = {n: key for key, _, _, nodes in STAGES for n in nodes}
_QUERY_STEPS = ("sql", "query", "metric")
_RANK = {"error": 3, "failed": 3, "warning": 2}  # a skipped step (not needed for this request) does not mark its stage


def compact(value: Any, *, items: int = 5, text: int = 600, depth: int = 4) -> Any:
    """A readable excerpt of a step output: short lists, short strings, bounded depth."""
    if depth <= 0:
        return "…"
    if isinstance(value, dict):
        return {str(k): compact(v, items=items, text=text, depth=depth - 1) for k, v in list(value.items())[:30]}
    if isinstance(value, (list, tuple)):
        out = [compact(v, items=items, text=text, depth=depth - 1) for v in list(value)[:items]]
        if len(value) > items:
            out.append(f"… {len(value) - items} more")
        return out
    if isinstance(value, str) and len(value) > text:
        return value[:text] + "…"
    return value


_MODEL_METHODS = {"compute": "_metrics", "rank": "scores", "drilldown": "profile", "compare": "compare"}


def _registered(name: str) -> dict[str, Any] | None:
    """A registered analytic function, or a method of the application risk model that exploration answers run."""
    if name.startswith("ApplicationRiskModel."):
        from secforce_agent.exploration.applications import ApplicationRiskModel

        fn = getattr(ApplicationRiskModel, name.split(".", 1)[1], None)
        return {"fn": fn, "description": "Application risk model (pandas), used to rank, profile and compare applications", "kind": "python"} if fn else None
    from secforce_agent.analytics.functions import FUNCTIONS

    return FUNCTIONS.get(name)


def _function_sources(names: set[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name in sorted(n for n in names if n):
        meta = _registered(name)
        if not meta:
            continue
        try:
            src = textwrap.dedent(inspect.getsource(meta["fn"]))
        except (OSError, TypeError):
            src = ""
        out[name] = {"name": name.split(".")[-1] if "." in name else name, "description": meta.get("description", ""), "kind": meta.get("kind", "python"),
                     "module": getattr(meta["fn"], "__module__", ""), "source": src[:12000]}
    return out


def _sandbox_runs(db: Any, investigation_id: str | None) -> list[dict[str, Any]]:
    if db is None or not investigation_id:
        return []
    from sqlalchemy import select

    from secforce_shared.models import SandboxExecution

    rows = db.scalars(select(SandboxExecution).where(SandboxExecution.investigation_id == investigation_id).order_by(SandboxExecution.created_at))
    return [{"id": r.id, "purpose": r.purpose, "code_origin": r.code_origin, "code": r.code, "backend": r.backend, "status": r.status,
             "duration_ms": r.duration_ms, "error": r.error, "input_summary": compact(r.input_summary), "result": compact(r.result),
             "stdout": (r.stdout or "")[-2000:]} for r in rows]


def _capability_runs(state: dict[str, Any], node_queries: list[dict[str, Any]], sandbox: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], list[int]]:
    """Each capability's playbook steps, with the queries they ran (matched by purpose, in order) and their Python."""
    caps = {c["id"]: c for c in state.get("capabilities") or []}
    used: set[int] = set()
    runs = []
    for r in state.get("results") or []:
        cid = r.get("capability_id")
        cap = caps.get(cid, {})
        steps = []
        for st in r.get("steps") or []:
            out = st.get("output")
            entry = {"id": st.get("id"), "name": st.get("name"), "type": st.get("type"), "description": st.get("description", ""),
                     "status": st.get("status"), "duration_ms": st.get("duration_ms", 0),
                     "python": st.get("type") in ("python", "stats", "output", "llm", "sandbox"),
                     "function": st.get("function"), "args": compact(st.get("args")) if st.get("args") else None,
                     "output": compact(out), "queries": []}
            if st.get("type") in _QUERY_STEPS and st.get("status") in ("ok", "warning", "failed"):
                purpose = f"{cid}: {st.get('name')}"
                for i, q in enumerate(node_queries):
                    if i not in used and q.get("purpose") == purpose:
                        used.add(i)
                        entry["queries"].append(q)
                        if st.get("type") == "sql":
                            break
            if isinstance(out, dict) and out.get("sandbox_execution") in sandbox:
                entry["sandbox"] = sandbox[out["sandbox_execution"]]
            steps.append(entry)
        runs.append({"capability_id": cid, "capability_name": r.get("capability_name") or cap.get("name"), "status": r.get("status"),
                     "duration_ms": r.get("duration_ms"), "message": r.get("message") or r.get("error"), "signal_count": r.get("signal_count", 0),
                     "playbook": cap.get("playbook_key"), "detection_criteria": cap.get("detection_criteria"),
                     "methodology": cap.get("methodology"), "steps": steps})
    return runs, sorted(set(range(len(node_queries))) - used)


def _explore_run(state: dict[str, Any], node: dict[str, Any], details: dict[str, Any]) -> dict[str, Any]:
    """An exploration answer (rank, drill into or compare applications) as one run: its SQL, then its pandas steps."""
    action, lens = details.get("action") or "rank", details.get("lens")
    steps = [{"id": f"q{i}", "name": q.get("purpose"), "type": "sql", "description": "", "status": q.get("status", "ok"),
              "duration_ms": q.get("duration_ms", 0), "python": False, "function": None, "args": None, "output": None, "queries": [q]}
             for i, q in enumerate(node["queries"], 1)]
    for i, st in enumerate(details.get("steps") or [], 1):
        method = _MODEL_METHODS["compute"] if str(st.get("name", "")).lower().startswith("compute") else _MODEL_METHODS.get(action, "scores")
        steps.append({"id": f"p{i}", "name": st.get("name"), "type": st.get("type", "python"), "description": st.get("detail", ""), "status": "ok",
                      "duration_ms": 0, "python": st.get("type", "python") == "python", "function": f"ApplicationRiskModel.{method}",
                      "args": {"lens": lens} if lens and method == "scores" else None, "output": None, "queries": []})
    factors = details.get("factors") or []
    label = {"rank": "Rank applications", "drilldown": "Profile an application", "compare": "Compare applications"}.get(action, action)
    return {"capability_id": "explore", "capability_name": f"{label}{f' by {lens}' if lens else ''}", "status": node["status"],
            "duration_ms": node["duration_ms"], "message": None, "signal_count": 0, "playbook": "application risk model",
            "detection_criteria": None,
            "methodology": f"Weighted factors: {', '.join(factors)}." if factors else None, "steps": steps}


def build_trail(state: dict[str, Any], *, insights: list[dict[str, Any]] | None = None, db: Any = None,
                investigation_id: str | None = None) -> dict[str, Any]:
    trace = state.get("trace") or []
    queries = state.get("queries") or []
    sandbox_list = _sandbox_runs(db, investigation_id)
    sandbox = {s["id"]: s for s in sandbox_list}
    stages = {key: {"key": key, "title": title, "description": desc, "status": "ok", "duration_ms": 0, "nodes": []}
              for key, title, desc, _ in STAGES}
    q = 0
    current = "understand"
    runs: list[dict[str, Any]] = []
    for rec in trace:
        n = int(rec.get("queries") or 0)
        node_queries = queries[q:q + n]
        q += n
        current = _STAGE_OF.get(rec.get("node"), current)
        node = {"node": rec.get("node"), "title": rec.get("title"), "summary": rec.get("summary", ""), "status": rec.get("status", "ok"),
                "duration_ms": rec.get("duration_ms", 0), "details": compact(rec.get("details") or {}, items=12), "queries": node_queries}
        if rec.get("node") == "execute_playbooks" and state.get("results"):
            runs, rest = _capability_runs(state, node_queries, sandbox)
            node["queries"] = [node_queries[i] for i in rest]
        elif rec.get("node") == "explore":
            runs.append(_explore_run(state, node, rec.get("details") or {}))
            node["queries"] = []
        st = stages[current]
        st["nodes"].append(node)
        st["duration_ms"] += node["duration_ms"] or 0
        if _RANK.get(node["status"], 0) > _RANK.get(st["status"], 0):
            st["status"] = node["status"]
    if q < len(queries):  # queries recorded outside any traced node (defensive)
        stages["execute"]["nodes"].append({"node": "other", "title": "Other governed queries", "summary": "", "status": "ok",
                                           "duration_ms": 0, "details": {}, "queries": queries[q:]})

    scope = state.get("domain_scope") or {}
    stages["domain"]["highlights"] = {
        "domains": [d.get("name") for d in state.get("domains") or []], "primary": scope.get("primary") or state.get("primary_domain"),
        "mode": scope.get("mode"), "reason": scope.get("reason"), "requested_by": scope.get("requested_by"),
        "subject_entity": state.get("subject_entity"), "not_used": [(scope.get("names") or {}).get(k, k) for k in scope.get("suggested") or []]}
    bc = state.get("business_context") or {}
    stages["context"]["highlights"] = {
        "terms": compact([t.get("name") if isinstance(t, dict) else t for t in bc.get("terms") or []], items=12),
        "metrics": compact([m.get("name") or m.get("key") if isinstance(m, dict) else m for m in bc.get("metrics") or []], items=12),
        "entities": [e.get("name") for e in state.get("entities") or []][:15],
        "relationships": len(state.get("relationships") or []),
        "security_context": [f"{i.get('name')} v{i.get('version')}" for i in ((state.get("security_context") or {}).get("items") or [])][:20]}
    stages["capabilities"]["highlights"] = {
        "selected": [{"id": c.get("id"), "name": c.get("name"), "domain": c.get("domain"), "category": c.get("category"),
                      "why": c.get("selection_reason"), "playbook": c.get("playbook_key")} for c in state.get("capabilities") or []],
        "blocked": compact([{"id": b.get("id"), "name": b.get("name"), "reason": b.get("reason") or b.get("why")} for b in state.get("blocked_capabilities") or []], items=12)}
    plan = state.get("plan") or {}
    stages["plan"]["highlights"] = {"plan_id": (state.get("analysis_plan") or {}).get("id"), "approved": state.get("approved", True),
                                    "steps": compact(plan.get("steps") or [], items=20), "query_budget": plan.get("query_budget"),
                                    "estimated_queries": plan.get("estimated_queries"), "lookback_days": plan.get("lookback_days"),
                                    "adhoc": bool(plan.get("adhoc"))}
    stages["execute"]["highlights"] = {"runs": runs, "sandbox": [s for s in sandbox_list if not any(
        st.get("sandbox", {}).get("id") == s["id"] for r in runs for st in r["steps"])]}
    found = insights if insights is not None else state.get("insights") or []
    stages["signals"]["highlights"] = {"signals": [{
        "id": s.get("id"), "rank": s.get("rank"), "title": s.get("title"), "capability_id": s.get("capability_id"),
        "capability_name": s.get("capability_name"), "classification": s.get("classification"), "severity": s.get("severity"),
        "priority": s.get("priority"), "confidence": s.get("confidence"), "affected_count": s.get("affected_count"),
        "detection_criteria": s.get("detection_criteria"), "how_discovered": s.get("how_discovered"),
        "baseline_comparison": compact(s.get("baseline_comparison")), "metrics": compact(s.get("metrics"), items=8)} for s in found]}
    stages["output"]["highlights"] = {"narrative": state.get("narrative", ""), "follow_ups": state.get("follow_ups") or [],
                                      "views": [{"type": v.get("type"), "title": v.get("title")} for v in state.get("views") or []],
                                      "errors": state.get("errors") or []}

    fnames = {st.get("function") for r in runs for st in r["steps"] if st.get("function") and st.get("function") != "sandbox"}
    py_steps = sum(1 for r in runs for st in r["steps"] if st["python"] and st["status"] != "skipped")
    if state.get("explore") and not stages["capabilities"]["nodes"]:
        stages["capabilities"]["highlights"]["note"] = ("No catalog capability was needed: the question asks to rank, profile or compare "
                                                       "applications, which the application risk model answers directly.")
    keep = {"domain": bool(stages["domain"]["highlights"]["domains"]), "capabilities": bool(state.get("explore")),
            "plan": bool(plan.get("steps"))}
    ordered = [stages[k] for k, *_ in STAGES if stages[k]["nodes"] or keep.get(k)]
    return safe({"version": 1, "question": state.get("question", ""), "stages": ordered, "functions": _function_sources(fnames),
                 "totals": {"nodes": len(trace), "queries": len(queries), "python_steps": py_steps, "sandbox_runs": len(sandbox_list),
                            "capabilities": len(runs), "signals": len(found),
                            "duration_ms": sum(int(r.get("duration_ms") or 0) for r in trace)}})
