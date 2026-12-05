"""The Security Knowledge Manager's LangGraph workflow (independent of the Data Analysis Agent's investigation graph).

    understand_intent ─┬─ workflow ───────────────────────────────────────────────┐
                       ├─ review / consistency / duplicates ── review_knowledge ───┤
                       ├─ explain ── discover_knowledge ── explain ────────────────┤
                       └─ create / update / improve ── discover_knowledge ── plan_changes
                              ├─ (questions) ───────────────────────────────────────┤
                              └─ validate_proposals ── stage_change_set ───────────── respond

Nodes are small and deterministic; they reach the registry only through the agent's tools (see tools.py), so each
step is traced and permission-checked. Session continuity lives in km_sessions.state (pending questions, collected facts,
the active change set), so a follow-up answer continues the same plan.
"""
from __future__ import annotations

import operator
import re
import time
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from admin_api.knowledge import authoring
from admin_api.knowledge.components import COMPONENTS, KIND_LABELS, STAGED_KINDS
from admin_api.knowledge.tools import VALIDATOR_FOR, ToolContext, ToolDenied, proposals_from
from admin_api.knowledge.validation import blocking_conflicts, summarize


class KMState(TypedDict, total=False):
    message: str
    session_id: str
    pending: dict[str, Any]  # carried between turns
    facts: dict[str, Any]
    intent: dict[str, Any]
    discoveries: dict[str, Any]
    generated: dict[str, Any]
    findings: list[dict[str, Any]]
    change_set_id: str | None
    status: str  # questions | needs_decision | proposed | drafted | review | answered | workflow | error
    reply: str
    questions: list[dict[str, Any]]
    recommendations: list[dict[str, Any]]
    suggestions: list[dict[str, Any]]
    review: dict[str, Any] | None
    results: list[dict[str, Any]]
    steps: Annotated[list[dict[str, Any]], operator.add]


NODE_TITLES = {"understand_intent": "Understand and decompose the request", "discover_knowledge": "Discover existing knowledge",
               "plan_changes": "Plan changes and generate records", "validate_proposals": "Validate against the registry",
               "stage_change_set": "Create the change set and drafts", "review_knowledge": "Review knowledge health",
               "explain": "Answer from the registry", "workflow": "Change-set workflow", "respond": "Respond"}


def _ctx(config) -> ToolContext:
    return config["configurable"]["ctx"]


def _step(node: str, summary: str, t0: float, **details: Any) -> list[dict[str, Any]]:
    return [{"node": node, "title": NODE_TITLES.get(node, node), "summary": summary, "ms": int((time.perf_counter() - t0) * 1000), **details}]


ANSWERING_NEW = re.compile(r"^\s*(help me|create|define|add|review|check|identify|improve|build|find|show|list|what|which|i want|i need|can you)\b", re.I)


META_SENTENCE = re.compile(r"\b(any one|either one|one of these|all of these|all are|every one|mandatory|enough|sufficient|alternative|specific to|"
                           r"shared across|all domains|cross[- ]domain|domain[- ]specific|applies to all)\b", re.I)


def criteria_only(text: str) -> str:
    """Keep the sentences that state criteria; drop the ones answering 'mandatory or alternative?' and 'which scope?'."""
    parts = [s.strip() for s in re.split(r"(?<=[.;!?])\s+", text) if s.strip()]
    return " ".join(s for s in parts if not META_SENTENCE.search(s)).strip()


# ----------------------------------------------------------------------------- nodes
def understand_intent(state: KMState, config) -> KMState:
    t0 = time.perf_counter()
    ctx = _ctx(config)
    msg = state["message"]
    pending = state.get("pending") or {}
    open_ask = bool(pending.get("questions") or pending.get("awaiting_choice") or pending.get("options"))
    picks_option = bool(pending.get("awaiting_choice") or pending.get("options")) and any(re.search(pat, msg.lower()) for _, pat in authoring.CHOICES)
    answering = open_ask and (picks_option or not ANSWERING_NEW.match(msg))
    intent = authoring.decompose(ctx.db, msg, ctx.index, ctx.llm, pending if answering else None)
    facts = dict(pending.get("facts") or {}) if answering else {"text": msg}
    if answering:
        low = msg.lower()
        asked = {q["id"] for q in pending.get("questions") or []}
        if "criteria" in asked and intent.choice is None:
            facts["criteria"] = criteria_only(msg) or msg
        if "match" in asked or "criteria" in asked:
            if re.search(r"\b(all|mandatory|must|every|both)\b", low):
                facts["match"] = "all"
            elif re.search(r"\b(any|alternative|either|one of|any one)\b", low):
                facts["match"] = "any"
        if re.search(r"\b(shared|across (all )?(security )?domains|all domains|cross[- ]domain)\b", low):
            facts["scope"] = "shared across domains"
        elif re.search(r"\b(specific|only|just)\b", low) or "domain-specific" in low:
            facts["scope"] = f"specific to {intent.domain or 'this domain'}"
        w = authoring._window_from(msg)
        if w:
            facts["window_days"] = w
        if intent.choice:
            facts["choice"] = intent.choice
        if intent.choice == "create_distinct" and "reuse_or_distinct" in asked:
            facts["distinct"] = True
            extra = re.sub(r"^.*?\b(distinct|separate|different)\b[^,.:;]*[,.:;]?\s*", "", msg, flags=re.I).strip()
            if extra and len(extra) > 8:
                facts["criteria"] = extra
        if intent.choice == "risk_factor":
            facts["risk_factor"] = True
    elif intent.choice:
        facts["choice"] = intent.choice
    intent.choice = intent.choice or facts.get("choice")
    if pending.get("subject") and answering:
        facts.setdefault("subject", pending["subject"])
    summary = f"{intent.operation} · {', '.join(COMPONENTS[c]['label'] for c in intent.components if c in COMPONENTS) or 'no component'} · subject '{intent.subject}'"
    return {"intent": intent.as_dict(), "facts": facts, "steps": _step("understand_intent", summary, t0, reasoning=intent.reasoning, answering=answering)}


def route_intent(state: KMState) -> str:
    op = state["intent"]["operation"]
    if op == "workflow":
        return "workflow"
    if op in ("review", "consistency", "duplicates"):
        return "review_knowledge"
    return "discover_knowledge"


def discover_knowledge(state: KMState, config) -> KMState:
    t0 = time.perf_counter()
    ctx = _ctx(config)
    it = state["intent"]
    q = f"{state.get('facts', {}).get('subject') or it['subject']} {state['message']}"
    by_comp = {}
    for comp, meta in COMPONENTS.items():
        kinds = [k for k in meta["kinds"] if k not in ("capability_revision", "playbook_revision")]
        hits = ctx.call("search_knowledge_registry", query=q, kinds=kinds, domain=it.get("domain"), limit=5)
        by_comp[comp] = [h for h in hits if h["score"] >= 0.12][:5]
    ents = []
    for e in it.get("entities") or []:
        r = ctx.call("get_knowledge_record", kind="ontology_entity", key=e)
        if r:
            ents.append({"key": e, "name": r["name"], "attributes": [a["name"] for a in r["spec"].get("attributes") or []][:30]})
    top = next((h for comp in it.get("components") or [] for h in by_comp.get(comp, [])), None)
    deps = ctx.call("get_record_dependencies", kind=top["kind"], key=top["key"]) if top else None
    n = sum(len(v) for v in by_comp.values())
    return {"discoveries": {"by_component": by_comp, "entities": ents, "top_dependencies": deps},
            "steps": _step("discover_knowledge", f"{n} related record(s) across {sum(bool(v) for v in by_comp.values())} component(s); "
                           f"entities {', '.join(e['key'] for e in ents) or 'none'}", t0)}


def route_discovered(state: KMState) -> str:
    return "explain" if state["intent"]["operation"] == "explain" else "plan_changes"


def plan_changes(state: KMState, config) -> KMState:
    t0 = time.perf_counter()
    ctx = _ctx(config)
    intent = authoring.Intent(**{k: v for k, v in state["intent"].items()})
    facts = dict(state.get("facts") or {})
    facts.setdefault("text", state["message"])
    try:
        gen = ctx.call("generate_knowledge_record", intent=intent, facts=facts)
    except ToolDenied as e:
        return {"status": "error", "reply": str(e), "steps": _step("plan_changes", str(e), t0)}
    gen = {**gen, "items": [i.as_item() if hasattr(i, "as_item") else i for i in gen.get("items") or []]}
    blocking_q = [q for q in gen.get("questions") or [] if not q.get("optional")]
    status = "questions" if blocking_q or gen.get("awaiting_choice") else "planned"
    return {"generated": gen, "facts": facts, "questions": gen.get("questions") or [], "recommendations": gen.get("recommendations") or [],
            "status": status, "steps": _step("plan_changes", f"{len(gen.get('items') or [])} plan item(s), {len(blocking_q)} open question(s)", t0)}


def route_planned(state: KMState) -> str:
    gen = state.get("generated") or {}
    if state.get("status") == "error":
        return "respond"
    if not gen.get("items"):
        return "respond"
    return "validate_proposals"


def validate_proposals(state: KMState, config) -> KMState:
    t0 = time.perf_counter()
    ctx = _ctx(config)
    items = state["generated"]["items"]
    props = proposals_from(items)
    findings = []
    for p in props:
        if p.action in ("reuse", "verify"):
            from admin_api.knowledge.validation import Validator

            findings += Validator(ctx.db, ctx.index, siblings=props, actor=ctx.actor).validate(p)
            continue
        res = ctx.call(VALIDATOR_FOR.get(p.kind, "validate_ontology"), proposal=p, siblings=props)
        findings += res["findings"]
    s = summarize(findings)
    return {"findings": findings, "steps": _step("validate_proposals", f"{s['errors']} blocking, {s['warnings']} warning(s) across "
                                                 f"{len([d for d in s['by_dimension'].values() if any(d.values())])} dimension(s)", t0, validation=s)}


def stage_change_set(state: KMState, config) -> KMState:
    t0 = time.perf_counter()
    ctx = _ctx(config)
    gen, it = state["generated"], state["intent"]
    items = [i.as_item() if hasattr(i, "as_item") else i for i in gen["items"]]
    blocking = blocking_conflicts([f for f in state.get("findings") or [] if any(f.get("item") == i["target_key"] and i["action"] in ("create", "update")
                                                                                 for i in items)])
    changing = [i for i in items if i["action"] in ("create", "update", "retire")]
    title = next((i["title"] for i in changing), it.get("subject") or "Knowledge change")
    prev = (state.get("pending") or {}).get("change_set_id")
    if prev:
        from admin_api.knowledge import changes

        try:
            cs_prev = changes.get(ctx.db, prev)
            if cs_prev.status in ("proposed", "drafted", "valid", "invalid"):
                changes.discard(ctx.db, cs_prev, ctx.actor)
        except Exception:
            pass
    if not ctx.actor.can_author():
        return {"status": "proposed", "change_set_id": None, "recommendations": [*(state.get("recommendations") or []),
                {"type": "permission", "message": f"Your role ({ctx.actor.role}) can review but not author knowledge: an admin or SME must draft this plan."}],
                "steps": _step("stage_change_set", "not staged: role cannot author", t0)}
    cs = ctx.call("create_change_set", title=title, objective=state["message"], domain=it.get("domain"), items=items, session_id=state.get("session_id"))
    awaiting = bool(gen.get("awaiting_choice")) or state.get("status") == "questions"
    if blocking or awaiting or not changing:
        ctx.call("validate_change_set", change_set_id=cs["id"])
        status = "needs_decision" if (blocking or awaiting) else "proposed"
        return {"change_set_id": cs["id"], "status": status,
                "steps": _step("stage_change_set", f"change set {cs['id']} proposed; not drafted "
                               f"({'blocking conflicts need your decision' if blocking else 'waiting for your choice' if awaiting else 'nothing to change'})", t0)}
    res = ctx.call("create_draft_record", change_set_id=cs["id"])
    return {"change_set_id": cs["id"], "status": "drafted", "findings": res["findings"],
            "steps": _step("stage_change_set", f"change set {cs['id']}: drafts written and validated ({res['summary']['errors']} blocking, "
                           f"{res['summary']['warnings']} warning(s))", t0)}


def review_knowledge(state: KMState, config) -> KMState:
    t0 = time.perf_counter()
    ctx = _ctx(config)
    it = state["intent"]
    focus = {"consistency": "consistency", "duplicates": "duplicates"}.get(it["operation"])
    domain = it.get("domain")
    if it["operation"] == "duplicates" and not re.search(r"\b(vulnerab|soc|third|vendor|iam|identity)\w*", state["message"].lower()):
        domain = None  # "across the system"
    rep = ctx.call("review_knowledge_health", domain=domain, focus=focus)
    return {"review": rep, "status": "review", "steps": _step("review_knowledge", f"{rep['total']} finding(s); {rep['by_severity']}", t0)}


def explain(state: KMState, config) -> KMState:
    t0 = time.perf_counter()
    d = state.get("discoveries") or {}
    hits = [h for comp in (state["intent"].get("components") or list(COMPONENTS)) for h in d.get("by_component", {}).get(comp, [])][:8]
    return {"results": hits, "status": "answered", "steps": _step("explain", f"{len(hits)} matching record(s)", t0)}


def workflow(state: KMState, config) -> KMState:
    t0 = time.perf_counter()
    ctx = _ctx(config)
    from admin_api.knowledge import changes

    w = state["intent"].get("workflow")
    cs_id = (state.get("pending") or {}).get("change_set_id")
    if not cs_id:
        return {"status": "workflow", "reply": "There is no active change set in this conversation yet. Tell me what you want to define or change.",
                "steps": _step("workflow", "no active change set", t0)}
    cs = changes.get(ctx.db, cs_id)
    if w == "submit":
        try:
            ctx.call("submit_for_approval", change_set_id=cs_id)
            reply = (f"Submitted change set {cs_id} ({len(cs.items)} item(s)) for approval. An approver reviews it in the Governance panel; nothing "
                     "is live until they approve and publish it.")
        except (changes.ChangeError, ToolDenied) as e:
            reply = f"I could not submit it: {e}"
    elif w in ("publish", "approve"):
        reply = (f"I can't {w} changes myself: approving and publishing are human decisions. Change set {cs_id} is {cs.status}. "
                 + ("An approver can approve and then publish it from the Governance panel." if cs.status in ("submitted", "approved")
                    else "Submit it for approval first."))
    elif w == "discard":
        try:
            changes.discard(ctx.db, cs, ctx.actor)
            reply = f"Discarded change set {cs_id} and withdrew its drafts. Nothing was published."
            cs_id = None
        except changes.ChangeError as e:
            reply = f"I could not discard it: {e}"
    else:
        reply = f"Change set {cs_id} is {cs.status}: " + ", ".join(f"{i.target_key} {i.status}" for i in cs.items)
    return {"status": "workflow", "reply": reply, "change_set_id": cs_id, "steps": _step("workflow", f"{w}: {cs.status}", t0)}


# ----------------------------------------------------------------------------- respond
def respond(state: KMState, config) -> KMState:
    t0 = time.perf_counter()
    ctx = _ctx(config)
    status = state.get("status") or "answered"
    it = state.get("intent") or {}
    suggestions: list[dict[str, Any]] = []
    if state.get("reply"):
        text = state["reply"]
    elif status == "review":
        text, suggestions = _review_text(state["review"])
    elif status == "answered":
        text, suggestions = _explain_text(state.get("results") or [], it)
    else:
        text, suggestions = _authoring_text(state, ctx)
    brief = {"status": status, "intent": it, "questions": state.get("questions"), "recommendations": state.get("recommendations"),
             "blocking": [f["message"] for f in state.get("findings") or [] if f["severity"] == "error"][:6], "draft_reply": text}
    if ctx.llm is not None and getattr(ctx.llm, "is_live", False) and status in ("questions", "needs_decision", "drafted", "proposed"):
        text = ctx.llm.reply(brief, text)
    return {"reply": text, "suggestions": suggestions, "steps": _step("respond", status, t0)}


def _name(i: dict[str, Any]) -> str:
    return (i.get("proposed") or {}).get("name") or i.get("title") or i.get("target_key")


def _authoring_text(state: KMState, ctx: ToolContext) -> tuple[str, list[dict[str, Any]]]:
    gen = state.get("generated") or {}
    items = [i.as_item() if hasattr(i, "as_item") else i for i in gen.get("items") or []]
    findings = state.get("findings") or []
    parts, sugg = [], []
    reused = [i for i in items if i["action"] in ("reuse", "verify")]
    changing = [i for i in items if i["action"] in ("create", "update", "retire")]
    if reused:
        parts.append("**Existing knowledge I found and will reuse:** " + "; ".join(f"{KIND_LABELS.get(i['target_kind'], i['target_kind'])} "
                                                                                    f"'{_name(i).replace('Reuse ', '')}' ({i['target_key']})" for i in reused[:8]) + ".")
    same = gen.get("same_concept") or []
    if same:
        parts.append("**Existing definitions of this concept:** " + "; ".join(f"'{s['name']}' ({s['key']}, {s['status']} "
                                                                              f"{s['kind'].replace('_', ' ')})" for s in same[:4]) + ".")
    for r in gen.get("recommendations") or []:
        parts.append(("**Recommendation:** " if r.get("type") in ("design", "reuse") else "") + r["message"])
        for o in r.get("options") or []:
            sugg.append({"label": o["label"], "message": o["label"]})
    blocking = [f for f in findings if f["severity"] == "error"]
    status = state.get("status")
    if status == "questions" or (status == "needs_decision" and gen.get("awaiting_choice")):
        qs = state.get("questions") or []
        parts.append("**Before I draft anything, I need your input:**\n" + "\n".join(f"{n + 1}. {q['question']}" + (f" _{q['why']}_" if q.get("why") else "")
                                                                                + (f"\n   Attributes available: {', '.join(q['suggestions'])}." if q.get("id") == "criteria" and q.get("suggestions") else "")
                                                                                for n, q in enumerate(qs)))
        for q in qs:
            for s in (q.get("suggestions") or [])[:3] if q.get("id") != "criteria" else []:
                sugg.append({"label": s, "message": s})
    elif status == "needs_decision":
        conflicts = blocking_conflicts(findings)
        parts.append("**I have not drafted this, because it conflicts with existing knowledge:**\n" + "\n".join(f"- {f['message']}" for f in conflicts[:4]))
        if conflicts and conflicts[0].get("guidance"):
            parts.append(conflicts[0]["guidance"])
        for f in conflicts[:2]:
            for o in f.get("options") or []:
                if not any(s["label"] == o["label"] for s in sugg):
                    sugg.append({"label": o["label"], "message": o["label"]})
    elif changing:
        verb = "drafted" if status == "drafted" else "proposed"
        parts.append(f"**Change set {state.get('change_set_id') or '(not saved)'}: I {verb} {len(changing)} change(s):**\n" +
                     "\n".join(f"- {i['action'].title()} {KIND_LABELS.get(i['target_kind'], i['target_kind']).lower()} **{_name(i)}** "
                               f"(`{i['target_key']}`): {i['reason']}" for i in changing))
        provs = [(i, k, v) for i in changing for k, v in (i.get("provenance") or {}).items()]
        user_f = sorted({k for _, k, v in provs if str(v).startswith("user")})
        agent_f = sorted({k for _, k, v in provs if str(v).startswith("agent")})
        if user_f or agent_f:
            parts.append(f"**From you:** {', '.join(user_f) or 'nothing yet'}. **My recommendations (not approved until a person approves them):** "
                         f"{', '.join(agent_f) or 'none'}. Everything else comes from existing approved records.")
        s = summarize(findings)
        if blocking:
            parts.append(f"**Validation:** {s['errors']} blocking issue(s) to resolve: " + "; ".join(f["message"] for f in blocking[:3]) + ".")
        else:
            parts.append(f"**Validation:** no blocking issues; {s['warnings']} warning(s) to review in the Validation panel.")
        if status == "drafted" and not blocking:
            parts.append("The drafts are not used by any agent. Review or edit them in the preview, then submit the change set for approval.")
            sugg.append({"label": "Submit for approval", "message": "Submit it for approval"})
        sugg.append({"label": "Discard this change set", "message": "Discard the change set"})
    if not parts:
        parts.append("I could not turn that into a knowledge change. Try naming what you want to define, measure, detect or review.")
    return "\n\n".join(parts), sugg[:6]


def _review_text(rep: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    scope = rep.get("domain") or "all domains"
    lines = [f"**Knowledge review of {scope}{' (' + rep['focus'] + ')' if rep.get('focus') else ''}:** {rep['total']} finding(s), "
             f"{rep['by_severity']['high']} high, {rep['by_severity']['medium']} medium, {rep['by_severity']['low']} low. No record was changed."]
    counts = [f"{v} {k.replace('_', ' ')}" for k, v in rep["counts"].items() if v]
    if counts:
        lines.append("By category: " + ", ".join(counts) + ".")
    if rep["remediation_plan"]:
        lines.append("**Prioritised remediation plan:**\n" + "\n".join(f"{p['rank']}. [{p['priority']}] {p['target']['kind_label']} "
                                                                         f"'{p['target']['name']}' ({p['target']['key']}): {p['why']}. {p['action']}"
                                                                         for p in rep["remediation_plan"][:8]))
    sugg = [{"label": f"Fix: {p['target']['name']}"[:60], "message": f"Improve the existing {p['target']['kind_label'].lower()} '{p['target']['name']}': {p['action']}"}
            for p in rep["remediation_plan"][:3]]
    return "\n\n".join(lines), sugg


def _explain_text(results: list[dict[str, Any]], it: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    if not results:
        return ("I found nothing in the registry for that. You can ask me to create it, or to review a domain's knowledge.",
                [{"label": "Review Vulnerability Management knowledge", "message": "Review all Vulnerability Management knowledge"}])
    lines = [f"- {r['kind_label']} **{r['name']}** (`{r['key']}`, {r['status']}{', v' + str(r['published_version']) if r.get('published_version') else ''}): "
             f"{(r.get('description') or '')[:160]}" for r in results]
    return "Here is what the registry holds:\n" + "\n".join(lines), []


# ----------------------------------------------------------------------------- graph
def build_graph():
    g = StateGraph(KMState)
    for name, fn in (("understand_intent", understand_intent), ("discover_knowledge", discover_knowledge), ("plan_changes", plan_changes),
                     ("validate_proposals", validate_proposals), ("stage_change_set", stage_change_set), ("review_knowledge", review_knowledge),
                     ("explain", explain), ("workflow", workflow), ("respond", respond)):
        g.add_node(name, fn)
    g.add_edge(START, "understand_intent")
    g.add_conditional_edges("understand_intent", route_intent, {"workflow": "workflow", "review_knowledge": "review_knowledge",
                                                                "discover_knowledge": "discover_knowledge"})
    g.add_conditional_edges("discover_knowledge", route_discovered, {"explain": "explain", "plan_changes": "plan_changes"})
    g.add_conditional_edges("plan_changes", route_planned, {"respond": "respond", "validate_proposals": "validate_proposals"})
    g.add_edge("validate_proposals", "stage_change_set")
    for n in ("stage_change_set", "review_knowledge", "explain", "workflow"):
        g.add_edge(n, "respond")
    g.add_edge("respond", END)
    return g.compile()


_GRAPH = None


def graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_graph()
    return _GRAPH


def mermaid() -> str:
    try:
        return graph().get_graph().draw_mermaid()
    except Exception:  # pragma: no cover
        return ""
