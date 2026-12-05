import pytest

from secforce_agent.agents.runner import resume_investigation, start_investigation
from secforce_shared.models import Insight, Investigation, InvestigationStep
from secforce_shared import settings_service

pytestmark = pytest.mark.integration


def test_interactive_question_runs_full_workflow(db):
    events = []
    r = start_investigation(db, mode="interactive", question="Which applications are not remediating vulnerabilities effectively?",
                            initiated_by="test", emit=lambda e, d: events.append(e))
    assert r["status"].startswith("completed")
    assert "VM-001" in [c["id"] for c in r["capabilities"]]
    assert {e["key"] for e in r["entities"]} >= {"application", "vulnerability"}
    assert r["insights"] and r["insights"][0]["classification"] == "confirmed"
    assert r["narrative"]
    inv = db.get(Investigation, r["investigation_id"])
    steps = db.query(InvestigationStep).filter_by(investigation_id=inv.id).all()
    # 26 nodes: the core pipeline plus classification, business context, security context, policy, persisted plan, orchestration,
    # diagnosis, follow-up investigation and evidence assembly
    assert len(steps) == 26
    assert not [s.node for s in steps if s.status == "error"]
    assert db.query(Insight).filter_by(investigation_id=inv.id).count() == len(r["insights"])
    for e in ("investigation", "node_start", "node_end", "capability_start", "capability_end", "token"):
        assert e in events


def test_trace_contains_no_secrets_or_prompts(db):
    r = start_investigation(db, mode="interactive", question="Is incident volume increasing?", initiated_by="test")
    steps = db.query(InvestigationStep).filter_by(investigation_id=r["investigation_id"]).all()
    blob = " ".join(str(s.details) + s.summary for s in steps).lower()
    for needle in ("api_key", "sk-ant", "password", "system prompt", "you are a"):
        assert needle not in blob


def test_discovery_mode_returns_ranked_signals(db):
    r = start_investigation(db, mode="discovery", question="Find the top signals", initiated_by="test", domains=["soc"])
    assert r["status"].startswith("completed")
    pr = [i["priority"] for i in r["insights"] if i["classification"] != "hypothesis"]
    assert pr == sorted(pr, reverse=True) and len(pr) >= 3


def test_plan_approval_interrupt_and_resume(db, admin_db):
    settings_service.update_section(admin_db, "agent", {"require_plan_approval": True})
    db.commit()
    try:
        r = start_investigation(db, mode="interactive", question="Which detection rules generate the most false positives?", initiated_by="test")
        assert r["status"] == "awaiting_approval"
        assert r["plan"]["steps"]
        done = resume_investigation(db, r["investigation_id"], approved=True)
        assert done["status"].startswith("completed") and done["insights"]
        r2 = start_investigation(db, mode="interactive", question="Which detection rules generate the most false positives?", initiated_by="test")
        rejected = resume_investigation(db, r2["investigation_id"], approved=False)
        assert not rejected.get("insights")
    finally:
        settings_service.update_section(admin_db, "agent", {"require_plan_approval": False})
        db.commit()


def test_subject_domain_leads_cross_domain_question(db):
    # "vulnerable servers" only qualifies the subject: incidents (SOC) should lead, vulnerability comes in as cross-domain context.
    r = start_investigation(db, mode="interactive", question="Are there security incidents connected to vulnerable servers?", initiated_by="test")
    assert r["status"].startswith("completed")
    assert r["capabilities"] and r["capabilities"][0]["domain"] == "soc"
    findings = [i for i in r["insights"] if i["classification"] != "hypothesis"]
    assert findings and findings[0]["domain"] == "soc"


def _selection(db, r):
    step = db.query(InvestigationStep).filter_by(investigation_id=r["investigation_id"], node="select_capabilities").one()
    return step.details


def test_component_question_uses_component_capability(db):
    r = start_investigation(db, mode="interactive", question="Vulns related to which components are taking longer time to fix",
                            initiated_by="test")
    assert r["status"].startswith("completed")
    ids = [c["id"] for c in r["capabilities"]]
    assert ids and ids[0] == "VM-021" and not {"VM-002", "VM-003", "VM-010"} & set(ids)
    check = _selection(db, r)["grouping_check"]
    assert check["label"] == "component" and check["covered"] is True
    top = [i for i in r["insights"] if i.get("capability_id") == "VM-021"]
    assert top and top[0]["affected_entities"][0]["id"] in {"auth-module", "xml-parser", "ssh-daemon"}


def test_uncovered_grouping_queries_the_data_grouped_by_it(db):
    r = start_investigation(db, mode="interactive", question="Which scanners find vulnerabilities that take longest to fix?",
                            initiated_by="test")
    assert r["status"].startswith("completed")
    assert r["capabilities"] == []  # nothing groups by scanner, so no application-level capability answers it
    check = _selection(db, r)["grouping_check"]
    assert check["label"] == "scanner" and check["covered"] is False
    a = r["adhoc"]
    assert a and a["grouping"] == "scanner" and a["rows"] and "scanner" in a["columns"]
    assert "No catalog capability groups results by scanner" in r["narrative"]


def test_suggested_questions_are_not_mistaken_for_groupings(db):
    from secforce_agent.agents import grouping
    from secforce_shared.ontology.service import OntologyService

    ents = OntologyService(db).entities()
    vocab, words = grouping.vocabulary(ents), grouping.entity_words(ents)
    for q in ("Which applications are not remediating vulnerabilities effectively?", "Which teams have the most overdue critical vulnerabilities?",
              "Is our mean time to remediate getting worse?", "Which servers are vulnerability hotspots?",
              "Which detection rules generate the most false positives?", "Is incident volume increasing?",
              "Are there recurring campaigns from the same threat actor?", "Is our response time slowing down?",
              "Which vendors have deteriorating risk scores?", "Which vendors have repeated control deficiencies?",
              "Which vendors have overdue remediation actions?", "Which critical vendors have missing or expired assessments?",
              "Are there security incidents connected to vulnerable servers?",
              "Which vendors support critical business services and have deteriorating risk?"):
        assert grouping.detect(q, vocab, words) is None, (q, grouping.detect(q, vocab, words))
