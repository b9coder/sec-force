"""Predictive and prescriptive capabilities: validated predictions with uncertainty, recommendations with reasons."""
import pytest

from secforce_agent.analytics.runner import capability_to_dict, run_capability
from secforce_agent.metadata import meta

pytestmark = pytest.mark.integration

PREDICTIVE = ["VM-022", "VM-023", "VM-024", "VM-025"]
PRESCRIPTIVE = ["VM-026", "VM-027", "VM-028", "VM-029"]


def _run(db, cap_id):
    return run_capability(db, capability_to_dict(meta(db).capability(cap_id)))


def test_every_capability_has_an_analytical_perspective(db):
    caps = [c for c in meta(db).capabilities() if c.domain == "vulnerability"]
    types = {c.id: capability_to_dict(c)["analytics_type"] for c in caps}
    assert set(types.values()) == {"descriptive", "diagnostic", "predictive", "prescriptive"}
    assert all(types[c] == "predictive" for c in PREDICTIVE) and all(types[c] == "prescriptive" for c in PRESCRIPTIVE)
    assert types["VM-001"] == "descriptive" and types["VM-D01"] == "diagnostic"
    d = capability_to_dict(next(c for c in caps if c.id == "VM-022"))
    assert d["analytics_perspectives"][0] == "predictive"
    for key in ("business_questions", "history_requirements", "limitations", "confidence_requirements", "follow_ups", "methodology"):
        assert d[key], key


@pytest.mark.parametrize("cap_id", PREDICTIVE)
def test_predictions_are_backtested_and_carry_their_uncertainty(db, cap_id):
    res = _run(db, cap_id)
    assert res["status"] in ("ok", "no_signal"), res.get("error")
    for s in res["signals"]:
        p = s["prediction"]
        assert p["validated"] is True and p["backtest"]["passed"] is True
        assert p["horizon"] and p["interval_level"] == 0.8 and (p.get("method") or p.get("methods"))
        assert "interval" in p["uncertainty"]
        for it in p["items"]:
            assert it["low"] <= it["estimate"] <= it["high"]
        assert s["analytics_type"] == "predictive"
        assert not s["hypotheses"], "no language-model step in a predictive playbook"


def test_sla_breach_prediction_beats_the_base_rate(db):
    res = _run(db, "VM-022")
    assert res["status"] == "ok" and res["signals"]
    bt = res["signals"][0]["prediction"]["backtest"]
    assert bt["skill"] > 0 and bt["items"] >= 20 and bt["brier"] < bt["base_rate_brier"]


def test_a_failed_backtest_produces_no_prediction(db):
    cap = capability_to_dict(meta(db).capability("VM-023"))
    cap["parameters"] = {**cap["parameters"], "max_mape": 0.0001}
    res = run_capability(db, cap)
    assert res["status"] == "ok" and not res["signals"]
    assert res["message"].startswith("No validated prediction")
    assert res["values"]["prediction_validated"] is False


@pytest.mark.parametrize("cap_id", PRESCRIPTIVE)
def test_recommendations_explain_why_with_evidence_and_constraints(db, cap_id):
    res = _run(db, cap_id)
    assert res["status"] == "ok" and res["signals"], res.get("error")
    s = res["signals"][0]
    rec = s["recommendation"]
    assert rec["actions"] and rec["basis"]
    for a in rec["actions"]:
        assert a["action"] and a["why"] and a["evidence"]
    assert s["analytics_type"] == "prescriptive"
    assert not s["hypotheses"]


def test_prioritization_excludes_accepted_risks_and_states_blockers(db):
    res = _run(db, "VM-026")
    rows = res["signals"][0]["evidence"]["rows"]
    assert [r["rank"] for r in rows] == sorted(r["rank"] for r in rows)
    assert all(r["remediation_status"] for r in rows)
    sig = res["signals"][0]
    assert sig["recommendation"]["expected_impact"].startswith("The first")


# ------------------------------------------------------------------------------- agent: one agent, every perspective
from secforce_agent.agents import perspectives as persp  # noqa: E402
from secforce_agent.agents.runner import start_investigation  # noqa: E402
from secforce_shared.models import InvestigationStep  # noqa: E402


@pytest.mark.parametrize("question,expected", [
    ("Which applications are likely to miss SLAs in the next 30 days?", "predictive"),
    ("What should we fix first?", "prescriptive"),
    ("Why is the backlog of Policy Engine growing?", "diagnostic"),
    ("Which teams consistently miss remediation SLAs?", "descriptive"),
])
def test_the_question_names_its_perspective(question, expected):
    assert persp.asked_perspectives(question)[0] == expected


def _selection(db, r):
    return db.query(InvestigationStep).filter_by(investigation_id=r["investigation_id"], node="select_capabilities").one().details


def test_a_predictive_question_runs_the_predictive_capability_and_states_uncertainty(db):
    r = start_investigation(db, mode="interactive", question="Which applications are likely to miss SLAs in the next 30 days?", initiated_by="test")
    assert r["status"].startswith("completed")
    sel = _selection(db, r)
    assert sel["perspectives_asked"][0] == "predictive"
    direct = [c for c in sel["selected"] if not c["complementary"]]
    assert direct[0]["id"] == "VM-022"
    top = r["insights"][0]
    assert top["capability_id"] == "VM-022" and top["prediction"]["validated"]
    assert "interval" in r["narrative"].lower() or "backtest" in r["narrative"].lower()


def test_a_prescriptive_question_returns_reasons_and_constraints(db):
    r = start_investigation(db, mode="interactive", question="What should we fix first?", initiated_by="test")
    top = r["insights"][0]
    assert top["analytics_type"] == "prescriptive"
    assert all(a["why"] for a in top["recommendation"]["actions"])


def test_other_perspectives_are_surfaced_only_when_material_and_never_all_of_them(db):
    r = start_investigation(db, mode="interactive", question="Which teams consistently miss remediation SLAs?", initiated_by="test")
    sel = _selection(db, r)
    extra = [c for c in sel["selected"] if c["complementary"]]
    assert 0 < len(extra) <= 2 and len(sel["selected"]) <= 6
    assert {c["analytics_type"] for c in extra} <= {"diagnostic", "predictive", "prescriptive"}
    shown = [i for i in r["insights"] if i.get("complementary")]
    for s in shown:
        ok, _ = persp.material(s)
        assert ok
    # direct answers lead; complementary outcomes follow
    flags = [bool(i.get("complementary")) for i in r["insights"] if i["classification"] != "hypothesis"]
    assert flags == sorted(flags)
    dropped = db.query(InvestigationStep).filter_by(investigation_id=r["investigation_id"], node="validate_signals").one().details["dropped"]
    assert all("not material" in d["reason"] for d in dropped if "complementary" in d["reason"])


def test_a_hypothesis_is_never_material():
    ok, why = persp.material({"classification": "hypothesis", "confidence": 0.9, "severity": "high"})
    assert not ok and "hypothesis" in why
    ok, why = persp.material({"classification": "confirmed", "analytics_type": "predictive", "confidence": 0.9, "severity": "high", "prediction": {"validated": False}})
    assert not ok and "backtest" in why
