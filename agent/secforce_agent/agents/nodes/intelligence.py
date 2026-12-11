"""Agent Intelligence nodes: classification, business context, policy enforcement, persisted planning,
plan review, execution orchestration, diagnosis, dynamic follow-up investigation and evidence assembly.

They extend the existing investigation graph (nodes/core.py) rather than replacing it: core nodes still resolve
domains, entities and relationships, select and run catalog capabilities, validate and score signals. These nodes
add the governed knowledge layers around them. Every rule is read from the Studio registries (published versions).
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt
from sqlalchemy import select

from secforce_agent.agents import data_request as dr
from secforce_agent.agents import drill, working_set
from secforce_agent.agents import planning
from secforce_agent.agents.nodes.core import _rt, node
from secforce_agent.agents.state import AgentState
from secforce_agent.analytics.runner import capability_to_dict, playbook_to_dict, run_capability
from secforce_agent.metadata import meta
from secforce_shared.models import AnalysisPlan, CapabilityGap, PlanStep
from secforce_shared.studio import metrics as metric_engine
from secforce_shared.studio import policies, queries, schemas

SENS = policies.SENSITIVITY


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _inv_id(config: RunnableConfig) -> str | None:
    return config["configurable"].get("thread_id")


def _role(state: AgentState) -> str:
    return ((state.get("context") or {}).get("role") or "analyst").lower()


def _plan(rt: dict[str, Any], state: AgentState) -> AnalysisPlan | None:
    pid = (state.get("analysis_plan") or {}).get("id")
    return rt["db"].get(AnalysisPlan, pid) if pid else None


def _step(plan: AnalysisPlan | None, kind: str, key: str | None = None) -> PlanStep | None:
    if plan is None:
        return None
    for s in plan.steps:
        if s.kind == kind and (key is None or (s.ref or {}).get("key") == key) and s.status in ("pending", "running", "failed"):
            return s
    return None


def _mark(s: PlanStep | None, status: str, output: dict[str, Any] | None = None, error: str | None = None, t0: float | None = None) -> None:
    if s is None:
        return
    s.status = status
    s.attempts = (s.attempts or 0) + (1 if status in ("completed", "failed") else 0)
    s.started_at = s.started_at or _now()
    if status in ("completed", "failed", "skipped", "cancelled"):
        s.finished_at = _now()
        if t0 is not None:
            s.duration_ms = int((time.perf_counter() - t0) * 1000)
    if output is not None:
        s.output = registry_safe(output)
    s.error = error


def registry_safe(obj: Any) -> Any:
    from secforce_agent.agents.runner import _safe

    return _safe(obj)


# ----------------------------------------------------------------------------- 1. classification
@node("classify_request", "Classify request type and complexity")
def classify_request(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db = rt["db"]
    q = state.get("question", "")
    mode = state.get("mode", "interactive")
    terms = planning.resolve_terms(db, q) if q else []
    metrics = planning.resolve_metrics(db, q, terms) if q else []
    dims = sorted({d for m in metrics for d in m["dimensions"]}) or None
    dimension = planning.detect_dimension(q, dims) if q else None
    qmatches = planning.match_queries(db, q) if q and mode == "interactive" else []
    unknown = planning.unknown_measure(db, q, terms, metrics, planning.vocabulary(db)) if q and mode == "interactive" else None
    explore = state.get("explore") or {}
    cls = planning.classify_request(q, mode=mode, intent=(state.get("understanding") or {}).get("intent"), explore_action=explore.get("action"),
                                    query_matches=qmatches, terms=terms, metrics=metrics, dimension=dimension, unknown=unknown)
    out: dict[str, Any] = {"request_class": cls,
                           "business_context": {"terms": terms, "metrics": metrics, "dimension": dimension, "query": qmatches[0] if cls["category"] == "retrieval" and qmatches else None,
                                                "unknown_measure": unknown, "query_candidates": [{k: m[k] for k in ("key", "score", "params")} for m in qmatches[:3]]}}
    # The capability pipeline handles diagnostic / discovery / governed retrieval even when the conversation rules saw a drill-down or a
    # ranking: "why is X deteriorating" needs a diagnosis, not a profile; an approved query is more precise than a generic ranking.
    # A comparison of entities already on screen ("compare these and explain why ...") stays a conversational comparison.
    if explore and explore.get("action") != "compare" and (cls["category"] in ("diagnostic", "discovery", "unsupported") or (cls["category"] == "retrieval" and out["business_context"]["query"])):
        out["explore"] = None
        if cls["category"] == "diagnostic" and explore.get("entity_ids"):
            out["business_context"]["subject_ids"] = list(explore["entity_ids"])
        cls["reasons"].append(f"overrides the conversational '{explore.get('action')}' reading")
    summary = f"{cls['category'].capitalize()}" + (f" ({cls['subtype']})" if cls.get("subtype") else "") + f" request, {cls['complexity']} complexity: " + "; ".join(cls["reasons"])
    return {**out, "_summary": summary, "_details": {**cls, "terms": [t["name"] for t in terms], "metrics": [m["key"] for m in metrics],
                                                     "dimension": dimension, "approved_query": (out["business_context"]["query"] or {}).get("key")}}


def route_after_classify(state: AgentState) -> str:
    return "explore" if state.get("explore") else "identify_domain"


# ----------------------------------------------------------------------------- 2. business context
@node("resolve_business_context", "Resolve business terminology and metrics")
def resolve_business_context(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db = rt["db"]
    ctx = dict(state.get("business_context") or {})
    cls = state.get("request_class") or {}
    doms = [d["key"] for d in state.get("domains", [])]
    if ctx.get("metrics") and doms:
        in_scope = [m for m in ctx["metrics"] if not m.get("domain") or m["domain"] in doms]
        ctx["metrics"] = in_scope or ctx["metrics"]
    subject_ids, names = list(ctx.get("subject_ids") or []), []
    if cls.get("category") == "diagnostic":
        if not subject_ids:
            subject_ids = _subject_ids(rt, state.get("question", ""))
        if subject_ids:
            rows = rt["executor"].run("SELECT ap.application_id, ap.name FROM secdata.applications ap WHERE ap.application_id = ANY(:ids)",
                                      {"ids": subject_ids}, purpose="Resolve the subject application of a diagnostic question", max_rows=20).rows
            names = [r["name"] for r in rows]
    ctx.update(subject_ids=subject_ids, subject_names=names,
               objective=_objective(cls, state.get("question", ""), ctx, names),
               expected_outputs=_expected(cls, ctx))
    out: dict[str, Any] = {"business_context": ctx}
    if subject_ids:
        out["scope_ids"] = subject_ids
    parts = []
    if ctx.get("terms"):
        parts.append("terms: " + ", ".join(f"'{t['matched']}' = {t['name']} (v{t['version']})" for t in ctx["terms"][:4]))
    if ctx.get("metrics"):
        parts.append("registered metrics: " + ", ".join(f"{m['name']} v{m['version']}" for m in ctx["metrics"][:4]))
    if ctx.get("dimension"):
        parts.append(f"compare by {ctx['dimension'].replace('_', ' ')}")
    if names:
        parts.append("subject: " + ", ".join(names))
    if ctx.get("unknown_measure"):
        parts.append(f"no registered definition for '{ctx['unknown_measure']}'")
    return {**out, "_summary": "; ".join(parts) or "No business glossary terms or registered metrics in the question.",
            "_details": {"terms": [{k: t[k] for k in ("name", "version", "matched", "definition")} for t in ctx.get("terms", [])],
                         "metrics": ctx.get("metrics", []), "dimension": ctx.get("dimension"), "subject": names,
                         "objective": ctx["objective"]}}


def _subject_ids(rt: dict[str, Any], question: str) -> list[str]:
    try:
        rows = rt["executor"].run("SELECT ap.application_id, ap.name FROM secdata.applications ap", {}, purpose="Index application names", max_rows=5000).rows
    except Exception:
        return []
    q = f" {planning._norm(question)} "
    hits = sorted((r for r in rows if f" {planning._norm(r['name'])} " in q), key=lambda r: -len(r["name"]))
    return [hits[0]["application_id"]] if hits else []


def _objective(cls: dict[str, Any], question: str, ctx: dict[str, Any], names: list[str]) -> str:
    c = cls.get("category")
    if c == "diagnostic":
        return f"Explain the drivers of the observed outcome for {', '.join(names) or 'the subject'}, separating supported factors from hypotheses."
    if c == "discovery":
        n = cls.get("requested_count") or 10
        return f"Discover and rank the {n} most significant evidence-backed security signals."
    if c == "retrieval":
        return f"Retrieve the requested records with an approved query: {question}"
    if c == "unsupported":
        return f"Identify whether a governed methodology exists for: {question}"
    if ctx.get("metrics") and ctx.get("dimension"):
        return f"Compare {', '.join(m['name'] for m in ctx['metrics'][:3])} across {ctx['dimension'].replace('_', ' ')} using registered definitions."
    return question


def _expected(cls: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
    return {"retrieval": ["data_table"], "descriptive": ["metric_comparison", "security_signal"] if ctx.get("metrics") else ["security_signal"],
            "diagnostic": ["diagnostic_explanation", "security_signal"], "discovery": ["investigation_report", "security_signal"],
            "unsupported": ["capability_gap"]}.get(cls.get("category"), [])


# ----------------------------------------------------------------------------- 3. capability discovery refinement
@node("refine_capabilities", "Select metrics, capabilities and playbooks for the request type")
def refine_capabilities(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db = rt["db"]
    cls = state.get("request_class") or {}
    cat = cls.get("category")
    ctx = state.get("business_context") or {}
    caps = list(state.get("capabilities") or [])
    notes: list[str] = []
    set_aside: list[dict[str, Any]] = []
    if cat == "retrieval" and ctx.get("query"):
        set_aside = [{"id": c["id"], "reason": "an approved query answers this directly"} for c in caps]
        caps = []
        notes.append(f"approved query {ctx['query']['key']} v{ctx['query']['version']} answers the question; no capability needed")
    elif cat == "unsupported":
        set_aside = [{"id": c["id"], "reason": "matched on keywords, but it does not measure what was asked"} for c in caps]
        caps = []
        notes.append("no registered capability or metric measures what was asked")
    elif cat == "diagnostic":
        active = {c.id: capability_to_dict(c) for c in meta(db).active_capabilities()}
        doms = [d["key"] for d in state.get("domains", [])] or list({c["domain"] for c in active.values()})
        q = (state.get("question") or "").lower()
        diag = []
        for c in active.values():
            if c.get("category") != "diagnostic" or c["domain"] not in doms:
                continue
            kw = sum(1 for k in c.get("keywords") or [] if len(k) > 2 and k.lower() in q)
            needs_subject = c.get("playbook_key") == "posture_deterioration_diagnosis"
            if needs_subject and not state.get("scope_ids"):
                continue
            score = kw * 3 + (10 if needs_subject else 0) + c.get("priority", 50) / 100
            if kw or needs_subject:
                diag.append((score, c))
        diag.sort(key=lambda x: -x[0])
        have = {c["id"] for c in caps}
        lead = [{**c, "selection_reason": "diagnostic capability for the observed outcome" + (" of the named subject" if state.get("scope_ids") else ""),
                 "selection_score": round(s, 2)} for s, c in diag[:2] if c["id"] not in have]
        caps = lead + [c for c in caps if c["id"] not in {x["id"] for x in lead}]
        if lead:
            notes.append("diagnostic capabilities first: " + ", ".join(c["id"] for c in lead))
    elif cat == "descriptive" and ctx.get("metrics") and ctx.get("dimension"):
        keep = [c for c in caps if set(c.get("required_metrics") or []) & {m["key"] for m in ctx["metrics"]}]
        caps = (keep or caps)[:2]
        notes.append(f"registered metrics computed by {ctx['dimension']}; {len(caps)} supporting capabilit{'y' if len(caps) == 1 else 'ies'}")
    # data requests ("show me the vulns on pro-db-0077", "export critical incidents") and follow-ups on the records an earlier answer
    # returned ("analyze these vulns", "only the overdue ones"): the records come first, and analyses are scoped to them
    out_extra: dict[str, Any] = {}
    question = state.get("question") or ""
    spec, ws = None, None
    if not state.get("explore"):
        try:
            focus = (state.get("context") or {}).get("focus")
            # a number or entity of the previous answer ("the 6 open critical vulns mentioned above"), then its record set
            hint = (state.get("context") or {}).get("records_hint") or ""
            # "the vulns for these" after a signal: every entity of that signal (named by the follow-up decision), not the
            # few its card lists
            ws = None if hint else (drill.resolve(rt["ontology"], rt["executor"], question, focus)
                                    or working_set.resolve(rt["ontology"], rt["executor"], question, focus))
            if hint:
                spec = dr.plan(rt["ontology"], rt["executor"], question + hint)
            elif ws:
                spec = ws["spec"]
            elif dr.wants_records(question, cat, bool(ctx.get("query"))):
                spec = dr.plan(rt["ontology"], rt["executor"], question)
            elif working_set.ANALYSE.search(question.lower()) and not ctx.get("query") and cat != "diagnostic":
                # "analyze the vulns of internet-facing apps": analysis of a named segment, not of the whole estate
                cand = dr.plan(rt["ontology"], rt["executor"], question)
                if cand and (cand.get("anchor") or cand.get("segments") or cand.get("filters") or cand.get("conditions")):
                    spec = cand
        except Exception as e:  # never block the analysis on record planning
            spec, ws = None, None
            notes.append(f"record retrieval not planned: {str(e)[:120]}")
    if spec:
        mode = ws["mode"] if ws else ("analyze" if working_set.ANALYSE.search(question.lower()) else "records")
        out_extra["data_request"] = {**spec, "mode": mode, "follow_up": bool(ws), "pivot": bool(ws and ws["pivot"]), "label": (ws or {}).get("label")}
        if ws and (ws.get("figure") or ws.get("carried_from")):
            notes.append(f"drill into {ws['label']}" if ws.get("figure") else f"follow-up kept on {ws['carried_from']} from the previous answer")
        elif ws:
            notes.append(f"follow-up on {ws['label']}" + (" (pivot to related records)" if ws["pivot"] else "")
                         + ("; narrowed" if ws.get("narrowed") else "") + f"; mode {mode}")
            if cat in ("unsupported", "retrieval") and mode == "analyze":
                out_extra["request_class"] = {**cls, "category": "discovery", "reasons": list(cls.get("reasons") or []) + ["analysis of the conversation's working set"]}
                out_extra["business_context"] = {**ctx, "query": None, "unknown_measure": None, "expected_outputs": ["data_table", "security_signal"]}
                cat = "discovery"
        else:
            a = spec.get("anchor")
            notes.append(f"records requested: {spec['target_name']} records" + (f" for {a['entity']} {', '.join(dict.fromkeys(a['names']))}" if a else ""))
        # read the records now: the analyses below are scoped to what they contain (their applications, servers, CVEs, components…)
        try:
            from secforce_agent.playbooks.engine import get_as_of

            eff = policies.effective_policy(db, domains=[d["key"] for d in state.get("domains", [])] or None, role=_role(state))
            records = dr.execute(rt["ontology"], rt["executor"], out_extra["data_request"], policy=eff, as_of=get_as_of(rt["executor"]))
            records.update(mode=mode, follow_up=bool(ws),
                           working_set_label=(ws or {}).get("label") if ws and not ws.get("narrowed") and not ws.get("pivot") and not ws.get("figure") else None)
            if ws and ws.get("figure"):
                records["drill"] = drill.reconcile(records, spec.get("figure"))
            if ws and ws.get("carried_from"):
                records["carried_from"] = ws["carried_from"]
            out_extra["records"] = records
        except Exception as e:
            records = None
            notes.append(f"records not read here ({str(e)[:120]}); retried when the plan runs")
        caps, aside, scope_note = _scoped_capabilities(db, rt, caps, records, mode, spec)
        set_aside += aside
        notes.append(scope_note)
        if records and records.get("scope"):
            out_extra["scope_by_column"] = records["scope"]
            if records["scope"].get("application_id"):
                out_extra["scope_ids"] = records["scope"]["application_id"]
    # a subject-specific diagnosis has nothing to diagnose without a subject
    if not (state.get("scope_ids") or out_extra.get("scope_ids")):
        for c in [c for c in caps if c.get("playbook_key") == "posture_deterioration_diagnosis"]:
            set_aside.append({"id": c["id"], "reason": "needs a named subject to diagnose"})
            caps.remove(c)
    # domain-first: nothing outside the request's domain scope (another domain only when asked for or approved)
    in_scope = {d["key"] for d in state.get("domains", [])}
    if in_scope and state.get("mode", "interactive") == "interactive" and not state.get("requested_capabilities"):
        for c in [c for c in caps if c.get("domain") not in in_scope]:
            set_aside.append({"id": c["id"], "reason": f"{c.get('domain')} is outside the domain scope of this request"})
            caps.remove(c)
    # governance: agents only run published capabilities whose playbook is published
    ok = []
    for c in caps:
        pb = meta(db).playbook(c.get("playbook_key"))
        if c.get("approval_status", "published") != "published":
            set_aside.append({"id": c["id"], "reason": f"capability is {c.get('approval_status')}, not published"})
        elif pb is None or (pb.status or "published") != "published":
            set_aside.append({"id": c["id"], "reason": f"playbook {c.get('playbook_key')} is not published"})
        else:
            ok.append(c)
    caps = ok
    return {**out_extra, "capabilities": caps, "_summary": "; ".join(notes) or f"Kept {len(caps)} catalog capabilit{'y' if len(caps) == 1 else 'ies'} for a {cat} request.",
            "_details": {"category": cat, "capabilities": [{"id": c["id"], "category": c.get("category"), "why": c.get("selection_reason")} for c in caps],
                         "set_aside": set_aside}}


def _scoped_capabilities(db, rt: dict[str, Any], selected: list[dict[str, Any]], records: dict[str, Any] | None, mode: str,
                         spec: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Catalog analyses that can be restricted to the records' own ids (applications, servers, CVEs, components…).

    A capability ranks entities by an id column (`parameters.id_column`); it is kept only when the records carry values for that
    column, and it then runs over those values alone. Enterprise-wide trends and rankings of other entities are set aside:
    they describe the estate, not these records.
    """
    scope = (records or {}).get("scope") or {}
    limit = 4 if mode == "analyze" else 2
    if not scope:
        return selected[:limit], [{"id": c["id"], "reason": "kept to the most relevant analyses for a record request"} for c in selected[limit:]], \
            f"additional analysis: {min(len(selected), limit)} capabilit{'y' if min(len(selected), limit) == 1 else 'ies'}"
    target = rt["ontology"].entity(spec["target"])
    dom = target.domain if target else None
    active = [capability_to_dict(c) for c in meta(db).active_capabilities()]
    order = {"application_id": 0, "server_id": 1, "cve_id": 2, "component": 3, "category": 4, "asset_id": 1, "vendor_id": 0, "team_id": 5}
    picked: list[tuple[float, dict[str, Any]]] = []
    sel_ids = [c["id"] for c in selected]
    for c in active:
        col = (c.get("parameters") or {}).get("id_column")
        n = len(scope.get(col) or [])
        if not col or not n or c.get("playbook_key") == "posture_deterioration_diagnosis":
            continue
        if c["domain"] != dom and not (c["id"] in sel_ids and col.endswith("_id")):
            continue  # another domain's analysis only when it ranks the same kind of entity (e.g. applications)
        score = (10 if c["id"] in sel_ids else 0) - order.get(col, 6) + c.get("priority", 50) / 100
        picked.append((score, {**c, "selection_reason": f"scoped to the {n} {col.replace('_id', '').replace('_', ' ')}(s) in these records"}))
    picked.sort(key=lambda x: -x[0])
    kept, seen_cols = [], {}
    for _s, c in picked:  # variety: at most two analyses per id column
        col = c["parameters"]["id_column"]
        if seen_cols.get(col, 0) >= 2:
            continue
        seen_cols[col] = seen_cols.get(col, 0) + 1
        kept.append(c)
        if len(kept) >= limit:
            break
    apps = scope.get("application_id") or []
    if mode == "analyze" and len(apps) == 1:  # one application in the set: diagnose its posture too
        diag = next((c for c in active if c.get("playbook_key") == "posture_deterioration_diagnosis" and c["domain"] == dom), None)
        if diag:
            kept.append({**diag, "selection_reason": "the records belong to a single application: diagnose its posture"})
    kept_ids = {c["id"] for c in kept}
    aside = [{"id": c["id"], "reason": "describes the whole estate or other entities, not these records"} for c in selected if c["id"] not in kept_ids]
    cols = sorted({(c.get("parameters") or {}).get("id_column") for c in kept if (c.get("parameters") or {}).get("id_column")})
    return kept, aside, (f"{len(kept)} analys{'is' if len(kept) == 1 else 'es'} scoped to the records' {', '.join(cols)}" if kept
                         else "no catalog analysis can be restricted to these records; the answer profiles them directly")


# ----------------------------------------------------------------------------- 4. policy enforcement
@node("validate_policies", "Validate policies and permissions")
def validate_policies(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db = rt["db"]
    role = _role(state)
    caps = list(state.get("capabilities") or [])
    doms = [d["key"] for d in state.get("domains", [])]
    eff = policies.effective_policy(db, domains=doms, capability_ids=[c["id"] for c in caps], role=role)
    decisions, blocked = [], list(state.get("blocked_capabilities") or [])
    deny_role = policies.check_role(eff, role)
    sens = {e.key: e.sensitivity for e in meta(db).ontology_entities()}
    max_s = SENS.index(eff.get("max_sensitivity", "restricted"))
    allowed = []
    for c in caps:
        reason = deny_role or policies.check_capability(eff, c)
        if not reason:
            too = [e for e in c.get("required_entities") or [] if SENS.index(sens.get(e, "internal")) > max_s]
            if too:
                reason = f"uses {', '.join(too)} classified above '{eff['max_sensitivity']}' for role '{role}'"
        if reason:
            blocked.append({"id": c["id"], "name": c["name"], "reason": f"policy: {reason}"})
            decisions.append({"capability": c["id"], "decision": "blocked", "reason": reason})
        else:
            allowed.append(c)
    budget = int(eff.get("max_capabilities", 12))
    if len(allowed) > budget:
        for c in allowed[budget:]:
            decisions.append({"capability": c["id"], "decision": "deferred", "reason": f"over the policy budget of {budget} capabilities"})
        allowed = allowed[:budget]
    ex = rt["executor"]  # limits are enforced by the executor and sandbox, whatever the LLM proposes
    ex.max_queries = min(ex.max_queries or 10**6, int(eff["max_queries"]))
    ex.max_rows = min(ex.max_rows or 10**9, int(eff["max_rows"]))
    ex.run_context = {"policy": eff, "investigation_id": _inv_id(config), "role": role, "started": time.time()}
    for c in caps:
        if c in allowed:
            decisions.append({"capability": c["id"], "decision": "allowed"})
    if deny_role:
        decisions.append({"decision": "denied", "reason": deny_role})
    from secforce_shared.studio.registry import audit

    for d in decisions:
        if d["decision"] in ("blocked", "denied"):
            audit(db, "policy_block", "capability", d.get("capability", "*"), actor=role, role=role, investigation_id=_inv_id(config), reason=d["reason"])
    summary = (f"Effective policy from {len(eff['sources'])} published polic{'y' if len(eff['sources']) == 1 else 'ies'} for role '{role}': "
               f"≤{eff['max_queries']} queries, ≤{eff['max_rows']} rows, Python {'on' if eff['python']['enabled'] else 'off'}, "
               f"ad-hoc SQL {'allowed' if eff['allow_adhoc_sql'] else 'blocked'}"
               + (f"; blocked {sum(d['decision'] == 'blocked' for d in decisions)} capabilit(ies)" if any(d["decision"] == "blocked" for d in decisions) else ""))
    if deny_role:
        summary = f"Denied: {deny_role}"
    return {"capabilities": allowed, "blocked_capabilities": blocked, "policy": {**eff, "decisions": decisions, "role": role},
            "_summary": summary, "_status": "stopped" if deny_role else "ok",
            "_details": {"sources": eff["sources"], "decisions": decisions,
                         "limits": {k: eff[k] for k in ("max_queries", "max_rows", "max_capabilities", "max_python_runs", "max_duration_seconds")}}}


# ----------------------------------------------------------------------------- 5. planning
@node("plan_analysis", "Create structured analysis plan")
def plan_analysis(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db = rt["db"]
    cls = state.get("request_class") or {"category": "descriptive", "complexity": "medium", "reasons": []}
    ctx = state.get("business_context") or {}
    eff = state.get("policy") or policies.effective_policy(db, role=_role(state))
    pbs = {}
    for c in state.get("capabilities") or []:
        pb = meta(db).playbook(c.get("playbook_key"))
        if pb:
            pbs[pb.key] = playbook_to_dict(pb)
    steps, spec = planning.build_plan_spec(state, classification=cls, context=ctx, policy=eff, playbooks=pbs)
    spec["output_schema"] = (ctx.get("expected_outputs") or [None])[0]
    ctx_for_versions = {**ctx, "output_schema": spec["output_schema"] if spec["output_schema"] != "capability_gap" else None}
    versions = planning.pinned_versions(db, state, ctx_for_versions, pbs, eff)
    interactive = state.get("mode", "interactive") == "interactive"
    reasons = []
    if interactive and cls["category"] in (eff.get("require_approval_for") or []):
        reasons.append(f"policy requires approval for {cls['category']} requests")
    # an approved, parameterised query is pre-approved by its SME publication; anything that runs analyses follows the setting
    if interactive and rt["agent_cfg"].get("require_plan_approval") and not (cls["category"] == "retrieval" and ctx.get("query")):
        reasons.append("plan approval is switched on in Settings")
    approval_steps = [a for s in steps for a in (s["ref"].get("approval_steps") or [])]
    if interactive and approval_steps:
        reasons.append("a playbook declares a human-approval checkpoint")
    plan = planning.persist_plan(db, investigation_id=_inv_id(config), question=state.get("question", ""), classification=cls, steps=steps, spec=spec,
                                 versions=versions, policy={k: v for k, v in eff.items() if k != "decisions"} | {"decisions": eff.get("decisions", [])},
                                 requires_approval=bool(reasons))
    if reasons:
        plan.spec = {**plan.spec, "approval_reasons": reasons}
    db.commit()
    legacy = dict(state.get("plan") or {})
    legacy.update(plan_id=plan.id, category=cls["category"], structured_steps=len(steps), requires_approval=bool(reasons))
    return {"analysis_plan": {"id": plan.id, "category": cls["category"], "requires_approval": bool(reasons), "approval_reasons": reasons},
            "plan": legacy,
            "_summary": f"Plan {plan.id}: {len(steps)} step(s) [{', '.join(dict.fromkeys(s['kind'] for s in steps))}]"
                        + (f"; needs approval ({'; '.join(reasons)})" if reasons else "; no approval needed"),
            "_details": {"plan_id": plan.id, "steps": [{k: s[k] for k in ("step_id", "kind", "title", "depends_on")} for s in steps],
                         "versions": versions, "requires_approval": bool(reasons)}}


# ----------------------------------------------------------------------------- 6. review
@node("review_plan", "Plan review / approval")
def review_plan(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db = rt["db"]
    plan = _plan(rt, state)
    ap = state.get("analysis_plan") or {}
    if not ap.get("requires_approval"):
        if plan is not None:
            planning.transition(plan, "approved", note="auto-approved: no approval required by policy or settings")
            db.commit()
        return {"approved": True, "_summary": "Auto-approved (no approval required for this request type and policy)."}
    if plan is not None:
        planning.transition(plan, "awaiting_approval", note="; ".join(ap.get("approval_reasons") or []))
        db.commit()
    decision = interrupt({"plan": state.get("plan"), "plan_id": ap.get("id"), "category": ap.get("category"),
                          "reasons": ap.get("approval_reasons"), "capabilities": [{"id": c["id"], "name": c["name"]} for c in state.get("capabilities", [])]})
    decision = decision or {}
    approved = bool(decision.get("approved"))
    out: dict[str, Any] = {"approved": approved}
    new_id = decision.get("plan_id")
    if approved and new_id and new_id != ap.get("id"):  # analyst approved a revised plan
        rev = db.get(AnalysisPlan, new_id)
        if rev is not None:
            ids = [c["id"] for c in (rev.spec or {}).get("capabilities", [])]
            caps = [capability_to_dict(c) for c in [x for x in meta(db).capabilities() if x.id in set(ids)]]
            out["capabilities"] = [{**c, "selection_reason": "included in the approved plan revision"} for c in caps]
            out["analysis_plan"] = {**ap, "id": rev.id}
            if (rev.spec or {}).get("scope", {}).get("time_window_days"):
                out["lookback_days"] = rev.spec["scope"]["time_window_days"]
            if plan is not None:
                planning.transition(plan, "cancelled", actor=decision.get("actor", "analyst"), note=f"superseded by revision {rev.id}")
            plan = rev
    if plan is not None:
        planning.transition(plan, "approved" if approved else "cancelled", actor=decision.get("actor", "analyst"), note=decision.get("note", ""))
        plan.approved_by = decision.get("actor", "analyst") if approved else None
        if not approved:
            for s in plan.steps:
                if s.status == "pending":
                    s.status = "cancelled"
        db.commit()
    return {**out, "_summary": "Plan approved by analyst." if approved else "Plan rejected by analyst.", "_status": "ok" if approved else "stopped"}


def route_after_review(state: AgentState) -> str:
    return "execute_playbooks" if state.get("approved", True) else "generate_findings"


# ----------------------------------------------------------------------------- 7. orchestration
@node("orchestrate_analysis", "Orchestrate retrieval, metric, relationship and capability steps")
def orchestrate_analysis(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db, ex = rt["db"], rt["executor"]
    plan = _plan(rt, state)
    if plan is not None and plan.status == "approved":
        planning.transition(plan, "running")
    ctx = state.get("business_context") or {}
    cls = state.get("request_class") or {}
    eff = state.get("policy") or {}
    views, metric_results, retrieval, errs = [], [], None, []
    lines = []
    # capability steps: executed by the playbook engine in execute_playbooks; record their outcome here
    for r in state.get("results") or []:
        s = _step(plan, "capability", r["capability_id"])
        _mark(s, "completed" if r["status"] == "ok" else ("failed" if r["status"] == "error" else "completed"),
              {"status": r["status"], "signals": r.get("signal_count", 0), "message": r.get("message"), "duration_ms": r.get("duration_ms"),
               "playbook_version": r.get("playbook_version"), "versions": (r.get("values") or {})}, r.get("error"))
        if r.get("status") == "ok":
            lines.append(f"{r['capability_id']}: {r.get('signal_count', 0)} signal(s)")
    # approved retrieval
    if cls.get("category") == "retrieval" and ctx.get("query"):
        s, t0 = _step(plan, "query"), time.perf_counter()
        try:
            retrieval = queries.run_query(db, ex, ctx["query"]["key"], ctx["query"]["params"], version=ctx["query"]["version"], max_rows=eff.get("max_rows"))
            retrieval["rows"] = _mask(retrieval["rows"], eff, retrieval.get("tables", []))
            retrieval["columns"] = [c for c in retrieval["columns"] if not retrieval["rows"] or c in retrieval["rows"][0]]
            _mark(s, "completed", {"rows": retrieval["row_count"], "query": retrieval["query"]}, t0=t0)
            views.append({"type": "data_table", "title": retrieval["query"]["name"], "query": retrieval["query"], "params": retrieval["params"],
                          "columns": retrieval["columns"], "rows": retrieval["rows"], "row_count": retrieval["row_count"], "sql": retrieval["sql"],
                          "presentation": retrieval["presentation"], "data_sources": retrieval["tables"], "as_of": retrieval["as_of"]})
            lines.append(f"approved query {retrieval['query']['key']} v{retrieval['query']['version']}: {retrieval['row_count']} row(s)")
        except Exception as e:  # recorded at step level; retryable from the plan page
            _mark(s, "failed", error=f"{type(e).__name__}: {str(e)[:300]}", t0=t0)
            errs.append(f"Approved query failed: {str(e)[:200]}")
    # requested records (data requests): governed retrieval along ontology relationships, shown before any analysis
    records = state.get("records")
    if records:
        views.insert(0, records)
        _mark(_step(plan, "query", "records"), "completed", {"rows": records["row_count"], "returned": records["returned"],
                                                             "truncated": records["truncated"], "path": records["path"]})
        lines.append(f"{records['row_count']} {records['entity_name'].lower()} record(s) retrieved")
    elif state.get("data_request"):
        s, t0 = _step(plan, "query", "records"), time.perf_counter()
        try:
            from secforce_agent.playbooks.engine import get_as_of

            records = dr.execute(rt["ontology"], ex, state["data_request"], policy=eff, as_of=get_as_of(ex))
            views.insert(0, records)
            _mark(s, "completed", {"rows": records["row_count"], "returned": records["returned"], "truncated": records["truncated"],
                                   "path": records["path"]}, t0=t0)
            lines.append(f"{records['row_count']} {records['entity_name'].lower()} record(s) retrieved")
        except PermissionError as e:
            _mark(s, "failed", error=str(e), t0=t0)
            errs.append(f"Records not retrieved: {e}")
        except Exception as e:
            _mark(s, "failed", error=f"{type(e).__name__}: {str(e)[:300]}", t0=t0)
            errs.append(f"Record retrieval failed: {str(e)[:200]}")
    # registered metrics by dimension
    dim = ctx.get("dimension")
    for m in (ctx.get("metrics") or [])[:3] if cls.get("category") == "descriptive" and dim else []:
        if dim not in m["dimensions"]:
            continue
        s, t0 = _step(plan, "metric", m["key"]), time.perf_counter()
        try:
            res = metric_engine.compute_metric(db, ex, m["key"], version=m["version"], dimension=dim,
                                               window_days=state.get("lookback_days") or (state.get("understanding") or {}).get("time_window_days"))
            metric_results.append(res)
            _mark(s, "completed", {"rows": res["row_count"], "validation": res["validation"], "metric": res["metric"]}, t0=t0)
        except Exception as e:
            _mark(s, "failed", error=f"{type(e).__name__}: {str(e)[:300]}", t0=t0)
            errs.append(f"Metric {m['key']} failed: {str(e)[:200]}")
    if metric_results:
        views.append(_comparison_view(metric_results, dim))
        lines.append(f"{len(metric_results)} registered metric(s) by {dim}")
    # relationship exploration for diagnostic subjects
    if cls.get("category") == "diagnostic" and state.get("scope_ids"):
        s, t0 = _step(plan, "relationship"), time.perf_counter()
        explored = []
        onto = rt["ontology"]
        for rk in [r["key"] for r in state.get("relationships", []) if r["source"] == "application" and r.get("executable")][:5]:
            try:
                res = onto.execute_relationship(ex, rk, source_ids=state["scope_ids"], limit=50, purpose=f"diagnostic context: {rk}")
                explored.append({"relationship": rk, "rows": res["row_count"], "sample": res["rows"][:3]})
            except Exception as e:
                explored.append({"relationship": rk, "error": str(e)[:200]})
        _mark(s, "completed" if explored else "skipped", {"relationships": explored}, t0=t0)
        if explored:
            lines.append(f"explored {len(explored)} relationship(s) of the subject")
    if plan is not None:
        db.commit()
    out: dict[str, Any] = {"analysis_views": views, "metric_results": metric_results, "retrieval": retrieval, "records": records}
    if errs:
        out["errors"] = errs
    return {**out, "_summary": "; ".join(lines) or "No additional orchestration needed.", "_status": "error" if errs and not (views or lines) else "ok",
            "_details": {"views": [v["type"] for v in views], "metric_validation": [{"metric": r["metric"]["key"], **r["validation"]} for r in metric_results]}}


def _mask(rows: list[dict[str, Any]], eff: dict[str, Any], tables: list[str]) -> list[dict[str, Any]]:
    denied = {a.split(".", 1)[1] for a in eff.get("denied_attributes") or [] if "." in a}
    if not denied:
        return rows
    return [{k: ("•••" if k in denied else v) for k, v in r.items()} for r in rows]


def _comparison_view(results: list[dict[str, Any]], dim: str) -> dict[str, Any]:
    dims: dict[str, dict[str, Any]] = {}
    for r in results:
        for row in r["rows"]:
            d = dims.setdefault(str(row["dimension"]), {"dimension": row["dimension"]})
            d[r["metric"]["key"]] = row["value"]
            d[f"{r['metric']['key']}__n"] = row.get("sample_size")
    obs = []
    for r in results:
        st, m = r["stats"], r["metric"]
        if not st:
            continue
        fmt = (lambda v: f"{v:.0%}") if m["format"] == "pct" else (lambda v: f"{v:.1f} {m.get('unit') or ''}".strip())
        obs.append(f"{m['name']}: best {st['best']} ({fmt(max(x['value'] for x in r['rows'] if x['dimension'] == st['best']))}), "
                   f"worst {st['worst']} ({fmt(min(x['value'] for x in r['rows'] if x['dimension'] == st['worst']) if m['higher_is_better'] else max(x['value'] for x in r['rows'] if x['dimension'] == st['worst']))}); "
                   f"spread {fmt(st['spread'])} across {st['n']} {r.get('dimension_label') or dim}s")
        for o in st.get("outliers") or []:
            worse = (o["z"] < 0) == m["higher_is_better"]
            obs.append(f"{o['dimension']} is an outlier on {m['name'].lower()} (z = {o['z']:+.1f}, {'worse' if worse else 'better'} than peers)")
        if not r["validation"]["ok"]:
            obs.append(f"{m['name']}: validation issues — {'; '.join(r['validation']['issues'])}")
    first = results[0]
    return {"type": "metric_comparison", "title": f"{', '.join(r['metric']['name'] for r in results)} by {first.get('dimension_label') or dim}",
            "dimension": dim, "dimension_label": first.get("dimension_label") or dim,
            "metrics": [{**r["metric"], "sql": r["sql"], "validation": r["validation"], "stats": r["stats"]} for r in results],
            "rows": sorted(dims.values(), key=lambda x: str(x["dimension"])), "observations": obs, "time_window": first["time_window"],
            "data_sources": sorted({t for r in results for t in _tables(r["sql"])})}


def _tables(sql: str) -> list[str]:
    import re

    return re.findall(r"\b(secdata\.[a-z_]+)\b", sql or "")


# ----------------------------------------------------------------------------- 8. guarded ad hoc SQL
def guard_adhoc(fn: Callable) -> Callable:
    """Policy + plan guard around the core ad-hoc SQL node: no free-form SQL when an approved query, a registered metric
    or a recorded capability gap already answers the request, or when policy forbids it."""

    @node("ad_hoc_query", "Generate and validate SQL")
    def skipped(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        cls = (state.get("request_class") or {}).get("category")
        if cls == "unsupported":
            why = "the request has no governed definition; inventing SQL for it would invent a metric"
        elif state.get("records"):
            why = "the requested records were retrieved through the ontology"
        elif state.get("retrieval") or state.get("metric_results"):
            why = "an approved query or registered metric already answered the request"
        else:
            why = "policy does not allow ad-hoc SQL for this role/domain"
        return {"adhoc": None, "_summary": f"Not run: {why}.", "_status": "skipped"}

    def wrapper(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        cls = (state.get("request_class") or {}).get("category")
        allowed = (state.get("policy") or {}).get("allow_adhoc_sql", True)
        if cls == "unsupported" or state.get("retrieval") or state.get("metric_results") or state.get("records") or not allowed:
            return skipped(state, config)
        return fn(state, config)

    wrapper.__name__ = "ad_hoc_query"
    return wrapper


# ----------------------------------------------------------------------------- 9. diagnosis / pattern discovery
@node("diagnose", "Diagnostic reasoning and signal discovery")
def diagnose(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    cls = (state.get("request_class") or {}).get("category")
    sigs = list(state.get("signals") or [])
    if cls == "diagnostic":
        d = next((s.get("diagnosis") for s in sigs if s.get("diagnosis")), None)
        if not d:
            return {"diagnosis": None, "_summary": "No diagnostic capability produced a diagnosis (subject missing or data insufficient).", "_status": "warning"}
        sup, out = d["supported_factors"], d["ruled_out_factors"]
        hyp = list(dict.fromkeys(h for s in sigs for h in (s.get("hypotheses") or [])))[:5]
        diag = {"subject": d["subject"], "observed_outcome": d["posture"], "supported_factors": sup, "ruled_out_factors": out, "hypotheses": hyp,
                "evidence": [f["evidence"] for f in sup], "methodology": next((s["methodology"] for s in sigs if s.get("diagnosis")), ""),
                "limitations": ["Factors are tested independently; interactions between them are not modelled.",
                                "Synthetic dataset: absolute values illustrate the method, not a real estate."]}
        _mark_python(rt, state)
        return {"diagnosis": diag, "_summary": f"{d['subject']}: {'deteriorating' if d['posture'].get('deteriorating') else 'not deteriorating'}; "
                f"{len(sup)} factor(s) supported by evidence ({', '.join(f['label'].lower() for f in sup[:3]) or 'none'}), {len(out)} ruled out, "
                f"{len(hyp)} hypothesis(es) kept separate.", "_details": {"supported": [f["factor"] for f in sup], "ruled_out": [f["factor"] for f in out]}}
    if cls == "discovery" and len(sigs) >= 2:
        return _cross_signal_patterns(rt, state, config, sigs)
    return {"_summary": "Not needed for this request type.", "_status": "skipped"}


def _mark_python(rt: dict[str, Any], state: AgentState) -> None:
    plan = _plan(rt, state)
    runs = [x for r in state.get("results") or [] for x in ((r.get("values") or {}).get("sandbox_runs") or [])]
    if plan is not None and runs:
        plan.lineage = {**(plan.lineage or {}), "sandbox_executions": runs}
        rt["db"].commit()


CROSS_SIGNAL_CODE = """
import pandas as pd
df = inputs["hits"]
result = {"values": {"patterns": []}}
if len(df):
    g = df.groupby(["entity_type", "entity"]).agg(analyses=("capability", "nunique"), capabilities=("capability", lambda s: sorted(set(s))),
                                                   max_priority=("priority", "max")).reset_index()
    g = g[g["analyses"] >= int(params.get("min_analyses", 2))].sort_values(["analyses", "max_priority"], ascending=False).head(5)
    result["values"]["patterns"] = g.to_dict(orient="records")
    result["calculations"] = ["Cross-signal concentration: entities flagged by >= %d independent capabilities" % int(params.get("min_analyses", 2))]
"""


def _cross_signal_patterns(rt: dict[str, Any], state: AgentState, config: RunnableConfig, sigs: list[dict[str, Any]]) -> dict[str, Any]:
    from secforce_agent.analytics.scoring import score_signal
    from secforce_agent.sandbox import run_python

    eff = state.get("policy") or {}
    plan = _plan(rt, state)
    s = _step(plan, "python")
    if not (eff.get("python") or {}).get("enabled", True):
        _mark(s, "skipped", {"reason": "Python disabled by policy"})
        return {"_summary": "Cross-signal analysis skipped: Python is disabled by policy.", "_status": "skipped"}
    hits = [{"entity_type": e.get("type"), "entity": e.get("name"), "capability": x.get("capability_id"), "priority": x.get("priority", 0)}
            for x in sigs if x.get("classification") != "hypothesis" for e in (x.get("affected_entities") or []) if e.get("name")]
    t0 = time.perf_counter()
    res = run_python(CROSS_SIGNAL_CODE, {"hits": {"columns": ["entity_type", "entity", "capability", "priority"], "rows": hits}}, {"min_analyses": 2},
                     purpose="Cross-signal pattern discovery", origin="registered", limits={k: (eff.get("python") or {}).get(k) for k in ("timeout_seconds", "memory_mb")},
                     db=rt["db"], investigation_id=_inv_id(config), plan_id=plan.id if plan else None)
    if not res.ok:
        _mark(s, "failed", {"sandbox": res.execution_id}, res.error, t0)
        return {"errors": [f"Cross-signal analysis failed: {res.error}"], "_summary": f"Sandbox run failed ({res.status}).", "_status": "error"}
    pats = (res.result or {}).get("values", {}).get("patterns", [])
    new = []
    for p in pats[:2]:
        sc = score_signal({"severity": "high" if p["analyses"] >= 3 else "medium", "business_impact": 0.6, "deviation_z": p["analyses"] / 1.5,
                           "persistence": 0.6, "completeness": 1.0, "trend_change_pct": None, "sample_size": p["analyses"] * 3, "min_sample": 3})
        new.append({"capability_id": None, "capability_name": "Cross-signal pattern analysis", "domain": (state.get("domains") or [{}])[0].get("key", "vulnerability"),
                    "title": f"{p['entity']} is flagged by {p['analyses']} independent analyses", "severity": "high" if p["analyses"] >= 3 else "medium",
                    "summary": f"{p['entity']} ({p['entity_type']}) appears in the findings of {', '.join(p['capabilities'])}. Concentration across independent "
                               f"analyses suggests a systemic problem rather than a single metric outlier.",
                    "entity_type": p["entity_type"], "affected_entities": [{"type": p["entity_type"], "name": p["entity"], "metrics": {"analyses": p["analyses"]}}],
                    "affected_count": 1, "metrics": [{"label": "Independent analyses", "value": p["analyses"], "format": "int"}], "trend": None,
                    "evidence": {"columns": ["capability"], "rows": [{"capability": c} for c in p["capabilities"]], "row_count": len(p["capabilities"]),
                                 "calculations": (res.result or {}).get("calculations", [])},
                    "recommended_action": f"Run a diagnostic review of {p['entity']} with its owner covering all {p['analyses']} findings together.",
                    "time_period": (sigs[0].get("time_period") or {}), "methodology": "Entities appearing in the flagged evidence of multiple capabilities (sandboxed pandas aggregation).",
                    "detection_criteria": "flagged by at least 2 independent capabilities", "scores": sc["components"], "priority": sc["priority"],
                    "confidence": sc["confidence"], "confidence_label": sc["confidence_label"], "classification": "potential", "hypotheses": [],
                    "relationships": [], "sql": [], "data_sources": sorted({t for x in sigs for t in x.get("data_sources") or []}),
                    "how_discovered": f"Secure Python run {res.execution_id} over {len(hits)} flagged entity references", "output_kind": "cross_signal_pattern"})
    _mark(s, "completed", {"sandbox": res.execution_id, "patterns": len(pats)}, t0=t0)
    if plan is not None:
        plan.lineage = {**(plan.lineage or {}), "sandbox_executions": [{"id": res.execution_id, "status": res.status, "purpose": "cross_signal_patterns"}]}
        rt["db"].commit()
    return {"signals": sigs + new, "_summary": f"Sandboxed cross-signal analysis found {len(pats)} entity(ies) flagged by several analyses; added {len(new)} pattern signal(s).",
            "_details": {"sandbox_execution": res.execution_id, "patterns": pats[:5]}}


# ----------------------------------------------------------------------------- 10. additional investigation
@node("investigate_further", "Additional investigation (dynamic plan revision)")
def investigate_further(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db, ex = rt["db"], rt["executor"]
    cls = (state.get("request_class") or {}).get("category")
    if cls not in ("diagnostic", "discovery") or not state.get("approved", True):
        return {"_summary": "Not needed for this request type.", "_status": "skipped"}
    eff = state.get("policy") or {}
    ran = {r["capability_id"] for r in state.get("results") or []}
    top = sorted([s for s in state.get("signals") or [] if s.get("classification") != "hypothesis" and s.get("capability_id")], key=lambda s: -s.get("priority", 0))[:3]
    budget_caps = max(0, int(eff.get("max_capabilities", 12)) - len(ran))
    budget_q = (ex.max_queries or 10**6) - len(ex.log)
    started = (getattr(ex, "run_context", None) or {}).get("started", time.time())
    if time.time() - started > float(eff.get("max_duration_seconds", 600)) * 0.7:
        return {"_summary": "Skipped: investigation is close to its time budget.", "_status": "skipped"}
    cand, outside = [], []
    in_scope = {d["key"] for d in state.get("domains", [])}
    for s in top:
        cap = meta(db).capability(s["capability_id"])
        for f in (cap.follow_ups if cap else []) or []:
            fc = meta(db).capability(f)
            if in_scope and fc is not None and fc.domain not in in_scope and state.get("mode", "interactive") == "interactive":
                outside.append({"capability": f, "domain": fc.domain, "because": s["title"]})  # offered, not run
                continue
            if f not in ran and f not in [c for c, _ in cand]:
                cand.append((f, s["title"]))
    picks = cand[: min(2, budget_caps)] if budget_q > 10 else []
    plan = _plan(rt, state)
    step = _step(plan, "capability", None) if False else (next((x for x in plan.steps if (x.ref or {}).get("kind") == "follow_up"), None) if plan else None)
    if not picks:
        _mark(step, "skipped", {"reason": "no follow-up recommended within budget"})
        if plan:
            db.commit()
        return {"_summary": "No additional investigation needed within the budget.", "_status": "skipped"}
    new_sigs, results, added = [], [], []
    for cid, why in picks:
        cap = meta(db).capability(cid)
        if cap is None or cap.status != "active":
            continue
        d = capability_to_dict(cap)
        reason = policies.check_capability(eff, d)
        if reason:
            continue
        r = run_capability(db, d, executor=ex, ontology=rt["ontology"], llm=None, scope_ids=state.get("scope_ids"))
        for s in r.get("signals", []):
            s["follow_up_of"] = why
        new_sigs += r.get("signals", [])
        results.append({k: v for k, v in r.items() if k not in ("signals", "queries")} | {"signal_count": len(r.get("signals", []))})
        added.append({"capability": cid, "version": cap.version, "because": why, "status": r["status"], "signals": len(r.get("signals", []))})
    if plan is not None:
        for a in added:
            db.add(PlanStep(plan_id=plan.id, seq=len(plan.steps) + 1, step_id=f"f{len(plan.steps) + 1}", kind="capability",
                            title=f"Follow-up {a['capability']} (because: {a['because'][:150]})", ref={"kind": "capability", "key": a["capability"], "version": a["version"], "dynamic": True},
                            status="completed" if a["status"] == "ok" else "failed", attempts=1, output=registry_safe(a), started_at=_now(), finished_at=_now()))
        _mark(step, "completed", {"added": added})
        plan.history = list(plan.history or []) + [{"at": _now().isoformat(), "from": plan.status, "to": plan.status, "actor": "agent",
                                                    "note": "dynamic revision: " + ", ".join(f"added {a['capability']}" for a in added)}]
        plan.versions = {**(plan.versions or {}), "capabilities": {**((plan.versions or {}).get("capabilities") or {}), **{a["capability"]: a["version"] for a in added}}}
        db.commit()
    validated = [s for s in new_sigs if (s.get("evidence") or {}).get("rows")]
    return {"signals": list(state.get("signals") or []) + validated, "results": list(state.get("results") or []) + results,
            "_summary": f"Plan revised with {len(added)} follow-up investigation(s): " + ", ".join(f"{a['capability']} ({a['signals']} signal(s))" for a in added),
            "_details": {"added": added, "outside_domain_scope": outside}}


# ----------------------------------------------------------------------------- 11. findings + evidence
def with_requested_count(fn: Callable) -> Callable:
    """Discovery questions that ask for 'the N most important signals' get at most N ranked findings."""

    def wrapper(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        out = fn(state, config)
        cls = state.get("request_class") or {}
        n = cls.get("requested_count")
        if cls.get("category") == "discovery" and n and out.get("insights"):
            ins = out["insights"]
            findings = [s for s in ins if s.get("classification") != "hypothesis"][:n]
            hyps = [s for s in ins if s.get("classification") == "hypothesis"][:3]
            out["insights"] = findings + hyps
            for i, s in enumerate(out["insights"], 1):
                s["rank"] = i
        return out

    wrapper.__name__ = getattr(fn, "__name__", "score_and_prioritize")
    return wrapper


def _scope_note(state: AgentState) -> str:
    """Which domain(s) the answer used and why; for a single domain, the other domains its findings connect to."""
    scope = state.get("domain_scope") or {}
    if not scope or state.get("mode", "interactive") != "interactive" or not scope.get("domains"):
        return ""
    names = scope.get("names") or {}
    doms = [names.get(d, d) for d in scope["domains"]]
    if scope.get("mode") == "cross":
        corr = sum(1 for i in state.get("insights") or [] if i.get("correlated_with"))
        return (f"\n\n_Scope: cross-domain ({', '.join(doms)}). {scope.get('reason', '')}"
                + (f" {corr} cross-domain link(s) are corroborated by the other domain's own analyses." if corr else "") + "_")
    sugg = state.get("cross_domain_suggestions") or []
    # the related domains and the expand buttons are in the domain panel under the answer (cross_domain_suggestions)
    return (f"\n\n_Scope: {doms[0]} only, the narrowest relevant domain; other domains were not queried"
            + (f" (related: {', '.join(x['domain_name'] for x in sugg)})" if sugg else "") + "._")


def findings_with_context(fn: Callable) -> Callable:
    """Narrative for registry-driven answers (approved query, registered metrics, gaps); otherwise the core narrative plus the diagnosis."""

    @node("generate_findings", "Generate executive findings")
    def own(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        rt = _rt(config)
        emit = rt.get("emit") or (lambda *_: None)
        text = _registry_narrative(state)
        for piece in text.split(" "):
            emit("token", {"text": piece + " "})
        return {"narrative": text, "follow_ups": _follow_ups(state), "_summary": "Narrative generated from governed results (approved query / registered metrics / gap)."}

    def wrapper(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        from secforce_agent.agents.nodes.context import apply_to_insights, context_paragraph

        rt = _rt(config)
        block = None
        if state.get("approved") is not False and (state.get("security_context") or {}).get("items"):
            if state.get("views"):
                block = state["views"][0].get("security_context")
            else:
                insights, block = apply_to_insights(state, rt)
                state = {**state, "insights": insights}
        out = answer(state, config)
        if state.get("approved") is False:
            return out
        if block:
            out["security_context_applied"] = block
            if not state.get("views"):
                out["insights"] = state["insights"]
            para = context_paragraph(block)
            if para:
                (rt.get("emit") or (lambda *_: None))("token", {"text": para})
                out["narrative"] = (out.get("narrative") or "") + para
        note = _scope_note(state)
        if note:
            (_rt(config).get("emit") or (lambda *_: None))("token", {"text": note})
            out["narrative"] = (out.get("narrative") or "") + note
        sugg = [x["question"] for x in state.get("cross_domain_suggestions") or []]
        if sugg:
            out["follow_ups"] = list(dict.fromkeys(sugg[:2] + list(out.get("follow_ups") or [])))[:6]
        return out

    def answer(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        cls = (state.get("request_class") or {}).get("category")
        if state.get("approved") is False:
            return fn(state, config)
        if state.get("records") or (state.get("data_request") and not state.get("insights")):
            return records_first(state, config)
        if cls == "unsupported" or (state.get("retrieval") and not state.get("insights")) or (state.get("metric_results") and not state.get("insights")):
            return own(state, config)
        out = fn(state, config)
        extra = _extra_sections(state)
        if extra:
            emit = _rt(config).get("emit") or (lambda *_: None)
            emit("token", {"text": extra})
            out["narrative"] = (out.get("narrative") or "") + extra
        return out

    def records_first(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        """Data requests: the requested records lead (count, scope, what stands out), then the additional analysis."""
        emit = _rt(config).get("emit") or (lambda *_: None)
        head = _records_narrative(state)
        emit("token", {"text": head})
        follow = _follow_ups(state)
        if not state.get("insights"):
            if (state.get("records") or {}).get("mode") == "analyze":
                more = ("\n\n**Additional analysis**\n\nNone of the catalog analyses that can be restricted to these records flagged them "
                        "against their peers; the profile above is the full picture.")
                emit("token", {"text": more})
                head += more
            extra = _extra_sections(state)
            if extra:
                emit("token", {"text": extra})
            return {"narrative": head + extra, "follow_ups": follow, "_summary": "Narrative generated from the retrieved records and their profile."}
        v = state.get("records") or {}
        analyze = v.get("mode") == "analyze"
        sep = "\n\n**Additional analysis**\n\n" if not analyze else "\n\n**Additional analysis: signals within this set**\n\n"
        emit("token", {"text": sep})
        scoped_q = state.get("question", "")
        if v.get("follow_up"):
            scoped_q = f"{scoped_q} (scope: {v.get('working_set_label') or v.get('title')}; every finding below is restricted to these records)"
        out = fn({**state, "question": scoped_q}, config)
        extra = _extra_sections(state)
        if extra:
            emit("token", {"text": extra})
        out["narrative"] = head + sep + (out.get("narrative") or "") + extra
        out["follow_ups"] = list(dict.fromkeys(follow + list(out.get("follow_ups") or [])))[:5]
        return out

    wrapper.__name__ = "generate_findings"
    return wrapper


def _records_narrative(state: AgentState) -> str:
    v = state.get("records")
    req = state.get("data_request") or {}
    if not v:
        errs = [e for e in state.get("errors") or [] if e.startswith(("Records not retrieved", "Record retrieval failed"))]
        return f"**I couldn't retrieve the requested {req.get('target_name', 'records').lower()} records.** " + (errs[-1] if errs else "")
    plural = dr._plural(v["entity_name"])
    if v.get("mode") == "analyze" and v["row_count"]:
        n = v["row_count"]
        what = f"{n} {plural if n != 1 else v['entity_name'].lower()}"
        text = (f"**Analysis of {v.get('working_set_label') or 'the ' + what}** — {v['title'][0].lower()}{v['title'][1:]}. "
                + (f"I re-read the {what}" if v.get("follow_up") else f"I retrieved the {what}")
                + " and ran only the analyses that can be restricted to them; enterprise-wide trends are left out. "
                  "The records are in the table below (**Download CSV** exports them).")
        hl = (v.get("profile") or {}).get("highlights") or []
        if hl:
            text += "\n\n**What stands out in this set**\n" + "".join(f"- {h}\n" for h in hl[:10])
        return text
    if not v["row_count"]:
        where = f" for {v['anchor']['entity']} {', '.join(v['anchor']['names'][:3])}" if v.get("anchor") else ""
        flt = "; ".join(f"{c.replace('_', ' ')} = {', '.join(vals)}" for c, vals in (v.get("filters") or {}).items())
        return f"**No {plural} found{where}**" + (f" with {flt}" if flt else "") + f". Searched {', '.join(v['data_sources'])}." + _drill_note(v)
    n = v["row_count"]
    if n > len(v["rows"]):
        exported = min(n, v["row_cap"])
        shown = (f" The table below shows the first {len(v['rows'])}; **Download CSV** exports {'all ' if exported == n else ''}{exported}"
                 + (f" (capped at {v['row_cap']} rows by policy)" if exported < n else "") + ".")
    else:
        shown = " All of them are in the table below, and **Download CSV** exports them."
    text = f"**Found {n} {plural if n != 1 else v['entity_name'].lower()}** — {v['title'][0].lower() + v['title'][1:]}.{shown}"
    text += _drill_note(v)
    hl = (v.get("profile") or {}).get("highlights") or []
    if hl:
        text += "\n\n**What stands out in these records**\n" + "".join(f"- {h}\n" for h in hl[:8])
    if v.get("path"):
        text += f"\n_Retrieved via the ontology relationship path {v['path']}, from {', '.join(v['data_sources'])}._"
    return text


def _drill_note(v: dict[str, Any]) -> str:
    """How these records relate to the number or entity of the previous answer they were opened from."""
    d = v.get("drill")
    if d:
        return f"\n\n{'✓' if d['matches'] else '⚠'} {d['text']}"
    if v.get("carried_from"):
        return f"\n\n_Kept on {v['carried_from']} from the previous answer; name another application, or ask across the enterprise, to widen it._"
    return ""


def _fmt(v: Any, fmt: str | None, unit: str | None = None) -> str:
    if v is None:
        return "n/a"
    if fmt == "pct":
        return f"{float(v):.0%}"
    if fmt == "days":
        return f"{float(v):.1f} days"
    if fmt == "int":
        return f"{int(v)}"
    return f"{float(v):.1f}{' ' + unit if unit else ''}" if isinstance(v, (int, float)) else str(v)


def _registry_narrative(state: AgentState) -> str:
    cls = state.get("request_class") or {}
    ctx = state.get("business_context") or {}
    if cls.get("category") == "unsupported":
        rel = ", ".join(f"{m['name']}" for m in ctx.get("metrics", [])[:4])
        return (f"**I can't answer this reliably with the governed knowledge available.** No registered metric, glossary term or analytical "
                f"capability defines **{ctx.get('unknown_measure') or 'what was asked'}**, and I won't invent a business definition or calculation. "
                f"I've logged this as a capability gap for SME review in the Agent Intelligence Studio."
                + (f" Related measures that are registered: {rel}." if rel else " Try asking about a registered measure such as remediation rate, "
                   "mean time to remediate or SLA compliance."))
    if state.get("retrieval"):
        r = state["retrieval"]
        rows, pres = r["rows"], r.get("presentation") or {}
        y, x = pres.get("y"), pres.get("x")
        head = ""
        if rows and x and y and y in rows[0]:
            top = rows[:3]
            head = " Top: " + "; ".join(f"{t.get(x)} ({t.get(y)})" for t in top) + "."
        p = ", ".join(f"{k} = {v}" for k, v in r["params"].items() if k not in ("as_of", "since"))
        return (f"Returned {r['row_count']} row(s) from the approved query **{r['query']['name']}** (v{r['query']['version']}; {p}), "
                f"data as of {r['as_of']}, from {', '.join(r.get('tables') or [])}.{head} This is a direct data retrieval, not an analytical finding.")
    if state.get("metric_results"):
        v = next((x for x in state.get("analysis_views") or [] if x["type"] == "metric_comparison"), None)
        tw = state["metric_results"][0]["time_window"]
        ms = "; ".join(f"**{r['metric']['name']}** v{r['metric']['version']} ({r['metric']['definition'].rstrip('.')})" for r in state["metric_results"])
        obs = " ".join(f"- {o}\n" for o in (v or {}).get("observations", [])[:6])
        return (f"Compared using the registered definitions {ms}, by {(v or {}).get('dimension_label', ctx.get('dimension'))}, "
                f"for {tw['start']} to {tw['end']}.\n\nKey observations:\n{obs}")
    return "No result."


def _extra_sections(state: AgentState) -> str:
    d = state.get("diagnosis")
    out = ""
    if d:
        sup = d["supported_factors"]
        out += "\n\n**What explains it (tested against evidence)**\n"
        out += "".join(f"- Supported: {f['label']} — {f['evidence']}\n" for f in sup) or "- No candidate factor met its evidence threshold.\n"
        if d["ruled_out_factors"]:
            out += "- Ruled out (evidence does not support): " + ", ".join(f["label"].lower() for f in d["ruled_out_factors"]) + "\n"
        if d.get("hypotheses"):
            out += "- Hypotheses still to validate (not findings): " + "; ".join(d["hypotheses"][:3]) + "\n"
    if state.get("metric_results") and state.get("insights"):
        v = next((x for x in state.get("analysis_views") or [] if x["type"] == "metric_comparison"), None)
        if v:
            out += "\n\n**Registered metrics**\n" + "".join(f"- {o}\n" for o in v["observations"][:5])
    return out


def _follow_ups(state: AgentState) -> list[str]:
    cls = (state.get("request_class") or {}).get("category")
    ctx = state.get("business_context") or {}
    if state.get("records"):
        v = state["records"]
        a, ent, pl = v.get("anchor"), v["entity_name"].lower(), dr._plural(v["entity_name"])
        cols, conds, filters = set(v.get("columns") or []), set(v.get("conditions") or []), v.get("filters") or {}
        out = []
        if v.get("mode") != "analyze" and v["row_count"]:
            out.append(f"Analyze these {pl} and show me interesting insights")
        if "sla_due_at" in cols and "overdue" not in conds and v["row_count"] > 1:
            out.append("Show only the ones past their due date")
        sev = next((b for b in (v.get("profile") or {}).get("breakdowns") or [] if b["column"] == "severity"), None)
        if sev and len(sev["items"]) > 1 and "severity" not in filters:
            out.append(f"Show only the {sev['items'][0]['value']} ones")
        if "is_recurrence" in cols and "recurring" not in conds and any("recurrence" in h for h in (v.get("profile") or {}).get("highlights") or []):
            out.append("Show only the recurring ones")
        apps = (v.get("scope") or {}).get("application_id") or []
        if a and a["entity"] == "application" and len(apps) == 1:
            out.append(f"Why is the vulnerability posture of {a['names'][0]} deteriorating?")
        return out[:4]
    if cls == "unsupported":
        return ["Compare remediation performance across application owners.", "Which applications are not remediating vulnerabilities effectively?"]
    if state.get("retrieval"):
        rows = state["retrieval"]["rows"]
        name = (rows[0].get("application") if rows else None)
        return [f"Why is the vulnerability posture of {name} deteriorating?"] if name else [] + ["Compare remediation performance across application owners."]
    if state.get("metric_results"):
        dim = ctx.get("dimension") or "team"
        return [f"Which {dim.replace('_', ' ')}s are not remediating effectively?", "Analyze all vulnerability data and identify the 10 most important security signals."]
    return []


@node("assemble_evidence", "Assemble evidence, lineage and output schemas")
def assemble_evidence(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db = rt["db"]
    plan = _plan(rt, state)
    cls = state.get("request_class") or {}
    ctx = state.get("business_context") or {}
    queries_log = state.get("queries") or []
    sources = sorted({t for q in queries_log for t in q.get("tables", [])})
    lineage_findings = []
    conform: list[dict[str, Any]] = []
    for i, s in enumerate(state.get("insights") or []):
        lineage_findings.append({"rank": s.get("rank", i + 1), "title": s["title"], "classification": s.get("classification"),
                                 "capability": s.get("capability_id"), "capability_version": next((c.get("version") for c in state.get("capabilities") or [] if c["id"] == s.get("capability_id")), None),
                                 "playbook": (s.get("playbook") or {}).get("key"), "sql_count": len(s.get("sql") or []), "data_sources": s.get("data_sources") or [],
                                 "relationships": [r.get("key") for r in s.get("relationships") or []], "follow_up_of": s.get("follow_up_of")})
        if s.get("classification") != "hypothesis":
            c = schemas.conform(db, "security_signal", {**s, "data_sources": s.get("data_sources") or sources})
            conform.append({"item": s["title"][:80], **c})
    report = None
    if cls.get("category") == "diagnostic" and state.get("diagnosis"):
        conform.append({"item": "diagnosis", **schemas.conform(db, "diagnostic_explanation", state["diagnosis"])})
    if cls.get("category") == "discovery":
        report = {"objective": ctx.get("objective") or state.get("question", ""), "analysis_plan": {"id": (state.get("analysis_plan") or {}).get("id"),
                  "steps": len(plan.steps) if plan else 0}, "methodology": sorted({s.get("methodology", "")[:200] for s in state.get("insights") or [] if s.get("methodology")}),
                  "findings": [{"rank": s.get("rank"), "title": s["title"], "severity": s.get("severity"), "confidence": s.get("confidence"),
                                "classification": s.get("classification")} for s in state.get("insights") or [] if s.get("classification") != "hypothesis"],
                  "hypotheses": ([s["title"] for s in state.get("insights") or [] if s.get("classification") == "hypothesis"]
                                 or list(dict.fromkeys(h for s in state.get("insights") or [] for h in (s.get("hypotheses") or [])))[:5]
                                 or ["No open hypotheses: every result above is an evidence-backed finding."]),
                  "evidence": [{"title": s["title"], "rows": (s.get("evidence") or {}).get("row_count")} for s in state.get("insights") or []],
                  "conclusions": (state.get("narrative") or "")[:1500], "recommendations": [s.get("recommended_action") for s in state.get("insights") or [] if s.get("recommended_action")][:10],
                  "limitations": ["Capabilities run within the policy budget; not every catalog capability was executed.", "Synthetic dataset."]}
        conform.append({"item": "investigation report", **schemas.conform(db, "investigation_report", report)})
    for v in state.get("analysis_views") or []:
        if v["type"] == "data_table":
            conform.append({"item": v["title"], **schemas.conform(db, "data_table", {**v, "data_sources": v.get("data_sources") or sources})})
        elif v["type"] == "metric_comparison":
            conform.append({"item": v["title"], **schemas.conform(db, "metric_comparison", v)})
    gap = None
    und = state.get("understanding") or {}
    if (und.get("catalog_fit") == "none" and not state.get("capabilities") and state.get("mode") == "interactive" and cls.get("category") != "unsupported"
            and not ctx.get("query") and not state.get("data_request")):  # an approved query or a record request is not a catalog gap
        # the model found no capability for the question: it was answered another way (a data query), but the catalog has a gap
        gap = _record_gap(db, state, config, catalog_miss=und)
    elif cls.get("category") == "unsupported" or (not state.get("insights") and not state.get("analysis_views") and not state.get("adhoc")
                                                 and not state.get("views") and state.get("approved", True) and state.get("mode") == "interactive"):
        gap = _record_gap(db, state, config)
    sandbox = [x for r in state.get("results") or [] for x in ((r.get("values") or {}).get("sandbox_runs") or [])] + \
        [{"id": t["details"].get("sandbox_execution")} for t in state.get("trace") or [] if t.get("node") == "diagnose" and (t.get("details") or {}).get("sandbox_execution")]
    lineage = {"findings": lineage_findings, "queries": [{"purpose": q.get("purpose"), "tables": q.get("tables"), "status": q.get("status"), "rows": q.get("rows")} for q in queries_log],
               "data_sources": sources, "sandbox_executions": sandbox, "output_conformance": conform,
               "versions": (plan.versions if plan else {}), "metrics": [{"key": r["metric"]["key"], "version": r["metric"]["version"]} for r in state.get("metric_results") or []]}
    if plan is not None:
        plan.lineage = registry_safe({**(plan.lineage or {}), **lineage})
        failed = any(s.status == "failed" for s in plan.steps)
        corr = next((x for x in plan.steps if (x.ref or {}).get("kind") == "cross_domain" and x.status == "pending"), None)
        if corr is not None:
            xs = [i for i in state.get("insights") or [] if i.get("cross_domain")]
            _mark(corr, "completed", {"cross_domain_links": len(xs), "corroborated": sum(1 for i in xs if i.get("correlated_with"))})
        for s in plan.steps:
            if s.status == "pending" and s.kind in ("validate", "llm") and state.get("approved", True) and not (s.ref or {}).get("kind"):
                _mark(s, "completed")  # validate_signals and generate_findings have run by now
            elif s.status == "pending":
                s.status = "skipped" if state.get("approved", True) else "cancelled"
        if plan.status in ("running", "approved"):
            planning.transition(plan, "failed" if failed and not (state.get("insights") or state.get("analysis_views")) else "completed",
                                note="steps failed: " + ", ".join(s.step_id for s in plan.steps if s.status == "failed") if failed else "")
        db.commit()
    analysis = {"category": cls.get("category"), "subtype": cls.get("subtype"), "complexity": cls.get("complexity"), "reasons": cls.get("reasons"),
                "plan_id": (state.get("analysis_plan") or {}).get("id"), "plan_status": plan.status if plan else None,
                "terms": [{k: t[k] for k in ("name", "version", "matched", "definition")} for t in ctx.get("terms", [])],
                "metrics": [{k: m[k] for k in ("key", "name", "version")} for m in ctx.get("metrics", [])],
                "views": state.get("analysis_views") or [], "diagnosis": state.get("diagnosis"), "report": report, "gap": gap,
                "versions": plan.versions if plan else {}, "output_conformance": conform,
                "query": (ctx.get("query") or {}).get("key"), "dimension": ctx.get("dimension"),
                "retrieval_rows": (state.get("retrieval") or {}).get("row_count"),
                "requires_approval": (state.get("analysis_plan") or {}).get("requires_approval", False),
                "output_schemas": sorted({c["schema"] for c in conform}), "sources": sources,
                "security_context": state.get("security_context_applied") or _context_selected(state),
                "python_used": bool(sandbox), "policy": {k: (state.get("policy") or {}).get(k) for k in ("role", "max_queries", "max_rows", "allow_adhoc_sql")}}
    ok = sum(1 for c in conform if c["ok"])
    return {"analysis": registry_safe(analysis), "lineage": lineage,
            "_summary": f"Lineage recorded for {len(lineage_findings)} finding(s) over {len(sources)} source table(s); {ok}/{len(conform)} output(s) conform to their schema"
                        + (f"; capability gap #{gap['id']} recorded" if gap else "") + ".",
            "_details": {"output_conformance": conform, "sandbox_executions": sandbox, "data_sources": sources}}


def _context_selected(state: AgentState) -> dict[str, Any] | None:
    """Security context that was selected but had nothing to apply to (still cited, with why it was selected)."""
    sc = state.get("security_context") or {}
    if not sc.get("items"):
        return None
    from secforce_agent.context.items import ContextItem

    return {"items": [{**ContextItem.from_artifact(x).brief(), "why_selected": (sc.get("why") or {}).get(x["key"], []), "used_for": [],
                       "status": "referenced", "notes": []} for x in sc["items"]], "missing_data": [], "facts": [], "signals": []}


def _record_gap(db, state: AgentState, config: RunnableConfig, catalog_miss: dict[str, Any] | None = None) -> dict[str, Any]:
    ctx = state.get("business_context") or {}
    q = (state.get("question") or "").strip()
    missing = {"measure": ctx.get("unknown_measure"), "terms": [t["name"] for t in ctx.get("terms", [])], "entities": [e["key"] for e in state.get("entities") or []],
               "set_aside_capabilities": [c["id"] for c in state.get("blocked_capabilities") or []],
               "reason": "no registered definition for the requested measure" if ctx.get("unknown_measure") else "no capability, metric or approved query matched"}
    if catalog_miss is not None:
        answered = bool(state.get("adhoc") or state.get("analysis_views") or state.get("views") or state.get("records") or state.get("retrieval"))
        missing.update(reason="the language model found no catalog capability that answers the question" + (", so it was answered with a data query" if answered else ""),
                       needed_capability=catalog_miss.get("missing_capability") or None,
                       considered=[{k: p.get(k) for k in ("id", "confidence", "reason")} for p in catalog_miss.get("set_aside_picks") or []])
    existing = db.scalar(select(CapabilityGap).where(CapabilityGap.question == q, CapabilityGap.status == "open"))
    if existing:
        existing.occurrences += 1
        existing.investigation_id = _inv_id(config)
        g = existing
    else:
        g = CapabilityGap(question=q, investigation_id=_inv_id(config), category=(state.get("request_class") or {}).get("category", "unsupported"),
                          missing=missing, resolution="general_purpose_path" if catalog_miss is not None else "explained_limitation")
        db.add(g)
    db.flush()
    from secforce_shared.studio.registry import audit

    audit(db, "capability_gap", "capability_gap", str(g.id), investigation_id=_inv_id(config), question=q[:300])
    db.commit()
    return {"id": g.id, "missing": missing, "occurrences": g.occurrences}
