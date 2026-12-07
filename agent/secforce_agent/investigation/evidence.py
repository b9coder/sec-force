"""A signal's evidence package: what was observed, about which entities, by which criteria, from which data and versions.

Built when the analysis finishes, so the finding can be explained, reproduced and extended later without the original
run's memory. Only references and a capped sample are stored: the supporting records are fetched again on demand through
the governed metric service, a page at a time, and the detection is re-run to check that the finding still holds.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from secforce_agent.investigation import catalog as cat
from secforce_shared.models import Insight, SignalEvidence
from secforce_shared.serialize import safe

log = logging.getLogger(__name__)
SAMPLE_ROWS = 50


def fingerprint(entities: list[dict[str, Any]]) -> str:
    """Entity ids and their measured values at detection time: the same data and criteria give the same fingerprint."""
    norm = sorted([str(e.get("id")), sorted((k, round(float(v), 4)) for k, v in (e.get("metrics") or {}).items()
                                             if isinstance(v, (int, float)) and not isinstance(v, bool))] for e in entities if e.get("id") is not None)
    return hashlib.sha256(json.dumps(norm, default=str).encode()).hexdigest()[:32]


def _fmt(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:.3g}" if abs(v) < 1 else f"{v:,.1f}".rstrip("0").rstrip(".")
    return str(v)


def statements(sig: dict[str, Any], label: str) -> dict[str, list[str]]:
    """Observed facts, interpretations and hypotheses, kept apart."""
    ev = sig.get("evidence") or {}
    facts = []
    if sig.get("affected_count") is not None:
        pop = ev.get("population")
        facts.append(f"{sig['affected_count']}{f' of {pop}' if pop else ''} {cat.plural(label)} met the detection criteria"
                     + (f": {sig['detection_criteria']}" if sig.get("detection_criteria") else "."))
    for e in (sig.get("affected_entities") or [])[:10]:
        ms = ", ".join(f"{k} {_fmt(v)}" for k, v in list((e.get("metrics") or {}).items())[:4])
        if ms:
            facts.append(f"{e.get('name') or e.get('id')}: {ms}.")
    for m in (sig.get("metrics") or [])[:4]:
        if m.get("baseline") is not None:
            facts.append(f"{m['label']}: {_fmt(m['value'])} against {m.get('baseline_label') or 'baseline'} {_fmt(m['baseline'])}.")
    interp = [x for x in (sig.get("summary"), sig.get("baseline_comparison")) if x]
    t = sig.get("trend") or {}
    if t.get("deterioration_pct") is not None:
        interp.append(f"{t.get('label') or 'Trend'}: {'worse' if t['deterioration_pct'] > 0 else 'better'} than baseline by "
                      f"{abs(t['deterioration_pct']) * 100:.0f}%.")
    return {"facts": facts, "interpretations": interp, "hypotheses": list(sig.get("hypotheses") or [])}


def record_metric(catalog: list[dict[str, Any]], key: str, sig: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The metric whose raw records are the signal's supporting records: filterable by the entity; the one the signal
    measures when its metrics or title name it ("open critical vulnerabilities"), otherwise the widest population."""
    fit = [m for m in catalog if m["raw"] and key in m["params"] and (not m["outputs"] or "raw" in m["outputs"])]
    if not fit:
        return None
    text = " ".join([(sig or {}).get("title") or ""] + [str(x.get("label") or "") for x in (sig or {}).get("metrics") or []]).lower()
    named = [m for m in fit if (m.get("name") or "").lower() and (m.get("name") or "").lower() in text]
    return min(named or fit, key=lambda m: (-len(m.get("name") or "") if named else 0, len(m["where"]), m["key"]))


def _versions(db, state: dict[str, Any], sig: dict[str, Any]) -> dict[str, Any]:
    from secforce_agent.agents import planning

    cid = sig.get("capability_id")
    cap = next((c for c in state.get("capabilities") or [] if c.get("id") == cid), {})
    pb = next((p for p in state.get("playbooks") or [] if p.get("capability_id") == cid), {})
    ctx_items = ((state.get("security_context_applied") or {}).get("items") or [])
    try:
        onto = planning.ontology_fingerprint(db)
    except Exception:
        onto = None
    return {"capability": {"id": cid, "version": cap.get("version")} if cid else None,
            "playbook": {"key": pb.get("key") or (sig.get("playbook") or {}).get("key"), "version": pb.get("version")},
            "metrics": {m["metric"]["key"]: m["metric"]["version"] for m in state.get("metric_results") or [] if m.get("metric")},
            "security_context": [{"key": x.get("key"), "version": x.get("version"), "name": x.get("name")} for x in ctx_items],
            "ontology": onto, "relationships": [r.get("key") for r in sig.get("relationships") or []]}


def build_package(db: Session, onto, sig: dict[str, Any], *, investigation_id: str, state: dict[str, Any] | None = None,
                  catalog: list[dict[str, Any]] | None = None, detection: dict[str, Any] | None = None,
                  queries: list[dict[str, Any]] | None = None, revalidation_spec: dict[str, Any] | None = None) -> SignalEvidence:
    """Persist the evidence package of a stored signal (`sig` carries its `id`)."""
    state = state or {}
    ent = cat.signal_entity(db, onto, sig)
    catalog = catalog if catalog is not None else cat.metric_catalog(db, sig.get("domain"))
    rm = record_metric(catalog, ent["key"], sig)
    ents_all = cat.all_entities(sig, _id_column(db, sig.get("capability_id")), ent["key"])
    tp = sig.get("time_period") or {}
    ev = sig.get("evidence") or {}
    rows = ev.get("rows") or []
    record_ref = {"entity_key": ent["key"], "ids": ent["ids"], "window_days": tp.get("lookback_days"), "as_of": tp.get("end")}
    if rm:
        record_ref.update(metric=rm["key"], metric_version=rm["version"], param=rm["params"][ent["key"]])
    gaps = []
    if not ent["ids"]:
        gaps.append("This is an aggregate signal: it names no specific entities to investigate.")
    elif not rm:
        gaps.append(f"No published metric can filter records by {ent['label']}: supporting records cannot be fetched again; the stored sample is shown.")
    completeness = float((sig.get("scores") or {}).get("data_completeness", 1.0) or 0.0)
    pkg = SignalEvidence(
        signal_id=sig["id"], investigation_id=investigation_id, domain=sig.get("domain") or "", entity_key=ent["key"],
        entities=safe([{"id": e.get("id"), "name": e.get("name"), "type": e.get("type") or ent["key"], "metrics": e.get("metrics") or {}}
                       for e in ents_all]),
        record_ref=safe(record_ref),
        metrics=safe(sig.get("metrics") or []),
        time_window=safe({**tp, "as_of": tp.get("end")}),
        filters=safe({"scope_ids": state.get("scope_ids"), "domains": [d.get("key") for d in state.get("domains") or []],
                      **(sig.get("filters") or {})}),
        detection=safe(detection or {"type": "capability", "capability_id": sig.get("capability_id"), "capability_name": sig.get("capability_name"),
                                     "criteria": sig.get("detection_criteria"), "methodology": sig.get("methodology"),
                                     "playbook": (sig.get("playbook") or {}).get("key"), "classification": sig.get("classification"),
                                     "baseline_comparison": sig.get("baseline_comparison"), "trend": {k: (sig.get("trend") or {}).get(k) for k in ("label", "deterioration_pct", "change_pct")}}),
        queries=safe([{k: q.get(k) for k in ("purpose", "kind", "sql", "params", "tables", "rows", "status", "duration_ms")} for q in (queries if queries is not None else sig.get("sql") or [])][:30]),
        provenance=safe({"data_sources": sig.get("data_sources") or [], "as_of": tp.get("end") or sig.get("as_of"), "how_discovered": sig.get("how_discovered"),
                         "population": ev.get("population"), "evidence_rows": ev.get("row_count", len(rows)), "investigation_id": investigation_id,
                         "question": state.get("question")}),
        versions=safe(_versions(db, state, sig)),
        statements=safe({**statements(sig, ent["label"]), "gaps": gaps, "questions": _questions(ent)}),
        sample=safe({"columns": ev.get("columns") or (list(rows[0].keys()) if rows else []), "rows": rows[:SAMPLE_ROWS], "row_count": ev.get("row_count", len(rows)),
                     "calculations": ev.get("calculations") or []}),
        completeness=completeness, confidence=float(sig.get("confidence") or 0.5),
        fingerprint=fingerprint(ents_all),
        revalidation=safe({"spec": revalidation_spec} if revalidation_spec else {}),
    )
    db.add(pkg)
    return pkg


def _questions(ent: dict[str, Any]) -> list[str]:
    """Recommended investigation questions for the signal."""
    if not ent["ids"]:
        return []
    n, label = len(ent["ids"]), ent["label"]
    noun = cat.plural(label) if n != 1 else label
    out = [f"Tell me more about these {noun}"]
    if n >= 2:
        out.append(f"Compare the {n} {noun}")
    return out + [f"How is their remediation trending?", "Show the supporting records", f"Why were these {noun} flagged?"]


def package_for(db: Session, signal_id: str) -> SignalEvidence | None:
    return db.query(SignalEvidence).filter(SignalEvidence.signal_id == signal_id).one_or_none()


def to_dict(p: SignalEvidence) -> dict[str, Any]:
    return {k: getattr(p, k) for k in ("id", "signal_id", "investigation_id", "domain", "entity_key", "entities", "record_ref", "metrics", "time_window",
                                       "filters", "detection", "queries", "provenance", "versions", "statements", "sample", "completeness",
                                       "confidence", "fingerprint", "revalidation")} | {"created_at": p.created_at.isoformat() if p.created_at else None}


# ----------------------------------------------------------------------------- revalidation
def revalidate(db: Session, rt: dict[str, Any], pkg: SignalEvidence, sig: Insight) -> dict[str, Any]:
    """Re-run the detection on the original window and compare with what was found: reproduced, changed or unavailable."""
    from secforce_shared.data_access.asof import get_as_of

    ex = rt["executor"]
    det = pkg.detection or {}
    as_of = (pkg.time_window or {}).get("as_of") or (pkg.provenance or {}).get("as_of")
    try:
        current = get_as_of(ex)
    except Exception:
        current = None
    out: dict[str, Any] = {"at": date.today().isoformat(), "detected_as_of": as_of, "data_as_of": str(current) if current else None}
    if current and as_of and str(current) != str(as_of)[:10]:
        out["freshness"] = f"The data has been refreshed since detection (now as of {current}); the check below re-runs the original window."
    try:
        if det.get("type") == "capability" and det.get("capability_id"):
            out.update(_recheck_capability(db, rt, pkg, det, as_of))
        elif (pkg.revalidation or {}).get("spec"):
            out.update(_recheck_requests(db, rt, pkg))
        else:
            out.update(status="not_checked", detail="This signal has no recorded detection that can be re-run.")
    except Exception as e:  # unavailable source, removed metric or capability, changed schema
        out.update(status="unavailable", detail=f"The finding could not be reproduced: {type(e).__name__}: {str(e)[:200]}")
    pkg.revalidation = safe({**(pkg.revalidation or {}), "last": out})
    return out


def _id_column(db, capability_id: str | None) -> str | None:
    from secforce_agent.metadata import meta

    cap = meta(db).capability(capability_id) if capability_id else None
    return ((getattr(cap, "parameters", None) or {}) if cap is not None else {}).get("id_column")


def _recheck_capability(db, rt, pkg: SignalEvidence, det: dict[str, Any], as_of) -> dict[str, Any]:
    from secforce_agent.analytics.runner import capability_to_dict, run_capability
    from secforce_agent.metadata import meta

    cap = meta(db).capability(det["capability_id"])
    if cap is None or cap.status != "active":
        return {"status": "unavailable", "detail": f"Capability {det['capability_id']} is no longer active, so the detection cannot be re-run."}
    r = run_capability(db, capability_to_dict(cap), executor=rt["executor"], ontology=rt["ontology"], llm=None,
                       as_of=date.fromisoformat(str(as_of)[:10]) if as_of else None)
    if r.get("status") != "ok" and not r.get("signals"):
        return {"status": "unavailable", "detail": f"The detection did not run: {r.get('error') or r.get('message') or r.get('status')}"}
    same = [s for s in r.get("signals") or [] if s.get("entity_type") == (pkg.entities or [{}])[0].get("type") or not pkg.entities] or r.get("signals") or []
    if not same:
        return {"status": "not_reproduced", "detail": "Re-running the detection on the same window no longer flags these entities.",
                "removed": [e["id"] for e in pkg.entities or []], "added": []}
    s = same[0]
    s_ents = cat.all_entities(s, (cap.parameters or {}).get("id_column"), pkg.entity_key)  # the same full set the package recorded
    fp = fingerprint(s_ents)
    if fp == pkg.fingerprint:
        return {"status": "reproduced", "detail": f"Re-running {det['capability_id']} on the original window gives the same entities and values."}
    before = {str(e["id"]): e for e in pkg.entities or []}
    after = {str(e["id"]): e for e in s_ents if e.get("id") is not None}
    moved = []
    for k in set(before) & set(after):
        for m, v in (before[k].get("metrics") or {}).items():
            nv = (after[k].get("metrics") or {}).get(m)
            if isinstance(v, (int, float)) and isinstance(nv, (int, float)) and round(float(v), 4) != round(float(nv), 4):
                moved.append({"id": k, "metric": m, "before": v, "after": nv})
    return {"status": "changed", "detail": "The detection still flags this pattern, but the entities or values differ from the original finding.",
            "added": sorted(set(after) - set(before)), "removed": sorted(set(before) - set(after)), "moved": moved[:20]}


def _recheck_requests(db, rt, pkg: SignalEvidence) -> dict[str, Any]:
    """Child signals: re-run the metric requests that produced them and compare the recorded values."""
    from secforce_shared.studio import metric_service

    spec = pkg.revalidation["spec"]
    diffs = []
    for chk in spec.get("checks") or []:
        res = metric_service.retrieve(db, rt["executor"], chk["request"], purpose=f"Revalidate: {chk.get('label', chk['request'].get('metric'))}")
        got = res.get("value") if res["output"] == "value" else next((r.get("value") for r in res.get("rows") or [] if str(r.get("dimension")) == str(chk.get("member"))), None)
        exp = chk.get("value")
        if got is None or exp is None or abs(float(got) - float(exp)) > max(1e-6, abs(float(exp)) * 0.001):
            diffs.append({"check": chk.get("label"), "expected": exp, "actual": got})
    if diffs:
        return {"status": "changed", "detail": "Some of the values behind this finding have changed.", "moved": diffs}
    return {"status": "reproduced", "detail": "The values behind this finding are unchanged."}


# ----------------------------------------------------------------------------- supporting records
def records(db: Session, ex, pkg: SignalEvidence, *, ids: list[str] | None = None, page: int = 1, page_size: int = 25,
            sort: str | None = None, descending: bool = False) -> dict[str, Any]:
    """The supporting records of a signal (or of some of its entities), a page at a time."""
    from secforce_shared.studio import metric_service

    ref = pkg.record_ref or {}
    if not ref.get("metric"):
        sample = pkg.sample or {}
        return {"source": "stored sample", "columns": sample.get("columns") or [], "rows": sample.get("rows") or [],
                "pagination": {"page": 1, "page_size": len(sample.get("rows") or []), "total": sample.get("row_count"), "pages": 1, "has_more": False},
                "note": "; ".join((pkg.statements or {}).get("gaps") or [])}
    sel = [str(i) for i in (ids or ref.get("ids") or [])]
    req = {"metric": ref["metric"], "output": "raw", "filters": [{"field": ref["param"], "op": "in", "value": sel}] if sel else [],
           "window_days": ref.get("window_days"), "as_of": ref.get("as_of"), "page": page, "page_size": page_size, "sort": sort, "descending": descending}
    res = metric_service.retrieve(db, ex, req, purpose=f"Supporting records of signal {pkg.signal_id}")
    return {"source": f"metric {ref['metric']} (raw records)", "metric": res["metric"], "columns": res.get("columns") or [], "rows": res.get("rows") or [],
            "pagination": res.get("pagination"), "time_window": res.get("time_window"), "filters": res.get("filters"),
            "request": {k: v for k, v in req.items() if v is not None}}
