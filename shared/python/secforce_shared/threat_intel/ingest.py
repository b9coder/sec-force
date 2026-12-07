"""Bootstrap of external threat intelligence: tables, source configuration, NVD applicability, and a first sync.

    python -m secforce_shared.threat_intel.ingest                     # live sync of sources that are empty or stale; snapshot if a feed fails
    python -m secforce_shared.threat_intel.ingest --mode snapshot     # committed snapshot only (deterministic, used by tests)
    python -m secforce_shared.threat_intel.ingest --refresh-snapshot  # fetch live (NVD is slow without NVD_API_KEY) and rewrite the snapshot

`THREAT_INTEL_MODE` (auto | live | snapshot | off) sets the default mode. Scheduled and manual syncs run in the Admin API
(External Data Sources); this command only prepares the database and fills it when it has no current data. Every load,
live or snapshot, goes through the same validated, all-or-nothing workflow (`sync.run_sync`), and records are upserted
with their history kept: nothing is dropped.

NVD affected products and version ranges come from the committed snapshot: NVD rate-limits unauthenticated clients, so
they are refreshed with `--refresh-snapshot` (set NVD_API_KEY in the environment for the faster limit).
"""
from __future__ import annotations

import argparse
import logging
import os
from datetime import timedelta
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from secforce_shared.models import ExternalDataSource
from secforce_shared.threat_intel import feeds, store
from secforce_shared.threat_intel.sources import SOURCES
from secforce_shared.threat_intel.sync import AlreadyRunning, recover_interrupted, run_sync, seed_sources, utcnow

log = logging.getLogger("secforce.threat_intel")

NVD_SOURCE = {"source": "nvd", "name": "NIST National Vulnerability Database (affected products and versions)", "url": "https://nvd.nist.gov/",
              "stale_after_hours": None}


def _load_nvd(conn, snap: dict[str, Any]) -> int:
    cves = store.inventory_cves(conn)
    n = store.load_applicability(conn, snap["nvd"], cves)
    store.publish_source(conn, {**NVD_SOURCE, "fetched_at": snap["nvd"].get("fetched_at"), "record_count": len(snap["nvd"].get("cves") or {}),
                                "mode": "snapshot", "note": "Affected products and version ranges from the committed snapshot",
                                "status": "active", "enabled": True})
    return n


def _needs_data(engine, key: str) -> bool:
    with Session(engine) as db:
        src = db.get(ExternalDataSource, key)
        if src is None or not src.enabled:
            return False
        if src.last_success_at is None:
            return True
        with engine.connect() as conn:
            if SOURCES[key].record_count(conn) == 0:
                return True
        return utcnow() - src.last_success_at > timedelta(hours=src.stale_after_hours or 48)


def ingest(database_url: str, mode: str = "auto", reader_role: str | None = "secforce_reader") -> dict[str, Any]:
    if mode == "off":
        return {"mode": "off"}
    engine = create_engine(database_url)
    out: dict[str, Any] = {}
    try:
        with engine.begin() as conn:
            store.ensure_schema(conn, reader_role)
        seed_sources(engine)
        recover_interrupted(engine)
        snap = feeds.load_snapshot() if feeds.SNAPSHOT.exists() else None
        if snap is not None:
            with engine.begin() as conn:
                out["nvd"] = {"applicability_rows": _load_nvd(conn, snap)}
        for key in SOURCES:
            # A fresh sample database (the generator recreates the schema) has empty tables while the source still says it
            # succeeded, so emptiness is checked on the data itself.
            if mode != "snapshot" and not _needs_data(engine, key):
                out[key] = {"status": "current"}
                continue
            try:
                if mode == "snapshot":
                    res = run_sync(engine, key, trigger="snapshot", actor="bootstrap", snapshot=snap)
                else:
                    res = run_sync(engine, key, trigger="bootstrap", actor="bootstrap")
                    if res["status"] != "succeeded" and mode == "auto" and snap is not None:
                        log.warning("threat intel: live %s sync failed (%s); loading the committed snapshot", key, res["error"])
                        res = run_sync(engine, key, trigger="snapshot", actor="bootstrap", snapshot=snap)
            except AlreadyRunning:
                out[key] = {"status": "already running"}
                continue
            out[key] = {k: res[k] for k in ("status", "mode", "retrieved", "inserted", "updated", "unchanged", "source_version", "error")}
        with engine.begin() as conn:
            out["mapping"] = store.refresh_mapping(conn)
            if reader_role:
                store.ensure_schema(conn, reader_role)
    finally:
        engine.dispose()
    return out


def refresh_snapshot(database_url: str) -> str:
    engine = create_engine(database_url)
    with engine.connect() as conn:
        cves = store.inventory_cves(conn)
    engine.dispose()
    kev = feeds.fetch_kev()
    epss = feeds.fetch_epss(cves)  # synthetic ids simply have no score
    known = [c for c in cves if c in kev["vulnerabilities"] or c in epss["scores"]]
    nvd = feeds.fetch_nvd(known, api_key=os.environ.get("NVD_API_KEY"))
    return str(feeds.save_snapshot(kev, epss, nvd, known))


def main() -> None:
    from secforce_shared.core.config import get_settings

    ap = argparse.ArgumentParser(description="Prepare external threat intelligence (CISA KEV, FIRST EPSS, NVD applicability)")
    ap.add_argument("--mode", choices=["auto", "live", "snapshot", "off"], default=os.environ.get("THREAT_INTEL_MODE", "auto"))
    ap.add_argument("--refresh-snapshot", action="store_true", help="Fetch every feed live and rewrite the committed snapshot")
    ap.add_argument("--database-url", default=None)
    a = ap.parse_args()
    url = a.database_url or get_settings().database_url
    if a.refresh_snapshot:
        print(f"Snapshot written: {refresh_snapshot(url)}")
        return
    print(f"Threat intelligence: {ingest(url, a.mode)}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
