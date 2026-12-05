"""Choose the security context relevant to one question.

Only the definitions that bear on the question's domain and entities, or that the question names, are selected;
the rest of the registry never reaches the analysis or a prompt. A selected definition pulls in the definitions it
builds on (classifications its conditions use, `references`), so it can be evaluated.
"""
from __future__ import annotations

import re
from typing import Any

from secforce_agent.context.items import ContextItem
from secforce_shared import security_context as sc

MAX_ITEMS = 20
RANK_INTENTS = {"rank", "compare", "discovery", "diagnostic", "descriptive", "prioritise"}
INTERPRET_INTENTS = {"rank", "drilldown", "compare", "diagnostic", "discovery", "descriptive"}


def _norm(t: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip() + " "


def _phrase_in(phrase: str, q: str) -> bool:
    p = _norm(phrase).strip()
    if not p:
        return False
    if f" {p} " in q:
        return True
    # tolerate a plural / singular difference on the last word
    return f" {p}s " in q or (p.endswith("s") and f" {p[:-1]} " in q)


def retrieve(items: list[ContextItem], question: str, *, domains: list[str] | None, entities: list[str] | None,
             intent: str | None = None) -> dict[str, Any]:
    """Select and explain. Returns {"items": [ContextItem], "why": {key: [reasons]}, "considered", "excluded_by_domain"}."""
    q = _norm(question)
    doms = set(domains or [])
    ents = list(dict.fromkeys(e for e in entities or [] if e))
    by_key = {i.key: i for i in items}
    by_label = {i.label: i for i in items if i.label}
    scored: dict[str, tuple[float, list[str]]] = {}
    excluded = 0
    for it in items:
        if doms and it.domain not in doms and it.domain not in (None, "shared") \
                and not set((it.spec.get("scope") or {}).get("domains") or []) & doms:
            excluded += 1
            continue
        score, why = 0.0, []
        refs = sc.referenced_entities(it.spec)
        if it.entity in ents:
            score += 3
            why.append(f"about {it.entity.replace('_', ' ')}, an entity in the question")
        elif refs & set(ents):
            score += 2
            why.append("reads " + ", ".join(sorted(e.replace("_", " ") for e in refs & set(ents))))
        words = [it.name, it.term, *(it.spec.get("keywords") or [])]
        hit = next((w for w in words if w and _phrase_in(w, q)), None)
        if hit:
            score += 3
            why.append(f"the question mentions '{hit}'")
        if score:
            if it.category == "risk_prioritization" and (intent in RANK_INTENTS or re.search(r"\b(prioriti|rank|top|most|concern)", q)):
                score += 1
                why.append("the question ranks or prioritises")
            if it.category == "interpretation_guidance" and intent in INTERPRET_INTENTS:
                score += 1
                why.append("the answer interprets trends and patterns")
            if it.category == "policy_exception" and ("vulnerability" in ents or "risk_exception" in ents):
                score += 1
                why.append("exceptions must be checked before recommending remediation")
        if score >= 3:
            scored[it.key] = (score, why)
    chosen = sorted(scored, key=lambda k: -scored[k][0])[:MAX_ITEMS]
    why = {k: scored[k][1] for k in chosen}
    # dependencies: definitions establishing the classifications that chosen ones use, and explicit references
    queue = list(chosen)
    while queue:
        it = by_key[queue.pop()]
        deps = [by_label[lab] for lab in sc.referenced_classifications(it.spec) if lab in by_label]
        deps += [by_key[r] for r in it.spec.get("references") or [] if r in by_key]
        for d in deps:
            if d.key not in why:
                why[d.key] = [f"needed by {it.name}"]
                chosen.append(d.key)
                queue.append(d.key)
    selected = [by_key[k] for k in chosen]
    order = list(sc.CATEGORIES)
    selected.sort(key=lambda i: (order.index(i.category) if i.category in order else 99, i.name))
    return {"items": selected, "why": why, "considered": len(items), "excluded_by_domain": excluded,
            "domains": sorted(doms), "entities": ents}
