"""Analytical perspectives in the agent: which perspective a question asks for, which capabilities answer it, and
which outcomes from other perspectives are worth surfacing alongside.

One agent serves every perspective. A capability carries its primary perspective (`analytics_type`) and the ones it
also supports (`analytics_perspectives`). Selection does not run every capability of every type: it adds at most a
few complementary capabilities, chosen by relevance (follow-up of a selected capability, shared entities, keyword
match), readiness (history and data are checked later by `check_executable`) and cost (steps in the playbook). A
complementary outcome is shown only when it is material and supported by evidence; otherwise it is noted in the trail.
"""
from __future__ import annotations

import re
from typing import Any

TYPES = ("descriptive", "diagnostic", "predictive", "prescriptive")

LABELS = {"descriptive": "What happened", "diagnostic": "Why it happened", "predictive": "What is likely to happen",
          "prescriptive": "What to do"}

_PATTERNS = {
    "predictive": r"\b(will|likely|forecast\w*|predict\w*|projected|projection|expect(?:ed)? to|at risk of|upcoming|future|"
                  r"next (?:\d+ )?(?:day|week|month|quarter|year)s?|going to|outlook|trajectory|how long will)\b",
    "prescriptive": r"\b(what should|should we|prioriti[sz]\w*|recommend\w*|fix first|first\b|focus|sequence|in what order|order|"
                    r"allocat\w*|resourc\w*|capacity|unblock|plan\b|roadmap|where to start|best way|how (?:do|can|should) we)\b",
    "diagnostic": r"\b(why|cause[sd]?|causing|driv(?:er|ers|ing)|explain|reason|root cause|contribut\w*|behind)\b",
    "descriptive": r"\b(which|what is|what are|how many|show|list|trend|current|status|compare|top)\b",
}


def asked_perspectives(question: str) -> list[str]:
    """The perspectives the question asks for, strongest first. Descriptive only when nothing else is asked."""
    q = (question or "").lower()
    found = [t for t in ("prescriptive", "predictive", "diagnostic") if re.search(_PATTERNS[t], q)]
    return found or (["descriptive"] if re.search(_PATTERNS["descriptive"], q) else [])


PLAYBOOK_STEPS = {"posture_deterioration_diagnosis": 12, "ranked_entity_analysis": 12, "prediction_analysis": 10,
                  "recommendation_analysis": 7, "trend_deterioration_analysis": 9, "distribution_shift_analysis": 9}


def supports(cap: dict[str, Any], kind: str) -> bool:
    return kind in (cap.get("analytics_perspectives") or [cap.get("analytics_type") or "descriptive"])


def cost(cap: dict[str, Any]) -> float:
    """Relative execution cost, 0..1: the playbook's steps and the history the capability needs."""
    steps = PLAYBOOK_STEPS.get(cap.get("playbook_key") or "", 9)
    hist = float((cap.get("history_requirements") or {}).get("min_history_days") or 0)
    return min(1.0, steps / 20 + hist / 2000)


def _keyword_hits(cap: dict[str, Any], question: str) -> int:
    q = question.lower()
    return sum(1 for k in cap.get("keywords") or [] if len(k) > 3 and k.lower() in q)


def boost(cap: dict[str, Any], asked: list[str]) -> tuple[float, str | None]:
    """Score added to a candidate that answers the perspective the question asks for."""
    if not asked:
        return 0.0, None
    if (cap.get("analytics_type") or "descriptive") == asked[0]:
        return 15.0, f"answers the {asked[0]} question"
    if supports(cap, asked[0]):
        return 6.0, f"also supports the {asked[0]} perspective"
    return 0.0, None


def best_of_type(kind: str, active: dict[str, dict[str, Any]], question: str, domains: set[str], exclude: set[str],
                 entity_keys: set[str]) -> tuple[float, dict[str, Any], str] | None:
    """The best capability whose primary perspective is `kind`, when the question asks for it and no selected one has it."""
    cands = []
    for c in active.values():
        if c["id"] in exclude or (domains and c["domain"] not in domains) or (c.get("analytics_type") or "descriptive") != kind:
            continue
        kw = _keyword_hits(c, question)
        overlap = len(entity_keys & set(c.get("required_entities") or []))
        if kw == 0 and overlap == 0:
            continue
        cands.append((20 + 4 * kw + 2 * overlap + float(c.get("priority", 50)) / 100, c,
                      f"best {kind} capability for the question ({kw} keyword match(es), {overlap} shared entities)"))
    cands.sort(key=lambda x: -x[0])
    return cands[0] if cands else None


def complementary(selected: list[dict[str, Any]], active: dict[str, dict[str, Any]], question: str, asked: list[str],
                  domains: set[str], limit: int) -> list[tuple[float, dict[str, Any], str]]:
    """Capabilities from other perspectives worth running alongside the selected ones.

    Candidates are the follow-ups of the selected capabilities and same-domain capabilities that share their entities.
    A candidate must add a perspective that no selected capability covers. Score: relevance (follow-up, shared entities,
    keywords) minus cost. At most one per perspective, at most `limit` in all.
    """
    if limit <= 0 or not selected:
        return []
    have = {t for c in selected for t in (c.get("analytics_perspectives") or [c.get("analytics_type") or "descriptive"])}
    sel_ids = {c["id"] for c in selected}
    follow = {f: c["id"] for c in selected for f in c.get("follow_ups") or []}
    ents = {e for c in selected for e in c.get("required_entities") or []}
    scored = []
    for c in active.values():
        kind = c.get("analytics_type") or "descriptive"
        if c["id"] in sel_ids or kind in have or (domains and c["domain"] not in domains):
            continue
        rel = 0.0
        why = []
        if c["id"] in follow:
            rel += 5
            why.append(f"follow-up of {follow[c['id']]}")
        shared = len(ents & set(c.get("required_entities") or []))
        rel += shared
        kw = _keyword_hits(c, question)
        rel += 1.5 * kw
        if kw:
            why.append(f"{kw} keyword match(es)")
        if rel < 3:
            continue
        score = rel - 3 * cost(c) + float(c.get("priority", 50)) / 100
        scored.append((score, c, f"complementary {kind} perspective: " + ("; ".join(why) or f"{shared} shared entities")))
    scored.sort(key=lambda x: -x[0])
    out, kinds = [], set()
    for score, c, why in scored:
        kind = c.get("analytics_type") or "descriptive"
        if kind in kinds or kind in asked:
            continue
        out.append((score, c, why))
        kinds.add(kind)
        if len(out) >= limit:
            break
    return out


def material(s: dict[str, Any], min_confidence: float = 0.6, min_priority: float = 45.0) -> tuple[bool, str]:
    """Whether a complementary outcome is worth showing: evidence-backed, confident and consequential."""
    if s.get("classification") == "hypothesis":
        return False, "a hypothesis, not an evidence-backed outcome"
    if s.get("analytics_type") == "predictive" and not (s.get("prediction") or {}).get("validated"):
        return False, "prediction not validated by its backtest"
    if float(s.get("confidence") or 0) < min_confidence:
        return False, f"confidence {s.get('confidence')} below {min_confidence}"
    if s.get("severity") not in ("high", "critical") and float(s.get("priority") or 0) < min_priority:
        return False, f"severity {s.get('severity')} and priority {s.get('priority')} below {min_priority}"
    return True, "material"
