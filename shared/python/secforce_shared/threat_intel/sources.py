"""External intelligence sources. Each source says where its data comes from, how to fetch it (with retries), how to
validate the payload, and how to write it with history kept. Adding a source (NVD, OSV, vendor advisories) means adding
a class here and registering it in SOURCES; the sync engine, scheduler, Admin Portal and agent access do not change.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

import httpx
from sqlalchemy.engine import Connection

from sqlalchemy import text

from secforce_shared.threat_intel import feeds, store

CVE_RE = re.compile(r"^CVE-\d{4}-\d{4,}$")


class SyncError(Exception):
    """The source could not be read or its payload failed validation. Nothing is written."""


@dataclass
class SyncContext:
    """What a fetch needs: an HTTP client factory (replaceable in tests), a logger, retry policy and the run's mode."""

    mode: str = "incremental"  # incremental | full
    client_factory: Callable[[], httpx.Client] | None = None
    log: Callable[[str], None] = lambda m: None
    max_attempts: int = 4
    backoff_seconds: float = 2.0
    attempts: int = 0
    sleep: Callable[[float], None] = time.sleep
    settings: dict[str, Any] = field(default_factory=dict)

    def client(self) -> httpx.Client:
        if self.client_factory:
            return self.client_factory()
        return httpx.Client(timeout=30.0, headers={"User-Agent": feeds.USER_AGENT}, follow_redirects=True)

    def get_json(self, c: httpx.Client, url: str, params: dict[str, Any] | None = None) -> Any:
        """GET with retries: network errors, 429 and 5xx are retried with exponential backoff (honouring Retry-After)."""
        last = None
        for attempt in range(1, self.max_attempts + 1):
            self.attempts += 1
            try:
                r = c.get(url, params=params)
                if r.status_code == 429 or r.status_code >= 500:
                    wait = _retry_after(r) or self.backoff_seconds * 2 ** (attempt - 1)
                    last = f"HTTP {r.status_code} from {url}"
                    if attempt < self.max_attempts:
                        self.log(f"{last}; retry {attempt}/{self.max_attempts - 1} in {wait:.0f}s")
                        self.sleep(min(wait, 60))
                        continue
                    raise SyncError(f"{last} after {attempt} attempts")
                if r.status_code >= 400:
                    raise SyncError(f"HTTP {r.status_code} from {url}: {r.text[:200]}")
                try:
                    return r.json()
                except ValueError as e:
                    raise SyncError(f"Invalid JSON from {url}: {e}") from e
            except httpx.HTTPError as e:
                last = f"{type(e).__name__} reading {url}"
                if attempt < self.max_attempts:
                    wait = self.backoff_seconds * 2 ** (attempt - 1)
                    self.log(f"{last}; retry {attempt}/{self.max_attempts - 1} in {wait:.0f}s")
                    self.sleep(wait)
                    continue
                raise SyncError(f"{last} after {attempt} attempts") from e
        raise SyncError(last or f"Could not read {url}")


def _retry_after(r: httpx.Response) -> float | None:
    try:
        return float(r.headers.get("Retry-After", ""))
    except ValueError:
        return None


@dataclass
class Fetched:
    """A validated payload, ready to write."""

    records: list[dict[str, Any]]
    retrieved: int
    version: str | None = None  # KEV catalogVersion, EPSS score date
    published_at: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


class Source:
    key: str
    defaults: dict[str, Any]

    def fetch(self, ctx: SyncContext, conn: Connection) -> Fetched:
        raise NotImplementedError

    def from_snapshot(self, snap: dict[str, Any], conn: Connection) -> Fetched:
        raise NotImplementedError

    def write(self, conn: Connection, f: Fetched, run_id: int | None, mode: str) -> dict[str, int]:
        raise NotImplementedError

    def record_count(self, conn: Connection) -> int:
        raise NotImplementedError


# ----------------------------------------------------------------------------- CISA KEV
class KevSource(Source):
    key = "cisa_kev"
    defaults = {
        "name": "CISA Known Exploited Vulnerabilities (KEV)",
        "description": ("CISA's catalog of vulnerabilities with reliable evidence of exploitation in the wild. Used as confirmed-exploitation "
                        "evidence when enriching vulnerability signals."),
        "provider": "Cybersecurity and Infrastructure Security Agency (CISA)",
        "url": feeds.KEV_FEED, "homepage": feeds.KEV_CATALOG,
        "data_elements": ["CVE identifier", "Vendor and product", "Vulnerability name and description", "Date added", "Required remediation action",
                          "Due date", "Known ransomware campaign use", "Notes and CWEs", "Catalog version and release date"],
        "interval_hours": 24, "run_at": "21:00", "stale_after_hours": 72, "full_sync_every_days": 1,
        "settings": {"min_catalog_ratio": 0.9},
    }

    def fetch(self, ctx: SyncContext, conn: Connection) -> Fetched:
        with ctx.client() as c:
            ctx.log("Downloading the KEV catalog")
            d = ctx.get_json(c, feeds.KEV_FEED)
        return self._validate(d, conn, ctx.settings)

    def from_snapshot(self, snap: dict[str, Any], conn: Connection) -> Fetched:
        k = snap["kev"]
        d = {"catalogVersion": k.get("catalog_version"), "dateReleased": k.get("released_at"), "count": k.get("count"),
             "vulnerabilities": list((k.get("vulnerabilities") or {}).values())}
        f = self._validate(d, conn, {"min_catalog_ratio": 0}, subset=True)
        f.meta["fetched_at"] = k.get("fetched_at")
        return f

    def _validate(self, d: Any, conn: Connection, settings: dict[str, Any], subset: bool = False) -> Fetched:
        if not isinstance(d, dict) or not isinstance(d.get("vulnerabilities"), list):
            raise SyncError("KEV payload has no 'vulnerabilities' list")
        if not d.get("catalogVersion") or not d.get("dateReleased"):
            raise SyncError("KEV payload has no catalogVersion or dateReleased")
        recs, bad = [], []
        for v in d["vulnerabilities"]:
            cve = str(v.get("cveID") or "").strip()
            try:
                added = date.fromisoformat(str(v.get("dateAdded"))[:10])
                due = date.fromisoformat(str(v["dueDate"])[:10]) if v.get("dueDate") else None
            except ValueError:
                bad.append(cve or "?")
                continue
            if not CVE_RE.match(cve):
                bad.append(cve or "?")
                continue
            recs.append({"cve_id": cve, "vendor_project": v.get("vendorProject"), "product": v.get("product"),
                         "vulnerability_name": v.get("vulnerabilityName"), "short_description": v.get("shortDescription"),
                         "date_added": added, "due_date": due, "required_action": v.get("requiredAction"),
                         "known_ransomware_campaign_use": v.get("knownRansomwareCampaignUse"), "notes": v.get("notes"),
                         "cwes": ", ".join(v.get("cwes") or [])})
        if bad and len(bad) > max(5, 0.01 * len(d["vulnerabilities"])):
            raise SyncError(f"{len(bad)} KEV records have an invalid CVE id or date (e.g. {', '.join(bad[:3])})")
        if len({r['cve_id'] for r in recs}) != len(recs):
            recs = list({r["cve_id"]: r for r in recs}.values())
        stored = conn.execute(text(f"SELECT count(*) FROM {store.SCHEMA}.threat_intel_kev WHERE removed_at IS NULL")).scalar() or 0
        ratio = float(settings.get("min_catalog_ratio", 0.9))
        if not subset and stored and len(recs) < ratio * stored:
            raise SyncError(f"The KEV catalog has {len(recs)} records, fewer than {ratio:.0%} of the {stored} stored: refusing a possibly truncated catalog")
        if not recs:
            raise SyncError("The KEV catalog is empty")
        return Fetched(records=recs, retrieved=len(d["vulnerabilities"]), version=str(d["catalogVersion"]), published_at=str(d["dateReleased"]),
                       meta={"subset": subset, "invalid": len(bad)})

    def write(self, conn: Connection, f: Fetched, run_id: int | None, mode: str) -> dict[str, int]:
        return store.upsert_kev(conn, f.records, f.version, feeds.KEV_FEED, run_id, reconcile=not f.meta.get("subset"))

    def record_count(self, conn: Connection) -> int:
        return int(conn.execute(text(f"SELECT count(*) FROM {store.SCHEMA}.threat_intel_kev WHERE removed_at IS NULL")).scalar() or 0)


# ----------------------------------------------------------------------------- FIRST EPSS
class EpssSource(Source):
    key = "first_epss"
    defaults = {
        "name": "FIRST Exploit Prediction Scoring System (EPSS)",
        "description": ("Daily estimate of the probability that a CVE sees exploitation activity in the next 30 days, with its percentile. "
                        "Scores are kept per day, so their history supports trends and forecasting."),
        "provider": "Forum of Incident Response and Security Teams (FIRST)",
        "url": feeds.EPSS_API, "homepage": feeds.EPSS_SITE,
        "data_elements": ["CVE identifier", "EPSS probability (next 30 days)", "Percentile", "Score date", "Model version",
                          "Daily history (one row per CVE and day)"],
        "interval_hours": 24, "run_at": "14:30", "stale_after_hours": 48, "full_sync_every_days": 7,
        "settings": {"scope": "inventory", "batch_size": 50, "history_days": [60, 90]},
    }

    def _scope(self, conn: Connection) -> list[str]:
        cves = store.inventory_cves(conn)
        kev = [r[0] for r in conn.execute(text(f"SELECT cve_id FROM {store.SCHEMA}.threat_intel_kev WHERE removed_at IS NULL "
                                                     f"AND cve_id = ANY(:c)"), {"c": cves})] if cves else []
        return sorted(set(cves) | set(kev))

    def fetch(self, ctx: SyncContext, conn: Connection) -> Fetched:
        """Incremental: the latest score of every CVE in the inventory, plus the 30-day series of CVEs with no history yet.
        Full (periodic reconciliation): the 30-day series of every CVE and the points 60 and 90 days back."""
        cves = self._scope(conn)
        if not cves:
            raise SyncError("No CVEs in the vulnerability inventory to score")
        size = int(ctx.settings.get("batch_size", 50))
        have = {r[0] for r in conn.execute(text(f"SELECT DISTINCT cve_id FROM {store.SCHEMA}.threat_intel_epss WHERE cve_id = ANY(:c)"), {"c": cves})}
        rows: list[dict[str, Any]] = []
        latest = None
        model = None

        def take(data: list[dict[str, Any]]) -> None:
            nonlocal latest, model
            for row in data:
                rows.append({"cve_id": row.get("cve"), "score_date": row.get("date"), "epss": row.get("epss"), "percentile": row.get("percentile"),
                             "model_version": row.get("model_version")})
                model = model or row.get("model_version")
                latest = max(latest or row.get("date") or "", row.get("date") or "")
                for p in row.get("time-series") or []:
                    rows.append({"cve_id": row.get("cve"), "score_date": p.get("date"), "epss": p.get("epss"), "percentile": p.get("percentile")})

        def batches(ids: list[str]):
            for i in range(0, len(ids), size):
                yield ids[i:i + size]

        with ctx.client() as c:
            series = cves if ctx.mode == "full" else [x for x in cves if x not in have]
            plain = [x for x in cves if x not in set(series)]
            ctx.log(f"Reading EPSS for {len(cves)} CVEs ({len(series)} with their 30-day history)")
            for ids in batches(plain):
                take(self._data(ctx, c, {"cve": ",".join(ids), "limit": len(ids) + 5}))
            for ids in batches(series):
                take(self._data(ctx, c, {"cve": ",".join(ids), "scope": "time-series", "limit": len(ids) + 5}))
            if ctx.mode == "full" and latest:
                for days in ctx.settings.get("history_days") or []:
                    d = (date.fromisoformat(latest) - timedelta(days=int(days))).isoformat()
                    for ids in batches(cves):
                        take(self._data(ctx, c, {"cve": ",".join(ids), "date": d, "limit": len(ids) + 5}))
        return self._validate(rows, len(cves), latest, model)

    def _data(self, ctx: SyncContext, c: httpx.Client, params: dict[str, Any]) -> list[dict[str, Any]]:
        d = ctx.get_json(c, feeds.EPSS_API, params)
        if not isinstance(d, dict) or str(d.get("status", "OK")).upper() != "OK" or not isinstance(d.get("data"), list):
            raise SyncError(f"Unexpected EPSS API response: {str(d)[:200]}")
        return d["data"]

    def from_snapshot(self, snap: dict[str, Any], conn: Connection) -> Fetched:
        e = snap["epss"]
        rows = [{"cve_id": c, "score_date": d, "epss": s["epss"], "percentile": s["percentile"]}
                for c, by_date in (e.get("scores") or {}).items() for d, s in by_date.items()]
        f = self._validate(rows, len(e.get("scores") or {}), e.get("score_date"), e.get("model_version"))
        f.meta["fetched_at"] = e.get("fetched_at")
        return f

    def _validate(self, rows: list[dict[str, Any]], requested: int, latest: str | None, model: str | None) -> Fetched:
        out, bad = [], 0
        for r in rows:
            try:
                cve, d = str(r["cve_id"]), date.fromisoformat(str(r["score_date"])[:10])
                e, p = float(r["epss"]), float(r["percentile"])
            except (KeyError, TypeError, ValueError):
                bad += 1
                continue
            if not CVE_RE.match(cve) or not (0 <= e <= 1) or not (0 <= p <= 1) or d > date.today() + timedelta(days=1):
                bad += 1
                continue
            out.append({"cve_id": cve, "score_date": d.isoformat(), "epss": e, "percentile": p, "model_version": r.get("model_version")})
        if bad > max(5, 0.01 * len(rows)):
            raise SyncError(f"{bad} EPSS rows failed validation (CVE id, date, or a score outside 0-1)")
        if not out:
            raise SyncError("The EPSS API returned no scores for the inventory's CVEs")
        return Fetched(records=out, retrieved=len(out), version=latest, published_at=latest,
                       meta={"requested_cves": requested, "scored_cves": len({r['cve_id'] for r in out}), "invalid": bad, "model_version": model})

    def write(self, conn: Connection, f: Fetched, run_id: int | None, mode: str) -> dict[str, int]:
        return store.upsert_epss(conn, f.records, feeds.EPSS_API, run_id, f.meta.get("model_version"))

    def record_count(self, conn: Connection) -> int:
        return int(conn.execute(text(f"SELECT count(DISTINCT cve_id) FROM {store.SCHEMA}.threat_intel_epss")).scalar() or 0)


SOURCES: dict[str, Source] = {s.key: s for s in (KevSource(), EpssSource())}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
