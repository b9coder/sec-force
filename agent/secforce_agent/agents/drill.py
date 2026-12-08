"""Drillable figures: every number an answer shows can be opened as the records behind it.

A figure is a number plus the record selection that produced it: the entity counted (vulnerabilities, findings,
incidents), the anchor it belongs to (an application), value filters (severity, status) and named conditions (past SLA,
open for more than 90 days, found in the last 180 days). The selection is the *definition* of the number, not a cached
list, so opening it re-reads current data under the caller's policy. The ids counted when the answer was built are kept
too, so the drill can say whether the records still match the number that was shown.

Figures are attached to application profiles, rankings and comparisons, and kept in the conversation's focus. A follow-up
such as "show the 6 open critical vulns mentioned above", "list those overdue ones" or a click on a figure tile resolves
to one figure (by its count, its words and the entity it names) and runs its selection. When no figure matches but the
follow-up refers back ("their critical vulnerabilities", "the vulns of this app"), the request stays on the entities the
previous answer was about instead of widening to the whole estate.
"""
from __future__ import annotations

import re
from typing import Any

from secforce_agent.agents import data_request as dr

NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "twenty": 20}
MAX_IDS = 500

# factor key of the application risk model -> how its number is selected
#   target, filters, conditions, noun (for the question), count_of (which part of a rate the records are)
APPLICATION_FIGURES: dict[str, dict[str, Any]] = {
    "open_critical": {"target": "vulnerability", "filters": {"status": ["open"], "severity": ["critical"]}, "conditions": [],
                      "noun": "open critical vulnerabilities"},
    "open_high": {"target": "vulnerability", "filters": {"status": ["open"], "severity": ["high"]}, "conditions": [],
                  "noun": "open high vulnerabilities"},
    "aged_90": {"target": "vulnerability", "filters": {"status": ["open"], "severity": ["critical", "high"]}, "conditions": ["aged_90"],
                "noun": "critical/high vulnerabilities open more than 90 days", "excludes_backlog": True},
    "overdue": {"target": "vulnerability", "filters": {"status": ["open"]}, "conditions": ["past_sla"],
                "noun": "open vulnerabilities past their SLA", "excludes_backlog": True},
    "sla_breach_rate": {"target": "vulnerability", "filters": {}, "conditions": ["found_180d", "breached_sla"],
                        "noun": "vulnerabilities found in the last 180 days that breached their SLA", "count_of": "breaches behind the rate"},
    "remediation_rate": {"target": "vulnerability", "filters": {"status": ["remediated"]}, "conditions": ["found_180d"],
                         "noun": "vulnerabilities found in the last 180 days and remediated", "count_of": "remediations behind the rate"},
    "mttr_days": {"target": "vulnerability", "filters": {}, "conditions": ["remediated_180d"],
                  "noun": "vulnerabilities remediated in the last 180 days", "count_of": "fixes behind the median"},
    "recurring": {"target": "vulnerability", "filters": {}, "conditions": ["recurring", "found_365d"],
                  "noun": "recurring vulnerabilities found in the last year"},
    "open_findings": {"target": "security_finding", "filters": {"status": ["open"], "severity": ["critical", "high"]}, "conditions": [],
                      "noun": "open critical/high security findings"},
}

SYNONYMS = {"vulns": "vulnerabilities", "vuln": "vulnerabilities", "vulnerability": "vulnerabilities", "crit": "critical",
            "crits": "critical", "overdue": "sla", "late": "sla", "breached": "sla", "breach": "sla", "breaches": "sla",
            "aged": "90", "aging": "90", "old": "90", "older": "90", "fixed": "remediated", "fixes": "remediated",
            "finding": "findings", "recurrences": "recurring", "recurrence": "recurring", "reopened": "recurring"}
STOP = {"the", "a", "an", "of", "on", "in", "for", "to", "and", "or", "show", "list", "me", "give", "get", "display", "mentioned",
        "above", "these", "those", "them", "that", "this", "which", "are", "is", "what", "with", "their", "its", "please", "all",
        "app", "application", "applications", "apps", "than", "more", "days", "day", "past", "previous", "earlier", "answer", "shown", "ones"}
REFER = re.compile(r"\b(mentioned|above|earlier|previous(ly)?|you (said|showed|listed|found)|shown|these|those|them|their|its|it|"
                   r"this (app|application|one)|that (app|application|one)|the same)\b")


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9/]+", (text or "").lower()):
        for part in w.split("/"):
            part = SYNONYMS.get(part, part)
            if part and part not in STOP and not part.isdigit() or part == "90":
                out.add(part)
    return out


def numbers(text: str) -> set[int]:
    q = (text or "").lower()
    found = {int(n) for n in re.findall(r"(?<![\w.])(\d{1,5})(?![\w.%])", q)}
    found |= {v for k, v in NUMBER_WORDS.items() if re.search(rf"\b{k}\b", q)}
    return found - {90, 180, 365, 30}  # windows in the labels, not counts


# ----------------------------------------------------------------------------- building figures
def application_figure(factor: str, app_id: str, app_name: str, value: Any, count: int | None, ids: list[str],
                       excluded: list[str] | None = None) -> dict[str, Any] | None:
    cfg = APPLICATION_FIGURES.get(factor)
    if cfg is None or count is None:
        return None
    noun = cfg["noun"]
    question = f"Show the {count} {noun} of {app_name}" if count else f"Show the {noun} of {app_name}"
    return {
        "id": f"application:{app_id}:{factor}", "factor": factor, "value": value, "count": int(count),
        "entity_type": "application", "entity_id": app_id, "entity_name": app_name,
        "target": cfg["target"], "filters": cfg["filters"], "conditions": cfg["conditions"], "noun": noun,
        "count_of": cfg.get("count_of"), "question": question, "ids": [str(i) for i in ids[:MAX_IDS]],
        "exclude_ids": [str(i) for i in (excluded or [])][:MAX_IDS] if cfg.get("excludes_backlog") else [],
    }


def attach_to_view(view: dict[str, Any], model) -> list[dict[str, Any]]:
    """Add a `drill` to each figure of an exploration view (profile KPIs, ranking cells, comparison matrix) and return
    the figures for the conversation's focus."""
    figures: list[dict[str, Any]] = []

    def fig(app_id: str, factor: str, value: Any) -> dict[str, Any] | None:
        try:
            f = model.figure(app_id, factor, value)
        except Exception:  # a figure without records behind it is still shown, just not drillable
            return None
        if f:
            figures.append(f)
        return f

    t = view.get("type")
    if t == "entity_profile":
        app_id = view["entity"]["id"]
        for k in view.get("kpis") or []:
            f = fig(app_id, k["key"], k.get("value"))
            if f:
                k["drill"] = _public(f)
    elif t == "ranked_table":
        for r in view.get("rows") or []:
            r["drill"] = {}
            for c in view.get("columns") or []:
                f = fig(r["id"], c["key"], (r.get("metrics") or {}).get(c["key"]))
                if f:
                    r["drill"][c["key"]] = _public(f)
    elif t == "comparison":
        for row in view.get("matrix") or []:
            row["drill"] = []
            for e, v in zip(view.get("entities") or [], row.get("values") or []):
                f = fig(e["id"], row["factor"], v)
                row["drill"].append(_public(f) if f else None)
    return figures


def _public(f: dict[str, Any]) -> dict[str, Any]:
    return {"id": f["id"], "question": f["question"], "count": f["count"], "noun": f["noun"], "count_of": f.get("count_of")}


# ----------------------------------------------------------------------------- resolving a follow-up
def match(question: str, figures: list[dict[str, Any]], named_ids: list[str] | None = None) -> dict[str, Any] | None:
    """The figure a follow-up asks to open, or None. Needs the figure's count or a reference back, and its words."""
    if not figures:
        return None
    q = (question or "").lower()
    nums = numbers(q)
    refers = bool(REFER.search(q))
    qwords = _words(q)
    pool = [f for f in figures if f.get("entity_id") in set(named_ids)] if named_ids else figures
    if named_ids and not pool:
        return None  # names something the figures are not about
    best, best_score, tie = None, 0.0, False
    for f in pool:
        fwords = _words(f["noun"] + " " + f["factor"].replace("_", " "))
        overlap = qwords & fwords
        target_words = _words(dr._plural(f["target"].replace("_", " ")))
        if not overlap or (target_words and not (qwords & target_words) and not (overlap - {"open"})):
            continue
        count_hit = f["count"] in nums
        if nums and not count_hit:
            continue  # "the 6 …" must be a figure that showed 6
        if not (count_hit or refers or named_ids):
            continue
        if not count_hit and not (fwords - target_words - {"open"}) <= qwords:
            continue  # without the count, every qualifier of the figure must be asked for ("its high vulns" is not "critical/high … 90 days")
        extra = len(qwords - fwords - target_words)
        missing = len(fwords - qwords)
        score = len(overlap) + (2.0 if count_hit else 0) + (0.5 if named_ids else 0) - 0.1 * missing - 0.05 * extra
        if score > best_score + 1e-9:
            best, best_score, tie = f, score, False
        elif abs(score - best_score) <= 1e-9:
            tie = True
    if best is None or (tie and not named_ids and len({f["entity_id"] for f in pool}) > 1):
        return None
    return best


def spec_for(onto, figure: dict[str, Any]) -> dict[str, Any] | None:
    """The data-request spec of a figure: its selection, anchored to its entity through the ontology."""
    t = onto.entity(figure["target"])
    if t is None:
        return None
    path = dr._path(dr._graph(onto), figure["entity_type"], figure["target"])
    if path is None:
        return None
    cols = {a.column_name or a.name for a in t.attributes}
    filters = [{"column": c, "values": v} for c, v in (figure.get("filters") or {}).items() if c in cols and v]
    conds = [c for c in figure.get("conditions") or [] if c in dr.CONDITIONS and set(dr.CONDITIONS[c][1]) <= cols]
    if len(conds) != len(figure.get("conditions") or []):
        return None  # the selection cannot be expressed exactly on this entity
    return {"target": t.key, "target_name": t.name, "filters": filters, "conditions": conds, "segments": [],
            "anchor": {"entity": figure["entity_type"], "ids": [figure["entity_id"]], "names": [figure["entity_name"]], "match_len": 0,
                       "path": [{"relationship": r.key, "forward": f} for r, f in path]},
            "exclude_ids": figure.get("exclude_ids") or [],
            "figure": {k: figure.get(k) for k in ("id", "factor", "value", "count", "noun", "count_of", "entity_name", "ids", "question")}}


def anchor_on_focus(onto, spec: dict[str, Any], focus: dict[str, Any]) -> dict[str, Any] | None:
    """A follow-up that refers back without naming anything: keep it on the entities of the previous answer."""
    if spec.get("anchor") or focus.get("entity_type") != "application" or not focus.get("ids"):
        return None
    if spec["target"] == "application":
        return None
    path = dr._path(dr._graph(onto), "application", spec["target"])
    if path is None:
        return None
    ids, names = list(focus["ids"]), list(focus.get("names") or focus["ids"])
    label = names[0] if len(ids) == 1 else f"the {len(ids)} applications in the previous answer"
    return {**spec, "anchor": {"entity": "application", "ids": ids, "names": names, "match_len": 0,
                               "path": [{"relationship": r.key, "forward": f} for r, f in path]},
            "carried_from": label}


def resolve(onto, ex, question: str, focus: dict[str, Any] | None) -> dict[str, Any] | None:
    """How a follow-up uses the numbers and entities of the previous answer. None: not a drill (normal handling)."""
    if not focus:
        return None
    q = (question or "").lower()
    if not (dr.wants_records(question, None, False) or re.search(r"\b(show|list|which|what are|see|open up|drill)\b", q)):
        return None
    figures = focus.get("figures") or []
    named = []
    if figures:
        names = {f["entity_id"]: f["entity_name"] for f in figures}
        named = [i for i, n in names.items() if n and re.search(rf"(?<![\w-]){re.escape(n.lower())}(?![\w-])", q)]
    f = match(question, figures, named or None)
    if f:
        spec = spec_for(onto, f)
        if spec:
            return {"spec": spec, "mode": "records", "pivot": False, "figure": f, "narrowed": False,
                    "label": f"the {f['count']} {f['noun']} of {f['entity_name']} shown in the previous answer"}
    if not REFER.search(q):
        return None
    plan = dr.plan(onto, ex, question) or {}
    if not plan.get("target"):
        return None
    if plan.get("anchor") and not (plan["anchor"]["entity"] == "application" and set(plan["anchor"]["ids"]) <= set(focus.get("ids") or [])):
        return None
    spec = anchor_on_focus(onto, {**plan, "anchor": None}, focus)
    if not spec:
        return None
    return {"spec": spec, "mode": "records", "pivot": False, "narrowed": False, "label": None, "carried_from": spec["carried_from"]}


# ----------------------------------------------------------------------------- reconciliation
def reconcile(records: dict[str, Any], figure: dict[str, Any] | None) -> dict[str, Any] | None:
    """Compare the drilled records with the number the previous answer showed."""
    if not figure or not records:
        return None
    got = int(records.get("row_count") or 0)
    shown = int(figure.get("count") or 0)
    now_ids = set(records.get("record_ids") or [])
    then_ids = set(figure.get("ids") or [])
    added, gone = sorted(now_ids - then_ids), sorted(then_ids - now_ids)
    ok = got == shown and (not then_ids or not (added or gone))
    what = f"{figure['noun']} of {figure['entity_name']}"
    if ok:
        text = f"These are the {shown} {what} counted in the previous answer."
    else:
        text = f"The previous answer counted {shown} {what}; the same selection now returns {got}."
        if gone:
            text += f" No longer selected: {', '.join(gone[:5])}{' and more' if len(gone) > 5 else ''} (remediated, reclassified or excluded since)."
        if added:
            text += f" Newly selected: {', '.join(added[:5])}{' and more' if len(added) > 5 else ''}."
    if figure.get("count_of"):
        text += f" The figure shown was {figure.get('value')}; these records are the {figure['count_of']}."
    return {"figure_id": figure["id"], "shown": shown, "returned": got, "matches": ok, "added": added[:50], "removed": gone[:50], "text": text,
            "question": figure.get("question")}
