"""Security Context nodes: retrieve the published definitions relevant to the question, and apply them.

`resolve_security_context` runs on both paths of the graph: after relationship discovery for analytical questions,
and before `explore` for application rankings, profiles and comparisons. It selects definitions by the question's
domain, entities, words and intent (agents/context/retrieval.py); the rest of the registry is never loaded into the
analysis or a prompt. Applying them happens where the data is: in `explore` (ranking adjustments, classifications,
exceptions, guidance) and, for analytical answers, on the applications the insights are about.
"""
from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig

from secforce_agent.agents.nodes.core import _rt, node
from secforce_agent.agents.state import AgentState
from secforce_agent.context.apply import ContextApplication
from secforce_agent.context.items import ContextItem, published_items
from secforce_agent.context.retrieval import retrieve

APP_ENTITIES = ["application", "vulnerability"]


def _serialise(it: ContextItem) -> dict[str, Any]:
    return {"key": it.key, "version": it.version, "name": it.name, "domain": it.domain, "description": it.description, "spec": it.spec,
            "owner": it.owner, "effective_from": it.effective_from.isoformat() if it.effective_from else None,
            "effective_to": it.effective_to.isoformat() if it.effective_to else None}


def items_of(state: AgentState) -> tuple[list[ContextItem], dict[str, list[str]]]:
    sc = state.get("security_context") or {}
    return [ContextItem.from_artifact(x) for x in sc.get("items") or []], sc.get("why") or {}


@node("resolve_security_context", "Retrieve security context")
def resolve_security_context(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db = rt["db"]
    q = state.get("question", "")
    explore = state.get("explore") or {}
    if explore:
        u = state.get("understanding") or {}
        domains = list(dict.fromkeys((u.get("domains") or ["vulnerability"]) + list(state.get("requested_domains") or [])))
        entities, intent = APP_ENTITIES, explore.get("action")
    else:
        domains = [d["key"] for d in state.get("domains") or []]
        entities = [e["key"] for e in state.get("entities") or []]
        if state.get("subject_entity"):
            entities = [state["subject_entity"]] + [e for e in entities if e != state["subject_entity"]]
        intent = (state.get("request_class") or {}).get("category")
    published = published_items(db)
    r = retrieve(published, q, domains=domains, entities=entities, intent=intent)
    chosen = r["items"]
    out = {"security_context": {"items": [_serialise(i) for i in chosen], "why": r["why"], "considered": r["considered"],
                                "excluded_by_domain": r["excluded_by_domain"], "domains": r["domains"], "entities": r["entities"]}}
    if not published:
        summary = "No security context is published yet; the analysis uses the ontology, catalog and metrics only."
    elif not chosen:
        summary = f"None of the {len(published)} published security context definitions applies to this question."
    else:
        by_cat: dict[str, list[str]] = {}
        for i in chosen:
            by_cat.setdefault(i.category_label, []).append(i.ref)
        summary = (f"Selected {len(chosen)} of {len(published)} published security context definitions for "
                   f"{', '.join(e.replace('_', ' ') for e in entities[:4]) or 'this question'}: "
                   + "; ".join(f"{c}: {', '.join(v)}" for c, v in by_cat.items()))
    return {**out, "_summary": summary,
            "_details": {"selected": [{"name": i.name, "version": i.version, "category": i.category_label, "why": r["why"].get(i.key, [])} for i in chosen],
                         "considered": r["considered"], "excluded_by_domain": r["excluded_by_domain"], "domains": domains, "entities": entities}}


def route_after_context(state: AgentState) -> str:
    return "explore" if state.get("explore") else "select_capabilities"


# ----------------------------------------------------------------------------- applying to analytical answers
def apply_to_insights(state: AgentState, rt: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Classify the applications the insights are about with the published criteria; cite what was used."""
    items, why = items_of(state)
    insights = list(state.get("insights") or [])
    if not items:
        return insights, None
    from secforce_agent.playbooks.engine import get_as_of

    app = ContextApplication(rt["executor"], rt["ontology"], items, why, get_as_of(rt["executor"]))
    app.backlog_exclusions()  # reports which exceptions are valid; analytical capabilities keep their own counts
    ids = sorted({str(e["id"]) for s in insights if s.get("entity_type") == "application" for e in s.get("affected_entities") or [] if e.get("id")})
    cls = app.classify(ids) if ids else {}
    app.guardrails()
    for i in items:  # guidance and rules without data to evaluate here are offered as interpretation context
        if i.key not in app.status:
            app._use(i, "interpretation" if i.category == "interpretation_guidance" else "reference",
                     "Provided as interpretation guidance for the findings" if i.category == "interpretation_guidance" else None, "referenced")
    out = []
    for s in insights:
        ents = [str(e["id"]) for e in s.get("affected_entities") or [] if e.get("id")] if s.get("entity_type") == "application" else []
        ctx = {rid: cls.get(rid, []) for rid in ents if cls.get(rid)}
        out.append({**s, "security_context": ctx} if ctx else s)
    return out, app.block()


def context_paragraph(block: dict[str, Any] | None) -> str:
    """A short, deterministic citation of the security context an answer used (names and versions), with gaps."""
    if not block or not block.get("items"):
        return ""
    used = [i for i in block["items"] if i["status"] in ("applied", "partially_applied")]
    refd = [i for i in block["items"] if i["status"] not in ("applied", "partially_applied")]
    parts = []
    if used:
        parts.append("**Security context applied:** " + "; ".join(f"{i['name']} v{i['version']}" for i in used) + ".")
    if refd:
        parts.append("Also considered: " + "; ".join(f"{i['name']} v{i['version']}" for i in refd) + ".")
    for f in block.get("facts") or []:
        parts.append(f["text"])
    for s in (block.get("signals") or [])[:2]:
        parts.append(s["text"])
    if block.get("missing_data"):
        parts.append("**Missing data:** " + "; ".join(m["what"] for m in block["missing_data"][:6])
                     + ". Classifications rest on the criteria that could be checked; nothing was assumed.")
    if block.get("samples_in_use"):
        parts.append(f"_{block['samples_in_use']} of these definitions are sample content approved for this environment, not enterprise policy._")
    return "\n\n" + " ".join(parts)
