"""Persistence of external threat intelligence in `secdata`, where analytical agents read it through the governed allowlist.

Tables are created once and kept: a sync inserts new records, updates changed ones and leaves the rest, so the last good
dataset survives a failed sync (every write of a sync happens in one transaction). EPSS scores are kept per CVE and
score date, so the history used for trends is never overwritten. Each record carries its source URL, the run that wrote
it and when it was ingested.

* threat_intel_kev: one row per CVE in the CISA KEV catalog (removed_at set if CISA drops it).
* threat_intel_epss: one row per CVE and score date.
* threat_intel_sources: what agents read about each feed: status, last successful sync, version, freshness threshold.
* threat_intel_applicability: NVD affected products and version ranges (from the committed snapshot).
* threat_intel_mapping: whether each inventory CVE affects the installed product and version (recomputed after each sync).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Iterable

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection

from secforce_shared.threat_intel.versions import describe, in_range

SCHEMA = "secdata"
TABLES = ["threat_intel_sources", "threat_intel_kev", "threat_intel_epss", "threat_intel_applicability", "threat_intel_mapping"]

DDL = [
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.threat_intel_sources (source text PRIMARY KEY, name text, url text, catalog_version text,
      released_at timestamptz, fetched_at timestamptz, record_count int, mode text, note text, status text, enabled boolean,
      last_attempt_at timestamptz, stale_after_hours int, last_error text)""",
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.threat_intel_kev (cve_id text PRIMARY KEY, vendor_project text, product text,
      vulnerability_name text, short_description text, date_added date, due_date date, required_action text,
      known_ransomware_campaign_use text, notes text, cwes text, catalog_version text, source_url text, content_hash text,
      first_seen_at timestamptz, last_seen_at timestamptz, updated_at timestamptz, removed_at timestamptz, run_id int)""",
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.threat_intel_epss (cve_id text, score_date date, epss numeric(8,5), percentile numeric(8,5),
      model_version text, source_url text, ingested_at timestamptz, run_id int, PRIMARY KEY (cve_id, score_date))""",
    f"CREATE INDEX IF NOT EXISTS threat_intel_epss_date_ix ON {SCHEMA}.threat_intel_epss (score_date)",
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.threat_intel_applicability (cve_id text, cpe_vendor text, cpe_product text, affected_versions text,
      exact_version text, version_start_including text, version_start_excluding text, version_end_including text,
      version_end_excluding text, nvd_last_modified timestamptz, nvd_cvss numeric(3,1), nvd_severity text)""",
    f"CREATE INDEX IF NOT EXISTS threat_intel_applicability_cve_ix ON {SCHEMA}.threat_intel_applicability (cve_id)",
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.threat_intel_mapping (cve_id text, component text, vendor text, product text,
      installed_version text, kev_listed boolean, epss_available boolean, mapping_status text, mapping_reason text,
      affected_versions text, evaluated_at timestamptz, PRIMARY KEY (cve_id, component))""",
]

# Columns added since the first layout (tables created by an earlier version are upgraded in place, data kept).
UPGRADES = {
    "threat_intel_sources": "status text, enabled boolean, last_attempt_at timestamptz, stale_after_hours int, last_error text",
    "threat_intel_kev": ("source_url text, content_hash text, first_seen_at timestamptz, last_seen_at timestamptz, updated_at timestamptz, "
                         "removed_at timestamptz, run_id int"),
    "threat_intel_epss": "source_url text, ingested_at timestamptz, run_id int",
}

KEV_FIELDS = ["vendor_project", "product", "vulnerability_name", "short_description", "date_added", "due_date", "required_action",
              "known_ransomware_campaign_use", "notes", "cwes"]


def now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def ensure_schema(conn: Connection, reader_role: str | None = "secforce_reader") -> None:
    conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
    for stmt in DDL:
        conn.execute(text(stmt))
    for table, cols in UPGRADES.items():
        conn.execute(text(f"ALTER TABLE {SCHEMA}.{table} " + ", ".join(f"ADD COLUMN IF NOT EXISTS {c.strip()}" for c in cols.split(","))))
    if reader_role and conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": reader_role}).scalar():
        conn.execute(text(f"GRANT USAGE ON SCHEMA {SCHEMA} TO {reader_role}"))
        for t in TABLES:
            conn.execute(text(f"GRANT SELECT ON {SCHEMA}.{t} TO {reader_role}"))


def inventory_cves(conn: Connection) -> list[str]:
    if not conn.execute(text(f"SELECT to_regclass('{SCHEMA}.vulnerabilities') IS NOT NULL")).scalar():
        return []
    return [r[0] for r in conn.execute(text(f"SELECT DISTINCT cve_id FROM {SCHEMA}.vulnerabilities WHERE cve_id IS NOT NULL ORDER BY 1"))]


def counts(conn: Connection, table: str) -> int:
    return int(conn.execute(text(f"SELECT count(*) FROM {SCHEMA}.{table}")).scalar() or 0)


# ----------------------------------------------------------------------------- KEV
def _hash(rec: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps({k: str(rec.get(k) or "") for k in KEV_FIELDS}, sort_keys=True).encode()).hexdigest()[:32]


def upsert_kev(conn: Connection, records: list[dict[str, Any]], catalog_version: str | None, source_url: str, run_id: int | None,
               reconcile: bool = True) -> dict[str, int]:
    """Insert new KEV records, update changed ones (by content hash), count the rest as unchanged. With `reconcile`, records
    no longer in the catalog are marked removed (kept for provenance, ignored by agents)."""
    ts = now()
    existing = {r[0]: (r[1], r[2]) for r in conn.execute(text(f"SELECT cve_id, content_hash, removed_at FROM {SCHEMA}.threat_intel_kev"))}
    out = {"inserted": 0, "updated": 0, "unchanged": 0, "removed": 0}
    seen = set()
    for rec in records:
        cve = rec["cve_id"]
        seen.add(cve)
        h = _hash(rec)
        params = {**{k: rec.get(k) for k in KEV_FIELDS}, "cve_id": cve, "catalog_version": catalog_version, "source_url": source_url,
                  "content_hash": h, "ts": ts, "run_id": run_id}
        old = existing.get(cve)
        if old is None:
            conn.execute(text(f"""INSERT INTO {SCHEMA}.threat_intel_kev (cve_id, {', '.join(KEV_FIELDS)}, catalog_version, source_url, content_hash,
                first_seen_at, last_seen_at, updated_at, run_id) VALUES (:cve_id, {', '.join(':' + k for k in KEV_FIELDS)}, :catalog_version,
                :source_url, :content_hash, :ts, :ts, :ts, :run_id)"""), params)
            out["inserted"] += 1
        elif old[0] != h or old[1] is not None:
            conn.execute(text(f"""UPDATE {SCHEMA}.threat_intel_kev SET {', '.join(f'{k} = :{k}' for k in KEV_FIELDS)}, catalog_version = :catalog_version,
                source_url = :source_url, content_hash = :content_hash, last_seen_at = :ts, updated_at = :ts, removed_at = NULL, run_id = :run_id
                WHERE cve_id = :cve_id"""), params)
            out["updated"] += 1
        else:
            out["unchanged"] += 1
    if seen:
        conn.execute(text(f"UPDATE {SCHEMA}.threat_intel_kev SET last_seen_at = :ts, catalog_version = :v WHERE cve_id = ANY(:ids) AND removed_at IS NULL"),
                     {"ts": ts, "v": catalog_version, "ids": sorted(seen)})
    if reconcile:
        gone = [c for c, (_, removed) in existing.items() if c not in seen and removed is None]
        if gone:
            conn.execute(text(f"UPDATE {SCHEMA}.threat_intel_kev SET removed_at = :ts, run_id = :run_id WHERE cve_id = ANY(:ids)"),
                         {"ts": ts, "run_id": run_id, "ids": gone})
        out["removed"] = len(gone)
    return out


# ----------------------------------------------------------------------------- EPSS
def upsert_epss(conn: Connection, rows: list[dict[str, Any]], source_url: str, run_id: int | None, model_version: str | None = None) -> dict[str, int]:
    """Keep one row per CVE and score date: new (CVE, date) pairs are inserted, a re-published score that differs is
    updated, the rest is unchanged. Earlier dates are never deleted."""
    out = {"inserted": 0, "updated": 0, "unchanged": 0, "removed": 0}
    if not rows:
        return out
    ts = now()
    cves = sorted({r["cve_id"] for r in rows})
    existing = {(r[0], str(r[1])): (float(r[2]), float(r[3])) for r in conn.execute(
        text(f"SELECT cve_id, score_date, epss, percentile FROM {SCHEMA}.threat_intel_epss WHERE cve_id = ANY(:c)"), {"c": cves})}
    ins, upd = [], []
    for r in {(x["cve_id"], str(x["score_date"])): x for x in rows}.values():  # one row per (CVE, date) even if the feed repeats it
        key = (r["cve_id"], str(r["score_date"]))
        p = {"cve_id": r["cve_id"], "score_date": str(r["score_date"]), "epss": round(float(r["epss"]), 5), "percentile": round(float(r["percentile"]), 5),
             "model_version": r.get("model_version") or model_version, "source_url": source_url, "ts": ts, "run_id": run_id}
        old = existing.get(key)
        if old is None:
            ins.append(p)
        elif abs(old[0] - p["epss"]) > 5e-6 or abs(old[1] - p["percentile"]) > 5e-6:
            upd.append(p)
        else:
            out["unchanged"] += 1
    if ins:
        conn.execute(text(f"""INSERT INTO {SCHEMA}.threat_intel_epss (cve_id, score_date, epss, percentile, model_version, source_url, ingested_at, run_id)
            VALUES (:cve_id, CAST(:score_date AS date), :epss, :percentile, :model_version, :source_url, :ts, :run_id)
            ON CONFLICT (cve_id, score_date) DO NOTHING"""), ins)
    if upd:
        conn.execute(text(f"""UPDATE {SCHEMA}.threat_intel_epss SET epss = :epss, percentile = :percentile, model_version = :model_version,
            source_url = :source_url, ingested_at = :ts, run_id = :run_id WHERE cve_id = :cve_id AND score_date = CAST(:score_date AS date)"""), upd)
    out["inserted"], out["updated"] = len(ins), len(upd)
    return out


# ----------------------------------------------------------------------------- freshness published to agents
def publish_source(conn: Connection, row: dict[str, Any]) -> None:
    cols = ["source", "name", "url", "catalog_version", "released_at", "fetched_at", "record_count", "mode", "note", "status", "enabled",
            "last_attempt_at", "stale_after_hours", "last_error"]
    p = {c: row.get(c) for c in cols}
    conn.execute(text(f"""INSERT INTO {SCHEMA}.threat_intel_sources ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})
        ON CONFLICT (source) DO UPDATE SET {', '.join(f'{c} = EXCLUDED.{c}' for c in cols if c != 'source')}"""), p)


# ----------------------------------------------------------------------------- NVD applicability and product mapping
def load_applicability(conn: Connection, nvd: dict[str, Any], cves: Iterable[str]) -> int:
    present = set(cves)
    rows = []
    for c, v in (nvd.get("cves") or {}).items():
        if c not in present:
            continue
        for m in v.get("matches") or []:
            rows.append({"cve_id": c, "cpe_vendor": m["vendor"], "cpe_product": m["product"], "affected_versions": describe(m),
                         "exact_version": m.get("exact_version"), "version_start_including": m.get("versionStartIncluding"),
                         "version_start_excluding": m.get("versionStartExcluding"), "version_end_including": m.get("versionEndIncluding"),
                         "version_end_excluding": m.get("versionEndExcluding"), "nvd_last_modified": v.get("last_modified"),
                         "nvd_cvss": (v.get("cvss") or {}).get("score"), "nvd_severity": (v.get("cvss") or {}).get("severity")})
    conn.execute(text(f"DELETE FROM {SCHEMA}.threat_intel_applicability"))
    if rows:
        conn.execute(text(f"""INSERT INTO {SCHEMA}.threat_intel_applicability (cve_id, cpe_vendor, cpe_product, affected_versions, exact_version,
            version_start_including, version_start_excluding, version_end_including, version_end_excluding, nvd_last_modified, nvd_cvss, nvd_severity)
            VALUES (:cve_id, :cpe_vendor, :cpe_product, :affected_versions, :exact_version, :version_start_including, :version_start_excluding,
            :version_end_including, :version_end_excluding, CAST(:nvd_last_modified AS timestamptz), :nvd_cvss, :nvd_severity)"""), rows)
    return len(rows)


def refresh_mapping(conn: Connection) -> dict[str, int]:
    """For each (CVE, component) in the inventory: is the CVE confirmed to affect the installed product and version?"""
    if not conn.execute(text(f"SELECT to_regclass('{SCHEMA}.vulnerabilities') IS NOT NULL")).scalar():
        return {}
    q = lambda sql: [dict(r) for r in conn.execute(text(sql)).mappings()]  # noqa: E731
    pairs = q(f"SELECT DISTINCT cve_id, component FROM {SCHEMA}.vulnerabilities WHERE cve_id IS NOT NULL")
    has_inv = conn.execute(text(f"SELECT to_regclass('{SCHEMA}.component_products') IS NOT NULL")).scalar()
    inv = {r["component"]: r for r in q(f"SELECT * FROM {SCHEMA}.component_products")} if has_inv else {}
    kev = {r["cve_id"]: r for r in q(f"SELECT cve_id, vendor_project, product FROM {SCHEMA}.threat_intel_kev WHERE removed_at IS NULL")}
    epss = {r["cve_id"] for r in q(f"SELECT DISTINCT cve_id FROM {SCHEMA}.threat_intel_epss")}
    app: dict[str, list[dict[str, Any]]] = {}
    for r in q(f"SELECT * FROM {SCHEMA}.threat_intel_applicability"):
        app.setdefault(r["cve_id"], []).append({"vendor": r["cpe_vendor"], "product": r["cpe_product"], "exact_version": r["exact_version"],
                                                "versionStartIncluding": r["version_start_including"], "versionStartExcluding": r["version_start_excluding"],
                                                "versionEndIncluding": r["version_end_including"], "versionEndExcluding": r["version_end_excluding"]})
    ts = now()
    rows = []
    for p in pairs:
        cve, comp = p["cve_id"], p["component"]
        k, has_epss, matches, prod = kev.get(cve), cve in epss, app.get(cve) or [], inv.get(comp)
        row = {"cve_id": cve, "component": comp, "vendor": prod and prod["vendor"], "product": prod and prod["product"],
               "installed_version": prod and prod["version"], "kev_listed": k is not None, "epss_available": has_epss,
               "affected_versions": None, "evaluated_at": ts}
        if not k and not has_epss:
            status, reason = "no_intel", f"{cve} is not in CISA KEV and has no EPSS score."
        elif prod is None:
            status, reason = "unmapped_component", f"Component '{comp}' has no product and version in the software inventory."
        elif not matches:
            status, reason = "version_unverified", (f"NVD lists no affected products and versions for {cve}, so it cannot be confirmed "
                                                    f"that {prod['product']} {prod['version']} is affected.")
        else:
            same = [m for m in matches if m["vendor"] == prod["cpe_vendor"] and m["product"] == prod["cpe_product"]]
            if not same:
                listed = sorted({f"{m['vendor']}:{m['product']}" for m in matches})
                kev_prod = f" (KEV: {k['vendor_project']} {k['product']})" if k else ""
                status, reason = "product_mismatch", (f"{cve} affects {', '.join(listed[:4])}{' and others' if len(listed) > 4 else ''}{kev_prod}, "
                                                      f"not {prod['product']} ({prod['cpe_vendor']}:{prod['cpe_product']}).")
            else:
                hit = next((m for m in same if in_range(prod["version"], m)), None)
                row["affected_versions"] = "; ".join(sorted({describe(m) for m in same}))[:500]
                if hit is None:
                    status, reason = "version_not_affected", (f"{prod['product']} {prod['version']} is outside the affected versions of {cve} "
                                                              f"({row['affected_versions']}).")
                else:
                    status, reason = "mapped", f"{prod['product']} {prod['version']} is within the affected versions of {cve} ({describe(hit)})."
        rows.append({**row, "mapping_status": status, "mapping_reason": reason})
    conn.execute(text(f"DELETE FROM {SCHEMA}.threat_intel_mapping"))
    if rows:
        conn.execute(text(f"""INSERT INTO {SCHEMA}.threat_intel_mapping (cve_id, component, vendor, product, installed_version, kev_listed, epss_available,
            mapping_status, mapping_reason, affected_versions, evaluated_at) VALUES (:cve_id, :component, :vendor, :product, :installed_version,
            :kev_listed, :epss_available, :mapping_status, :mapping_reason, :affected_versions, :evaluated_at)"""), rows)
    return pd.Series([r["mapping_status"] for r in rows]).value_counts().to_dict() if rows else {}
