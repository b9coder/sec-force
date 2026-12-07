"""What a follow-up about a signal wants to know, and the targeted steps that answer it.

The ask is read from the question with the governed vocabulary: business glossary terms and metric names pick the
measures, metric dimension labels pick attribute breakdowns ("severity distribution") and related entities ("which
components"). Only what the question needs is planned; an open question ("tell me more") gets an overview of every
measure that can be taken for the signal's entities.
"""
from __future__ import annotations

import re
from typing import Any

from secforce_agent.investigation import catalog as cat

COMPARE = re.compile(r"\b(compare|comparison|versus|vs\.?|side by side|differ|difference|differences|against each other|which (one|of them) is worse)\b")
RECORDS = re.compile(r"\b(supporting (records|data|evidence)|underlying (records|data)|show (me )?(the )?(records|rows|raw data|vulnerabilities|findings)|"
                     r"list (the |all )?(records|vulnerabilities|findings)|export)\b")
EXPLAIN = re.compile(r"\b(why (was|were|is|are) (it|they|this|these|those)? ?(flagged|identified|detected|a signal)|criteria|threshold|how (was|were|did) .{0,40}"
                     r"(found|detected|identified|calculated)|what data|which data|evidence behind|explain (the|this) (finding|signal)|reproduce|still (valid|true|hold)|"
                     r"revalidate|re-?check|provenance)\b")
TREND = re.compile(r"\b(trend|trending|over time|history|historical|month(ly)? by month|getting (worse|better)|improv(ing|ed)|deteriorat\w*)\b")
RELATION = re.compile(r"\b(contribut\w*|caus\w*|driv(e|ing|er)s?|explain|related|relate|linked|link|associated|association|overlap\w*|connected|behind|responsible)\b")
FRESH = re.compile(r"\b(still (valid|true|hold)|revalidate|re-?check|reproduce|fresh|up to date|changed)\b")


def interpret(db, question: str, sig: dict[str, Any], refs: list[dict[str, Any]], targets: list[str], catalog: list[dict[str, Any]],
              onto) -> dict[str, Any]:
    from secforce_agent.agents import planning

    q = (question or "").lower()
    key = sig["entity"]["key"]
    usable = cat.measurable(catalog, key)
    terms = planning.resolve_terms(db, question)
    named = {m["key"] for m in planning.resolve_metrics(db, question, terms, [sig["domain"]] if sig.get("domain") else None)}
    measures = [m for m in usable if m["key"] in named]
    entity_words = set().union(*(d["nouns"] for d in cat.entity_keys(onto, catalog).values()), sig["entity"]["nouns"])
    attr = {w: d for w, d in cat.attribute_dimensions(catalog).items() if w not in entity_words}  # "applications" names an entity, not a breakdown
    breakdown = next((d for w, d in sorted(attr.items(), key=lambda x: -len(x[0])) if re.search(rf"\b{re.escape(w)}\b", q)), None)
    if len(refs) >= 2:
        mode = "relation"
    elif targets:
        mode = "related"
    elif EXPLAIN.search(q):
        mode = "explain"
    elif RECORDS.search(q):
        mode = "records"
    elif COMPARE.search(q):
        mode = "compare"
    else:
        mode = "profile"
    trend = bool(TREND.search(q)) and mode in ("profile", "compare")
    if not measures:
        if mode in ("profile", "compare") and not breakdown and not trend:
            measures = usable  # an open question: every measure that can be taken for these entities
        elif mode in ("related", "relation"):
            measures = [m for m in usable if m["unit"] == "count"][:2] + [m for m in usable if m["unit"] == "days"][:1]
        elif trend:
            measures = [m for m in usable if m["time_mode"] != "none"][:2]
        elif breakdown:
            measures = [m for m in usable if m["unit"] == "count"][:1]
    return {"mode": mode, "measures": measures, "breakdown": breakdown, "trend": trend, "targets": targets,
            "terms": [{"name": t["name"], "matched": t["matched"]} for t in terms], "revalidate": bool(FRESH.search(q)),
            "relation_words": bool(RELATION.search(q)), "usable": [m["key"] for m in usable]}
