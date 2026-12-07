"""External threat intelligence feeds: CISA KEV, FIRST EPSS and NVD product applicability.

Each feed is read live, or from the committed snapshot (`snapshot/threat_intel_snapshot.json`) when the network is
not available or a deterministic run is wanted (tests). The snapshot holds the real records for the CVEs in the
sample inventory, with the catalogue version and the time they were fetched; `refresh_snapshot` rebuilds it.
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import httpx

KEV_FEED = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
KEV_CATALOG = "https://www.cisa.gov/known-exploited-vulnerabilities-catalog"
EPSS_API = "https://api.first.org/data/v1/epss"
EPSS_SITE = "https://www.first.org/epss/"
NVD_API = "https://services.nvd.nist.gov/rest/json/cves/2.0"
NVD_SITE = "https://nvd.nist.gov/vuln/detail/"
SNAPSHOT = Path(__file__).parent / "snapshot" / "threat_intel_snapshot.json"
USER_AGENT = "secforce-threat-intel/1.0"


def kev_link(cve: str) -> str:
    return f"{KEV_CATALOG}?search_api_fulltext={cve}"


def epss_link(cve: str) -> str:
    return f"{EPSS_API}?cve={cve}&scope=time-series"


def nvd_link(cve: str) -> str:
    return f"{NVD_SITE}{cve}"


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _client(timeout: float) -> httpx.Client:
    return httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT}, follow_redirects=True)


# ----------------------------------------------------------------------------- KEV
def fetch_kev(timeout: float = 30.0) -> dict[str, Any]:
    with _client(timeout) as c:
        r = c.get(KEV_FEED)
        r.raise_for_status()
        d = r.json()
    return {"catalog_version": d.get("catalogVersion"), "released_at": d.get("dateReleased"), "fetched_at": now(),
            "count": d.get("count") or len(d.get("vulnerabilities") or []), "url": KEV_FEED,
            "vulnerabilities": {v["cveID"]: v for v in d.get("vulnerabilities") or []}}


# ----------------------------------------------------------------------------- EPSS
def _epss_rows(c: httpx.Client, params: dict[str, Any]) -> list[dict[str, Any]]:
    r = c.get(EPSS_API, params=params)
    r.raise_for_status()
    return r.json().get("data") or []


def fetch_epss(cves: Iterable[str], history_days: tuple[int, ...] = (60, 90), timeout: float = 30.0) -> dict[str, Any]:
    """Latest score and the 30-day daily series of each CVE, plus the scores `history_days` before the latest date."""
    cves = sorted({c for c in cves if c})
    scores: dict[str, dict[str, dict[str, float]]] = {}
    model = None
    latest_date = None
    with _client(timeout) as c:
        for i in range(0, len(cves), 50):
            batch = ",".join(cves[i:i + 50])
            for row in _epss_rows(c, {"cve": batch, "scope": "time-series", "limit": 100}):
                s = scores.setdefault(row["cve"], {})
                s[row["date"]] = {"epss": float(row["epss"]), "percentile": float(row["percentile"])}
                model = model or row.get("model_version")
                latest_date = max(latest_date or row["date"], row["date"])
                for p in row.get("time-series") or []:
                    s.setdefault(p["date"], {"epss": float(p["epss"]), "percentile": float(p["percentile"])})
        if latest_date:
            for days in history_days:
                d = (date.fromisoformat(latest_date) - timedelta(days=days)).isoformat()
                for i in range(0, len(cves), 50):
                    for row in _epss_rows(c, {"cve": ",".join(cves[i:i + 50]), "date": d, "limit": 100}):
                        scores.setdefault(row["cve"], {})[row["date"]] = {"epss": float(row["epss"]), "percentile": float(row["percentile"])}
    return {"fetched_at": now(), "score_date": latest_date, "model_version": model, "url": EPSS_API, "scores": scores}


# ----------------------------------------------------------------------------- NVD applicability
def _nvd_matches(doc: dict[str, Any]) -> list[dict[str, Any]]:
    from secforce_shared.threat_intel.versions import cpe_parts

    out, seen = [], set()
    for v in doc.get("vulnerabilities") or []:
        for conf in v["cve"].get("configurations") or []:
            for node in conf.get("nodes") or []:
                for m in node.get("cpeMatch") or []:
                    if not m.get("vulnerable"):
                        continue
                    p = cpe_parts(m["criteria"])
                    row = {"vendor": p["vendor"], "product": p["product"], "exact_version": p["version"],
                           **{k: m.get(k) for k in ("versionStartIncluding", "versionStartExcluding", "versionEndIncluding", "versionEndExcluding") if m.get(k)}}
                    key = json.dumps(row, sort_keys=True)
                    if key not in seen:
                        seen.add(key)
                        out.append(row)
    return out


def fetch_nvd(cves: Iterable[str], api_key: str | None = None, timeout: float = 30.0, pause: float | None = None) -> dict[str, Any]:
    """Vulnerable CPE matches per CVE. Without an API key NVD allows 5 requests per 30 seconds."""
    pause = pause if pause is not None else (0.7 if api_key else 6.5)
    headers = {"apiKey": api_key} if api_key else {}
    out: dict[str, Any] = {}
    with _client(timeout) as c:
        for cve in sorted(set(cves)):
            for attempt in range(4):
                try:
                    r = c.get(NVD_API, params={"cveId": cve}, headers=headers)
                    if r.status_code in (403, 429, 503):
                        raise httpx.HTTPStatusError("rate limited", request=r.request, response=r)
                    r.raise_for_status()
                    d = r.json()
                    vs = d.get("vulnerabilities") or []
                    out[cve] = {"last_modified": vs[0]["cve"].get("lastModified") if vs else None, "matches": _nvd_matches(d),
                                "cvss": _cvss(vs[0]["cve"]) if vs else None}
                    break
                except httpx.HTTPError:
                    time.sleep(pause * (attempt + 2))
            time.sleep(pause)
    return {"fetched_at": now(), "url": NVD_API, "cves": out}


def _cvss(cve: dict[str, Any]) -> dict[str, Any] | None:
    for k in ("cvssMetricV31", "cvssMetricV30"):
        for m in (cve.get("metrics") or {}).get(k) or []:
            if m.get("type") == "Primary":
                d = m["cvssData"]
                return {"score": d.get("baseScore"), "severity": d.get("baseSeverity"), "vector": d.get("vectorString")}
    return None


# ----------------------------------------------------------------------------- snapshot
def load_snapshot(path: Path = SNAPSHOT) -> dict[str, Any]:
    return json.loads(path.read_text())


def save_snapshot(kev: dict[str, Any], epss: dict[str, Any], nvd: dict[str, Any], cves: Iterable[str], path: Path = SNAPSHOT) -> Path:
    """Keep only the records of the inventory's CVEs, with each feed's version and fetch time."""
    cves = set(cves)
    snap = {
        "note": "Real CISA KEV, FIRST EPSS and NVD records for the CVEs in the SecForce sample inventory. Rebuild with "
                "`python -m secforce_shared.threat_intel.ingest --refresh-snapshot`.",
        "kev": {**{k: v for k, v in kev.items() if k != "vulnerabilities"},
                "vulnerabilities": {c: v for c, v in sorted(kev["vulnerabilities"].items()) if c in cves}},
        "epss": {**{k: v for k, v in epss.items() if k != "scores"},
                 "scores": {c: dict(sorted(v.items())) for c, v in sorted(epss["scores"].items()) if c in cves}},
        "nvd": {**{k: v for k, v in nvd.items() if k != "cves"}, "cves": {c: v for c, v in sorted(nvd["cves"].items()) if c in cves}},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snap, indent=1, sort_keys=False) + "\n")
    return path
