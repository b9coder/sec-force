"""Knowledge health review: duplicates, missing dependencies, outdated records, inconsistent metrics and incomplete
playbooks across a domain, with a prioritised remediation plan. Read-only: it never changes a record.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from itertools import combinations
from typing import Any

from admin_api.knowledge.components import KIND_LABELS
from admin_api.knowledge.index import KnowledgeIndex, Record, norm_name
from admin_api.knowledge.validation import _formula, _step_signature, _thresholds

CATEGORIES = {
    "duplicate": "Duplicate or overlapping definitions",
    "missing_dependency": "Missing dependencies",
    "outdated": "Outdated, expired or stalled records",
    "inconsistent": "Inconsistent definitions and metrics",
    "incomplete": "Incomplete playbooks and capabilities",
}
SEV = {"high": 3, "medium": 2, "low": 1}
REVIEW_KINDS = ("security_context", "glossary_term", "metric", "capability", "playbook", "query_template", "data_source", "policy", "output_schema")


def _ref(r: Record) -> dict[str, Any]:
    return {"kind": r.kind, "key": r.key, "name": r.name, "status": r.status, "kind_label": KIND_LABELS.get(r.kind, r.kind)}


def review(idx: KnowledgeIndex, domain: str | None = None, *, focus: str | None = None) -> dict[str, Any]:
    """focus: None (everything) | 'consistency' (metrics, definitions and capabilities) | 'duplicates'."""
    recs = [r for r in idx.records if r.kind in REVIEW_KINDS and r.status not in ("superseded", "rejected")
            and (domain is None or r.domain in (domain, None, "shared", "cross_domain"))]
    used_by = {r.ref: len(idx.dependencies(r.kind, r.key)["used_by"]) for r in recs}
    findings: list[dict[str, Any]] = []

    def add(cat: str, sev: str, r: Record, msg: str, action: str, related: list[Record] | None = None, component: str | None = None):
        impact = used_by.get(r.ref, 0)
        findings.append({"category": cat, "category_label": CATEGORIES[cat], "severity": sev, "record": _ref(r), "message": msg,
                         "recommended_action": action, "related": [_ref(x) for x in related or []], "impact": impact,
                         "component": component or r.component, "priority": round(SEV[sev] * (1 + math.log1p(impact)) + (0.5 if r.is_live else 0), 2)})

    # ---- duplicates
    if focus in (None, "duplicates"):
        by_kind: dict[str, list[Record]] = {}
        for r in recs:
            by_kind.setdefault({"glossary_term": "def", "security_context": "def"}.get(r.kind, r.kind), []).append(r)
        for group, rs in by_kind.items():
            for a, b in combinations(rs, 2):
                if a.key == b.key:
                    continue
                names_a = {norm_name(a.name)} | {norm_name(s) for s in a.synonyms}
                names_b = {norm_name(b.name)} | {norm_name(s) for s in b.synonyms}
                same_label = set(a.provides) & set(b.provides)
                if a.kind == "metric" and b.kind == "metric" and _formula(a.spec) and _formula(a.spec) == _formula(b.spec):
                    add("duplicate", "high", a, f"'{a.name}' and '{b.name}' compute the same formula", f"Retire one of them and point users at the other.", [b])
                elif same_label:
                    add("duplicate", "high", a, f"'{a.name}' and '{b.name}' both establish classification '{next(iter(same_label))}'",
                        "Keep one definition per classification; retire or rescope the other.", [b])
                elif names_a & names_b and a.kind == b.kind:
                    add("duplicate", "medium", a, f"'{a.name}' and '{b.name}' share the name or a synonym", "Consolidate them, or rename one to say how it differs.", [b])
                elif names_a & names_b:
                    da, db_ = a.spec.get("definition") or a.description, b.spec.get("definition") or b.description
                    if idx.similarity(da, db_) < 0.45:
                        add("inconsistent", "high" if a.is_live and b.is_live else "medium", a,
                            f"'{a.name}' ({a.kind.replace('_', ' ')}) and '{b.name}' ({b.kind.replace('_', ' ')}) define the same concept differently",
                            "Align the wording: the glossary should describe what the security context defines.", [b])
                elif a.kind in ("playbook",) and b.kind == "playbook":
                    sa, sb = _step_signature(a.spec.get("steps")), _step_signature(b.spec.get("steps"))
                    if sa and sb and len(sa & sb) / len(sa | sb) >= 0.75 and not (a.extra.get("is_template") or b.extra.get("is_template")):
                        add("duplicate", "low", a, f"playbooks '{a.name}' and '{b.name}' share most of their steps", "Consider consolidating them.", [b])
                elif a.kind == b.kind and a.kind in ("capability", "metric", "query_template") and idx.similarity(a.text(), b.text()) >= 0.62:
                    add("duplicate", "medium", a, f"'{a.name}' and '{b.name}' overlap strongly (similarity {idx.similarity(a.text(), b.text()):.2f})",
                        "Check whether one can be retired or both clearly differentiated.", [b])
    if focus == "duplicates":
        return _finish(findings, domain, focus)

    # ---- missing dependencies
    for r in recs:
        for d in idx.dependencies(r.kind, r.key)["uses"]:
            if d["kind"] == "table":
                continue
            if not d["exists"]:
                sev = "high" if r.is_live and d["kind"] in ("metric", "playbook", "ontology_entity", "query_template", "output_schema") else "medium"
                if d["kind"] in ("ontology_attribute", "classification", "capability"):
                    sev = "medium" if r.is_live else "low"
                add("missing_dependency", sev, r, f"references {d['kind'].replace('_', ' ')} '{d['key']}', which does not exist",
                    f"Create '{d['key']}' or remove the reference.")
            elif d["status"] in ("retired", "inactive", "superseded"):
                add("missing_dependency", "high" if r.is_live else "medium", r, f"references {d['kind'].replace('_', ' ')} '{d['key']}', which is {d['status']}",
                    "Point it at the current replacement.")
            elif d["status"] not in ("published", None) and r.is_live:
                add("missing_dependency", "medium", r, f"is live but depends on {d['kind'].replace('_', ' ')} '{d['key']}', which is only {d['status']}",
                    f"Approve and publish '{d['key']}', or remove the dependency.")

    # ---- outdated
    stale = datetime.now(timezone.utc) - timedelta(days=30)
    for r in recs:
        if r.is_expired:
            add("outdated", "high" if r.is_live else "medium", r, f"effective period ended on {r.effective_to}", "Renew it with a new version or retire it.")
        if r.status in ("draft", "in_review", "approved") and r.updated_at and _dt(r.updated_at) < stale:
            add("outdated", "low", r, f"has been {r.status} since {r.updated_at[:10]}", "Finish the review or withdraw the draft.")
        if r.kind == "security_context" and r.spec.get("sample") and r.status != "published":
            add("outdated", "medium", r, "sample definition still awaiting SME approval: agents do not use it", "Review it: approve, adapt or reject it.")
        if r.extra.get("pending_revision"):
            add("outdated", "low", r, f"has a pending revision v{r.extra['pending_revision']} that is not published", "Review the pending revision.")

    # ---- inconsistent metrics / definitions
    metrics = [r for r in recs if r.kind == "metric"]
    for r in metrics:
        if not r.spec.get("validation_rules"):
            add("inconsistent", "low", r, "has no validation rules (value range or minimum rows)", "Add validation rules.")
        if not r.spec.get("methodology"):
            add("inconsistent", "low", r, "has no documented methodology", "Document how it is calculated.")
    for a, b in combinations(metrics, 2):
        sa, sb = set(norm_name(a.name).split()), set(norm_name(b.name).split())
        if len(sa & sb) >= 2 and a.spec.get("time_window_days") and b.spec.get("time_window_days") and a.spec["time_window_days"] != b.spec["time_window_days"] \
                and a.spec.get("unit") == b.spec.get("unit"):
            add("inconsistent", "medium", a, f"'{a.name}' uses a {a.spec['time_window_days']}-day window but the related '{b.name}' uses "
                f"{b.spec['time_window_days']} days", "Align windows of comparable metrics or document why they differ.", [b])
    for g in [r for r in recs if r.kind == "glossary_term"]:
        for m in g.spec.get("related_metrics") or []:
            mr = idx.get("metric", m)
            if mr is not None and mr.status != "published":
                add("inconsistent", "medium", g, f"links metric '{m}', which is {mr.status}", "Publish the metric or unlink it.", [mr])
    defs = [r for r in recs if r.kind in ("glossary_term", "security_context")]
    for a, b in combinations(defs, 2):
        if norm_name(a.name) == norm_name(b.name) or (set(a.provides) & set(b.provides)):
            ta, tb = _thresholds(a.text()), _thresholds(b.text())
            clash = {u for u in ta.keys() & tb.keys() if ta[u] != tb[u]}
            if clash:
                u = next(iter(clash))
                add("inconsistent", "medium", a, f"'{a.name}' says {ta[u]:g} {u} where '{b.name}' says {tb[u]:g} {u}", "Align the thresholds.", [b])
    caps = [r for r in recs if r.kind == "capability"]
    for c in caps:
        for m in c.spec.get("required_metrics") or []:
            mr = idx.get("metric", m)
            if mr and mr.domain not in (c.domain, None, "shared"):
                add("inconsistent", "low", c, f"requires metric '{m}' from another domain ({mr.domain})", "Confirm the cross-domain dependency is intended.", [mr])
    if focus == "consistency":
        return _finish([f for f in findings if f["category"] in ("inconsistent", "duplicate", "missing_dependency")], domain, focus)

    # ---- incomplete playbooks and capabilities
    for p in [r for r in recs if r.kind == "playbook"]:
        steps = p.spec.get("steps") or []
        if not steps:
            add("incomplete", "high", p, "has no steps", "Add steps or retire it.")
            continue
        if not any(s.get("type") in ("validate", "output") for s in steps):
            add("incomplete", "medium", p, "has no validate or output step: results are never checked", "Add a validation step after retrieval.")
        unvalidated = [s["id"] for s in steps if s.get("type") in ("sql", "query") and not s.get("optional")
                       and not any(v.get("type") == "validate" and v.get("input") in (s.get("output"), s.get("id")) for v in steps)]
        if len(unvalidated) >= 2:
            add("incomplete", "low", p, f"{len(unvalidated)} retrieval steps are not validated ({', '.join(unvalidated[:4])})",
                "Add data-sufficiency validation after them.")
        if not p.extra.get("is_template") and not idx.dependencies("playbook", p.key)["used_by"]:
            add("incomplete", "low", p, "is not used by any capability", "Link it from a capability, or retire it.")
    for c in caps:
        missing = [f for f, label in (("example_questions", "example questions"), ("validation_criteria", "validation criteria"),
                                      ("output_schema", "an output contract")) if not c.spec.get(f)]
        if missing:
            add("incomplete", "low", c, f"has no {', '.join(missing)}", "Complete the capability so it can be matched, validated and evaluated.")
    return _finish(findings, domain, focus)


def _dt(iso: str) -> datetime:
    try:
        d = datetime.fromisoformat(iso)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def _finish(findings: list[dict[str, Any]], domain: str | None, focus: str | None) -> dict[str, Any]:
    seen, uniq = set(), []
    for f in sorted(findings, key=lambda x: -x["priority"]):
        k = (f["category"], f["record"]["kind"], f["record"]["key"], f["message"])
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    counts = {c: sum(f["category"] == c for f in uniq) for c in CATEGORIES}
    plan, n = [], 0
    for f in uniq:
        if f["severity"] == "low" and n >= 10:
            continue
        n += 1
        plan.append({"rank": n, "priority": f["severity"], "action": f["recommended_action"], "target": f["record"], "why": f["message"],
                     "component": f["component"], "category": f["category_label"]})
        if n >= 15:
            break
    return {"domain": domain, "focus": focus, "total": len(uniq), "counts": counts,
            "by_severity": {s: sum(f["severity"] == s for f in uniq) for s in SEV}, "findings": uniq, "remediation_plan": plan,
            "changes_made": 0, "note": "Read-only review: no record was changed. Pick an item to start a governed change."}
