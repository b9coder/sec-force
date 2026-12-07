"""External Data Sources in the Admin API: listing, configuration (audited), Refresh Now (one at a time), sync history.
The feeds are replaced with httpx.MockTransport: no network."""
import threading
import time

import httpx
import pytest

pytestmark = pytest.mark.integration

ADMIN = {"X-SecForce-User": "admin-ann", "X-SecForce-Role": "admin"}
ANALYST = {"X-SecForce-User": "analyst-a", "X-SecForce-Role": "analyst"}
BASE = "/api/admin/external-sources"

def _catalog() -> dict:
    """The snapshot's KEV records as a live catalog: a full catalog, so the truncation guard accepts it."""
    from secforce_shared.threat_intel import feeds

    k = feeds.load_snapshot()["kev"]
    vulns = list(k["vulnerabilities"].values())
    return {"catalogVersion": "2026.12.05", "dateReleased": "2026-12-05T15:00:00.000Z", "count": len(vulns), "vulnerabilities": vulns}


@pytest.fixture()
def restore(database):
    """Put the sample intelligence and default configuration back after the test."""
    yield
    from sqlalchemy import create_engine, text

    from secforce_shared.threat_intel import ingest, sync

    e = create_engine(database)
    with e.begin() as c:
        c.execute(text("TRUNCATE secdata.threat_intel_kev, secdata.threat_intel_epss"))
        c.execute(text("DELETE FROM external_source_runs"))
        c.execute(text("DELETE FROM external_data_sources"))
    sync.seed_sources(e)
    e.dispose()
    ingest.ingest(database, mode="snapshot")


@pytest.fixture()
def feed(monkeypatch):
    """A KEV feed the test controls: `gate` holds each request until set."""
    from secforce_shared.threat_intel.sources import SyncContext

    catalog = _catalog()
    state = {"gate": threading.Event(), "calls": 0, "size": len(catalog["vulnerabilities"])}
    state["gate"].set()

    def handler(req):
        state["calls"] += 1
        state["gate"].wait(15)
        return httpx.Response(200, json=catalog)

    monkeypatch.setattr(SyncContext, "client", lambda self: httpx.Client(transport=httpx.MockTransport(handler)))
    return state


def test_sources_are_listed_with_status_schedule_and_counts(client):
    r = client.get(BASE)
    assert r.status_code == 200
    by = {s["key"]: s for s in r.json()}
    assert set(by) >= {"cisa_kev", "first_epss"}
    kev, epss = by["cisa_kev"], by["first_epss"]
    for s in (kev, epss):
        for k in ("name", "description", "provider", "url", "data_elements", "interval_hours", "run_at", "last_success_at", "last_attempt_at",
                  "next_run_at", "status", "last_counts", "last_error", "records", "last_run"):
            assert k in s
        assert s["status"] in ("active", "syncing", "failed", "disabled")
    assert kev["url"].startswith("https://www.cisa.gov/") and epss["url"].startswith("https://api.first.org/")
    assert kev["interval_hours"] == 24 and epss["run_at"] == "14:30"
    assert kev["records"] > 0 and kev["last_run"]["mode"] == "snapshot"


def test_configuration_changes_are_validated_and_audited(client, restore):
    assert client.patch(f"{BASE}/first_epss", json={"interval_hours": 12}, headers=ANALYST).status_code == 403
    assert client.patch(f"{BASE}/first_epss", json={"run_at": "25:00"}, headers=ADMIN).status_code == 422
    assert client.patch(f"{BASE}/first_epss", json={"interval_hours": 0}, headers=ADMIN).status_code == 422

    r = client.patch(f"{BASE}/first_epss", json={"interval_hours": 12, "run_at": "02:15"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["interval_hours"] == 12 and s["run_at"] == "02:15" and s["updated_by"] == "admin-ann"
    assert s["next_run_at"][11:16] in ("02:15", "14:15")

    r = client.patch(f"{BASE}/first_epss", json={"enabled": False}, headers=ADMIN)
    assert r.json()["status"] == "disabled" and r.json()["next_run_at"] is None
    assert client.post(f"{BASE}/first_epss/refresh", headers=ADMIN).status_code == 409, "a disabled source is not refreshed"
    assert client.patch(f"{BASE}/first_epss", json={"enabled": True}, headers=ADMIN).json()["status"] == "active"

    audit = client.get(f"{BASE}/audit", params={"key": "first_epss"}).json()
    changes = [a["details"]["changes"] for a in audit if a["action"] == "update_config"]
    assert {"enabled": {"from": True, "to": False}} in changes
    assert any(c.get("interval_hours") == {"from": 24, "to": 12} for c in changes)
    assert all(a["actor"] == "admin-ann" for a in audit)


def test_refresh_now_runs_once_and_reports_counts(client, feed, restore):
    assert client.post(f"{BASE}/cisa_kev/refresh", headers=ANALYST).status_code == 403
    feed["gate"].clear()
    r = client.post(f"{BASE}/cisa_kev/refresh", headers=ADMIN)
    assert r.status_code == 202, r.text
    run_id = r.json()["run_id"]
    assert client.get(f"{BASE}/cisa_kev").json()["status"] == "syncing"
    second = client.post(f"{BASE}/cisa_kev/refresh", headers=ADMIN)
    assert second.status_code == 409 and "already in progress" in second.json()["detail"]
    feed["gate"].set()

    for _ in range(100):
        run = client.get(f"{BASE}/cisa_kev/runs/{run_id}").json()
        if run["status"] != "running":
            break
        time.sleep(0.1)
    assert run["status"] == "succeeded" and run["trigger"] == "manual" and run["triggered_by"] == "admin-ann"
    assert run["retrieved"] == feed["size"] and run["duration_ms"] is not None and run["finished_at"]
    assert run["inserted"] + run["updated"] + run["unchanged"] == feed["size"] and run["inserted"] == 0, "already loaded: no duplicates"
    assert feed["calls"] == 1

    s = client.get(f"{BASE}/cisa_kev").json()
    assert s["status"] == "active" and s["source_version"] == "2026.12.05" and s["last_run"]["id"] == run_id
    history = client.get(f"{BASE}/cisa_kev/runs").json()
    assert history[0]["id"] == run_id and any(h["trigger"] == "snapshot" for h in history)
    assert any(a["action"] == "manual_refresh" and a["details"]["run_id"] == run_id for a in client.get(f"{BASE}/audit").json())
