"""External Data Sources: the sync workflow behind scheduled runs and Refresh Now (CISA KEV, FIRST EPSS).

The feeds are replaced by httpx.MockTransport, so these tests never reach the network."""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

pytestmark = pytest.mark.integration

INVENTORY_CVE = "CVE-2022-22965"  # Spring4Shell: present in the sample inventory


@pytest.fixture()
def eng(database):
    from secforce_shared.threat_intel import ingest, store, sync

    e = create_engine(database)

    def reset():
        with e.begin() as c:
            store.ensure_schema(c)
            c.execute(text("TRUNCATE secdata.threat_intel_kev, secdata.threat_intel_epss"))
            c.execute(text("DELETE FROM external_source_runs"))
            c.execute(text("DELETE FROM external_data_sources"))
        sync.seed_sources(e)

    reset()
    yield e
    reset()
    ingest.ingest(database, mode="snapshot")  # leave the sample intelligence as other tests expect it
    e.dispose()


def kev_catalog(version: str, records: list[tuple[str, str]]) -> dict:
    return {"catalogVersion": version, "dateReleased": "2026-12-04T15:00:00.000Z", "count": len(records),
            "vulnerabilities": [{"cveID": c, "vendorProject": "Vendor", "product": "Product", "vulnerabilityName": name,
                                 "dateAdded": "2024-01-10", "shortDescription": name, "requiredAction": "Apply updates.",
                                 "dueDate": "2024-01-31", "knownRansomwareCampaignUse": "Unknown", "notes": "", "cwes": ["CWE-94"]}
                                for c, name in records]}


def client_for(handler):
    return lambda: httpx.Client(transport=httpx.MockTransport(handler))


def kev_handler(payload, calls=None):
    def h(request: httpx.Request):
        if calls is not None:
            calls.append(request)
        return httpx.Response(200, json=payload)
    return h


def epss_handler(day: str, calls: list | None = None, fail_after: int | None = None):
    """Answers like api.first.org: one row per requested CVE, on `day` (or on the `date` asked for)."""
    def h(request: httpx.Request):
        if calls is not None:
            calls.append(request)
            if fail_after is not None and len(calls) > fail_after:
                return httpx.Response(503, text="unavailable")
        q = request.url.params
        d = q.get("date") or day
        rows = []
        for i, cve in enumerate(q.get("cve", "").split(",")):
            row = {"cve": cve, "epss": f"{0.01 + i / 1000:.5f}", "percentile": "0.50000", "date": d}
            if q.get("scope") == "time-series":
                prev = (datetime.fromisoformat(d) - timedelta(days=1)).date().isoformat()
                row["time-series"] = [{"epss": "0.00900", "percentile": "0.40000", "date": prev}]
            rows.append(row)
        return httpx.Response(200, json={"status": "OK", "status-code": 200, "total": len(rows), "data": rows})
    return h


def kev_rows(e):
    with e.connect() as c:
        return {r[0]: r for r in c.execute(text("SELECT cve_id, vulnerability_name, removed_at, run_id FROM secdata.threat_intel_kev"))}


def source(e, key):
    from secforce_shared.models import ExternalDataSource

    with Session(e) as db:
        return db.get(ExternalDataSource, key)


# ----------------------------------------------------------------------------- ingestion and duplicates
def test_kev_sync_inserts_updates_and_never_duplicates(eng):
    from secforce_shared.threat_intel.sync import run_sync

    v1 = kev_catalog("2026.12.01", [(INVENTORY_CVE, "Spring4Shell"), ("CVE-2021-44228", "Log4Shell"), ("CVE-2014-0160", "Heartbleed")])
    r1 = run_sync(eng, "cisa_kev", trigger="manual", actor="tester", client_factory=client_for(kev_handler(v1)))
    assert r1["status"] == "succeeded" and (r1["inserted"], r1["updated"], r1["unchanged"]) == (3, 0, 0)
    assert r1["trigger"] == "manual" and r1["triggered_by"] == "tester" and r1["retrieved"] == 3

    r2 = run_sync(eng, "cisa_kev", client_factory=client_for(kev_handler(v1)))
    assert (r2["inserted"], r2["updated"], r2["unchanged"]) == (0, 0, 3)
    assert len(kev_rows(eng)) == 3, "a repeated sync adds no duplicate"

    v2 = kev_catalog("2026.12.02", [(INVENTORY_CVE, "Spring4Shell (renamed)"), ("CVE-2021-44228", "Log4Shell"), ("CVE-2024-1086", "Linux nf_tables")])
    r3 = run_sync(eng, "cisa_kev", client_factory=client_for(kev_handler(v2)))
    assert (r3["inserted"], r3["updated"], r3["unchanged"], r3["removed"]) == (1, 1, 1, 1)
    rows = kev_rows(eng)
    assert rows[INVENTORY_CVE][1] == "Spring4Shell (renamed)" and rows["CVE-2014-0160"][2] is not None, "dropped from the catalog: kept, marked removed"

    src = source(eng, "cisa_kev")
    assert src.status == "active" and src.source_version == "2026.12.02" and src.last_success_at and src.last_error is None
    assert src.last_counts["inserted"] == 1 and src.next_run_at > src.last_success_at
    with eng.connect() as c:
        pub = c.execute(text("SELECT * FROM secdata.threat_intel_sources WHERE source = 'cisa_kev'")).mappings().one()
        assert pub["status"] == "active" and pub["mode"] == "live" and pub["catalog_version"] == "2026.12.02" and pub["record_count"] == 3
        m = c.execute(text("SELECT kev_listed FROM secdata.threat_intel_mapping WHERE cve_id = :c"), {"c": INVENTORY_CVE}).scalar()
        assert m is True, "the CVE-to-product mapping is recomputed after each sync"


def test_epss_history_is_kept_across_daily_syncs(eng):
    from secforce_shared.threat_intel.sync import run_sync

    calls: list = []
    r1 = run_sync(eng, "first_epss", client_factory=client_for(epss_handler("2026-12-05", calls)))
    assert r1["status"] == "succeeded" and r1["mode"] == "full" and r1["inserted"] > 0
    assert any(c.url.params.get("scope") == "time-series" for c in calls) and any(c.url.params.get("date") for c in calls), \
        "the first (full) sync reads the 30-day series and earlier points"

    calls.clear()
    r2 = run_sync(eng, "first_epss", client_factory=client_for(epss_handler("2026-12-06", calls)))
    assert r2["status"] == "succeeded" and r2["mode"] == "incremental"
    assert not any(c.url.params.get("scope") for c in calls), "incremental: latest scores only"
    with eng.connect() as c:
        dates = {str(r[0]) for r in c.execute(text("SELECT score_date FROM secdata.threat_intel_epss WHERE cve_id = :c"), {"c": INVENTORY_CVE})}
        dup = c.execute(text("SELECT count(*) FROM (SELECT cve_id, score_date FROM secdata.threat_intel_epss GROUP BY 1, 2 HAVING count(*) > 1) d")).scalar()
    assert {"2026-12-04", "2026-12-05", "2026-12-06"} <= dates, "earlier days are kept, not overwritten"
    assert dup == 0
    assert source(eng, "first_epss").source_version == "2026-12-06"

    r3 = run_sync(eng, "first_epss", client_factory=client_for(epss_handler("2026-12-06")))
    assert r3["inserted"] == 0 and r3["unchanged"] > 0, "a re-run of the same day inserts nothing"


# ----------------------------------------------------------------------------- failures and retries
def test_failed_sync_keeps_the_last_good_dataset(eng):
    from secforce_shared.threat_intel.sync import run_sync

    good = kev_catalog("2026.12.01", [(INVENTORY_CVE, "Spring4Shell"), ("CVE-2021-44228", "Log4Shell")])
    run_sync(eng, "cisa_kev", client_factory=client_for(kev_handler(good)))
    before, ok_at = kev_rows(eng), source(eng, "cisa_kev").last_success_at

    calls: list = []
    down = lambda req: (calls.append(req), httpx.Response(503, text="down"))[1]  # noqa: E731
    r = run_sync(eng, "cisa_kev", trigger="manual", client_factory=client_for(down), sleep=lambda s: None)
    assert r["status"] == "failed" and "503" in r["error"] and r["attempts"] == len(calls) == 4
    assert any("retry" in x["message"] for x in r["logs"])
    assert kev_rows(eng) == before
    src = source(eng, "cisa_kev")
    assert src.status == "failed" and src.last_success_at == ok_at and "503" in src.last_error
    with eng.connect() as c:
        pub = c.execute(text("SELECT status, last_error, fetched_at, catalog_version FROM secdata.threat_intel_sources WHERE source = 'cisa_kev'")).mappings().one()
    assert pub["status"] == "failed" and pub["last_error"] and pub["catalog_version"] == "2026.12.01" and pub["fetched_at"] is not None

    # a truncated catalog is refused instead of marking most of the catalog removed
    truncated = kev_catalog("2026.12.02", [(INVENTORY_CVE, "Spring4Shell")])
    r = run_sync(eng, "cisa_kev", client_factory=client_for(kev_handler(truncated)))
    assert r["status"] == "failed" and "truncated" in r["error"] and kev_rows(eng) == before

    bad = {"catalogVersion": "x", "dateReleased": "2026-12-04", "vulnerabilities": "nope"}
    assert run_sync(eng, "cisa_kev", client_factory=client_for(kev_handler(bad)))["status"] == "failed"
    assert kev_rows(eng) == before

    r = run_sync(eng, "cisa_kev", client_factory=client_for(kev_handler(good)))
    assert r["status"] == "succeeded" and source(eng, "cisa_kev").status == "active" and source(eng, "cisa_kev").last_error is None


def test_rate_limits_are_retried_and_counted(eng):
    from secforce_shared.threat_intel.sync import run_sync

    good = kev_catalog("2026.12.01", [(INVENTORY_CVE, "Spring4Shell")])
    calls: list = []
    waits: list = []

    def flaky(req):
        calls.append(req)
        if len(calls) <= 2:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json=good)

    r = run_sync(eng, "cisa_kev", client_factory=client_for(flaky), sleep=waits.append)
    assert r["status"] == "succeeded" and r["attempts"] == 3 and waits == [7.0, 7.0]


def test_partial_epss_failure_writes_nothing(eng):
    from secforce_shared.threat_intel.sync import run_sync

    calls: list = []
    r = run_sync(eng, "first_epss", client_factory=client_for(epss_handler("2026-12-06", calls, fail_after=2)), sleep=lambda s: None)
    assert r["status"] == "failed" and len(calls) > 2
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM secdata.threat_intel_epss")).scalar() == 0, "batches read before the failure are not written"


# ----------------------------------------------------------------------------- concurrency
def test_concurrent_refreshes_of_one_source_are_refused(eng):
    from secforce_shared.threat_intel import sync

    gate, entered = threading.Event(), threading.Event()
    good = kev_catalog("2026.12.01", [(INVENTORY_CVE, "Spring4Shell")])

    def slow(req):
        entered.set()
        gate.wait(10)
        return httpx.Response(200, json=good)

    out: dict = {}
    t = threading.Thread(target=lambda: out.update(r=sync.run_sync(eng, "cisa_kev", client_factory=client_for(slow))))
    t.start()
    assert entered.wait(10)
    assert sync.is_running(eng, "cisa_kev") and source(eng, "cisa_kev").status == "syncing"
    with pytest.raises(sync.AlreadyRunning):
        sync.run_sync(eng, "cisa_kev", trigger="manual", client_factory=client_for(kev_handler(good)))
    assert not sync.is_running(eng, "first_epss"), "the lock is per source"
    gate.set()
    t.join(10)
    assert out["r"]["status"] == "succeeded" and not sync.is_running(eng, "cisa_kev")
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM external_source_runs WHERE source_key = 'cisa_kev'")).scalar() == 1


def test_interrupted_runs_are_closed_as_failed(eng):
    from secforce_shared.models import ExternalSourceRun
    from secforce_shared.threat_intel import sync

    with Session(eng) as db:
        db.add(ExternalSourceRun(source_key="cisa_kev", trigger="scheduled", mode="full", status="running", started_at=sync.utcnow()))
        db.commit()
    assert sync.recover_interrupted(eng) == 1
    with Session(eng) as db:
        r = db.query(ExternalSourceRun).filter_by(source_key="cisa_kev").one()
        assert r.status == "failed" and "Interrupted" in r.error


# ----------------------------------------------------------------------------- schedule and snapshot
def test_next_run_is_anchored_at_the_configured_time():
    from secforce_shared.models import ExternalDataSource
    from secforce_shared.threat_intel.sync import next_run

    src = ExternalDataSource(key="x", name="x", enabled=True, interval_hours=24, run_at="14:30")
    at = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
    assert next_run(src, at) == datetime(2026, 12, 7, 14, 30, tzinfo=timezone.utc)
    assert next_run(src, datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)) == datetime(2026, 12, 8, 14, 30, tzinfo=timezone.utc)
    src.interval_hours = 6
    assert next_run(src, datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)) == datetime(2026, 12, 7, 20, 30, tzinfo=timezone.utc)
    src.enabled = False
    assert next_run(src, at) is None


def test_snapshot_loads_through_the_same_workflow(eng):
    from secforce_shared.threat_intel import feeds
    from secforce_shared.threat_intel.sync import run_sync

    snap = feeds.load_snapshot()
    r = run_sync(eng, "cisa_kev", trigger="snapshot", actor="bootstrap", snapshot=snap)
    assert r["status"] == "succeeded" and r["mode"] == "snapshot" and r["inserted"] >= 5
    with eng.connect() as c:
        pub = c.execute(text("SELECT mode, fetched_at FROM secdata.threat_intel_sources WHERE source = 'cisa_kev'")).mappings().one()
    assert pub["mode"] == "snapshot" and pub["fetched_at"].date().isoformat() == snap["kev"]["fetched_at"][:10], \
        "freshness is the snapshot's fetch time, not the load time"
