"""How CISA KEV and FIRST EPSS change remediation priority. The one place this logic lives: signal enrichment and the
risk-based ranking (VM-026, VM-027, VM-029) both call it.

Rules
* KEV is evidence that a vulnerability has been exploited in the wild. It is not evidence of widespread exploitation,
  nor that this organisation was attacked.
* EPSS is an estimated probability that a CVE sees exploitation activity, anywhere, in the next 30 days. It is not a
  prediction that a particular application will be compromised.
* Intelligence only raises priority; it never lowers it. A KEV-listed vulnerability keeps its KEV weight whatever its
  EPSS score.
* Only vulnerabilities that are present (open) and whose CVE is confirmed to affect the installed product and version
  (mapping status `mapped`) are enriched.
"""
from __future__ import annotations

from typing import Any

# Aligned with the sample security context `vm.criteria.elevated_priority_vulnerability` (EPSS >= 0.5 elevates priority).
EPSS_HIGH = 0.5
EPSS_ELEVATED = 0.1
TREND_MIN_DELTA = 0.02

KEV_WEIGHT = 2.0
RANSOMWARE_BONUS = 0.25
EPSS_WEIGHT = {"high": 1.5, "elevated": 1.2, "low": 1.0}
RISING_FACTOR = 1.1

# Signal priority points (0-100 scale), capped and never negative.
POINTS = {"kev": 12, "ransomware": 3, "kev_exposed": 3, "kev_critical_asset": 3, "epss_high": 8, "epss_high_with_kev": 3,
          "epss_elevated": 4, "rising": 2, "aging_critical_threat": 4}
MAX_UPLIFT = 25

MAPPING_LABELS = {
    "mapped": "Confirmed: the CVE affects the installed product and version",
    "product_mismatch": "Not enriched: the CVE does not affect the installed product",
    "version_not_affected": "Not enriched: the installed version is outside the affected versions",
    "version_unverified": "Not enriched: the affected products and versions could not be verified",
    "unmapped_component": "Not enriched: the component has no product/version in the software inventory",
    "no_intel": "No intelligence: not in CISA KEV and no EPSS score",
}

KEV_MEANING = ("CISA KEV lists vulnerabilities with reliable evidence of exploitation in the wild. Listing does not mean the "
               "exploitation is widespread, or that this environment has been attacked.")
EPSS_MEANING = ("EPSS estimates the probability that a CVE sees exploitation activity anywhere in the next 30 days. It is "
                "an estimate across all organisations, not a prediction that a particular application will be compromised.")


def epss_tier(epss: float | None) -> str | None:
    if epss is None:
        return None
    return "high" if epss >= EPSS_HIGH else "elevated" if epss >= EPSS_ELEVATED else "low"


def epss_trend(points: list[tuple[str, float]]) -> dict[str, Any] | None:
    """Direction of the EPSS score from its history: the latest score against the scores about 30 and 90 days earlier."""
    pts = sorted((str(d), float(v)) for d, v in points if v is not None)
    if not pts:
        return None
    from datetime import date

    last_d, last = pts[-1]
    ld = date.fromisoformat(last_d[:10])

    def at(days: int) -> tuple[str, float] | None:
        cands = [(abs((ld - date.fromisoformat(d[:10])).days - days), d, v) for d, v in pts[:-1] if (ld - date.fromisoformat(d[:10])).days >= days * 0.8]
        return (min(cands)[1], min(cands)[2]) if cands else None

    p30, p90 = at(30), at(90)
    ref = p30 or p90
    direction = "unknown"
    delta = None
    if ref:
        delta = round(last - ref[1], 5)
        if delta >= TREND_MIN_DELTA and last >= ref[1] * 1.25:
            direction = "rising"
        elif -delta >= TREND_MIN_DELTA and last <= ref[1] * 0.8:
            direction = "falling"
        else:
            direction = "stable"
    return {"direction": direction, "latest": last, "latest_date": last_d, "delta": delta,
            "prior_30d": {"date": p30[0], "epss": p30[1]} if p30 else None,
            "prior_90d": {"date": p90[0], "epss": p90[1]} if p90 else None,
            "points": [{"date": d, "epss": v} for d, v in pts]}


def finding_weight(intel: dict[str, Any]) -> tuple[float, list[str]]:
    """Multiplier on a finding's risk score and the reasons. 1.0 when the finding is not enriched."""
    if intel.get("mapping_status") != "mapped":
        return 1.0, []
    reasons: list[str] = []
    kev_w = 0.0
    if intel.get("kev_listed"):
        kev_w = KEV_WEIGHT + (RANSOMWARE_BONUS if intel.get("kev_ransomware") else 0.0)
        reasons.append("CISA KEV: exploited in the wild" + (", used in ransomware campaigns" if intel.get("kev_ransomware") else ""))
    tier = epss_tier(intel.get("epss"))
    epss_w = EPSS_WEIGHT.get(tier or "low", 1.0)
    if tier in ("high", "elevated"):
        reasons.append(f"EPSS {intel['epss']:.1%} estimated 30-day exploitation likelihood")
    w = max(kev_w, epss_w)  # a low EPSS never pulls a KEV finding down
    if (intel.get("epss_trend") or "") == "rising" and not intel.get("kev_listed"):
        w *= RISING_FACTOR
        reasons.append("EPSS rising")
    return round(max(w, 1.0), 3), reasons


def signal_uplift(findings: list[dict[str, Any]]) -> dict[str, Any]:
    """Priority points a signal gains from the enriched findings behind it, with the reason for each part.

    Each finding: kev_listed, kev_ransomware, epss, epss_trend, internet_facing, criticality, severity, is_overdue, age_days."""
    f = [x for x in findings if x.get("mapping_status") == "mapped"]
    kev = [x for x in f if x.get("kev_listed")]
    non_kev = [x for x in f if not x.get("kev_listed")]
    high = [x for x in non_kev if epss_tier(x.get("epss")) == "high"]
    elevated = [x for x in non_kev if epss_tier(x.get("epss")) == "elevated"]
    rising = [x for x in non_kev if x.get("epss_trend") == "rising" and epss_tier(x.get("epss")) in ("high", "elevated")]
    parts: list[dict[str, Any]] = []

    def add(key: str, n: int, text: str) -> None:
        if n:
            parts.append({"factor": key, "points": POINTS[key], "findings": n, "reason": text})

    add("kev", len(kev), f"{len(kev)} open finding(s) on CISA KEV ({_cves(kev)}): exploitation in the wild is confirmed, so slow remediation leaves a known-exploited weakness open")
    add("ransomware", sum(1 for x in kev if x.get("kev_ransomware")), "CISA marks a KEV-listed CVE as known to be used in ransomware campaigns")
    add("kev_exposed", sum(1 for x in kev if x.get("internet_facing")), "a KEV-listed finding is on an internet-facing application")
    add("kev_critical_asset", sum(1 for x in kev if x.get("criticality") == "critical"), "a KEV-listed finding is on a critical application")
    if high:
        key = "epss_high_with_kev" if kev else "epss_high"
        add(key, len(high), f"{len(high)} other open finding(s) with EPSS of at least {EPSS_HIGH:.0%} ({_cves(high)}): a high estimated likelihood of exploitation activity in the next 30 days")
    elif elevated and not kev:
        add("epss_elevated", len(elevated), f"{len(elevated)} open finding(s) with EPSS of at least {EPSS_ELEVATED:.0%} ({_cves(elevated)}): an elevated estimated likelihood of exploitation activity")
    add("rising", len(rising), f"EPSS is rising for {_cves(rising)}")
    aging = [x for x in f if (x.get("kev_listed") or epss_tier(x.get("epss")) == "high") and x.get("severity") == "critical"
             and x.get("criticality") == "critical" and (x.get("is_overdue") or (x.get("age_days") or 0) > 90)]
    add("aging_critical_threat", len(aging), f"{len(aging)} aging or overdue critical finding(s) on critical applications carry KEV or high-EPSS threat evidence: they rank above similar delays with lower threat exposure")
    total = min(MAX_UPLIFT, sum(p["points"] for p in parts))
    return {"points": total, "parts": parts, "capped": sum(p["points"] for p in parts) > MAX_UPLIFT}


def _cves(xs: list[dict[str, Any]], n: int = 3) -> str:
    ids = sorted({x["cve_id"] for x in xs})
    return ", ".join(ids[:n]) + (f" and {len(ids) - n} more" if len(ids) > n else "")


def kev_statement(cve: str, k: dict[str, Any]) -> str:
    s = f"{cve} has been on CISA KEV since {k.get('date_added')}: CISA has evidence it has been exploited in the wild."
    if k.get("ransomware"):
        s += " CISA marks it as known to be used in ransomware campaigns."
    return s + " This confirms exploitation has occurred; it does not show how widespread it is or that this environment was targeted."


def epss_statement(cve: str, e: dict[str, Any]) -> str:
    s = (f"EPSS estimates a {e['epss']:.1%} probability that {cve} sees exploitation activity in the next 30 days "
         f"(higher than {e['percentile']:.0%} of scored CVEs, as of {e['date']}).")
    t = e.get("trend") or {}
    if t.get("direction") in ("rising", "falling") and t.get("prior_30d"):
        s += f" It is {t['direction']} (from {t['prior_30d']['epss']:.1%} on {t['prior_30d']['date']})."
    return s + " This is a likelihood estimate across all organisations, not a prediction that this application will be compromised."
