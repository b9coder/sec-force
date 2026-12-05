"""Security Context: lifecycle, versioning, effective dates, retrieval, applicability and agent consumption."""
from datetime import date, timedelta

import pytest
from sqlalchemy import delete, select

from secforce_agent.agents.runner import start_investigation
from secforce_agent.context import ContextEvaluator, published_items, retrieve
from secforce_agent.context.evaluate import FALSE, TRUE, UNKNOWN
from secforce_agent.context.items import ContextItem
from secforce_shared import security_context as sc
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.models import StudioArtifact
from secforce_shared.ontology.service import OntologyService
from secforce_shared.studio import registry

pytestmark = pytest.mark.integration

EXAMPLE = "Identify the 10 most concerning applications based on vulnerability exposure."


def _reset(db) -> None:
    """Back to the installed state: every sample definition v1, in review, pending SME approval."""
    from admin_api.domains import __file__ as domains_init
    from admin_api.studio.seed import load_security_context
    from pathlib import Path

    db.execute(delete(StudioArtifact).where(StudioArtifact.kind == sc.KIND))
    db.flush()
    for pack in sorted(Path(domains_init).parent.iterdir()):
        if pack.is_dir() and not pack.name.startswith("_"):
            load_security_context(db, pack, pack.name, force=True)
    db.commit()


def _publish(db, keys=None, actor="sme-approver"):
    for a in db.scalars(select(StudioArtifact).where(StudioArtifact.kind == sc.KIND, StudioArtifact.status == "in_review")):
        if keys is None or a.key in keys:
            registry.approve(db, a, actor=actor, role="approver")
            registry.publish(db, a, actor=actor, role="approver")
    db.commit()


@pytest.fixture()
def vm_context(admin_db):
    """All sample VM definitions published (as an approver would), restored to 'pending approval' afterwards."""
    _reset(admin_db)
    _publish(admin_db, keys={a.key for a in admin_db.scalars(select(StudioArtifact).where(StudioArtifact.kind == sc.KIND,
                                                                                         StudioArtifact.domain == "vulnerability"))})
    yield
    _reset(admin_db)


# ----------------------------------------------------------------------------- seed and lifecycle
def test_samples_install_pending_sme_approval_and_are_not_used(admin_db, agent_db):
    _reset(admin_db)
    rows = list(admin_db.scalars(select(StudioArtifact).where(StudioArtifact.kind == sc.KIND)))
    vm = [r for r in rows if r.domain == "vulnerability"]
    assert len(vm) >= 18
    assert {r.status for r in rows} == {"in_review"}
    assert all((r.spec or {}).get("sample") for r in rows)
    assert all(r.validation.get("ok") for r in rows)
    cats = {r.spec["category"] for r in vm}
    assert cats == set(sc.CATEGORIES)
    names = {r.name for r in vm}
    assert {"Critical Vulnerability", "Critical Application", "Internet-Facing Application", "Overdue Vulnerability", "Aged Vulnerability"} <= names
    # nothing pending approval reaches the agent
    assert published_items(agent_db) == []


def test_lifecycle_versioning_and_retirement_through_the_api(client, admin_db, agent_db):
    _reset(admin_db)
    sme = {"X-SecForce-User": "sme.alice", "X-SecForce-Role": "sme"}
    approver = {"X-SecForce-User": "approver.bob", "X-SecForce-Role": "approver"}
    analyst = {"X-SecForce-User": "ana", "X-SecForce-Role": "analyst"}
    body = {"key": "vm.test.exposed_restricted", "name": "Exposed restricted-data application", "domain": "vulnerability",
            "description": "test", "effective_from": str(date.today() - timedelta(days=1)),
            "spec": {"category": "classification_criteria", "definition": "Internet-facing and restricted data.", "source": "test",
                     "applies_to": {"entity": "application"}, "classification": {"label": "exposed_restricted_app", "term": "Exposed restricted app"},
                     "conditions": {"match": "all", "rules": [{"attribute": "internet_facing", "operator": "is_true"},
                                                              {"attribute": "data_classification", "operator": "eq", "value": "restricted"}]}}}
    assert client.post("/api/studio/security_context", json=body, headers=analyst).status_code == 403
    r = client.post("/api/studio/security_context", json=body, headers=sme)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "draft" and r.json()["effective_from"]
    base = "/api/studio/security_context/vm.test.exposed_restricted"
    v = client.post(f"{base}/versions/1/validate", headers=sme).json()
    assert v["ok"], v
    t = client.post(f"{base}/versions/1/test", json={"params": {}}, headers=sme).json()
    assert t["ok"] and t["output"]["counts"]["true"] > 0
    assert client.post(f"{base}/versions/1/publish", headers=approver).status_code == 409  # not approved yet
    assert client.post(f"{base}/versions/1/submit", headers=sme).status_code == 200
    assert client.post(f"{base}/versions/1/approve", json={"note": "ok"}, headers=sme).status_code == 403  # smes author; approvers approve
    assert client.post(f"{base}/versions/1/approve", json={"note": "ok"}, headers=approver).json()["status"] == "approved"
    assert not [i for i in published_items(agent_db) if i.key == "vm.test.exposed_restricted"]  # approved is not enough
    assert client.post(f"{base}/versions/1/publish", headers=approver).json()["status"] == "published"
    live = [i for i in published_items(agent_db) if i.key == "vm.test.exposed_restricted"]
    assert len(live) == 1 and live[0].version == 1
    # a new version is a draft: the agent keeps using v1 until v2 is published
    d2 = client.post(f"{base}/draft", json={"note": "tighten"}, headers=sme).json()
    assert d2["version"] == 2 and d2["status"] == "draft"
    assert client.put(f"{base}/versions/1", json={"name": "x"}, headers=sme).status_code == 409  # published versions are immutable
    spec2 = {**body["spec"], "definition": "Internet-facing and restricted or confidential data."}
    spec2["conditions"]["rules"][1] = {"attribute": "data_classification", "operator": "in", "value": ["restricted", "confidential"]}
    assert client.put(f"{base}/versions/2", json={"spec": spec2}, headers=sme).status_code == 200
    assert [i.version for i in published_items(agent_db) if i.key == "vm.test.exposed_restricted"] == [1]
    for step, who in (("validate", sme), ("submit", sme), ("approve", approver), ("publish", approver)):
        assert client.post(f"{base}/versions/2/{step}", json={}, headers=who).status_code == 200, step
    d = client.get(base).json()
    assert {v["version"]: v["status"] for v in d["versions"]} == {2: "published", 1: "superseded"}
    assert [i.version for i in published_items(agent_db) if i.key == "vm.test.exposed_restricted"] == [2]
    diff = client.get(f"{base}/diff?a=1&b=2").json()["changes"]
    assert any(c["field"] == "definition" for c in diff)
    # retire: agents stop using it, history stays, it can be restored
    r = client.post(f"{base}/retire", json={"note": "replaced by policy"}, headers=approver).json()
    assert r["status"] == "retired" and r["retired_by"] == "approver.bob"
    assert not [i for i in published_items(agent_db) if i.key == "vm.test.exposed_restricted"]
    assert client.post(f"{base}/versions/2/restore", headers=approver).json()["status"] == "published"
    actions = [a["action"] for a in client.get(base).json()["audit"]]
    assert {"create", "validate", "submit", "approve", "publish", "retire"} <= set(actions)
    _reset(admin_db)


def test_effective_window_controls_use(client, admin_db, agent_db):
    _reset(admin_db)
    _publish(admin_db, keys={"vm.overdue_vulnerability"})
    a = registry.published(admin_db, sc.KIND, "vm.overdue_vulnerability")
    assert [i.key for i in published_items(agent_db)] == ["vm.overdue_vulnerability"]
    a.effective_to = date.today() - timedelta(days=1)
    admin_db.commit()
    assert published_items(agent_db) == []  # published but expired
    a.effective_to, a.effective_from = None, date.today() + timedelta(days=5)
    admin_db.commit()
    assert published_items(agent_db) == []  # published but not yet effective
    assert published_items(agent_db, on=date.today() + timedelta(days=6))
    bad = client.post("/api/studio/security_context", headers={"X-SecForce-Role": "sme"},
                      json={"key": "vm.test.window", "name": "Window", "spec": {"category": "security_definition", "definition": "x", "applies_to": {"entity": "vulnerability"}},
                            "effective_from": "2027-01-10", "effective_to": "2027-01-01"})
    assert bad.status_code == 400
    _reset(admin_db)


def test_structural_validation():
    errors, _ = sc.validate_structure({"category": "nope", "definition": ""})
    assert any("category" in e for e in errors) and any("definition" in e for e in errors) and any("applies_to" in e for e in errors)
    errors, warnings = sc.validate_structure({"category": "classification_criteria", "definition": "d", "source": "s",
                                              "applies_to": {"entity": "application"}, "classification": {"label": "x"},
                                              "conditions": {"match": "any", "rules": [{"attribute": "made_up", "operator": "eq", "value": 1},
                                                                                       {"attribute": "criticality", "operator": "bogus"}]}},
                                             entity_attributes={"application": {"criticality"}})
    assert any("unknown operator" in e for e in errors)
    assert any("made_up" in w for w in warnings)
    errors, _ = sc.validate_structure({"category": "risk_prioritization", "definition": "d", "applies_to": {"entity": "vulnerability"},
                                       "effect": {"action": "elevate_priority", "points": 99}})
    assert any("points" in e for e in errors)


# ----------------------------------------------------------------------------- retrieval and applicability
def test_retrieval_is_dynamic_and_scoped(vm_context, admin_db, agent_db):
    _publish(admin_db)  # also the SOC sample
    items = published_items(agent_db)
    assert {i.domain for i in items} == {"vulnerability", "soc"}
    r = retrieve(items, EXAMPLE, domains=["vulnerability"], entities=["application", "vulnerability"], intent="rank")
    keys = {i.key for i in r["items"]}
    assert {"vm.criteria.critical_application", "vm.criteria.internet_facing", "vm.rule.critical_on_exposed_critical",
            "vm.policy.consider_risk_acceptances"} <= keys
    assert "soc.escalation_worthy_incident" not in keys and r["excluded_by_domain"] >= 1
    assert all(r["why"][k] for k in keys)
    # a narrow question pulls only what it needs, plus the definitions those build on
    r = retrieve(items, "How many overdue vulnerabilities are there?", domains=["vulnerability"], entities=["vulnerability"], intent="descriptive")
    keys = {i.key for i in r["items"]}
    assert "vm.overdue_vulnerability" in keys
    assert "vm.guidance.deteriorating_remediation" not in keys  # about applications, not named
    # dependencies: the exposed-critical rule needs both application classifications
    r = retrieve(items, "prioritise exploited vulnerabilities", domains=["vulnerability"], entities=[], intent="rank")
    keys = {i.key for i in r["items"]}
    assert "vm.rule.exploited_on_exposed_critical" in keys
    assert {"vm.criteria.critical_application", "vm.criteria.internet_facing"} <= keys
    # another domain's question gets that domain's context only
    r = retrieve(items, "Which incidents should be escalated?", domains=["soc"], entities=["security_incident"], intent="descriptive")
    assert [i.key for i in r["items"]] == ["soc.escalation_worthy_incident"]


def test_conditions_classify_with_three_valued_logic_and_report_missing_data(vm_context, agent_db):
    from secforce_agent.playbooks.engine import get_as_of

    items = published_items(agent_db)
    ex = QueryExecutor(agent_db)
    ev = ContextEvaluator(ex, OntologyService(agent_db), items, get_as_of(ex))
    by = {i.key: i for i in items}
    crit = ev.evaluate(by["vm.criteria.critical_application"])
    c = crit.counts()
    assert c["total"] == 100 and c["true"] > 0 and c["false"] > 0
    assert any("security_designation" in m for m in crit.unavailable)  # reported, not assumed
    apps = ev.frame("application")
    for rid in crit.ids(TRUE)[:10]:
        assert crit.basis(rid)  # every classification says why
    tier = apps[apps["criticality"] == "critical"].index
    assert set(tier) <= set(crit.ids(TRUE))
    # an application that only meets 'restricted data' is critical too (any)
    restricted = apps[(apps["criticality"] != "critical") & (apps["data_classification"] == "restricted")].index
    assert set(restricted) <= set(crit.ids(TRUE))
    exposed = ev.evaluate(by["vm.criteria.internet_facing"])
    assert set(exposed.ids(TRUE)) == set(apps[apps["internet_facing"] == True].index)  # noqa: E712
    overdue = ev.evaluate(by["vm.overdue_vulnerability"])
    assert overdue.counts()["true"] > 0 and not overdue.unavailable
    # 'all' with an unrecorded attribute: never confirmed, the checkable part is a potential match
    rule = ev.evaluate(by["vm.rule.exploited_on_exposed_critical"])
    assert rule.counts()["true"] == 0 and any("known_exploited" in m for m in rule.unavailable)
    assert rule.potential_ids()
    # exceptions: the exception register is not mapped in the ontology, so nothing is a valid exclusion
    valid = ev.evaluate(by["vm.policy.valid_exception"])
    assert valid.values is None and valid.unavailable


def test_unknown_values_are_not_assumed(agent_db):
    item = ContextItem(key="t", version=1, name="t", domain="vulnerability", description="", spec={
        "category": "classification_criteria", "definition": "d", "applies_to": {"entity": "vulnerability"},
        "classification": {"label": "fixed_fast"}, "conditions": {"match": "all", "rules": [{"attribute": "remediated_at", "operator": "older_than_days", "value": 1}]}})
    from secforce_agent.playbooks.engine import get_as_of

    ex = QueryExecutor(agent_db)
    ev = ContextEvaluator(ex, OntologyService(agent_db), [item], get_as_of(ex))
    res = ev.evaluate(item)
    frame = ev.frame("vulnerability")
    open_ids = frame[frame["remediated_at"].isna()].index
    assert (res.values.loc[open_ids] == UNKNOWN).all()  # null remediation date: unknown, not false
    assert (res.values == TRUE).any() and not (res.values == FALSE).all()


# ----------------------------------------------------------------------------- agent consumption
def test_agent_ranks_with_published_context_and_cites_it(vm_context, agent_db):
    events = []
    r = start_investigation(agent_db, mode="interactive", question=EXAMPLE, initiated_by="test", emit=lambda e, d: events.append((e, d)))
    assert r["status"].startswith("completed")
    view = r["views"][0]
    assert view["type"] == "ranked_table" and len(view["rows"]) == 10
    block = view["security_context"]
    used = {i["key"]: i for i in block["items"]}
    assert all(i["version"] >= 1 and i["name"] for i in block["items"])
    assert used["vm.criteria.critical_application"]["status"] == "partially_applied"  # security designation is missing
    assert used["vm.rule.critical_on_exposed_critical"]["status"] == "applied"
    assert used["vm.rule.exploited_on_exposed_critical"]["status"] == "partially_applied"
    assert "soc.escalation_worthy_incident" not in used
    missing = " ".join(m["what"] for m in block["missing_data"])
    assert "known_exploited" in missing and "security_designation" in missing and "risk exception" in missing
    for row in view["rows"]:
        terms = {c["term"]: c for c in row["context"]["classifications"]}
        assert {"Critical Application", "Internet-Facing Application"} <= set(terms)
        assert row["criticality"] == "critical" or terms["Critical Application"]["value"] in ("yes", "no")
        if terms["Critical Application"]["value"] == "yes":
            assert terms["Critical Application"]["basis"]
        # technical severity stays visible next to any priority change
        assert "open_critical" in row["metrics"]
        if row.get("context_adjustments"):
            assert row["score"] > row["base_score"]
            assert terms["Critical Application"]["value"] == "yes" and terms["Internet-Facing Application"]["value"] == "yes"
    assert any(r_.get("context_adjustments") for r_ in view["rows"])
    # the trace shows the retrieval, and the answer cites names and versions
    nodes = [d["node"] for e, d in events if e == "node_end"]
    assert "resolve_security_context" in nodes
    assert "Security context applied:" in r["narrative"] and " v1" in r["narrative"]
    assert "Missing data" in r["narrative"]
    assert r["analysis"]["security_context"]["items"]


def test_agent_without_published_context_is_unchanged(admin_db, agent_db):
    _reset(admin_db)  # samples pending approval only
    r = start_investigation(agent_db, mode="interactive", question=EXAMPLE, initiated_by="test")
    view = r["views"][0]
    assert "security_context" not in view
    assert all("context" not in row and "context_adjustments" not in row for row in view["rows"])
    assert "Security context applied" not in r["narrative"]


def test_only_published_versions_reach_the_agent(admin_db, agent_db):
    _reset(admin_db)
    a = registry.versions(admin_db, sc.KIND, "vm.criteria.critical_application")[0]
    registry.approve(admin_db, a, actor="approver.bob", role="approver")
    admin_db.commit()
    r = start_investigation(agent_db, mode="interactive", question=EXAMPLE, initiated_by="test")
    assert "security_context" not in r["views"][0]  # approved but not published
    registry.publish(admin_db, a, actor="approver.bob", role="approver")
    admin_db.commit()
    r = start_investigation(agent_db, mode="interactive", question=EXAMPLE, initiated_by="test")
    used = {i["key"] for i in r["views"][0]["security_context"]["items"]}
    assert used == {"vm.criteria.critical_application"}
    registry.retire(admin_db, sc.KIND, "vm.criteria.critical_application", actor="approver.bob", role="approver")
    admin_db.commit()
    r = start_investigation(agent_db, mode="interactive", question=EXAMPLE, initiated_by="test")
    assert "security_context" not in r["views"][0]
    _reset(admin_db)


def test_analytical_answers_classify_affected_applications(vm_context, agent_db):
    r = start_investigation(agent_db, mode="interactive", question="Which applications are not remediating vulnerabilities effectively?",
                            initiated_by="test")
    assert r["status"].startswith("completed")
    sc_block = r["analysis"]["security_context"]
    assert sc_block and sc_block["items"]
    app_insights = [i for i in r["insights"] if i.get("entity_type") == "application" and i.get("affected_entities")]
    if app_insights:
        assert any(i.get("security_context") for i in app_insights)
    assert "Security context" in r["narrative"]
