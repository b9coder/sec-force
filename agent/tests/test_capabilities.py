"""Every catalogued capability runs end to end against the deterministic sample data."""
import pytest
from sqlalchemy import select

from secforce_agent.analytics.runner import capability_to_dict, run_capability
from secforce_agent.metadata import meta
from secforce_shared.models import Capability

pytestmark = pytest.mark.integration


def _run(db, cap_id):
    cap = meta(db).capability(cap_id)
    return run_capability(db, capability_to_dict(cap))


def test_catalog_has_52_capabilities(admin_db):
    caps = admin_db.scalars(select(Capability)).all()
    by_domain = {}
    for c in caps:
        by_domain[c.domain] = by_domain.get(c.domain, 0) + 1
    # 41 original capabilities + VM-D01 (posture deterioration diagnosis) + IAM-001 (privileged identity alert exposure)
    # + VM-022..VM-029 (predictive and prescriptive perspectives) + VM-030 (exploitation likelihood exposure, KEV and EPSS)
    assert by_domain == {"vulnerability": 31, "soc": 10, "third_party": 10, "iam": 1}


@pytest.mark.parametrize("cap_id", [f"VM-{i:03d}" for i in range(1, 31)] + [f"SOC-{i:03d}" for i in range(1, 11)] + [f"TPR-{i:03d}" for i in range(1, 11)] + ["IAM-001"])  # VM-D01 needs a subject: tests/test_intelligence.py
def test_capability_runs(db, cap_id):
    res = _run(db, cap_id)
    assert res["status"] in ("ok", "no_signal"), res.get("error")
    assert res["queries"], "a capability must execute governed queries"
    for q in res["queries"]:
        assert q["status"] == "ok", q
    for s in res["signals"]:
        assert s["evidence"]["rows"], f"{cap_id} signal without evidence"
        assert s["severity"] in ("critical", "high", "medium", "low")
        assert 0 <= s["confidence"] <= 1
        assert s["classification"] in ("confirmed", "potential", "hypothesis")
        assert s["sql"] and s["methodology"]


def _flagged_ids(res):
    return {e["id"] for s in res["signals"] for e in s["affected_entities"]}


def test_remediation_effectiveness_finds_injected_poor_performers(db):
    ids = _flagged_ids(_run(db, "VM-001"))
    assert {"APP013", "APP014", "APP015"} & ids


def test_component_remediation_lag_flags_slow_components(db):
    res = _run(db, "VM-021")
    assert res["status"] == "ok" and res["signals"]
    sig = res["signals"][0]
    rows = sig["evidence"]["rows"]
    assert {"component", "applications", "median_days_to_fix", "sla_breach_rate"} <= set(rows[0])
    flagged = _flagged_ids(res)
    assert flagged and flagged <= {r["component"] for r in rows}
    # the sample data's slowest components (median ~50-60 days to fix vs ~40 for the typical component)
    assert "auth-module" in flagged and "template-engine" not in flagged


def test_noisy_detection_rule_is_flagged(db):
    assert "DR017" in _flagged_ids(_run(db, "SOC-005"))


def test_mttd_shows_no_deterioration(db):
    # The generator injects no detection slowdown; a correct capability reports no signal.
    assert _run(db, "SOC-003")["signals"] == []
