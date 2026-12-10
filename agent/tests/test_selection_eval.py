"""Capability picking: the model's picks with confidence and reasons, "nothing fits", the richer catalog, and the selection cases."""
import pytest

from secforce_agent.agents.llm import CapabilityPick, LLMClient, Understanding, catalog_text, settle

CAT = {"VM-001", "VM-022", "VM-030"}


def _u(picks, fit="fits", missing=""):
    return Understanding(intent="question", capability_picks=[CapabilityPick(id=i, confidence=c, why="w") for i, c in picks],
                         catalog_fit=fit, missing_capability=missing)


def test_picks_keep_order_and_drop_low_confidence_and_unknown_ids():
    u = settle(_u([("VM-030", "high"), ("VM-999", "high"), ("VM-022", "low"), ("VM-001", "medium")]), CAT)
    assert u.capability_ids == ["VM-030", "VM-001"] and u.catalog_fit == "fits"
    assert {a["id"]: a["reason"][:3] for a in u.set_aside_picks} == {"VM-999": "not", "VM-022": "low"}


def test_nothing_fits_leaves_no_capability():
    u = settle(_u([("VM-022", "medium")], fit="none", missing="exploitation likelihood"), CAT)
    assert u.capability_ids == [] and u.catalog_fit == "none" and u.set_aside_picks[0]["id"] == "VM-022"
    u = settle(_u([("VM-022", "low")]), CAT)  # only low-confidence picks: nothing fits either
    assert u.capability_ids == [] and u.catalog_fit == "none"


def test_ids_without_picks_still_work():
    u = settle(Understanding(intent="question", capability_ids=["VM-001", "VM-404"]), CAT)
    assert u.capability_ids == ["VM-001"]


def test_the_model_sees_perspective_questions_and_limits_but_not_derived_fields():
    text = catalog_text([{"id": "VM-030", "domain": "vulnerability", "name": "Exploitation", "analytics_type": "predictive", "dimensions": ["cve"],
                          "description": "d", "business_questions": ["Which will be exploited?"], "example_questions": ["Exploited soon?"],
                          "limitations": ["EPSS is not a prediction for one application."]}])
    assert "(predictive; results per cve)" in text and "Answers: Which will be exploited? | Exploited soon?" in text and "Limits: EPSS" in text
    props = Understanding.model_json_schema()["properties"]
    assert {"capability_picks", "catalog_fit", "missing_capability"} <= set(props) and "capability_ids" not in props


# ----------------------------------------------------------------------------- with the database


@pytest.mark.integration
def test_selection_cases_pass_with_keyword_rules(db):
    from secforce_agent.agents import selection_eval

    ev = selection_eval.evaluate(db, llm="off")
    assert ev["cases"] >= 30 and ev["scored"] >= 25
    assert ev["passed"] == ev["scored"], selection_eval.report(ev)


@pytest.mark.integration
def test_when_nothing_fits_the_question_gets_no_capability_and_a_gap_is_recorded(db, monkeypatch):
    from secforce_agent.agents.runner import start_investigation
    from secforce_shared.models import CapabilityGap, InvestigationStep

    def understand(self, question, domains, capabilities, entities):
        u = Understanding(intent="question", domains=["vulnerability"], primary_domain="vulnerability",
                          capability_picks=[CapabilityPick(id="VM-022", confidence="low", why="same data, but it predicts SLA breaches")],
                          catalog_fit="none", missing_capability="average CVSS score per business unit", reasoning="an aggregate")
        return settle(u, {c["id"] for c in capabilities})

    monkeypatch.setattr(LLMClient, "understand", understand)
    q = "What is the average CVSS score of open vulnerabilities in each business unit, as a selection test?"
    r = start_investigation(db, mode="interactive", question=q, initiated_by="test")
    steps = {s.node: s for s in db.query(InvestigationStep).filter_by(investigation_id=r["investigation_id"])}
    assert steps["understand"].details["catalog_fit"] == "none"
    assert steps["understand"].details["capability_picks"][0]["why"].startswith("same data")
    assert not [c for c in r["capabilities"] if not c.get("complementary")]
    assert "No catalog capability answers this question" in steps["select_capabilities"].summary
    gap = db.query(CapabilityGap).filter_by(question=q).one()
    assert gap.resolution == "general_purpose_path" and gap.missing["needed_capability"] == "average CVSS score per business unit"
    assert gap.missing["considered"][0]["id"] == "VM-022"


@pytest.mark.integration
def test_picks_carry_their_reason_into_the_trail(db, monkeypatch):
    from secforce_agent.agents.runner import start_investigation
    from secforce_shared.models import InvestigationStep

    def understand(self, question, domains, capabilities, entities):
        u = Understanding(intent="question", domains=["vulnerability"], primary_domain="vulnerability",
                          capability_picks=[CapabilityPick(id="VM-030", confidence="high", why="it ranks findings by KEV and EPSS")])
        return settle(u, {c["id"] for c in capabilities})

    monkeypatch.setattr(LLMClient, "understand", understand)
    r = start_investigation(db, mode="interactive", question="Which vulnerabilities are most likely to be exploited?", initiated_by="test")
    sel = db.query(InvestigationStep).filter_by(investigation_id=r["investigation_id"], node="select_capabilities").one().details
    top = sel["selected"][0]
    assert top["id"] == "VM-030" and "proposed with high confidence: it ranks findings by KEV and EPSS" in top["why"]
