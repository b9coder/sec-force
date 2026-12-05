"""Domain-first analysis: the narrowest relevant domain by default, enterprise-wide within it, other domains only when the user
asks for them or approves the agent's recommendation, and follow-ups that keep the scope."""
import pytest

from secforce_agent.agents import domain_scope as ds
from secforce_agent.agents.runner import start_investigation
from secforce_agent.metadata import meta
from secforce_shared.ontology.service import OntologyService
from secforce_shared.testing import sse_events


def _domains(db):
    return [{"key": d.key, "name": d.name} for d in meta(db).enabled_domains()]


@pytest.mark.integration
@pytest.mark.parametrize("q,mode,domains,by", [
    ("Show me the top applications across the enterprise that are not getting remediated", "single", ["vulnerability"], "default"),
    ("Which vendors support critical business services and have deteriorating risk?", "single", ["third_party"], "default"),  # services are shared
    ("Which vendors have overdue remediation actions?", "single", ["third_party"], "default"),  # "remediation actions" is TPRM, not VM remediation
    ("Is incident volume increasing?", "single", ["soc"], "default"),
    ("Are there security incidents connected to vulnerable servers?", "cross", ["soc", "vulnerability"], "question"),
    ("Rank applications by security concern including incidents", "cross", ["vulnerability", "soc"], "question"),
    ("Do a cross-domain analysis of Policy Engine", "cross", None, "question"),
])
def test_scope_decisions(db, q, mode, domains, by):
    onto = OntologyService(db)
    subj = onto.resolve_subject(q)
    sc = ds.decide(onto, _domains(db), q, primary=subj.domain if subj else "vulnerability")
    assert sc["mode"] == mode and sc["requested_by"] == by and sc["reason"]
    if domains:
        assert sc["domains"] == domains


@pytest.mark.integration
def test_follow_ups_keep_scope_and_expansion_is_detected(db):
    onto, doms = OntologyService(db), _domains(db)
    first = ds.decide(onto, doms, "Which teams have the most overdue critical vulnerabilities?", primary="vulnerability")
    prev = {"question": "Which teams have the most overdue critical vulnerabilities?", "domain_scope": first}
    # a follow-up that names nothing new keeps the scope; one that names another domain's records starts that domain
    assert ds.decide(onto, doms, "which of those are getting worse?", previous=prev)["requested_by"] == "follow_up"
    assert ds.decide(onto, doms, "Is incident volume increasing?", primary="soc", previous=prev)["domains"] == ["soc"]
    assert ds.expansion(onto, doms, "Expand this analysis to Security Operations (SOC)", prev) == ["soc"]
    assert ds.expansion(onto, doms, "Which detection rules are noisy?", prev) is None
    sc = ds.decide(onto, doms, prev["question"], primary="vulnerability", previous=prev, expand=["soc"])
    assert sc["mode"] == "cross" and sc["domains"] == ["vulnerability", "soc"] and sc["requested_by"] == "user_approval"


@pytest.mark.integration
def test_single_domain_answer_stays_in_its_domain_and_recommends_expansion(db):
    r = start_investigation(db, mode="interactive", question="Which teams have the most overdue critical vulnerabilities?", initiated_by="test")
    assert r["domain_scope"]["mode"] == "single" and [d["key"] for d in r["domains"]] == ["vulnerability"]
    assert r["capabilities"] and {c["domain"] for c in r["capabilities"]} == {"vulnerability"}
    assert not [i for i in r["insights"] if i.get("cross_domain") or i.get("domain") != "vulnerability"]
    # no query touched another domain's tables
    soc_tprm = ("security_incidents", "assets", "vendors", "third_parties", "incident_assets")
    assert not [t for t in r["data_sources"] if t.split(".")[-1] in soc_tprm]
    sugg = r["cross_domain_suggestions"]
    assert sugg and all(x["question"].startswith("Expand this analysis to") for x in sugg)
    assert sugg[0]["question"] in r["follow_ups"] and "_Scope: Vulnerability Management only" in r["narrative"]
    pv = r["plan_view"]
    assert pv["domain_scope"]["mode"] == "single" and pv["scope_text"].startswith("Single domain")
    assert pv["steps"] and pv["uses_python"] and any(s["kind"] == "capability" and s["steps"] for s in pv["steps"])
    assert pv["data_sources"]


@pytest.mark.integration
def test_approved_expansion_orchestrates_domain_agents_and_correlates(client):
    cid = client.post("/api/chat/conversations", json={}).json()["id"]

    def say(q):
        return dict(sse_events(client.post(f"/api/chat/conversations/{cid}/messages", json={"content": q})))["result"]

    first = say("Which teams have the most overdue critical vulnerabilities?")
    assert first["domain_scope"]["mode"] == "single"
    exp = say("Expand this analysis to Security Operations (SOC)")
    sc = exp["domain_scope"]
    assert sc["mode"] == "cross" and sc["requested_by"] == "user_approval" and set(sc["domains"]) == {"vulnerability", "soc"}
    assert exp["question"] == first["question"]  # the previous analysis, re-run with the approved domain
    assert {c["domain"] for c in exp["capabilities"]} == {"vulnerability", "soc"}  # one agent per domain
    assert any(i.get("cross_domain") for i in exp["insights"])
    assert any(s["kind"] == "relationship" and "Correlate findings" in s["title"] for s in exp["plan_view"]["steps"])
    msgs = client.get(f"/api/chat/conversations/{cid}").json()["messages"]
    assert msgs[-2]["content"] == "Expand this analysis to Security Operations (SOC)"  # stored as the user typed it
    # a follow-up that names nothing new keeps the expanded scope
    follow = say("which of these look worst?")
    assert follow["domain_scope"]["requested_by"] == "follow_up"


@pytest.mark.integration
def test_cross_domain_question_correlates_findings(db):
    r = start_investigation(db, mode="interactive", question="Are there security incidents connected to vulnerable servers?", initiated_by="test")
    assert r["domain_scope"]["mode"] == "cross" and r["domain_scope"]["requested_by"] == "question"
    assert {c["domain"] for c in r["capabilities"]} == {"soc", "vulnerability"}
    links = [i for i in r["insights"] if i.get("cross_domain")]
    assert links
    corr = [i for i in links if i.get("correlated_with")]
    for i in corr:  # corroborated links are no longer bare hypotheses and say which analysis corroborated them
        assert i["classification"] == "potential" and "Correlation:" in i["summary"]


@pytest.mark.integration
def test_enterprise_ranking_stays_in_vulnerability_management_until_expanded(client):
    cid = client.post("/api/chat/conversations", json={}).json()["id"]

    def say(q):
        return dict(sse_events(client.post(f"/api/chat/conversations/{cid}/messages", json={"content": q})))["result"]

    r = say("Show me the top four applications with the highest security concerns")
    v = r["views"][0]
    assert v["type"] == "ranked_table" and r["domain_scope"]["mode"] == "single"
    assert "incidents_90" not in [f["key"] for f in v["factors"]] and v["excluded_domains"][0]["domain"] == "soc"
    assert abs(sum(f["weight"] for f in v["factors"]) - 1.0) < 0.01  # re-weighted over the VM factors
    assert not [t for t in r["data_sources"] if "incident" in t]
    r2 = say("Expand this analysis to Security Operations (SOC)")
    v2 = r2["views"][0]
    assert r2["domain_scope"]["mode"] == "cross" and "incidents_90" in [f["key"] for f in v2["factors"]] and not v2["excluded_domains"]


@pytest.mark.integration
def test_discovery_jobs_keep_their_configured_domains(db):
    r = start_investigation(db, mode="discovery", question="Find the top signals", initiated_by="test", domains=["soc"])
    assert r["domain_scope"]["mode"] == "single" and r["domain_scope"]["requested_by"] == "job"
    assert not [i for i in r["insights"] if i.get("cross_domain")]
