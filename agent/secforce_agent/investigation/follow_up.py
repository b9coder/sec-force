"""Which path a follow-up takes in a conversation that already shows signals.

A question that names something in an earlier signal is not necessarily about that signal: "show me all vulns for Risk
Service" wants records, "which apps need immediate attention" is a new analysis, "why is Risk Service's backlog growing"
is a drill-down into the signal. The language model decides, in the understanding call the investigation makes anyway
(`Understanding.follow_up`, given the conversation's signals); rules check its answer (a signal it names must be in the
conversation, a low-confidence answer is not used) and decide alone when the model is not available.

The understanding is handed on to the investigation, so the model is called once per question either way.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from secforce_agent.agents import data_request as dr
from secforce_agent.investigation.resolve import INVESTIGATE, PRONOUN, SIGNAL_WORD, _norm

# the user picked the signal itself: its card, its title quoted back, "signal 2"
HARD_REASONS = ("selected", "named by its title", "signal ")
# the signal's own records: "the supporting records", "the evidence behind it" (the drill-down's records mode)
SIGNAL_RECORDS = re.compile(r"\b(supporting|underlying|evidence|behind (this|that|it|the (signal|finding)))\b")
MAX_LISTED = 8
MAX_HINT_NAMES = 25


def conversation_text(signals: list[dict[str, Any]]) -> str:
    """The conversation's signals, numbered as the model refers to them (most recent last)."""
    lines = []
    for i, s in enumerate(signals[-MAX_LISTED:], 1):
        names = list((s["entity"].get("names") or {}).values())
        about = f" (about {len(names)} {s['entity'].get('label') or 'entities'}: {', '.join(names[:6])}{', …' if len(names) > 6 else ''})" if names else ""
        lines.append(f"{i}. {s['title']}{about}")
    return "\n".join(lines)


def _understand(db: Session, rt: dict[str, Any], question: str, conversation: str):
    from secforce_agent.analytics.runner import capability_to_dict
    from secforce_agent.metadata import meta

    domains = [{"key": d.key, "name": d.name, "keywords": d.keywords or []} for d in meta(db).enabled_domains()]
    caps = [capability_to_dict(c) for c in meta(db).active_capabilities()]
    ents = [{"name": e.name, "domain": e.domain} for e in rt["ontology"].entities()]
    return rt["llm"].understand(question, domains, caps, ents, conversation=conversation)


def _records_hint(q: str, resolution: dict[str, Any], named: bool) -> str:
    """"show me the vulns for these": the active signal's entities, named, so the records path can anchor on them."""
    sigs = resolution.get("signals") or []
    if named or len(sigs) != 1 or not PRONOUN.search(q):
        return ""
    names = list((sigs[0]["entity"].get("names") or {}).values())
    return f" for {', '.join(names[:MAX_HINT_NAMES])}" if names else ""


def _named(q: str, resolution: dict[str, Any]) -> bool:
    return any(len(n) > 2 and re.search(rf"\b{re.escape(_norm(n))}\b", q)
               for s in resolution.get("candidates") or [] for n in (s["entity"].get("names") or {}).values())


def rules(question: str) -> str:
    """The keyword rules' path for a follow-up that names a signal's entities: records or the signal."""
    q = _norm(question)
    if dr.wants_records(question, None, False) and not INVESTIGATE.search(q) and not SIGNAL_WORD.search(q):
        return "records"
    return "signal"


def decide(db: Session, rt: dict[str, Any], question: str, resolution: dict[str, Any]) -> dict[str, Any]:
    """{path: "signal", resolution} for the signal drill-down, or {path: "pipeline", understanding, records_hint, why}."""
    reason = resolution.get("reason") or ""
    if reason.startswith(HARD_REASONS):
        return {"path": "signal", "resolution": resolution, "why": f"the signal was {reason}", "decided_by": "rules"}
    if SIGNAL_RECORDS.search(_norm(question)):
        return {"path": "signal", "resolution": resolution, "why": "it asks for the signal's own supporting records", "decided_by": "rules"}
    cands = resolution.get("candidates") or resolution.get("options") or []
    listed = cands[-MAX_LISTED:]
    q = _norm(question)
    u = _understand(db, rt, question, conversation_text(listed))
    fu = u.follow_up
    live = u.picked_by == "language model"
    if live and fu is not None and fu.confidence in ("high", "medium") and fu.kind in ("records", "signal", "analysis", "view"):
        if fu.kind == "signal":
            sig = listed[fu.signal - 1] if fu.signal and 1 <= fu.signal <= len(listed) else None
            if sig is not None:
                res = {"signals": [sig], "targets": resolution.get("targets") or [], "reason": f"the language model: {fu.why}", "candidates": cands}
                return {"path": "signal", "resolution": res, "why": fu.why, "decided_by": "language model"}
            if not resolution.get("clarify") and resolution.get("signals"):  # no number given: the rules' pick stands
                return {"path": "signal", "resolution": resolution, "why": fu.why, "decided_by": "language model"}
            return {"path": "signal", "resolution": resolution, "why": "the model did not say which signal", "decided_by": "rules"}
        hint = _records_hint(q, resolution, _named(q, resolution)) if fu.kind == "records" else ""
        return {"path": "pipeline", "understanding": u.model_dump(), "records_hint": hint, "why": fu.why, "kind": fu.kind,
                "decided_by": "language model"}
    path = rules(question)
    why = ("it asks for records" if path == "records" else "it refers to a signal") + (
        "" if live else f" ({u.picked_by})")
    if path == "records":
        return {"path": "pipeline", "understanding": u.model_dump(), "records_hint": _records_hint(q, resolution, _named(q, resolution)),
                "why": why, "kind": "records", "decided_by": "rules"}
    return {"path": "signal", "resolution": resolution, "why": why, "decided_by": "rules"}
