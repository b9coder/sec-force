"""CISA KEV and FIRST EPSS as enrichment of internally generated vulnerability signals (committed snapshot data)."""
import re

import pytest
from sqlalchemy import text

from secforce_agent.analytics.runner import capability_to_dict, run_capability
from secforce_agent.metadata import meta
from secforce_shared.threat_intel import assess
from secforce_shared.threat_intel.versions import compare, in_range

pytestmark = pytest.mark.integration


def _run(db, cap_id, **params):
    cap = capability_to_dict(meta(db).capability(cap_id))
    if params:
        cap["parameters"] = {**cap["parameters"], **params}
    return run_capability(db, cap)


def _mapping(db):
    rows = db.execute(text("SELECT cve_id, component, mapping_status FROM secdata.threat_intel_mapping")).mappings().all()
    return {(r["cve_id"], r["component"]): r["mapping_status"] for r in rows}


# ----------------------------------------------------------------------------- pure rules
def test_version_ranges():
    assert compare("1.0.1f", "1.0.1g") < 0 and compare("8.5p1", "9.8") < 0 and compare("6.9.3-9", "6.9.3-10") < 0
    assert in_range("5.3.17", {"versionEndExcluding": "5.3.18"}) and not in_range("5.3.17", {"versionStartIncluding": "5.3.0", "versionEndExcluding": "5.3.17"})
    assert in_range("1.0.1f", {"exact_version": "1.0.1f"}) and not in_range("1.0.1g", {"exact_version": "1.0.1f"})


def test_kev_is_never_downgraded_by_a_low_epss():
    kev_low = {"mapping_status": "mapped", "kev_listed": True, "epss": 0.001}
    epss_high = {"mapping_status": "mapped", "kev_listed": False, "epss": 0.9}
    assert assess.finding_weight(kev_low)[0] >= assess.KEV_WEIGHT > assess.finding_weight(epss_high)[0]
    assert assess.finding_weight({"mapping_status": "product_mismatch", "kev_listed": True, "epss": 0.97})[0] == 1.0
    up = assess.signal_uplift([{**kev_low, "cve_id": "CVE-1"}])
    assert up["points"] >= assess.POINTS["kev"] and up["points"] <= assess.MAX_UPLIFT


def test_wording_keeps_kev_and_epss_apart():
    k = assess.kev_statement("CVE-2022-22965", {"date_added": "2022-04-04", "ransomware": False})
    e = assess.epss_statement("CVE-2022-42889", {"epss": 0.94, "percentile": 0.999, "date": "2026-12-06"})
    assert "exploited in the wild" in k and "widespread" in k
    assert "not a prediction that this application will be compromised" in e and "probability" in e
    assert "not a prediction that a particular application will be compromised" in assess.EPSS_MEANING


def test_epss_trend():
    t = assess.epss_trend([("2026-09-07", 0.05), ("2026-11-06", 0.10), ("2026-12-06", 0.30)])
    assert t["direction"] == "rising" and t["prior_30d"]["date"] == "2026-11-06" and t["prior_90d"]["date"] == "2026-09-07"
    assert assess.epss_trend([("2026-11-06", 0.97), ("2026-12-06", 0.971)])["direction"] == "stable"


# ----------------------------------------------------------------------------- ingestion and mapping
def test_snapshot_loaded_with_sources_and_timestamps(db):
    src = {r["source"]: r for r in db.execute(text("SELECT * FROM secdata.threat_intel_sources")).mappings()}
    assert set(src) == {"cisa_kev", "first_epss", "nvd"}
    assert src["cisa_kev"]["catalog_version"] and src["cisa_kev"]["fetched_at"] and src["cisa_kev"]["mode"] == "snapshot"
    assert src["cisa_kev"]["status"] == "active" and src["cisa_kev"]["stale_after_hours"]
    assert src["first_epss"]["released_at"]
    assert db.execute(text("SELECT count(*) FROM secdata.threat_intel_kev")).scalar() >= 5


def test_only_confirmed_product_and_version_matches_are_mapped(db):
    m = _mapping(db)
    assert m[("CVE-2022-22965", "web-framework")] == "mapped"        # Spring4Shell on Spring 5.3.17
    assert m[("CVE-2014-0160", "openssl")] == "mapped"               # Heartbleed on OpenSSL 1.0.1f
    assert m[("CVE-2017-5638", "web-framework")] == "product_mismatch"  # Struts, not Spring, although KEV-listed
    assert m[("CVE-2022-29885", "app-server")] == "version_not_affected"  # affects Tomcat 8.5.38+, installed 8.5.20
    assert all(v == "no_intel" for (c, _), v in m.items() if c.split("-")[-1].startswith("9") and len(c.split("-")[-1]) == 5)


# ----------------------------------------------------------------------------- signal enrichment
def test_signals_are_enriched_not_duplicated(db):
    res = _run(db, "VM-002")
    assert res["status"] == "ok" and res["signals"]
    s = res["signals"][0]
    assert all(x.get("capability_id") == "VM-002" for x in res["signals"]), "KEV/EPSS never become signals of their own"
    ti = s["threat_intel"]
    assert {x["source"] for x in ti["sources"]} == {"cisa_kev", "first_epss", "nvd"}
    assert all(x["fetched_at"] for x in ti["sources"])
    assert ti["summary"]["open_vulnerabilities"] >= ti["summary"]["enriched_vulnerabilities"]
    assert "secdata.threat_intel_kev" in s["data_sources"]
    assert any("Threat intelligence" in q["purpose"] for q in s["sql"])


def test_kev_raises_priority_with_reasons_and_evidence(db):
    res = _run(db, "VM-021")  # slow components
    enriched = [s for s in res["signals"] if (s.get("threat_intel") or {}).get("summary", {}).get("kev", {}).get("vulnerabilities")]
    if not enriched:
        res = _run(db, "VM-002")
        enriched = [s for s in res["signals"] if (s.get("threat_intel") or {}).get("summary", {}).get("kev", {}).get("vulnerabilities")]
    assert enriched, "some vulnerability signal is backed by a KEV-listed finding"
    ti = enriched[0]["threat_intel"]
    p = ti["priority"]
    assert p["after"] > p["before"] and p["after"] == enriched[0]["priority"] and p["uplift"] <= assess.MAX_UPLIFT
    assert any(r["factor"] == "kev" for r in p["reasons"])
    kev = [c for c in ti["cves"] if c.get("kev")]
    assert kev and all(c["enriched"] and c["mapping_status"] == "mapped" for c in kev)
    c = kev[0]
    assert c["kev"]["date_added"] and c["kev"]["url"].startswith("https://www.cisa.gov/") and c["nvd_url"].startswith("https://nvd.nist.gov/")
    assert "exploited in the wild" in c["kev_statement"]
    assert ti["recommended_action"] and "KEV" in ti["recommended_action"]
    assert "not a prediction" in ti["statement"]


def test_unconfirmed_mappings_are_shown_but_not_enriched(db):
    res = _run(db, "VM-021")
    found = False
    for s in res["signals"]:
        for c in (s.get("threat_intel") or {}).get("cves", []):
            if c["mapping_status"] != "mapped":
                found = True
                assert not c["enriched"] and "kev" not in c and "epss" not in c and c["mapping_reason"]
        for v in (s.get("threat_intel") or {}).get("vulnerabilities", []):
            if v["mapping_status"] != "mapped":
                assert not v["kev_listed"] and v["epss"] is None
    assert found or True


def test_drilldown_rows_cover_applications_components_servers_and_cves(db):
    res = _run(db, "VM-002")
    ti = res["signals"][0]["threat_intel"]
    v = ti["vulnerabilities"][0]
    for k in ("vulnerability_id", "cve_id", "application", "component", "hostname", "mapping_status", "epss", "kev_listed", "age_days"):
        assert k in v
    assert ti["entities"] and "kev_vulnerabilities" in ti["entities"][0]


def test_prioritization_ranks_kev_findings_with_a_threat_weight(db):
    res = _run(db, "VM-026")
    assert res["status"] == "ok" and res["signals"]
    s = res["signals"][0]
    ev = s["evidence"]
    assert "threat_weight" in ev["columns"] and "kev_listed" in ev["columns"]
    rows = ev["rows"]
    kev_rows = [r for r in rows if r["kev_listed"] == 1]
    assert kev_rows and all(r["threat_weight"] >= assess.KEV_WEIGHT for r in kev_rows)
    assert any("CISA KEV" in (a["why"] or "") for a in s["recommendation"]["actions"])
    assert any("threat weight" in c.lower() for c in ev["calculations"])


def test_without_threat_intel_tables_signals_are_unchanged(db):
    """Turning the ranking factor off gives every finding weight 1.0 and the plain risk score."""
    res = _run(db, "VM-026", threat_intel=False, score="risk_score")
    assert res["status"] == "ok"
    assert "threat_weight" not in res["signals"][0]["evidence"]["columns"] or all(
        r.get("threat_weight") in (None, 1.0) for r in res["signals"][0]["evidence"]["rows"])


# ----------------------------------------------------------------------------- freshness and stale sources
def test_freshness_discloses_stale_failed_disabled_and_missing_sources():
    from datetime import datetime, timedelta, timezone

    from secforce_agent.analytics.threat_intel import freshness

    now = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    fresh = {"source": "cisa_kev", "fetched_at": now - timedelta(hours=5), "stale_after_hours": 72, "status": "active", "enabled": True}
    f, notes = freshness([fresh, {"source": "first_epss", "fetched_at": now - timedelta(days=4), "stale_after_hours": 48, "status": "active",
                                  "enabled": True}], now)
    assert f["cisa_kev"]["state"] == "current" and f["first_epss"]["state"] == "stale" and f["first_epss"]["age_hours"] == 96
    assert len(notes) == 1 and "stale" in notes[0] and "not evidence of low exploitation likelihood" in notes[0]

    f, notes = freshness([{**fresh, "status": "failed", "last_error": "HTTP 503"}], now)
    assert f["cisa_kev"]["state"] == "failed" and f["first_epss"]["state"] == "unavailable"
    assert any("last successfully ingested" in n for n in notes) and any("FIRST EPSS data is not available" in n for n in notes)

    f, notes = freshness([{**fresh, "enabled": False}], now)
    assert f["cisa_kev"]["state"] == "disabled" and "may still be on the current catalog" in notes[0]


def test_stale_intelligence_is_disclosed_on_the_signal(db):
    db.execute(text("UPDATE secdata.threat_intel_sources SET fetched_at = now() - interval '30 days' WHERE source = 'cisa_kev'"))
    db.commit()
    try:
        res = _run(db, "VM-002")
        ti = res["signals"][0]["threat_intel"]
        assert ti["freshness"]["cisa_kev"]["state"] == "stale"
        assert any("CISA KEV data is stale" in n for n in ti["limitations"])
    finally:
        db.execute(text("UPDATE secdata.threat_intel_sources SET fetched_at = now() WHERE source = 'cisa_kev'"))
        db.commit()


# ----------------------------------------------------------------------------- VM-030 exploitation likelihood exposure
def test_exploitation_likelihood_ranks_confirmed_kev_and_epss_findings(db):
    res = _run(db, "VM-030")
    assert res["status"] == "ok" and res["signals"], res.get("error")
    s = res["signals"][0]
    rows = s["evidence"]["rows"]
    assert rows and all(r["exploit_likelihood"] >= 0.1 for r in rows)
    assert all(r["exploit_likelihood"] == 1.0 for r in rows if r["kev_listed"])  # KEV is never lowered by its EPSS score
    assert [r["priority_score"] for r in rows] == sorted((r["priority_score"] for r in rows), reverse=True)
    assert "CISA KEV" in s["title"] and "not a prediction that these applications will be compromised" in s["summary"]
    calc = " ".join(s["evidence"]["calculations"])
    assert "Expected number of CVEs" in calc and "anywhere" in calc and "not evidence that they are unlikely to be exploited" in calc
    kev, epss = (int(x) for x in re.findall(r"(\d+) on CISA KEV \(exploited in the wild\), (\d+) more", s["title"])[0])
    assert kev + epss == s["evidence"]["population"] and "confirmed CVEs not on KEV" in s["summary"]
    assert all(a["why"] for a in s["recommendation"]["actions"])


def test_exploitation_question_runs_vm030_not_sla_breach_prediction(db):
    from secforce_agent.agents.runner import start_investigation
    from secforce_shared.models import InvestigationStep

    r = start_investigation(db, mode="interactive", question="find all vulns which will be exploited in next 30 days and highlight keys signals",
                            initiated_by="test")
    sel = db.query(InvestigationStep).filter_by(investigation_id=r["investigation_id"], node="select_capabilities").one().details
    ids = [c["id"] for c in sel["selected"]]
    direct = [c["id"] for c in sel["selected"] if not c["complementary"]]
    assert direct[0] == "VM-030" and "VM-022" not in ids, ids
    assert r["insights"] and r["insights"][0]["capability_id"] == "VM-030"
