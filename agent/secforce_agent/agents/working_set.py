"""The conversation's working set: the records the previous answer returned, so follow-ups stay on them.

After "List critical open vulnerabilities on Onboarding Portal", the answer's focus records *how* those records were
selected (target entity, named anchor, value filters, conditions) and which records they were. A follow-up then:

  * refines the set   "only the overdue ones", "just the critical ones"   -> same selection, narrower filters
  * analyses the set  "analyze these vulns and show me insights"        -> the set re-read, profiled, and catalog
                                                                          analyses scoped to its applications, servers, CVEs…
  * pivots from it    "show the incidents related to these"             -> records of another entity linked to the set
  * starts afresh     names another thing ("…on Policy Engine"), or asks for the enterprise / all applications /
                      "instead" / "start over", or asks about a different entity without referring back

Selections are re-executed (never cached rows), so a follow-up sees current data under the caller's policy.
"""
from __future__ import annotations

import re
from typing import Any

from secforce_agent.agents import data_request as dr
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.ontology.service import OntologyService

REF = re.compile(r"\b(these|those|them|they|this (list|set|data|segment|result|results|group)|that (list|set|segment|group)|the above|above|"
                 r"the (same|previous|last|earlier|current) (list|set|results?|ones|records|segment)|of them|among them|from (that|this|the previous) "
                 r"(list|answer|result)|the ones|ones (that|which|with|past|due|from)|this (app|application|server|vendor|asset))\b")
CONTINUE = re.compile(r"^\s*(and |also |now |then )?(only|just|which of|of those|of these|filter|narrow|drill|dig|break (it|them|these|those) down|"
                      r"sort|group|what about (the )?(ones|those)|exclude|without)\b")
ANALYSE = re.compile(r"\b(analy[sz]e|analysis|insights?|patterns?|what stands out|interesting|summari[sz]e|explain|deeper|more detail|drill|dig)\b")
NEW_SCOPE = re.compile(r"\b(all (the )?(apps|applications|servers|assets|vendors|teams|vulnerabilities|vulns|incidents)|across (the |our )?(enterprise|"
                       r"organi[sz]ation|estate|company|portfolio)|enterprise[- ]wide|company[- ]wide|whole (estate|enterprise|portfolio)|instead|"
                       r"start (over|again|afresh)|new (search|analysis|question)|everything|in general|overall)\b")


def focus_from_records(view: dict[str, Any], spec: dict[str, Any] | None) -> dict[str, Any] | None:
    if not view or not spec:
        return None
    return {"entity_type": "records", "view": "records", "entity": view["entity"], "entity_name": view["entity_name"], "title": view["title"],
            "row_count": view["row_count"], "spec": {k: spec.get(k) for k in ("target", "target_name", "anchor", "filters", "conditions", "segments")},
            "record_ids": view.get("record_ids") or [], "scope": view.get("scope") or {},
            "label": f"the {view['row_count']} {dr._plural(view['entity_name']) if view['row_count'] != 1 else view['entity_name'].lower()} from the previous answer"}


def _merge_filters(base: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = {f["column"]: f for f in base or []}
    for f in new or []:
        out[f["column"]] = f  # "only the high ones" replaces severity = critical, keeps status = open
    return list(out.values())


def resolve(onto: OntologyService, ex: QueryExecutor, question: str, focus: dict[str, Any] | None) -> dict[str, Any] | None:
    """How a follow-up relates to the working set. None means a fresh request (normal handling)."""
    if not focus or focus.get("entity_type") != "records" or not focus.get("spec"):
        return None
    q = (question or "").lower().strip()
    if NEW_SCOPE.search(q):
        return None
    refers = bool(REF.search(q) or CONTINUE.search(q))
    base = focus["spec"]
    new = dr.plan(onto, ex, question) or {}
    if not new.get("target"):  # "only the critical ones": no entity named, so read filters against the working set's entity
        t = onto.entity(base["target"])
        named = dr.find_anchors(onto, ex, question, {e.key: 1 for e in onto.entities()})
        new = {"filters": dr._filters(onto, ex, t, question) if t else [], "conditions": dr.conditions(onto, base["target"], question),
               "anchor": ({**named[0], "path": []} if named else None)}
    new_anchor = new.get("anchor")
    old_anchor = base.get("anchor") or {}
    if new_anchor and not (new_anchor["entity"] == old_anchor.get("entity") and set(new_anchor["ids"]) <= set(old_anchor.get("ids") or [])):
        # names something else: "...on Policy Engine" starts a new segment, unless it only names a member of the set
        return None
    if refers and new.get("target") and new["target"] != base["target"]:
        # "only the ones on internet facing apps": the entity named is a qualifier of the working set, not a new target
        bt = onto.entity(base["target"])
        segs, bools, rest = dr.segments(onto, ex, question, bt, dr._graph(onto)) if bt else ([], [], q)
        if any(sg["entity"] == new["target"] for sg in segs):
            new = {"segments": segs, "filters": dr._filters(onto, ex, bt, rest) + bools, "conditions": dr.conditions(onto, bt.key, question)}
    target = new.get("target") or base["target"]
    if target != base["target"] and not refers:
        return None  # a different kind of record, asked on its own
    if not refers and (new.get("target") or new.get("segments")):
        return None  # names what it is about ("analyze vulnerabilities on production servers") without referring back: a new segment
    if not refers and not (new.get("filters") or new.get("conditions")) and not ANALYSE.search(q):
        return None  # no reference, nothing to narrow, not a request to analyse: a question of its own
    wants = dr.wants_records(question, None, False) or bool(re.search(r"^\s*(and |now |then )?(only|just)\b", q))
    if target == base["target"]:
        spec = {**base, "filters": _merge_filters(base.get("filters") or [], new.get("filters") or []),
                "conditions": list(dict.fromkeys((base.get("conditions") or []) + (new.get("conditions") or []))),
                "segments": list({sg["entity"]: sg for sg in (base.get("segments") or []) + (new.get("segments") or [])}.values())}
        mode = "records" if wants else "analyze"
        return {"spec": spec, "mode": mode, "pivot": False, "label": focus.get("label"), "title": focus.get("title"),
                "narrowed": bool(new.get("filters") or new.get("conditions") or new.get("segments"))}
    # pivot: records of another entity linked to the working set
    ids = focus.get("record_ids") or []
    path = dr._path(dr._graph(onto), base["target"], target)
    if not ids or path is None:
        return None
    t = onto.entity(target)
    spec = {"target": target, "target_name": t.name if t else target, "filters": new.get("filters") or [], "conditions": new.get("conditions") or [],
            "anchor": {"entity": base["target"], "ids": ids, "names": [focus.get("title") or base["target"]], "match_len": 0,
                       "label": focus.get("label"), "path": [{"relationship": r.key, "forward": f} for r, f in path]}}
    return {"spec": spec, "mode": "records" if wants or not re.search(r"\b(analy[sz]e|insights?)\b", q) else "analyze", "pivot": True,
            "label": focus.get("label"), "narrowed": False}
