"""LangGraph nodes. Nodes are generic orchestration: all domain/business logic comes from the
ontology, the analytical catalog and playbooks (metadata), so adding a domain needs no node changes.

Runtime resources (DB session, executor, LLM, event emitter) arrive via config["configurable"].
"""
from __future__ import annotations

import logging

import functools
import time
from typing import Any, Callable

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from secforce_agent.agents import domain_scope, grouping
from secforce_agent.agents import perspectives as persp
from secforce_agent.agents.units import durations_in_days
from secforce_agent.agents.state import AgentState
from secforce_agent.exploration import intent as explore_intent
from secforce_agent.exploration.applications import LENSES, ApplicationRiskModel
from secforce_agent.analytics.runner import capability_to_dict, check_executable, playbook_to_dict, run_capability
from secforce_agent.analytics.scoring import score_signal
from secforce_shared.data_access.sql_validator import SQLValidationError
from secforce_agent.metadata import meta
from secforce_shared.ontology.service import OntologyService, RelationshipError

SIGNAL_ENDPOINTS = ["security_incident", "third_party", "application", "vulnerability", "asset", "risk_finding", "business_service"]

log = logging.getLogger(__name__)


PRIMARY_BOOST = 40.0  # primary-domain capabilities rank ahead of context-domain ones
PRIMARY_EXTRA = 2     # primary-domain capabilities added for cross-domain questions when the hints have none


def _primary_candidates(state: AgentState, active: dict[str, dict[str, Any]], onto: OntologyService, primary: str,
                        exclude: set[str]) -> list[tuple[float, dict[str, Any], str]]:
    """Rank primary-domain capabilities for a cross-domain question.

    A capability scores for using the question's subject entity, for using an entity that has a direct ontology
    relationship to an entity from another mentioned domain (it can bridge to the context domain), and for keyword hits.
    """
    question = (state.get("question") or "").lower()
    subject = state.get("subject_entity")
    entity_dom = {e["key"]: e["domain"] for e in state.get("entities", [])}
    other_ents = {k for k, d in entity_dom.items() if d != primary}
    bridges: set[str] = set()
    for r in onto.relationships(active_only=True):
        if onto.active_implementation(r) is None:
            continue
        if r.target_entity in other_ents:
            bridges.add(r.source_entity)
        if r.source_entity in other_ents:
            bridges.add(r.target_entity)
    out = []
    for c in active.values():
        if c["domain"] != primary or c["id"] in exclude:
            continue
        req = set(c.get("required_entities") or [])
        uses_subject = bool(subject and subject in req)
        bridge = sorted(req & bridges)
        kw = sum(1 for k in c.get("keywords") or [] if len(k) > 3 and k.lower() in question)
        score = 6 * uses_subject + 8 * bool(bridge) + 3 * kw + float(c.get("priority", 50)) / 100
        if score < 6:
            continue
        reasons = (["uses the question's subject"] if uses_subject else []) + ([f"links to the other domain through {', '.join(bridge)}"] if bridge else []) \
            + ([f"{kw} keyword match(es)"] if kw else [])
        out.append((score, c, "primary-domain analysis: " + "; ".join(reasons)))
    out.sort(key=lambda x: -x[0])
    return out


def _plural(name: str) -> str:
    """English plural for entity display names (Third Party -> Third Parties, Vulnerability -> Vulnerabilities)."""
    if name.endswith("y") and not name.endswith(("ay", "ey", "oy", "uy")):
        return name[:-1] + "ies"
    if name.endswith(("s", "x", "ch", "sh")):
        return name + "es"
    return name + "s"


def _rt(config: RunnableConfig) -> dict[str, Any]:
    return config["configurable"]["runtime"]


def node(name: str, title: str) -> Callable:
    """Wrap a node: time it, emit start/finish events and append a UI-safe trace record."""

    def deco(fn: Callable[[AgentState, RunnableConfig], dict[str, Any]]):
        @functools.wraps(fn)
        def wrapper(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
            rt = _rt(config)
            emit = rt.get("emit") or (lambda *_: None)
            emit("node_start", {"node": name, "title": title})
            t0 = time.perf_counter()
            q0 = len(rt["executor"].log)
            try:
                out = fn(state, config) or {}
                status = out.pop("_status", "ok")
            except Exception as e:  # keep the investigation alive and record the failure
                if type(e).__name__ in ("GraphInterrupt", "Interrupt") or e.__class__.__module__.startswith("langgraph"):
                    raise
                out, status = {"errors": [f"{title}: {type(e).__name__}: {str(e)[:300]}"], "_summary": f"Failed: {str(e)[:200]}"}, "error"
            summary = out.pop("_summary", "")
            details = out.pop("_details", {})
            new_queries = rt["executor"].log[q0:]
            rec = {"node": name, "title": title, "summary": summary, "details": details, "status": status,
                   "duration_ms": int((time.perf_counter() - t0) * 1000), "queries": len(new_queries)}
            emit("node_end", rec)
            out["trace"] = [rec]
            if new_queries:
                out["queries"] = new_queries
            return out

        return wrapper

    return deco


# ----------------------------------------------------------------------------- 1. understand
@node("understand", "Understand the request")
def understand(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db, llm = rt["db"], rt["llm"]
    mode = state.get("mode", "interactive")
    if mode in ("discovery", "scheduled"):
        u = {"intent": "discovery" if not state.get("requested_capabilities") else "question",
             "domains": state.get("requested_domains") or [], "capability_ids": state.get("requested_capabilities") or [],
             "entity_terms": [], "time_window_days": state.get("lookback_days"),
             "reasoning": f"{mode.capitalize()} run for domains {state.get('requested_domains') or 'all'}."}
        return {"understanding": u, "_summary": u["reasoning"], "_details": {"intent": u["intent"]}}
    question = state.get("question", "")
    focus = (state.get("context") or {}).get("focus")
    # Conversational exploration (rank / drill down / compare) is recognised first, without a model call.
    apps, units = _application_index(rt["executor"])
    req = explore_intent.detect(question, apps, units, focus)
    if req:
        return _explore_understanding(req, apps, llm, "conversation rules")
    domains = [{"key": d.key, "name": d.name, "keywords": d.keywords or []} for d in meta(db).enabled_domains()]
    caps = [capability_to_dict(c) for c in meta(db).active_capabilities()]
    ents = [{"name": e.name, "domain": e.domain} for e in rt["ontology"].entities()]
    u = dict(state.get("pre_understanding") or {}) or llm.understand(question, domains, caps, ents).model_dump()
    fu = (state.get("context") or {}).get("follow_up") or {}
    if u.get("intent") in ("rank", "drilldown", "compare"):
        req = explore_intent.detect(question, apps, units, focus, llm_hint=u)
        if req:
            return _explore_understanding(req, apps, llm, f"{llm.provider} intent '{u['intent']}'")
        u["intent"] = "question"
    if state.get("requested_domains"):
        u["domains"] = list(dict.fromkeys(state["requested_domains"] + u.get("domains", [])))
    summary = u.get("reasoning") or f"Intent: {u.get('intent')}"
    if fu.get("kind"):
        summary = (f"Follow-up taken as {'a request for records' if fu['kind'] == 'records' else 'a new analysis' if fu['kind'] == 'analysis' else 'a change to the view'}"
                   f", not a drill-down into an earlier signal ({fu.get('decided_by')}: {fu.get('why')}). ") + summary
    if u.get("capability_picks"):
        summary += f" Capabilities proposed by {u.get('picked_by') or 'the language model'}: " + ", ".join(f"{p['id']} ({p['confidence']})" for p in u["capability_picks"]) + "."
    if (u.get("picked_by") or "").startswith("keyword rules (") and "failed" in u["picked_by"]:
        summary += f" The language model was not used: {u['picked_by'].split('(', 1)[1].rstrip(')')}."
    if u.get("catalog_fit") == "none" and llm.is_live:
        summary += (" No catalog capability answers this" + (f" (needed: {u['missing_capability']})" if u.get("missing_capability") else "")
                    + "; it will be answered with a data query and recorded as a catalog gap.")
    elif u.get("catalog_fit") == "partial" and u.get("missing_capability"):
        summary += f" The catalog answers part of it; missing: {u['missing_capability']}."
    return {"understanding": u, "explore": None, "_summary": summary,
            "_details": {"intent": u.get("intent"), "domains": u.get("domains"), "capability_hints": u.get("capability_ids"),
                         "capability_picks": u.get("capability_picks"), "catalog_fit": u.get("catalog_fit"), "picked_by": u.get("picked_by"),
                         "missing_capability": u.get("missing_capability") or None, "set_aside_picks": u.get("set_aside_picks") or [],
                         "time_window_days": u.get("time_window_days"), "provider": llm.provider, "follow_up": fu or None}}


def _application_index(executor) -> tuple[dict[str, str], list[str]]:
    try:
        rows = executor.run("SELECT ap.application_id, ap.name, ap.business_unit FROM secdata.applications ap", {},
                            purpose="Index application names for conversational references", max_rows=5000).rows
    except Exception:  # exploration is optional; analytical questions still work
        return {}, []
    return {r["application_id"]: r["name"] for r in rows}, sorted({r["business_unit"] for r in rows if r.get("business_unit")})


def _explore_understanding(req, apps: dict[str, str], llm, how: str) -> dict[str, Any]:
    names = [apps.get(i, i) for i in req.entity_ids]
    what = {"rank": f"rank applications by {'remediation failure' if req.lens == 'remediation' else 'security concern'} (top {req.limit}"
                    + (f", {req.business_unit}" if req.business_unit else "") + ")",
            "drilldown": f"drill into {', '.join(names)}",
            "compare": f"compare {', '.join(names)}"}[req.action]
    reasoning = f"Exploration request: {what}; targets resolved from {req.resolved_by} ({how})."
    u = {"intent": req.action, "domains": ["vulnerability"], "entity_terms": ["application"], "capability_ids": [],
         "time_window_days": None, "reasoning": reasoning, "lens": req.lens, "limit": req.limit}
    return {"understanding": u, "explore": req.to_dict(), "_summary": reasoning,
            "_details": {"intent": req.action, "lens": req.lens, "targets": names, "resolved_by": req.resolved_by, "provider": llm.provider}}


# ----------------------------------------------------------------------------- 2. identify domain
@node("identify_domain", "Identify InfoSec domain")
def identify_domain(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db, onto = rt["db"], rt["ontology"]
    all_domains = {d.key: d for d in meta(db).enabled_domains()}
    keys = [k for k in (state.get("understanding", {}).get("domains") or []) if k in all_domains]
    how = "request classification"
    if not keys and state.get("question"):
        matches = onto.resolve_terms(state["question"])
        keys = list(dict.fromkeys(m.domain for m in matches[:3]))
        how = "ontology entity matches"
    if not keys and state.get("mode") in ("discovery", "scheduled"):
        keys = list(all_domains)
        how = "all enabled domains"
    # The primary domain is the domain of what the question is about (its subject), so that
    # "incidents connected to vulnerable servers" leads with SOC analysis and uses VM as context.
    primary, subject = None, None
    if state.get("mode", "interactive") not in ("discovery", "scheduled") and not state.get("requested_capabilities"):
        subj = onto.resolve_subject(state.get("question", "")) if state.get("question") else None
        if subj and subj.domain in all_domains:
            primary, subject = subj.domain, subj
        elif (llm_primary := state.get("understanding", {}).get("primary_domain")) in all_domains:
            primary = llm_primary
        elif keys:
            primary = keys[0]
        if primary:
            keys = [primary] + [k for k in keys if k != primary]
    # domain-first: the narrowest relevant domain unless cross-domain analysis was asked for or approved (agents/domain_scope.py)
    ctx = state.get("context") or {}
    scope = domain_scope.decide(onto, [{"key": k, "name": d.name} for k, d in all_domains.items()], state.get("question", ""),
                                mode=state.get("mode", "interactive"), requested=state.get("requested_domains") or None, primary=primary,
                                previous=ctx.get("previous"), expand=ctx.get("expand_domains"), llm_domains=keys)
    if state.get("requested_capabilities"):  # a job that names its capabilities is scoped by them
        scope = {**scope, "domains": list(dict.fromkeys(scope["domains"] + keys)), "requested_by": "job"}
        scope["mode"] = "cross" if len(scope["domains"]) > 1 else "single"
    keys = scope["domains"] or keys[:1]
    primary = scope.get("primary") or primary
    doms = [{"key": k, "name": all_domains[k].name, "color": all_domains[k].color} for k in keys]
    summary = domain_scope.describe(scope) or f"Analysing {', '.join(d['name'] for d in doms) or 'no specific domain'} (from {how})."
    if primary and len(doms) > 1 and subject:
        summary += f" Led by {all_domains[primary].name}, because the question asks about {_plural(subject.name).lower()}."
    return {"domains": doms, "primary_domain": primary, "subject_entity": subject.key if subject else None, "domain_scope": scope, "_summary": summary,
            "_details": {"domains": [d["name"] for d in doms], "primary_domain": primary, "scope": scope.get("mode"),
                         "requested_by": scope.get("requested_by"), "reason": scope.get("reason"),
                         "not_used": [scope["names"].get(k, k) for k in scope.get("suggested") or []],
                         "subject": f"{subject.name} ({subject.matched_on})" if subject else None}}


# ----------------------------------------------------------------------------- 3. resolve entities
@node("resolve_entities", "Resolve ontology entities")
def resolve_entities(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    onto: OntologyService = _rt(config)["ontology"]
    dom_keys = [d["key"] for d in state.get("domains", [])]
    matches = onto.resolve_terms(state.get("question", ""), dom_keys) if state.get("question") else []
    ents: dict[str, dict[str, Any]] = {m.key: {"key": m.key, "name": m.name, "domain": m.domain, "score": m.score, "matched_on": m.matched_on}
                                       for m in matches}
    # entities required by hinted / requested capabilities
    hinted = (state.get("understanding", {}).get("capability_ids") or []) + (state.get("requested_capabilities") or [])
    db = _rt(config)["db"]
    for cid in hinted:
        cap = meta(db).capability(cid)
        for ek in (cap.required_entities if cap else []) or []:
            e = onto.entity(ek)
            if e and ek not in ents:
                ents[ek] = {"key": ek, "name": e.name, "domain": e.domain, "score": 0.5, "matched_on": f"required by {cid}"}
    if not ents and state.get("mode") in ("discovery", "scheduled"):
        for e in onto.entities():
            if e.domain in dom_keys:
                ents[e.key] = {"key": e.key, "name": e.name, "domain": e.domain, "score": 0.3, "matched_on": "domain scope"}
    out = sorted(ents.values(), key=lambda x: -x["score"])
    for e in out:
        ent = onto.entity(e["key"])
        e["source_table"] = ent.source_table if ent else None
        e["is_custom"] = bool(ent.is_custom) if ent else False
    return {"entities": out, "_summary": f"Resolved {len(out)} entities: {', '.join(e['name'] for e in out[:8])}" if out else "No ontology entities matched.",
            "_details": {"entities": [{k: e[k] for k in ("name", "domain", "matched_on")} for e in out[:12]]}}


# ----------------------------------------------------------------------------- 4. relationships
@node("discover_relationships", "Discover entity relationships")
def discover_relationships(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    onto: OntologyService = _rt(config)["ontology"]
    keys = [e["key"] for e in state.get("entities", [])]
    rels = onto.relationships_among(keys, include_neighbors=len(keys) <= 3)
    out = []
    for r in rels:
        impl = onto.active_implementation(r)
        out.append({"key": r.key, "name": r.name, "source": r.source_entity, "target": r.target_entity, "domain": r.domain,
                    "cardinality": r.cardinality, "executable": impl is not None, "is_custom": r.is_custom,
                    "cross_domain": (onto.entity(r.source_entity).domain if onto.entity(r.source_entity) else None)
                    != (onto.entity(r.target_entity).domain if onto.entity(r.target_entity) else None)})
    return {"relationships": out, "_summary": f"{len(out)} relationships available ({sum(r['cross_domain'] for r in out)} cross-domain).",
            "_details": {"relationships": [f"{r['source']} {r['name']} {r['target']}" for r in out[:15]]}}


# ----------------------------------------------------------------------------- 5. select capabilities
@node("select_capabilities", "Select analytical capabilities")
def select_capabilities(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db, onto, limits = rt["db"], rt["ontology"], rt["limits"]
    mode = state.get("mode", "interactive")
    dom_keys = [d["key"] for d in state.get("domains", [])]
    active = {c.id: capability_to_dict(c) for c in meta(db).active_capabilities()}
    asked = persp.asked_perspectives(state.get("question") or "")
    entity_keys = {e["key"] for e in state.get("entities", [])}
    chosen: list[tuple[float, dict[str, Any], str]] = []
    if state.get("requested_capabilities"):
        for cid in state["requested_capabilities"]:
            if cid in active:
                chosen.append((100.0, active[cid], "requested by job configuration"))
        budget = len(chosen)
    elif mode in ("discovery", "scheduled") or state.get("understanding", {}).get("intent") == "discovery":
        for c in active.values():
            if dom_keys and c["domain"] not in dom_keys:
                continue
            chosen.append((float(c.get("priority", 50)), c, f"discovery ranking (business priority {c.get('priority')})"))
        budget = int(limits.get("discovery_max_capabilities", 12))
    else:
        und = state.get("understanding", {})
        hints = und.get("capability_ids") or []
        picks = {p["id"]: p for p in und.get("capability_picks") or []}
        no_fit = und.get("catalog_fit") == "none"
        primary = state.get("primary_domain")
        seen: set[str] = set()
        for rank, cid in enumerate(hints):
            if cid in active:
                c = active[cid]
                overlap = len(entity_keys & set(c["required_entities"]))
                boost = PRIMARY_BOOST if primary and c["domain"] == primary else 0
                pboost, pwhy = persp.boost(c, asked)
                p = picks.get(cid)
                said = f"; proposed with {p['confidence']} confidence: {p['why']}" if p and p.get("why") else ""
                chosen.append((50 - rank * 10 + overlap * 2 + boost + pboost, c, f"matched the question (rank {rank + 1}, {overlap} entity overlaps)"
                               + (" in the primary domain" if boost else "") + (f"; {pwhy}" if pwhy else "") + said))
                seen.add(cid)
        # the model judged that nothing in the catalog answers the question: do not fall back to the nearest capability by keywords
        if not no_fit and asked and asked[0] != "descriptive" and not any((c.get("analytics_type") or "descriptive") == asked[0] for _, c, _ in chosen):
            # the question asks for a perspective (e.g. a prediction) that no matched capability gives as its primary output
            best = persp.best_of_type(asked[0], active, state.get("question") or "", set(dom_keys), seen, entity_keys)
            if best:
                chosen.append(best)
                seen.add(best[1]["id"])
        if primary and len(state.get("domains", [])) > 1 and not no_fit:
            # A cross-domain question: make sure the subject's own domain is analysed, not only the context domains.
            for score, c, why in _primary_candidates(state, active, onto, primary, exclude=seen)[:PRIMARY_EXTRA]:
                chosen.append((score + PRIMARY_BOOST, c, why))
                seen.add(c["id"])
            # ... and every other domain in scope gets its own domain agent (its best-matching capability)
            for d in state["domains"][1:]:
                if not any(c["domain"] == d["key"] for _, c, _ in chosen):
                    cands = _primary_candidates(state, active, onto, d["key"], exclude=seen)[:1] or sorted(
                        [(float(c.get("priority", 50)) / 10, c, f"highest-priority {d['name']} analysis")
                         for c in active.values() if c["domain"] == d["key"] and c["id"] not in seen and c.get("category") != "diagnostic"
                         and c.get("playbook_key") != "posture_deterioration_diagnosis"], key=lambda x: -x[0])[:1]
                    for score, c, why in cands:
                        chosen.append((score, c, f"{d['name']} agent for the cross-domain analysis: {why}"))
                        seen.add(c["id"])
        budget = int(limits.get("max_capabilities_per_run", 4))
        if len(state.get("domains", [])) > 1:
            budget = max(budget, len(state["domains"]) + 1)
    grouping_check = None
    if mode == "interactive" and not state.get("requested_capabilities") and state.get("understanding", {}).get("intent") != "discovery":
        chosen, grouping_check = _apply_grouping(state, active, onto, chosen)
    chosen.sort(key=lambda x: -x[0])
    in_scope = {d["key"] for d in state.get("domains", [])}
    outside = []
    if mode == "interactive" and in_scope and not state.get("requested_capabilities"):
        # domain-first: another domain's capability runs only when that domain is in scope (asked for or approved)
        outside = [{"id": c["id"], "name": c["name"], "domain": c["domain"]} for _, c, _ in chosen if c["domain"] not in in_scope]
        chosen = [x for x in chosen if x[1]["domain"] in in_scope]
    selected, blocked = [], []
    runnable = []
    for score, c, why in chosen:
        problems = check_executable(c, onto)
        if problems:
            blocked.append({"id": c["id"], "name": c["name"], "reason": "; ".join(problems)})
            continue
        runnable.append((score, c, why))
    if mode == "interactive" and len(in_scope) > 1:
        # cross-domain: each domain in scope keeps its best analysis (its domain agent) before the budget is filled by score
        for d in state.get("domains", []):
            best = next(((sc, c, why) for sc, c, why in runnable if c["domain"] == d["key"]), None)
            if best and len(selected) < budget:
                selected.append({**best[1], "selection_reason": best[2], "selection_score": round(best[0], 2)})
    for score, c, why in runnable:
        if len(selected) < budget and c["id"] not in {x["id"] for x in selected}:
            selected.append({**c, "selection_reason": why, "selection_score": round(score, 2)})
    extra = []
    if (mode == "interactive" and selected and not state.get("requested_capabilities") and not grouping_check
            and state.get("understanding", {}).get("intent") != "discovery" and (state.get("request_class") or {}).get("category") != "discovery"):
        # other perspectives on the same subject: run a few, show them only when material (validate_signals)
        n = int(limits.get("max_complementary_per_run", 2))
        for score, c, why in persp.complementary(selected, active, state.get("question") or "", asked, in_scope or set(dom_keys), n):
            problems = check_executable(c, onto)
            if problems:
                blocked.append({"id": c["id"], "name": c["name"], "reason": "; ".join(problems)})
                continue
            extra.append({**c, "selection_reason": why, "selection_score": round(score, 2), "complementary": True})
    selected += extra
    summary = (f"Selected {len(selected)} capabilit{'y' if len(selected) == 1 else 'ies'}: " + ", ".join(f"{c['id']} {c['name']}" for c in selected)
               if selected else "No catalog capability matches; will explore the ontology directly.")
    off = sorted({c.inactive_reason for c in meta(db).capabilities() if getattr(c, "inactive_reason", None)
                  and "switched off" in (c.inactive_reason or "")})
    if not active and off:
        summary = f"No capability is available: {off[0]}. The question is answered with data queries."
    elif not selected and (state.get("understanding") or {}).get("catalog_fit") == "none":
        need = (state.get("understanding") or {}).get("missing_capability")
        summary = ("No catalog capability answers this question" + (f" (needed: {need})" if need else "")
                   + "; it will be answered with a data query, and the gap is recorded for review.")
    if grouping_check and not grouping_check["covered"] and (state.get("understanding") or {}).get("catalog_fit") == "none":
        summary = summary.replace("answered with a data query", f"answered with a data query grouped by {grouping_check['label']}")
    elif grouping_check and not grouping_check["covered"]:
        summary = (f"No catalog capability groups results by {grouping_check['label']}; will query the data grouped by "
                   f"{grouping_check['label']} instead of answering per application.")
    if extra:
        summary += " Also checking " + ", ".join(f"{c['id']} ({c['analytics_type']})" for c in extra) + " for material outcomes from other perspectives."
    if asked:
        summary = f"Question asks: {', '.join(asked)}. " + summary
    if blocked:
        summary += f" {len(blocked)} blocked by ontology state."
    if outside:
        summary += f" {len(outside)} from other domains not run (outside the domain scope): " + ", ".join(dict.fromkeys(c["id"] for c in outside)) + "."
    return {"capabilities": selected, "blocked_capabilities": blocked, "_summary": summary, "grouping": grouping_check,
            "perspectives": asked,
            "_details": {"selected": [{"id": c["id"], "name": c["name"], "why": c["selection_reason"], "analytics_type": c.get("analytics_type"),
                                       "complementary": bool(c.get("complementary"))} for c in selected], "perspectives_asked": asked,
                         "blocked": blocked, "budget": budget, "candidates": len(chosen), "grouping_check": grouping_check,
                         "outside_domain_scope": outside}}


GROUP_BOOST = 100.0  # capabilities that group by what the question asks for rank ahead of everything else
GROUP_MAX = 2        # at most this many grouping capabilities, so the answer stays on the requested grouping


def _apply_grouping(state: AgentState, active: dict[str, dict[str, Any]], onto: OntologyService,
                    chosen: list[tuple[float, dict[str, Any], str]]) -> tuple[list[tuple[float, dict[str, Any], str]], dict[str, Any] | None]:
    """When the question asks for results by an attribute ("which components"), keep only capabilities that group by it.

    Returns the new candidate list and a trace record. With no capability for the grouping the list is empty, so the
    ad-hoc step queries the data grouped by it instead of answering with capabilities that rank something else.
    """
    question = state.get("question") or ""
    ents = onto.entities()
    g = grouping.detect(question, grouping.vocabulary(ents), grouping.entity_words(ents))
    if g is None:
        return chosen, None
    dom_keys = {d["key"] for d in state.get("domains", [])} | {g.domain}
    hints = state.get("understanding", {}).get("capability_ids") or []
    q = question.lower()
    covering = []
    for c in active.values():
        if c["domain"] not in dom_keys or not grouping.covers(c, g):
            continue
        kw = sum(1 for k in c.get("keywords") or [] if len(k) > 3 and k.lower() in q)
        hint = (10 - 2 * hints.index(c["id"])) if c["id"] in hints else 0
        score = GROUP_BOOST + 3 * kw + hint + float(c.get("priority", 50)) / 100
        covering.append((score, c, f"groups results by {g.label}, as the question asks ('{g.matched}')"
                         + (f"; {kw} keyword match(es)" if kw else "")))
    covering.sort(key=lambda x: -x[0])
    covering = covering[:GROUP_MAX]
    if (state.get("understanding") or {}).get("catalog_fit") == "none":
        # the model found no capability that measures what was asked: grouping by the same attribute is not enough, so the
        # data is queried grouped by it instead
        covering = []
    keep = {c["id"] for _, c, _ in covering}
    set_aside = [{"id": c["id"], "name": c["name"], "groups_by": c.get("dimensions") or []} for _, c, _ in chosen if c["id"] not in keep]
    check = {**g.to_dict(), "covered": bool(covering), "capabilities": [c["id"] for _, c, _ in covering], "set_aside": set_aside}
    return covering, check


# ----------------------------------------------------------------------------- 6. playbooks
@node("retrieve_playbooks", "Retrieve playbooks")
def retrieve_playbooks(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    db = _rt(config)["db"]
    out = []
    for c in state.get("capabilities", []):
        pb = meta(db).playbook(c.get("playbook_key"))
        if pb:
            d = playbook_to_dict(pb)
            out.append({"capability_id": c["id"], "key": d["key"], "name": d["name"], "version": d["version"],
                        "steps": [{"id": s.get("id"), "name": s.get("name"), "type": s.get("type")} for s in d["steps"]]})
    return {"playbooks": out, "_summary": f"Loaded {len(out)} playbook(s): " + ", ".join(sorted({p['name'] for p in out})) if out else "No playbooks needed.",
            "_details": {"playbooks": [{"capability": p["capability_id"], "playbook": p["name"], "steps": len(p["steps"])} for p in out]}}


# ----------------------------------------------------------------------------- 7. plan
@node("build_plan", "Build investigation plan")
def build_plan(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    limits = _rt(config)["limits"]
    steps = []
    for p in state.get("playbooks", []):
        cap = next(c for c in state["capabilities"] if c["id"] == p["capability_id"])
        steps.append({"capability_id": cap["id"], "capability": cap["name"], "playbook": p["name"],
                      "sql_steps": sum(1 for s in p["steps"] if s["type"] in ("sql", "relationship")), "steps": len(p["steps"])})
    est = sum(s["sql_steps"] for s in steps) + 4
    plan = {"steps": steps, "estimated_queries": est, "query_budget": int(limits.get("max_queries_per_run", 80)),
            "row_limit": int(limits.get("max_rows_per_query", 5000)),
            "adhoc": not steps, "domain_scope": state.get("domain_scope"),
            "cross_domain": bool(_rt(config)["agent_cfg"].get("cross_domain_discovery", True)) and (state.get("domain_scope") or {}).get("mode") == "cross",
            "lookback_days": state.get("lookback_days") or state.get("understanding", {}).get("time_window_days")}
    return {"plan": plan, "_summary": f"{len(steps)} capability run(s), ~{est} governed queries (budget {plan['query_budget']}).",
            "_details": plan}


# ----------------------------------------------------------------------------- 8. human in the loop
@node("approve_plan", "Plan approval")
def approve_plan(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    needs = rt["agent_cfg"].get("require_plan_approval") and state.get("mode") == "interactive"
    if not needs:
        return {"approved": True, "_summary": "Auto-approved (approval not required for this mode)."}
    decision = interrupt({"plan": state.get("plan"), "capabilities": [{"id": c["id"], "name": c["name"]} for c in state.get("capabilities", [])]})
    approved = bool((decision or {}).get("approved"))
    return {"approved": approved, "_summary": "Plan approved by analyst." if approved else "Plan rejected by analyst.",
            "_status": "ok" if approved else "stopped"}


def _scope_for(state: AgentState, cap: dict[str, Any]) -> list[str] | None:
    """Ids a capability is restricted to: the working set's values for the column it ranks by, else the named subject."""
    col = (cap.get("parameters") or {}).get("id_column")
    by_col = state.get("scope_by_column") or {}
    if by_col:
        return by_col.get(col) or (state.get("scope_ids") if cap.get("playbook_key") == "posture_deterioration_diagnosis" else None)
    return state.get("scope_ids")


# ----------------------------------------------------------------------------- 9. execute
@node("execute_playbooks", "Execute playbooks")
def execute_playbooks(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    if not state.get("approved", True):
        return {"results": [], "_summary": "Skipped: plan was not approved.", "_status": "skipped"}
    emit = rt.get("emit") or (lambda *_: None)
    results, signals, errors = [], [], []
    overrides = {}
    lb = state.get("lookback_days") or state.get("understanding", {}).get("time_window_days")
    if lb:
        overrides["lookback_days"] = int(lb)
    population = None
    if state.get("records"):  # analyses of a working set compute every metric over that set, not the whole estate
        from secforce_shared.data_access.population import from_records

        population = from_records(state["records"], rt["ontology"])
    for c in state.get("capabilities", []):
        emit("capability_start", {"id": c["id"], "name": c["name"]})
        try:
            r = run_capability(rt["db"], c, executor=rt["executor"], ontology=rt["ontology"],
                               llm=rt["llm"] if rt["llm_cfg"].get("enable_hypotheses", True) else None,
                               overrides=overrides, scope_ids=_scope_for(state, c), emit=emit, population=population)
        except SQLValidationError as e:  # query budget
            r = {"capability_id": c["id"], "capability_name": c["name"], "status": "error", "error": str(e), "signals": [], "steps": []}
        dom_name = next((d["name"] for d in state.get("domains", []) if d["key"] == c["domain"]), c["domain"])
        for s in r.get("signals", []):
            s["domain_name"] = dom_name
            if c.get("complementary"):
                s["complementary"] = True
        signals += r.get("signals", [])
        if r.get("error"):
            errors.append(f"{c['id']}: {r['error']}")
        results.append({k: v for k, v in r.items() if k not in ("signals", "queries")} | {"signal_count": len(r.get("signals", []))})
        emit("capability_end", {"id": c["id"], "name": c["name"], "status": r.get("status"), "signals": len(r.get("signals", [])),
                                "message": r.get("message") or r.get("error")})
    n_ok = sum(1 for r in results if r["status"] == "ok")
    return {"results": results, "signals": signals, "errors": errors,
            "_summary": f"Ran {len(results)} capabilit{'y' if len(results) == 1 else 'ies'} ({n_ok} ok); {len(signals)} candidate signal(s).",
            "_details": {"runs": [{"capability": r["capability_id"], "status": r["status"], "signals": r["signal_count"],
                                   "duration_ms": r.get("duration_ms"), "message": r.get("message") or r.get("error"),
                                   "steps": [{"name": s["name"], "type": s["type"], "status": s["status"], "ms": s["duration_ms"]} for s in r.get("steps", [])]}
                                  for r in results]}}


# ----------------------------------------------------------------------------- 10. ad hoc
@node("ad_hoc_query", "Generate and validate SQL")
def ad_hoc_query(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    g = state.get("grouping")
    if g and not g.get("covered") and not state.get("capabilities") and state.get("mode") == "interactive":
        return _grouped_adhoc(state, rt, g)
    if state.get("capabilities") or not state.get("entities") or state.get("mode") != "interactive":
        return {"adhoc": None, "_summary": "Not needed: catalog capabilities cover the request." if state.get("capabilities") else "Not applicable.",
                "_status": "skipped"}
    onto: OntologyService = rt["ontology"]
    ex = rt["executor"]
    ent_keys = [e["key"] for e in state["entities"]]
    llm = rt["llm"]
    out, why_not = _dataset_adhoc(state, rt, state.get("question", ""), ent_keys)
    if out:
        return out
    if llm.is_live and rt["llm_cfg"].get("enable_sql_generation", True):
        gen = llm.generate_sql(state.get("question", ""), onto.schema_context(ent_keys))
        if gen is not None:
            v = ex.validate(gen.sql)
            if v.ok:
                try:
                    res = ex.run(gen.sql, {}, purpose="Agent-generated SQL (validated, last resort)", max_rows=200)
                    cols, rows, fixed = durations_in_days(res.columns, res.rows[:200])
                    return {"adhoc": {"kind": "generated_sql", "sql": v.sql, "explanation": _with_unit_note(gen.explanation, fixed),
                                      "columns": cols, "rows": rows, "row_count": res.row_count, "tables": v.tables,
                                      "last_resort": why_not},
                            "_summary": f"LLM-generated SQL passed validation and returned {res.row_count} rows"
                                        + (f" (no dataset query: {why_not[:120]})." if why_not else "."),
                            "_details": {"sql": v.sql, "tables": v.tables, "dataset_query_not_used": why_not}}
                except Exception as e:
                    rt["executor"].log[-1:]  # already logged
                    return {"adhoc": None, "errors": [f"Generated SQL failed: {str(e)[:200]}"], "_summary": "Generated SQL failed at execution.", "_status": "error"}
            return {"adhoc": {"kind": "rejected_sql", "sql": gen.sql, "errors": v.errors},
                    "_summary": f"LLM-generated SQL rejected by validator: {'; '.join(v.errors)[:200]}", "_status": "warning"}
    # Deterministic path: explore the best ontology relationship for the resolved entities
    rels = onto.relationships_among(ent_keys, include_neighbors=True)

    def rank(r) -> tuple:
        both = r.source_entity in ent_keys and r.target_entity in ent_keys
        custom = r.is_custom or bool(onto.entity(r.source_entity) and onto.entity(r.source_entity).is_custom) or bool(onto.entity(r.target_entity) and onto.entity(r.target_entity).is_custom)
        pos = min(ent_keys.index(r.source_entity) if r.source_entity in ent_keys else 99, ent_keys.index(r.target_entity) if r.target_entity in ent_keys else 99)
        return (not both, not custom, pos)

    rels = [r for r in sorted(rels, key=rank) if onto.active_implementation(r)]
    if not rels:
        ent = onto.entity(ent_keys[0])
        sql = f"SELECT * FROM {ent.source_table} LIMIT 50"
        try:
            res = ex.run(sql, {}, purpose=f"Preview {ent.name} records", max_rows=50)
        except Exception as e:
            return {"adhoc": None, "errors": [str(e)[:200]], "_summary": f"Could not query {ent.name}: {str(e)[:150]}", "_status": "error"}
        return {"adhoc": {"kind": "entity_preview", "entity": ent.name, "sql": sql, "columns": res.columns, "rows": res.rows, "row_count": res.row_count,
                          "explanation": f"No relationship is defined for {ent.name}; showing records from {ent.source_table}."},
                "_summary": f"Previewed {res.row_count} {ent.name} records.", "_details": {"sql": sql}}
    r = rels[0]
    impl = onto.active_implementation(r)
    src, tgt = onto.entity(r.source_entity), onto.entity(r.target_entity)
    sd = src.display_attribute or src.primary_key
    sql = (f"SELECT s.{src.primary_key} AS source_id, s.{sd} AS source_name, t.*\n"
           f"FROM (\n{impl.query_template.strip().rstrip(';')}\n) AS r\n"
           f"JOIN {src.source_table} s ON s.{src.primary_key} = r.{impl.source_key}\n"
           f"JOIN {tgt.source_table} t ON t.{tgt.primary_key} = r.{impl.target_key}")
    try:
        res = ex.run(sql, {}, purpose=f"Resolve {src.name} {r.name} {tgt.name}", max_rows=200)
    except Exception as e:
        return {"adhoc": None, "errors": [str(e)[:300]], "_summary": f"Relationship query failed: {str(e)[:150]}", "_status": "error"}
    agg_sql = (f"SELECT s.{sd} AS {src.key}, COUNT(*) AS {tgt.key}_count\nFROM (\n{impl.query_template.strip().rstrip(';')}\n) AS r\n"
               f"JOIN {src.source_table} s ON s.{src.primary_key} = r.{impl.source_key}\nGROUP BY s.{sd}\nORDER BY {tgt.key}_count DESC")
    try:
        agg = ex.run(agg_sql, {}, purpose=f"Aggregate {tgt.name} per {src.name}", max_rows=25)
        agg_rows, agg_cols = agg.rows, agg.columns
    except Exception:
        agg_rows, agg_cols = [], []
    return {"adhoc": {"kind": "relationship", "relationship": {"key": r.key, "name": r.name, "source": src.name, "target": tgt.name,
                                                               "is_custom": r.is_custom},
                      "sql": sql, "columns": res.columns, "rows": res.rows, "row_count": res.row_count, "truncated": res.truncated,
                      "aggregate": {"sql": agg_sql, "columns": agg_cols, "rows": agg_rows},
                      "explanation": f"Resolved the ontology relationship {src.name} {r.name} {tgt.name} using its SQL implementation (v{impl.version}) "
                                     f"and joined both entities' source tables."},
            "_summary": f"Executed relationship {src.name} {r.name} {tgt.name}: {res.row_count} rows.",
            "_details": {"relationship": r.key, "rows": res.row_count}}


def _dataset_adhoc(state: AgentState, rt: dict[str, Any], question: str, keys: list[str], *, note: str = "",
                   group_column: str | None = None) -> tuple[dict[str, Any] | None, str | None]:
    """The model fills in a dataset query (typed parameters, no SQL); the data service validates it against the ontology and
    the role's policy and runs it.

    Returns (node output, None) on success, or (None, why not) so the caller can fall back to generated SQL, the last resort.
    One retry tells the model why its first query was rejected. The data service (mcp-server project) owns dataset queries:
    the agent calls its internal REST API, the same engine MCP clients reach through its tools.
    """
    llm = rt["llm"]
    plan_fn = getattr(llm, "plan_dataset_query", None)
    if not (llm.is_live and plan_fn and rt["llm_cfg"].get("prefer_dataset_queries", True)):
        return None, None
    from secforce_shared import data_service_client as data
    from secforce_agent.agents.prompts.templates import dataset_catalog_text as prompt_text

    role = ((state.get("context") or {}).get("role") or "analyst").lower()
    described = []
    try:
        for k in list(dict.fromkeys(keys))[:4]:
            try:
                described.append(data.describe_dataset(k, role))
            except data.DataServiceRefused:
                continue
    except data.DataServiceUnavailable as e:
        log.warning("Data service unavailable: %s", e)
        return None, f"the data service is unavailable ({e})"
    context = prompt_text(described)
    if not context:
        return None, "no dataset this role may query"
    problem = ""
    for attempt in range(2):
        plan = plan_fn(question + (f"\n\nYour previous dataset query was rejected: {problem}. Fix it." if problem else ""), context)
        if plan is None:
            return None, "the model returned no dataset query"
        if not plan.expressible or not plan.dataset:
            return None, plan.reason or "the model judged the question not expressible as a dataset query"
        req = plan.request()
        if group_column and group_column not in str(req.get("group_by") or req.get("rows") or ""):
            problem = f"group the results by {group_column}"
            continue
        try:
            res = data.query_dataset(req["dataset"], req, role)
        except data.DataServiceRefused as e:
            problem = str(e)
            log.warning("Dataset query not used: %s", problem)
            continue
        except data.DataServiceUnavailable as e:
            log.warning("Data service unavailable: %s", e)
            return None, f"the data service is unavailable ({e})"
        cols, rows, fixed = durations_in_days(res["columns"], res["rows"][:200])
        explanation = " ".join(x for x in (note, plan.explanation or res["explanation"]) if x)
        n = res.get("total", res["row_count"])
        return {"adhoc": {"kind": "dataset_query", "dataset": res["dataset"], "request": req, "sql": res["sql"],
                          "explanation": _with_unit_note(explanation, fixed), "columns": cols, "rows": rows, "row_count": n,
                          "tables": res["data_sources"], "output": res["output"], "pivot": res.get("pivot")},
                "_summary": f"Answered with a {res['output']} query of the {res['dataset_name']} dataset (no SQL written): {n} row(s)"
                            + (" after one retry." if attempt else "."),
                "_details": {"dataset": res["dataset"], "request": req, "sql": res["sql"], "retried": bool(attempt),
                             "data_service_queries": res.get("lineage")}}, None
    return None, f"dataset query rejected: {problem}"


def _with_unit_note(explanation: str, fixed: list[str]) -> str:
    if not fixed:
        return explanation
    return f"{explanation} Durations converted from seconds to days: {', '.join(fixed)}."


def _grouped_adhoc(state: AgentState, rt: dict[str, Any], g: dict[str, Any]) -> dict[str, Any]:
    """The question asks for results by an attribute no capability groups by: query the data grouped by it.

    The model writes the SQL when one is configured (and the validator accepts it and it groups by the column);
    otherwise a deterministic summary per value is built from the entity's columns.
    """
    onto: OntologyService = rt["ontology"]
    ex, llm = rt["executor"], rt["llm"]
    label, col, table = g["label"], g["column"], g["table"]
    note = f"No catalog capability groups results by {label}, so this is an exploratory query of the data grouped by {label}."
    out, why_not = _dataset_adhoc(state, rt, f"{state.get('question', '')}\n\nAnswer with one row per {label}: group by {col} and include "
                                  f"the measures the question is about, sorted so the most relevant {label} comes first.",
                                  [g["entity"]], note=note, group_column=col)
    if out:
        out["adhoc"]["grouping"] = label
        return out
    if llm.is_live and rt["llm_cfg"].get("enable_sql_generation", True):
        ask = (f"{state.get('question', '')}\n\nAnswer with one row per {label}: group by {table}.{col} and include the measures the "
               f"question is about, ordered so the most relevant {label} comes first.")
        schema = onto.schema_context([g["entity"]])
        problem = ""
        for _attempt in range(2):  # one retry, told why the first query failed
            gen = llm.generate_sql(ask + (f"\n\nYour previous query failed: {problem}. Fix it." if problem else ""), schema)
            if gen is None:
                break
            v = ex.validate(gen.sql)
            if not (v.ok and col.lower() in v.sql.lower()):
                problem = "; ".join(v.errors) or f"it must group by {table}.{col}"
                log.warning("Grouped SQL by %s not used: %s", label, problem)
                continue
            try:
                res = ex.run(gen.sql, {}, purpose=f"Agent-generated SQL grouped by {label} (validated)", max_rows=200)
            except Exception as e:
                problem = str(getattr(e, "orig", None) or e).splitlines()[0][:300]
                log.warning("Grouped SQL by %s failed: %s", label, problem)
                continue
            cols, rows, fixed = durations_in_days(res.columns, res.rows[:200])
            return {"adhoc": {"kind": "generated_sql", "sql": v.sql, "explanation": _with_unit_note(f"{note} {gen.explanation}", fixed),
                              "columns": cols, "rows": rows, "row_count": res.row_count, "tables": v.tables, "grouping": label},
                    "_summary": f"Queried the data grouped by {label}: LLM-generated SQL passed validation and returned {res.row_count} rows"
                                + (" after one retry." if _attempt else "."),
                    "_details": {"sql": v.sql, "tables": v.tables, "grouping": label, "retried": bool(_attempt), "converted_to_days": fixed}}
    ent = onto.entity(g["entity"])
    cols = {a.column_name or a.name for a in ent.attributes} if ent else set()
    measures = ["COUNT(*) AS records"]
    order = "records"
    if "application_id" in cols:
        measures.append("COUNT(DISTINCT t.application_id) AS applications")
    if {"detected_at", "remediated_at"} <= cols:
        measures += ["COUNT(*) FILTER (WHERE t.remediated_at IS NULL) AS open",
                     "ROUND(CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (t.remediated_at - t.detected_at)) / 86400) AS numeric), 1)"
                     " AS median_days_to_fix"]
        order = "median_days_to_fix DESC NULLS LAST, records"
    sql = (f"SELECT t.{col} AS {label.replace(' ', '_')}, {', '.join(measures)}\nFROM {table} t\nWHERE t.{col} IS NOT NULL\n"
           f"GROUP BY t.{col}\nORDER BY {order} DESC\nLIMIT 50")
    try:
        res = ex.run(sql, {}, purpose=f"Summarise {ent.name if ent else table} by {label}", max_rows=50)
    except Exception as e:
        return {"adhoc": None, "errors": [str(e)[:200]], "_summary": f"Could not query the data by {label}: {str(e)[:150]}", "_status": "error"}
    return {"adhoc": {"kind": "grouped", "sql": sql, "columns": res.columns, "rows": res.rows, "row_count": res.row_count, "grouping": label,
                      "explanation": f"{note} One row per {label} from {table}."},
            "_summary": f"Summarised {res.row_count} {label} values from {table}.", "_details": {"sql": sql, "grouping": label}}


# ----------------------------------------------------------------------------- 11. baselines
@node("compare_baselines", "Compare with historical baselines")
def compare_baselines(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    signals = state.get("signals", [])
    notes = []
    for s in signals:
        t = s.get("trend") or {}
        if t.get("baseline_mean") is not None and t.get("recent_mean") is not None:
            direction = "worse" if (t.get("deterioration_pct") or 0) > 0 else "better or flat"
            s["baseline_comparison"] = (f"Recent average {t['recent_mean']:.3g} vs baseline {t['baseline_mean']:.3g} "
                                        f"({(t.get('change_pct') or 0):+.0%}); trend is {direction}.")
        else:
            s["baseline_comparison"] = f"Compared against the peer population; {s['scores']['persistence']:.0%} of flagged entities are worse than their own prior period."
        notes.append(f"{s['capability_id']}: {s['baseline_comparison']}")
    return {"signals": signals, "_summary": f"Baseline comparison applied to {len(signals)} signal(s).", "_details": {"comparisons": notes[:12]}}


# ----------------------------------------------------------------------------- 12. cross-domain patterns
@node("discover_patterns", "Discover cross-domain patterns")
def discover_patterns(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    onto: OntologyService = rt["ontology"]
    ex = rt["executor"]
    signals = list(state.get("signals", []))
    max_hops = int(rt["agent_cfg"].get("max_relationship_hops", 3))
    new_signals, explored = [], []
    dom_names = {d.key: d.name for d in meta(rt["db"]).domains()}
    scope = state.get("domain_scope") or {}
    in_scope = {d["key"] for d in state.get("domains", [])}
    candidates = sorted([s for s in signals if s.get("entity_type") and onto.entity(s["entity_type"]) and
                         any(e.get("id") for e in s.get("affected_entities", []))],
                        key=lambda s: (bool(state.get("primary_domain")) and s.get("domain") != state.get("primary_domain"), -s["priority"]))[:3]
    if scope and scope.get("mode") != "cross":
        # domain-first: no cross-domain queries. Say which other domains the findings connect to, for the user to approve.
        sugg = _cross_domain_suggestions(state, onto, candidates, dom_names, max_hops)
        return {"cross_domain_suggestions": sugg, "_status": "skipped",
                "_summary": f"Not run: {domain_scope.describe(scope).split('.')[0]}." + (
                    f" Can be expanded to {', '.join(x['domain_name'] for x in sugg)} if you approve." if sugg else ""),
                "_details": {"scope": scope.get("mode"), "suggestions": sugg}}
    if not rt["agent_cfg"].get("cross_domain_discovery", True):
        return {"_summary": "Cross-domain discovery disabled in settings.", "_status": "skipped"}
    if len(in_scope) > 1:  # start from every domain agent's strongest findings, so links can be checked in both directions
        pool = sorted([s for s in signals if s.get("entity_type") and onto.entity(s["entity_type"]) and s.get("classification") != "hypothesis"
                       and any(e.get("id") for e in s.get("affected_entities", []))], key=lambda s: -s["priority"])
        per = [x for d in in_scope for x in [s for s in pool if s.get("domain") == d][:2]]
        candidates = sorted(per, key=lambda s: -s["priority"])[:4] or candidates
    if not candidates and (state.get("context") or {}).get("previous"):
        # an approved expansion starts from the previous answer's findings
        for f in ((state.get("context") or {}).get("previous") or {}).get("findings") or []:
            if f.get("entity_type") and onto.entity(f["entity_type"]) and f.get("ids"):
                candidates.append({"capability_id": f.get("capability_id"), "capability_name": f.get("capability_name") or f.get("title"),
                                   "title": f.get("title"), "domain": f.get("domain"), "entity_type": f["entity_type"], "priority": 0,
                                   "time_period": None, "affected_entities": [{"id": i} for i in f["ids"]]})
        candidates = candidates[:3]
    for s in candidates:
        ids = [e["id"] for e in s["affected_entities"] if e.get("id")]
        paths = onto.find_paths(s["entity_type"], max_hops=max_hops)
        paths = [p for p in paths if _endpoint(p, s["entity_type"]) in SIGNAL_ENDPOINTS]
        if in_scope and scope.get("requested_by") != "job":  # only the domains the user asked for or approved
            paths = [p for p in paths if getattr(onto.entity(_endpoint(p, s["entity_type"])), "domain", None) in in_scope]
        paths.sort(key=lambda p: (SIGNAL_ENDPOINTS.index(_endpoint(p, s["entity_type"])), len(p)))
        for path in paths[:2]:
            try:
                cur, chain, evidence = list(ids), [], []
                for rel, fwd in path:
                    res = onto.execute_relationship(ex, rel.key, source_ids=cur if fwd else None, target_ids=None if fwd else cur,
                                                    limit=2000, purpose=f"Cross-domain hop {rel.name}")
                    impl = onto.active_implementation(rel)
                    nxt_key = impl.target_key if fwd else impl.source_key
                    cur = sorted({str(r[nxt_key]) for r in res["rows"] if r.get(nxt_key) is not None})
                    chain.append(f"{rel.source_entity} {rel.name} {rel.target_entity}" + ("" if fwd else " (reverse)"))
                    evidence.append({"hop": rel.name, "rows": res["row_count"], "ids": cur[:10]})
                    if not cur:
                        break
            except (RelationshipError, SQLValidationError) as e:
                explored.append({"signal": s["capability_id"], "error": str(e)[:150]})
                continue
            end = _endpoint(path, s["entity_type"])
            end_ent = onto.entity(end)
            explored.append({"signal": s["capability_id"], "path": chain, "linked": len(cur), "endpoint": end})
            if not cur or not end_ent:
                continue
            # correlate: which linked records the other domain's own agent flagged independently
            linked = set(cur)
            corr = []
            for o in signals:
                if o is s or o.get("cross_domain") or o.get("domain") != end_ent.domain or o.get("entity_type") != end:
                    continue
                hit = sorted(linked & {str(e.get("id")) for e in o.get("affected_entities", []) if e.get("id")})
                if hit:
                    corr.append({"capability_id": o.get("capability_id"), "title": o.get("title"), "ids": hit[:10], "count": len(hit)})
            raw = {"severity": "medium" if len(cur) < 10 else "high", "business_impact": 0.6, "deviation_z": 1.0 + (0.5 if corr else 0),
                   "persistence": 0.4, "completeness": 1.0, "sample_size": len(cur), "min_sample": 3, "kind": "hypothesis"}
            sc = score_signal(raw)
            src_name = onto.entity(s["entity_type"]).name
            new_signals.append({
                "capability_id": None, "capability_name": "Cross-domain pattern discovery", "domain": end_ent.domain,
                "domain_name": dom_names.get(end_ent.domain, end_ent.domain), "cross_domain": True, "related_domains": [s["domain"], end_ent.domain],
                "title": f"Cross-domain link: {_plural(src_name)} flagged by {s['capability_name']} connect to {len(cur)} {_plural(end_ent.name) if len(cur) != 1 else end_ent.name} in {dom_names.get(end_ent.domain, end_ent.domain)}",
                "summary": (f"Following the ontology path {' → '.join(chain)}, the entities flagged by {s['capability_id']} connect to {len(cur)} "
                            f"{end_ent.name} records in the {end_ent.domain} domain. This is a correlation through shared infrastructure or "
                            f"dependencies, not evidence of causation; it is worth a joint review."
                            + "".join(f" Correlation: {c['count']} of them {'is' if c['count'] == 1 else 'are'} also flagged by {c['capability_id']} "
                                      f"('{c['title']}'): {', '.join(c['ids'][:5])}." for c in corr)),
                "severity": raw["severity"], "entity_type": end, "affected_entities": [{"type": end, "id": i, "name": i, "metrics": {}} for i in cur[:8]],
                "correlated_with": corr,
                "affected_count": len(cur), "metrics": [{"label": "Linked records", "value": len(cur), "format": "int"},
                                                       *([{"label": f"Also flagged by {dom_names.get(end_ent.domain, end_ent.domain)} analyses",
                                                           "value": sum(c["count"] for c in corr), "format": "int"}] if corr else []),
                                                       {"label": "Source entities", "value": len(ids), "format": "int"},
                                                       {"label": "Relationship hops", "value": len(chain), "format": "int"}],
                "trend": None, "evidence": {"columns": ["hop", "rows", "ids"], "rows": evidence, "row_count": len(evidence),
                                            "calculations": [f"Start: {len(ids)} {src_name} ids from {s['capability_id']}"] + [f"{c}" for c in chain]},
                "recommended_action": f"Review the linked {end_ent.name.lower()} records together with the owners of the flagged {src_name.lower()}s.",
                "time_period": s.get("time_period"), "methodology": "Ontology path traversal using query-backed relationship implementations.",
                "detection_criteria": "Any linked records across a domain boundary within the hop limit.",
                "scores": sc["components"], "priority": sc["priority"], "confidence": sc["confidence"], "confidence_label": sc["confidence_label"],
                "classification": "potential" if corr else "hypothesis", "hypotheses": [f"Shared {chain[0].split()[-1] if chain else 'dependencies'} may connect the two risk areas."],
                "relationships": [{"key": rel.key, "name": rel.name, "source": rel.source_entity, "target": rel.target_entity} for rel, _ in path],
                "sql": [], "data_sources": sorted({onto.entity(rel.source_entity).source_table for rel, _ in path} | {onto.entity(rel.target_entity).source_table for rel, _ in path}),
                "how_discovered": f"Cross-domain exploration from signal '{s['title']}' over {len(chain)} relationship hop(s).",
                "baseline_comparison": "Not applicable (relationship traversal).", "parent_capability_id": s["capability_id"],
            })
    return {"signals": signals + new_signals, "_summary": f"Explored {len(explored)} ontology path(s); {len(new_signals)} cross-domain pattern(s) found.",
            "_details": {"paths": explored}}


def _cross_domain_suggestions(state: AgentState, onto: OntologyService, candidates: list[dict[str, Any]], dom_names: dict[str, str],
                              max_hops: int) -> list[dict[str, Any]]:
    """Other domains this answer's findings (or its subject) connect to through the ontology. No data is queried."""
    in_scope = {d["key"] for d in state.get("domains", [])}
    starts = [(s["entity_type"], s.get("capability_id"), s.get("title")) for s in candidates]
    rec = state.get("records") or {}
    for key in (rec.get("entity"), state.get("subject_entity")):
        if key and onto.entity(key) and key not in [x[0] for x in starts]:
            starts.append((key, None, None))
    out: dict[str, dict[str, Any]] = {}
    for start, cap, title in starts[:4]:
        src = onto.entity(start)
        for path in sorted(onto.find_paths(start, max_hops=max_hops), key=len):
            end = onto.entity(_endpoint(path, start))
            if not end or end.domain in in_scope or end.domain in out or end.key not in SIGNAL_ENDPOINTS:
                continue
            name = dom_names.get(end.domain, end.domain)
            chain = " → ".join(f"{r.source_entity} {r.name} {r.target_entity}" + ("" if f else " (reverse)") for r, f in path)
            out[end.domain] = {"domain": end.domain, "domain_name": name, "from_entity": src.name if src else start, "to_entity": end.name,
                               "from_capability": cap, "from_signal": title, "path": chain, "hops": len(path),
                               "question": f"Expand this analysis to {name}",
                               "why": f"The {_plural(src.name).lower() if src else start} in this answer connect to {_plural(end.name).lower()} "
                                      f"in {name} ({len(path)} relationship hop{'s' if len(path) != 1 else ''})."}
    return list(out.values())[:3]


def _endpoint(path, start: str) -> str:
    cur = start
    for rel, fwd in path:
        cur = rel.target_entity if fwd else rel.source_entity
    return cur


# ----------------------------------------------------------------------------- 13-15
@node("validate_signals", "Validate candidate signals")
def validate_signals(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    min_conf = float(_rt(config)["limits"].get("min_confidence", 0.3))
    kept, dropped = [], []
    for s in state.get("signals", []):
        ev = s.get("evidence") or {}
        ok, why = persp.material(s) if s.get("complementary") else (True, "")
        if not ev.get("rows"):
            dropped.append({"title": s["title"], "reason": "no traceable evidence"})
        elif not ok:
            dropped.append({"title": s["title"], "reason": f"complementary {s.get('analytics_type')} outcome not material: {why}"})
        elif s.get("classification") != "hypothesis" and s.get("confidence", 0) < min_conf:
            dropped.append({"title": s["title"], "reason": f"confidence {s.get('confidence')} below {min_conf}"})
        else:
            kept.append(s)
    by = {k: sum(1 for s in kept if s.get("classification") == k) for k in ("confirmed", "potential", "hypothesis")}
    return {"signals": kept, "_summary": f"{len(kept)} signal(s) passed validation ({by['confirmed']} confirmed, {by['potential']} potential, "
                                         f"{by['hypothesis']} hypotheses); {len(dropped)} dropped.",
            "_details": {"dropped": dropped, "classification": by}}


@node("score_and_prioritize", "Score and prioritise insights")
def score_and_prioritize(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    limits = _rt(config)["limits"]
    primary = state.get("primary_domain")
    # Findings before hypotheses; within each, results about the question's subject domain first.
    sigs = sorted(state.get("signals", []), key=lambda s: (s.get("classification") == "hypothesis", bool(s.get("complementary")),
                                                           bool(primary) and not s.get("cross_domain") and s.get("domain") != primary,
                                                           -s.get("priority", 0)))
    if state.get("mode") in ("discovery", "scheduled"):
        n = int(limits.get("discovery_top_n", 10))
        findings = [s for s in sigs if s.get("classification") != "hypothesis"][:n]
        hyps = [s for s in sigs if s.get("classification") == "hypothesis"][:3]
        sigs = findings + hyps
    for i, s in enumerate(sigs, 1):
        s["rank"] = i
    return {"insights": sigs, "_summary": f"Ranked {len(sigs)} insight(s) by priority (business impact, severity, trend, deviation, persistence, confidence, completeness).",
            "_details": {"ranking": [{"rank": s["rank"], "title": s["title"], "priority": s["priority"], "severity": s["severity"], "confidence": s["confidence"]} for s in sigs]}}


# ----------------------------------------------------------------------------- exploration branch
@node("explore", "Explore the estate")
def explore(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Rank, drill into or compare applications: validated SQL for the data, pandas for the analysis."""
    rt = _rt(config)
    req = state.get("explore") or {}
    # domain-first: application rankings, profiles and comparisons stay in Vulnerability Management unless other domains are asked for
    ctx = state.get("context") or {}
    all_domains = {d.key: d for d in meta(rt["db"]).enabled_domains()}
    scope = domain_scope.decide(rt["ontology"], [{"key": k, "name": d.name} for k, d in all_domains.items()], state.get("question", ""),
                                primary="vulnerability", previous=ctx.get("previous"), expand=ctx.get("expand_domains"),
                                requested=state.get("requested_domains") or None)
    # published security context retrieved for this question (nodes/context.py): exceptions shape the backlog counts,
    # rules adjust priority, criteria classify, guidance flags potential signals
    from secforce_agent.agents.nodes.context import items_of
    from secforce_agent.context.apply import ContextApplication

    items, why = items_of(state)
    sctx = None
    if items:
        from secforce_agent.playbooks.engine import get_as_of

        sctx = ContextApplication(rt["executor"], rt["ontology"], items, why, get_as_of(rt["executor"]))
    model = ApplicationRiskModel(rt["executor"], cross_domain=scope["mode"] == "cross",
                                 exclude_backlog=sctx.backlog_exclusions() if sctx else None)
    action, lens = req.get("action"), req.get("lens", "risk")
    potential: dict[str, list[dict[str, Any]]] = {}
    if sctx:
        sctx.ev.metrics["application"] = model.metrics
    if action == "rank":
        adj, potential = sctx.adjustments() if sctx else ({}, {})
        view = model.rank(lens, req.get("limit", 10), req.get("business_unit"), req.get("criticality"), adjustments=adj)
        summary = f"Ranked {view['population']} applications by {LENSES[lens]['label'].lower()}; showing the top {len(view['rows'])}."
        if adj:
            summary += f" Security context priority rules raised {len(adj)} application(s)."
        ids = [r["id"] for r in view["rows"]]
    elif action == "drilldown":
        view = model.profile(req["entity_ids"][0])
        summary = (f"Built the profile for {view['entity']['name']}: security concern #{view['lenses']['risk']['rank']} and "
                   f"remediation #{view['lenses']['remediation']['rank']} of {view['lenses']['risk']['of']}.")
        ids = [view["entity"]["id"]]
    else:
        view = model.compare(req["entity_ids"])
        summary = f"Compared {len(view['entities'])} applications on {len(view['matrix'])} metrics."
        ids = [e["id"] for e in view["entities"]]
    if sctx:
        cls, counts, sig = sctx.classify(ids), sctx.record_counts(ids), sctx.interpret(ids, model.names())
        sctx.guardrails()
        per = {i: {"classifications": cls.get(i, []), "records": counts.get(i, []), "signals": sig.get(i, []),
                   "potential_priority": potential.get(i, [])} for i in ids}
        for r in view.get("rows") or view.get("entities") or ([view["entity"]] if view.get("entity") else []):
            if r.get("id") in per:
                r["context"] = per[r["id"]]
        view["security_context"] = sctx.block()
        summary += f" Applied {sum(1 for x in view['security_context']['items'] if x['status'] in ('applied', 'partially_applied'))} security context definition(s)."
    view["queries"] = [{"purpose": q["purpose"], "sql": q["sql"], "rows": q.get("rows"), "status": q["status"]}
                       for q in rt["executor"].log if q.get("status") == "ok" and "dataset reference" not in q["purpose"]][-8:]
    view["analysis_steps"] = model.steps
    plan = {"kind": "exploration", "action": action, "lens": lens, "steps": (
        [{"type": "sql", "name": q["purpose"]} for q in view["queries"]] + [{"type": s["type"], "name": s["name"]} for s in model.steps])}
    from secforce_agent.agents.runner import _safe  # plain JSON types for the checkpointer (no numpy scalars)

    from secforce_agent.agents import drill

    figures = drill.attach_to_view(view, model)  # every number of the view can be opened as its records
    view = _safe(view)
    focus = explore_intent.focus_from_view(view, (state.get("context") or {}).get("focus"))
    if focus is not None:
        focus["figures"] = _safe(figures)
    plan["domain_scope"] = scope
    names = {k: d.name for k, d in all_domains.items()}
    sugg = [{"domain": x["domain"], "domain_name": names.get(x["domain"], x["domain"]), "question": f"Expand this analysis to {names.get(x['domain'], x['domain'])}",
             "why": f"Leaves out {x['what']} ({names.get(x['domain'], x['domain'])})."} for x in view.get("excluded_domains") or [] if x["domain"] in names]
    doms = [{"key": k, "name": names[k], "color": all_domains[k].color} for k in scope["domains"] if k in all_domains]
    return {"views": [view], "focus": focus, "plan": plan, "insights": [], "capabilities": [], "_summary": summary + " " + domain_scope.describe(scope),
            "domain_scope": scope, "domains": doms, "primary_domain": scope.get("primary"), "cross_domain_suggestions": sugg,
            "_details": {"action": action, "lens": lens, "steps": model.steps, "queries": len(view["queries"]),
                         "factors": list(model.lenses[lens]["weights"]) if action == "rank" else None, "scope": scope.get("mode")}}


@node("generate_findings", "Generate executive findings")
def generate_findings(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    emit = rt.get("emit") or (lambda *_: None)
    llm = rt["llm"]
    insights = state.get("insights", [])
    parts = []
    if state.get("views"):
        for tok in llm.stream_view_narrative(state.get("question", ""), state["views"]):
            parts.append(tok)
            emit("token", {"text": tok})
        fu = explore_intent.follow_ups(state["views"][0])
        return {"narrative": "".join(parts), "follow_ups": fu,
                "_summary": f"Summary generated ({'LLM ' + llm.provider if llm.is_live else 'template'}); {len(fu)} follow-up questions.",
                "_details": {"provider": llm.provider, "model": llm.model}}
    if not insights and state.get("adhoc"):
        a = state["adhoc"]
        text = (f"**Exploratory result (not an analytical finding).** {a.get('explanation', '')} The query returned "
                f"{a.get('row_count', 0)} rows; see the table below and the SQL executed." if a.get("rows") is not None
                else f"The generated query was rejected by the SQL safety validator: {', '.join(a.get('errors', []))}.")
        for piece in text.split(" "):
            parts.append(piece + " ")
            emit("token", {"text": piece + " "})
    elif not insights and not state.get("capabilities"):
        text = ("I couldn't map this request to the ontology or the analytical catalog. Try naming an entity (application, vendor, "
                "incident, detection rule…) or pick one of the suggested questions.")
        parts.append(text)
        emit("token", {"text": text})
    else:
        for tok in llm.stream_narrative(state.get("question", ""), insights, state.get("mode", "interactive")):
            parts.append(tok)
            emit("token", {"text": tok})
    caps = [capability_to_dict(c) for c in meta(rt["db"]).active_capabilities()]
    fu = llm.follow_ups(state.get("question", ""), insights, caps)
    return {"narrative": "".join(parts), "follow_ups": fu, "_summary": f"Narrative generated ({'LLM ' + llm.provider if llm.is_live else 'template'}); {len(fu)} follow-up questions.",
            "_details": {"provider": llm.provider, "model": llm.model}}


@node("respond", "Return structured results")
def respond(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    if state.get("views"):
        v = state["views"][0]
        return {"_summary": f"Returned an interactive {v['type'].replace('_', ' ')} with its evidence."}
    if state.get("records"):  # follow-ups ("analyze these", "only the overdue ones") stay on these records
        from secforce_agent.agents.working_set import focus_from_records

        focus = focus_from_records(state["records"], state.get("data_request"))
        prev = (state.get("context") or {}).get("focus") or {}
        if focus is not None and state["records"].get("drill") and prev.get("figures"):
            # opened from a number: the other numbers of that answer stay one click (or one "and the overdue ones?") away
            focus["figures"] = prev["figures"]
            for k in ("ids", "names"):
                if prev.get(k):
                    focus[f"source_{k}"] = prev[k]
    else:
        focus = explore_intent.focus_from_insights(state.get("insights", []))
    return {"focus": focus,
            "_summary": f"Returned {len(state.get('insights', []))} insight(s) with evidence"
                        + (" and an exploratory result." if state.get("adhoc") else ".")}
