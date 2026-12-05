"""Output functions for diagnostic playbooks: turn a tested factor table into evidence-backed findings.

Supported factors become findings (confirmed when strong, potential when weak); factors without support are kept
as explicitly ruled-out evidence, and LLM ideas stay hypotheses. Severity, confidence and data completeness are
computed separately.
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from secforce_agent.analytics.context import AnalysisContext
from secforce_agent.analytics.functions import _records, analytic_function
from secforce_agent.analytics.scoring import score_signal


@analytic_function("diagnostic_findings", "Build a diagnosis: posture trend + supported contributing factors + ruled-out factors", kind="output")
def diagnostic_findings(ctx: AnalysisContext, input: str = "factors", **_: Any) -> dict[str, Any]:
    cap, p = ctx.capability, ctx.params
    df = ctx.frames.get(input)
    if df is None or df.empty:
        ctx.stopped = ctx.stopped or "No factors were evaluated"
        return {"signals": 0}
    posture = ctx.values.get("posture") or {}
    factors = _records(df)
    supported = sorted([f for f in factors if f["status"] == "supported"], key=lambda f: -float(f.get("strength") or 0))
    ruled_out = [f for f in factors if f["status"] != "supported"]
    subject = posture.get("subject") or "the application"
    completeness = float(ctx.values.get("completeness", 1.0) or 1.0)
    as_of = ctx.as_of
    period = {"start": str(ctx.sql_params()["since"]), "end": str(as_of), "lookback_days": p.get("lookback_days", 90)}
    affected = [{"type": "application", "id": i, "name": subject, "metrics": {}} for i in (ctx.scope_ids or [])][:1]
    evidence = {"columns": ["label", "status", "strength", "evidence", "threshold"], "rows": [{k: f.get(k) for k in ("label", "status", "strength", "evidence", "threshold")} for f in factors],
                "row_count": len(factors), "population": None, "calculations": list(ctx.calculations)}
    det = bool(posture.get("deteriorating"))
    change = posture.get("change_pct")
    title = (f"{subject}: vulnerability posture is deteriorating — {len(supported)} contributing factor(s) supported by evidence" if det
             else f"{subject}: no material posture deterioration detected" + (f"; {len(supported)} risk factor(s) still present" if supported else ""))
    summary = (f"Open backlog moved from about {posture.get('backlog_start')} to {posture.get('backlog_end')} (month-end average, "
               f"{(change or 0):+.0%}; trend {posture.get('slope_per_month'):+.2f}/month). "
               + ("Supported by evidence: " + "; ".join(f"{f['label'].lower()} ({f['evidence']})" for f in supported[:4]) + ". " if supported else "No candidate factor met its evidence threshold. ")
               + (f"Ruled out: {', '.join(f['label'].lower() for f in ruled_out[:6])}." if ruled_out else ""))
    sev = "high" if det and len(supported) >= 2 else ("medium" if det or supported else "low")
    raw = {"severity": sev, "business_impact": 0.6, "deviation_z": 1.0 + len(supported) * 0.5, "persistence": 0.8 if det else 0.4,
           "completeness": completeness, "trend_change_pct": change if change is not None else None, "sample_size": int(len(factors) * 3), "min_sample": 3}
    scored = score_signal(raw)
    trend = None
    flow = ctx.frames.get("flow")
    if flow is not None and not flow.empty:
        pts = [{"period": str(r["period"])[:10], "value": r.get("backlog_end"), "inflow": r.get("inflow"), "remediated": r.get("remediated")} for r in _records(flow)]
        trend = {"label": f"Open backlog at month end ({subject})", "points": pts, "series_keys": ["value", "inflow", "remediated"],
                 "change_pct": change, "deterioration_pct": change, "persistence": 0.8 if det else 0.4}
    base = {"capability_id": cap.get("id"), "capability_name": cap.get("name"), "domain": cap.get("domain"), "entity_type": "application",
            "affected_entities": affected, "affected_count": len(affected), "time_period": period, "methodology": cap.get("methodology", ""),
            "detection_criteria": cap.get("detection_criteria", ""), "relationships": list(ctx.relationships_used)}
    diagnosis = {"subject": subject, "posture": posture, "supported_factors": supported, "ruled_out_factors": ruled_out,
                 "hypotheses": list(ctx.hypotheses)}
    ctx.signals.append({**base, "title": title, "summary": summary, "severity": sev, "metrics": [
        {"label": "Open backlog now", "value": posture.get("open_now"), "format": "int"},
        {"label": "Backlog change (month-end avg)", "value": change, "format": "pct_change"},
        {"label": "Supported factors", "value": len(supported), "format": "int", "baseline": len(factors), "baseline_label": "Factors tested"}],
        "trend": trend, "evidence": evidence, "recommended_action": _action(supported, subject), "scores": scored["components"],
        "priority": scored["priority"], "confidence": scored["confidence"], "confidence_label": scored["confidence_label"],
        "classification": "confirmed" if det and supported else "potential", "hypotheses": list(ctx.hypotheses), "diagnosis": diagnosis,
        "output_kind": "diagnostic_explanation"})
    for f in supported[:4]:  # each supported factor is its own evidence-backed finding
        strong = float(f.get("strength") or 0) >= 0.35
        fs = score_signal({**raw, "severity": "medium", "deviation_z": 1 + float(f.get("strength") or 0) * 2, "kind": None})
        ctx.signals.append({**base, "title": f"{subject}: {f['label'].lower()}", "summary": f"{f['evidence']}. Threshold: {f['threshold']}.",
                            "severity": "medium", "metrics": [{"label": "Factor strength", "value": f.get("strength"), "format": "number"}],
                            "trend": None, "evidence": {"columns": ["evidence", "threshold", "metric"], "rows": [{k: f.get(k) for k in ("evidence", "threshold", "metric")}],
                                                        "row_count": 1, "calculations": [c for c in ctx.calculations if "factor" in c.lower()]},
                            "recommended_action": _action([f], subject), "scores": fs["components"], "priority": round(fs["priority"] * 0.9, 4),
                            "confidence": fs["confidence"], "confidence_label": fs["confidence_label"],
                            "classification": "confirmed" if strong else "potential", "hypotheses": [], "factor": f["factor"],
                            "output_kind": "contributing_factor"})
    ctx.values["flagged_count"] = len(supported) or (1 if det else 0)
    return {"signals": len(ctx.signals), "supported": len(supported), "ruled_out": len(ruled_out), "deteriorating": det}


ACTIONS = {
    "inflow_surge": "Find the source of the new findings for {s} (new release, scanner coverage change or new components) and add a pre-release security gate.",
    "remediation_gap": "Agree a burn-down target for {s} with its owner; current remediation does not keep pace with inflow.",
    "slower_fixes": "Review the remediation workflow and change windows for {s}; fixes take longer than before.",
    "severity_shift": "Prioritise the critical/high findings of {s} and check whether newly exposed components drive them.",
    "recurrence": "Fix the root cause behind recurring findings in {s} (base images, dependency pinning, regression tests).",
    "component_concentration": "Upgrade or replace the dominant vulnerable component of {s}.",
    "team_capacity": "Rebalance remediation capacity for the team that owns {s}.",
    "sla_breaches": "Escalate the past-SLA findings of {s} through the exception process or fix them.",
}


def _action(supported: list[dict[str, Any]], subject: str) -> str:
    if not supported:
        return f"Keep monitoring {subject}; no contributing factor met its evidence threshold."
    return " ".join(ACTIONS.get(f["factor"], "Review {s}.").format(s=subject) for f in supported[:2])


__all__ = ["diagnostic_findings", "pd"]
