"""Signal scoring: severity and confidence are computed separately and never conflated."""
from __future__ import annotations

from typing import Any

SEVERITY_SCORE = {"critical": 1.0, "high": 0.75, "medium": 0.5, "low": 0.25, "info": 0.1}
CRITICALITY_IMPACT = {"critical": 1.0, "high": 0.75, "medium": 0.5, "low": 0.25}

WEIGHTS = {
    "business_impact": 0.22,
    "security_severity": 0.22,
    "trend_deterioration": 0.14,
    "statistical_deviation": 0.14,
    "persistence": 0.10,
    "confidence": 0.12,
    "data_completeness": 0.06,
}


def clamp(x: float | None, lo: float = 0.0, hi: float = 1.0) -> float:
    if x is None:
        return lo
    try:
        x = float(x)
    except (TypeError, ValueError):
        return lo
    if x != x:
        return lo
    return max(lo, min(hi, x))


def score_signal(raw: dict[str, Any]) -> dict[str, Any]:
    """raw keys: severity, business_impact, deviation_z, persistence, completeness, trend_change_pct, sample_size, min_sample, kind."""
    severity = raw.get("severity", "medium")
    sev = SEVERITY_SCORE.get(severity, 0.5)
    bi = clamp(raw.get("business_impact", 0.5))
    z = abs(float(raw.get("deviation_z") or 0.0))
    deviation = clamp(z / 3.0)
    persistence = clamp(raw.get("persistence", 0.5))
    completeness = clamp(raw.get("completeness", 1.0))
    change = raw.get("trend_change_pct")
    trend = clamp((change or 0.0) / 1.0) if change is not None else clamp(raw.get("trend_deterioration", 0.3))
    n, min_n = float(raw.get("sample_size") or 0), float(raw.get("min_sample") or 5)
    sample_factor = clamp(n / (min_n * 3)) if min_n else 1.0

    confidence = clamp(0.30 * clamp(z / 2.0) + 0.25 * persistence + 0.25 * completeness + 0.20 * sample_factor)
    if raw.get("kind") == "hypothesis":
        confidence = min(confidence, 0.45)

    components = {
        "business_impact": round(bi, 3),
        "security_severity": round(sev, 3),
        "trend_deterioration": round(trend, 3),
        "statistical_deviation": round(deviation, 3),
        "persistence": round(persistence, 3),
        "confidence": round(confidence, 3),
        "data_completeness": round(completeness, 3),
    }
    priority = sum(WEIGHTS[k] * components[k] for k in WEIGHTS)
    if raw.get("kind") == "hypothesis":
        classification = "hypothesis"
    elif confidence >= 0.6 and completeness >= 0.8 and (z >= 1.0 or persistence >= 0.6):
        classification = "confirmed"
    else:
        classification = "potential"
    return {
        "components": components,
        "priority": round(priority * 100, 1),
        "confidence": round(confidence, 3),
        "confidence_label": "high" if confidence >= 0.7 else ("medium" if confidence >= 0.45 else "low"),
        "classification": classification,
    }
