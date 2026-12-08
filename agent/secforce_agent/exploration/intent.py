"""Recognise exploration requests and resolve what they refer to.

Handles enterprise-wide ranking ("top four applications with the highest security concern"), drill-down
("drill into Advisor API", "tell me more about the second one") and comparison ("compare these applications").
References such as "these", "them", "it" or "the second one" resolve against the conversation's focus: the
entities shown by the previous answer.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                "twelve": 12, "fifteen": 15, "twenty": 20, "dozen": 12}
ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10}

RE_APP = re.compile(r"\b(app|apps|application|applications|portfolio|estate)\b")
RE_COMPARE = re.compile(r"\b(compare|comparison|comparing|versus|vs\.?|side[- ]by[- ]side|differences? between|how do .* differ)\b")
RE_RANK = re.compile(r"\b(top|rank|ranked|ranking|highest|riskiest|worst|most at risk|most (concerning|exposed|vulnerable)|leaderboard|biggest (security )?concerns?)\b")
RE_DRILL = re.compile(r"\b(drill|deep[- ]?dive|dig (into|deeper)|details?|more about|tell me about|profile|break ?down|zoom|focus on|"
                      r"look (into|at)|investigate|why is|what'?s (going on|wrong) with|show me)\b")
RE_PREV_MANY = re.compile(r"\b(these|those|them|they|above|listed|all of them|each of them|the same)\b")
RE_PREV_ONE = re.compile(r"\b(it|this (app|application|one)|that (app|application|one))\b")
RE_ORDINAL = re.compile(r"\b(?:(" + "|".join(ORDINALS) + r")(?: one| app| application)?|#\s?(\d{1,2})|(?:number|no\.?|rank) ?(\d{1,2}))\b")
RE_TOPN = re.compile(r"\btop\s+(\d{1,2}|" + "|".join(NUMBER_WORDS) + r")\b")
RE_REMEDIATION = re.compile(r"(remediat|not (getting|being) (fixed|patched|remediated|addressed)|unremediated|\baging\b|\bageing\b|\baged\b|"
                            r"overdue|backlog|\bsla\b|stale|slow(ly)? to (fix|patch|remediate)|recurring|lingering|not fixed)")
# records of another kind about an application ("show the critical vulns of Advisor API"): a data request, not a profile
RE_ITEMS = re.compile(r"\b(vulns?|vulnerabilit(y|ies)|cves?|findings?|incidents?|alerts?|exceptions?|tickets?|records)\b")
RE_PROFILE = re.compile(r"\b(drill|deep[- ]?dive|profile|tell me (more )?about|more about|zoom|focus on|what'?s (going on|wrong) with|why is)\b")
RE_CRITICALITY = re.compile(r"\b(critical|high|medium|low)[- ]criticality\b")


@dataclass
class ExploreRequest:
    action: str  # rank | drilldown | compare
    lens: str = "risk"  # risk | remediation
    limit: int = 10
    entity_ids: list[str] = field(default_factory=list)
    business_unit: str | None = None
    criticality: str | None = None
    resolved_by: str = ""  # how the target entities were found

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _named(q: str, apps: dict[str, str]) -> list[str]:
    """Application ids named in the text (by name or id), in order of appearance; longer names win overlaps."""
    hits: list[tuple[int, int, str]] = []
    for app_id, name in apps.items():
        for term in (name, app_id):
            if not term:
                continue
            m = re.search(r"(?<![\w-])" + re.escape(term.lower()) + r"(?![\w-])", q)
            if m:
                hits.append((m.start(), -len(term), app_id))
                break
    hits.sort()
    out, taken = [], []
    for start, neg_len, app_id in hits:
        end = start - neg_len
        if any(s <= start < e for s, e in taken) or app_id in out:
            continue
        taken.append((start, end))
        out.append(app_id)
    return out


def _number(q: str, default: int) -> int:
    m = RE_TOPN.search(q)
    if not m:
        return default
    tok = m.group(1)
    return int(tok) if tok.isdigit() else NUMBER_WORDS.get(tok, default)


def _ordinal(q: str) -> int | None:
    m = RE_ORDINAL.search(q)
    if not m:
        return None
    if m.group(1):
        return ORDINALS[m.group(1)]
    return int(m.group(2) or m.group(3))


def detect(question: str, apps: dict[str, str], business_units: list[str] | None = None, focus: dict[str, Any] | None = None,
           llm_hint: dict[str, Any] | None = None) -> ExploreRequest | None:
    """Return an exploration request, or None to let the analytical investigation handle the question."""
    q = " " + (question or "").lower().strip() + " "
    focus = focus if focus and focus.get("entity_type") == "application" else None
    focus_ids: list[str] = list((focus or {}).get("ids") or [])
    # the last list the analyst saw (a ranking or comparison), kept while they drill into one of its members
    list_ids: list[str] = list((focus or {}).get("list_ids") or focus_ids)
    named = _named(q, apps)
    lens = "remediation" if RE_REMEDIATION.search(q) else "risk"
    about_apps = bool(RE_APP.search(q) or named)
    many_ref = bool(RE_PREV_MANY.search(q))
    one_ref = bool(RE_PREV_ONE.search(q))
    ordinal = _ordinal(q)
    hint = (llm_hint or {}).get("intent")
    if RE_ITEMS.search(q) and not RE_PROFILE.search(q) and not RE_COMPARE.search(q) and not (RE_RANK.search(q) and about_apps and not named):
        return None

    # 1. comparison
    if RE_COMPARE.search(q) or hint == "compare":
        pool = list_ids if len(list_ids) > len(focus_ids) else focus_ids
        ids = named if len(named) >= 2 else (named + [i for i in pool if i not in named])
        n = _number(q, 6)
        ids = ids[:max(2, min(n, 6))]
        if len(ids) >= 2:
            return ExploreRequest("compare", lens, len(ids), ids,
                                  resolved_by="named in the question" if len(named) >= 2 else "the applications in the previous answer")
    # 2. drill-down into one application
    if named and (RE_DRILL.search(q) or len(q.split()) <= 6 or hint == "drilldown") and not RE_RANK.search(q):
        return ExploreRequest("drilldown", lens, 1, named[:1], resolved_by="named in the question")
    if list_ids and ordinal and 1 <= ordinal <= len(list_ids) and (RE_DRILL.search(q) or about_apps or len(q.split()) <= 8):
        return ExploreRequest("drilldown", lens, 1, [list_ids[ordinal - 1]], resolved_by=f"item {ordinal} of the last list")
    if focus_ids and one_ref and RE_DRILL.search(q) and not many_ref:
        return ExploreRequest("drilldown", lens, 1, focus_ids[:1], resolved_by="the application in the previous answer")
    # 3. enterprise-wide ranking
    if (RE_RANK.search(q) and about_apps) or (hint == "rank" and about_apps):
        bu = next((b for b in (business_units or []) if b and re.search(r"(?<![\w-])" + re.escape(b.lower()) + r"(?![\w-])", q)), None)
        crit = RE_CRITICALITY.search(q)
        return ExploreRequest("rank", lens, max(1, min(_number(q, int((llm_hint or {}).get("limit") or 10)), 25)), [],
                              business_unit=bu, criticality=crit.group(1) if crit else None, resolved_by="the whole estate")
    return None


def focus_from_view(view: dict[str, Any], previous: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """What a later "these", "it" or "the second one" should refer to.

    A profile keeps the list it was opened from (``list_ids``), so "the third one" or "compare it with the others"
    still work after drilling in.
    """
    if view.get("entity_type") != "application":
        return None
    if view["type"] == "ranked_table":
        ids, names = [r["id"] for r in view["rows"]], [r["name"] for r in view["rows"]]
    elif view["type"] == "entity_profile":
        ids, names = [view["entity"]["id"]], [view["entity"]["name"]]
    elif view["type"] == "comparison":
        ids, names = [e["id"] for e in view["entities"]], [e["name"] for e in view["entities"]]
    else:
        return None
    out = {"entity_type": "application", "ids": ids, "names": names, "view": view["type"], "lens": view.get("lens")}
    if view["type"] == "entity_profile" and previous and previous.get("entity_type") == "application":
        prev_list = previous.get("list_ids") or previous.get("ids") or []
        if len(prev_list) > 1:
            out["list_ids"] = prev_list
    return out


def focus_from_insights(insights: list[dict[str, Any]]) -> dict[str, Any] | None:
    """After an analytical answer, focus on the applications its top finding flagged."""
    for s in insights:
        if s.get("classification") == "hypothesis" or s.get("entity_type") != "application":
            continue
        ents = [e for e in s.get("affected_entities") or [] if e.get("id")]
        if ents:
            return {"entity_type": "application", "ids": [e["id"] for e in ents][:10], "names": [e.get("name") or e["id"] for e in ents][:10],
                    "view": "insight", "source": s.get("capability_id")}
    return None


def follow_ups(view: dict[str, Any]) -> list[str]:
    """Next steps that keep the conversation going from this view."""
    t = view["type"]
    if t == "ranked_table":
        rows = view["rows"]
        other = "remediation" if view.get("lens") == "risk" else "risk"
        out = [f"Drill into {rows[0]['name']}"] if rows else []
        if len(rows) >= 2:
            out.append(f"Compare the top {min(len(rows), 4)} and explain why they are high risk")
        out.append("Show the top applications that are not getting remediated" if other == "remediation"
                   else "Show the top applications with the highest security concern")
        if len(rows) >= 2:
            out.append(f"Tell me more about the second one ({rows[1]['name']})")
        return out[:4]
    if t == "entity_profile":
        name = view["entity"]["name"]
        bu = view["entity"].get("business_unit")
        out = [f"Compare {name} with the other top applications"]
        if bu:
            out.append(f"Show the top applications in {bu}")
        out.append("Show the top applications that are not getting remediated")
        out.append(f"Which security incidents involve {name}'s servers?")
        return out[:4]
    if t == "comparison":
        ents = view["entities"]
        out = [f"Drill into {e['name']}" for e in ents[:2]]
        out.append("Show the top applications that are not getting remediated")
        return out
    return []
