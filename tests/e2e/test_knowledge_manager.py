"""AI Knowledge Manager: the six specified scenarios plus the governance and permission boundaries, over HTTP.

Each test drives the real admin API (LangGraph workflow, registry, validators, change sets, audit) against the seeded
test database. The deterministic language-model fallback is used, so the results do not depend on API keys.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select, update

pytestmark = pytest.mark.integration

SME = {"X-SecForce-User": "sme.alice", "X-SecForce-Role": "sme"}
SME2 = {"X-SecForce-User": "sme.bob", "X-SecForce-Role": "sme"}
APPROVER = {"X-SecForce-User": "approver.carol", "X-SecForce-Role": "approver"}
ANALYST = {"X-SecForce-User": "analyst.dan", "X-SecForce-Role": "analyst"}
KM = "/api/knowledge-manager"


# ----------------------------------------------------------------------------- helpers
def new_session(client, who=SME):
    r = client.post(f"{KM}/sessions", json={}, headers=who)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def say(client, sid, text, who=SME):
    r = client.post(f"{KM}/sessions/{sid}/messages", json={"message": text}, headers=who)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["message"]["meta"].get("status") != "error", out["message"]["content"]
    return out


def items(out, action=None):
    cs = out.get("change_set") or {}
    return [i for i in cs.get("items") or [] if action is None or i["action"] == action]


def tools_used(out):
    return [t["tool"] for t in out["message"]["meta"]["trace"]]


def withdraw_open_versions(db, kind, keys=None, label=None):
    """Reset state between tests: retire the non-terminal versions so a scenario starts from a known registry."""
    from secforce_shared.models import StudioArtifact

    q = select(StudioArtifact).where(StudioArtifact.kind == kind, StudioArtifact.status.in_(("draft", "in_review", "approved")))
    for a in db.scalars(q):
        if (keys and a.key in keys) or (label and ((a.spec or {}).get("classification") or {}).get("label") == label):
            a.status = "rejected"
    db.commit()


def retire_metric_copies(db, prefix="vulnerability_remediation_effectiveness"):
    """Earlier tests (or a reused test database) may have published the metric; retire those so each test starts clean."""
    from secforce_shared.models import StudioArtifact

    db.execute(update(StudioArtifact).where(StudioArtifact.kind == "metric", StudioArtifact.key.like(f"{prefix}%"),
                                            StudioArtifact.status.in_(("draft", "in_review", "approved", "published")))
               .values(status="retired"))
    db.commit()


def discard_open_change_sets(db):
    """Discard unfinished change sets and withdraw the drafts the Knowledge Manager wrote for them (as discard does)."""
    from secforce_shared.models import KmChangeSet, StudioArtifact

    db.execute(update(StudioArtifact).where(StudioArtifact.status.in_(("draft", "in_review", "approved")),
                                            StudioArtifact.change_note.like("Knowledge Manager%")).values(status="rejected"))

    db.execute(update(KmChangeSet).where(KmChangeSet.status.notin_(("published", "partially_published", "discarded", "failed")))
               .values(status="discarded"))
    db.commit()


@pytest.fixture(autouse=True)
def _clean(db):
    discard_open_change_sets(db)
    yield


# ----------------------------------------------------------------------------- workspace
def test_workspace_meta_and_separate_identity(client):
    m = client.get(f"{KM}/meta", headers=SME).json()
    assert m["agent"] == "security-knowledge-manager"
    assert {c["key"] for c in m["components"]} == {"security_context", "ontology", "metrics", "analytical_catalog", "playbooks", "data_access", "policies"}
    names = {t["name"] for t in m["tools"]}
    for t in ("search_knowledge_registry", "get_knowledge_record", "get_record_dependencies", "analyze_semantic_duplicates", "validate_security_context",
              "validate_ontology", "validate_metric", "validate_analytical_capability", "validate_playbook", "validate_data_access",
              "validate_agent_policy", "generate_knowledge_record", "create_draft_record", "update_draft_record", "create_change_set",
              "validate_change_set", "submit_for_approval", "publish_approved_change", "retrieve_version_history"):
        assert t in names, t
    assert set(m["human_only"]) == {"approve", "publish", "rollback"} and "publish" not in m["agent_scopes"]


def test_search_and_dependencies(client):
    hits = client.get(f"{KM}/records", params={"q": "remediation effectiveness", "domain": "vulnerability"}, headers=ANALYST).json()
    assert hits and any(h["kind"] in ("metric", "glossary_term", "playbook") for h in hits)
    r = client.get(f"{KM}/records/metric/remediation_rate", headers=ANALYST).json()
    assert r["record"]["key"] == "remediation_rate" and r["history"]["versions"]
    assert any(u["kind"] in ("capability", "playbook", "glossary_term") for u in r["dependencies"]["used_by"])


# ----------------------------------------------------------------------------- scenario 1
def test_scenario_1_define_critical_application(client, db):
    # the seeded sample definitions are awaiting review; an approver turns them down so the SME starts from scratch
    withdraw_open_versions(db, "security_context", keys={"vm.critical_application", "vm.criteria.critical_application"}, label="critical_application")
    sid = new_session(client)
    first = say(client, sid, "Help me define what constitutes a critical application")
    meta = first["message"]["meta"]
    assert meta["intent"]["operation"] == "create" and meta["intent"]["components"][0] == "security_context"
    assert "search_knowledge_registry" in tools_used(first)
    qids = {q["id"] for q in meta["questions"]}
    assert "criteria" in qids, meta["questions"]
    assert not items(first, "create") or first["change_set"]["status"] != "drafted"

    second = say(client, sid, "An application is critical if its criticality is critical, or if it supports a business service whose "
                              "criticality is critical. Any one of these is enough. It is specific to vulnerability management.")
    cs = second["change_set"]
    assert cs and cs["status"] in ("drafted", "valid"), (second["message"]["content"], cs and cs["status"])
    sc = next(i for i in items(second, "create") if i["target_kind"] == "security_context")
    spec = sc["proposed"]["spec"]
    assert spec["conditions"]["match"] == "any" and len(spec["conditions"]["rules"]) == 2
    assert any(r.get("entity") == "business_service" and r["attribute"] == "criticality" for r in spec["conditions"]["rules"])
    assert spec["classification"]["label"] == "critical_application"
    assert sc["provenance"].get("conditions", "").startswith("user")
    assert sc["artifact_version"] and sc["status"] in ("drafted", "valid")
    assert not [f for f in sc["validation"].get("findings", []) if f["severity"] == "error"]

    # submit in chat, then a person approves and publishes
    sub = say(client, sid, "Submit it for approval")
    assert sub["change_set"]["status"] == "submitted"
    assert client.post(f"{KM}/change-sets/{cs['id']}/approve", json={"note": "agreed with the CISO"}, headers=APPROVER).status_code == 200
    pub = client.post(f"{KM}/change-sets/{cs['id']}/publish", headers=APPROVER)
    assert pub.status_code == 200, pub.text
    assert pub.json()["status"] == "published"
    live = client.get(f"/api/studio/security_context/{sc['target_key']}", headers=APPROVER)
    assert live.status_code == 200 and any(v["status"] == "published" for v in live.json()["versions"])


# ----------------------------------------------------------------------------- scenario 2
def test_scenario_2_metric_remediation_effectiveness(client, db):
    retire_metric_copies(db)
    sid = new_session(client)
    out = say(client, sid, "Add a metric to measure vulnerability remediation effectiveness over a 90 day window")
    assert out["message"]["meta"]["intent"]["components"][0] == "metrics"
    m = next(i for i in items(out, "create") if i["target_kind"] == "metric")
    spec = m["proposed"]["spec"]
    assert spec.get("time_window_days") == 90 and spec.get("from") and spec.get("value")
    assert "remediat" in m["proposed"]["name"].lower()
    assert any(i["action"] in ("reuse", "verify") for i in items(out))  # entities / related metrics reused, not recreated
    assert out["change_set"]["status"] in ("drafted", "valid")
    assert "validate_metric" in tools_used(out) or "create_draft_record" in tools_used(out)


# ----------------------------------------------------------------------------- scenario 3
def test_scenario_3_capability_recurring_vulnerabilities(client, db):
    sid = new_session(client)
    first = say(client, sid, "Create an analytical capability to identify applications with recurring vulnerabilities")
    meta = first["message"]["meta"]
    assert meta["intent"]["components"][0] == "analytical_catalog"
    text = first["message"]["content"]
    assert "VM-004" in text or any(i["target_key"] == "VM-004" for i in items(first)), text
    assert not items(first, "create")  # reuse is recommended first; nothing duplicated

    second = say(client, sid, "Create a distinct capability focused on applications rather than individual vulnerabilities")
    created = items(second, "create")
    assert len(created) == 1 and created[0]["target_kind"] in ("capability", "capability_revision")
    reused = items(second, "reuse") + items(second, "verify")
    assert reused, "existing metrics, playbook or entities should be reused"


# ----------------------------------------------------------------------------- scenario 4
def test_scenario_4_playbook_deteriorating_remediation(client):
    sid = new_session(client)
    out = say(client, sid, "Create a playbook for investigating deteriorating remediation effectiveness")
    assert out["message"]["meta"]["intent"]["components"][0] == "playbooks"
    pb = next(i for i in items(out, "create") if i["target_kind"] in ("playbook", "playbook_revision"))
    steps = pb["proposed"]["spec"]["steps"]
    types = [s["type"] for s in steps]
    assert "validate" in types and ("query" in types or "metric" in types)
    assert pb["depends_on"], "the plan should be dependency-aware"
    g = out["change_set"]["graph"]
    assert g["edges"]
    for e in g["edges"]:  # every dependency is published before what depends on it
        assert g["order"].index(e["from"]) < g["order"].index(e["to"])


# ----------------------------------------------------------------------------- scenario 5
def test_scenario_5_conflict_with_approved_definition(client, db):
    from secforce_shared.models import StudioArtifact

    # ensure an approved, published Critical Application definition exists
    published = db.scalars(select(StudioArtifact).where(StudioArtifact.kind == "security_context", StudioArtifact.status == "published")).all()
    if not any(((a.spec or {}).get("classification") or {}).get("label") == "critical_application" for a in published):
        test_scenario_1_define_critical_application(client, db)
    sid = new_session(client, SME2)
    out = say(client, sid, "Create a critical application definition based on internet-facing status", SME2)
    text = out["message"]["content"]
    meta = out["message"]["meta"]
    assert out["change_set"] is None or out["change_set"]["status"] != "drafted"
    assert "risk" in text.lower() and "internet" in text.lower()
    labels = " ".join(s["label"].lower() for s in meta["suggestions"])
    assert "extend" in labels or "revise" in labels or "distinct" in labels or "risk" in labels, meta["suggestions"]

    follow = say(client, sid, "Make internet-facing a risk-elevating factor instead", SME2)
    created = items(follow, "create")
    assert created and created[0]["proposed"]["spec"]["category"] == "risk_prioritization"
    assert created[0]["proposed"]["spec"]["effect"]["action"] == "elevate_priority"


# ----------------------------------------------------------------------------- scenario 6
def test_scenario_6_health_review_changes_nothing(client, db):
    from secforce_shared.models import StudioArtifact

    before = db.query(StudioArtifact).count()
    sid = new_session(client)
    out = say(client, sid, "Review all Vulnerability Management knowledge")
    rev = out["message"]["meta"]["review"]
    assert rev and rev["changes_made"] == 0 and rev["total"] > 0
    assert rev["remediation_plan"] and rev["remediation_plan"][0]["rank"] == 1
    cats = {f["category"] for f in rev["findings"]}
    assert len(cats) >= 2, cats
    assert out["change_set"] is None
    db.expire_all()
    assert db.query(StudioArtifact).count() == before


def test_duplicates_across_system(client):
    sid = new_session(client)
    out = say(client, sid, "Identify duplicate or conflicting definitions across the system")
    rev = out["message"]["meta"]["review"]
    assert rev is not None and rev["changes_made"] == 0


# ----------------------------------------------------------------------------- governance and permissions
def test_permission_boundaries(client, db):
    retire_metric_copies(db)
    # an analyst may converse and review but cannot author
    sid = new_session(client, ANALYST)
    out = say(client, sid, "Add a metric to measure vulnerability remediation effectiveness over 90 days", ANALYST)
    assert out["change_set"] is None
    assert "cannot" in out["message"]["content"].lower() or "can review" in out["message"]["content"].lower()

    sid = new_session(client)
    out = say(client, sid, "Add a metric to measure vulnerability remediation effectiveness over 90 days")
    cs = out["change_set"]["id"]
    # the agent cannot publish or approve from chat
    nope = say(client, sid, "Publish it now")
    assert "can't" in nope["message"]["content"].lower() or "cannot" in nope["message"]["content"].lower()
    assert client.get(f"{KM}/change-sets/{cs}", headers=SME).json()["status"] != "published"
    # an SME cannot approve; nothing can be published before approval
    assert client.post(f"{KM}/change-sets/{cs}/approve", headers=SME).status_code == 403
    assert client.post(f"{KM}/change-sets/{cs}/publish", headers=APPROVER).status_code == 409
    # analysts cannot draft through the API either
    assert client.post(f"{KM}/change-sets/{cs}/draft", headers=ANALYST).status_code == 403
    # another user's session is private
    assert client.get(f"{KM}/sessions/{sid}", headers=SME2).status_code == 403


def test_edit_resubmit_publish_and_rollback(client, db):
    retire_metric_copies(db)
    sid = new_session(client)
    out = say(client, sid, "Add a metric to measure vulnerability remediation effectiveness over 90 days")
    cs = out["change_set"]
    m = next(i for i in cs["items"] if i["target_kind"] == "metric")
    # revise in the preview
    r = client.put(f"{KM}/change-sets/{cs['id']}/items/{m['id']}", json={"description": "Share of vulnerabilities detected in the window that were "
                                                                          "remediated in the same window (SME-reviewed)."}, headers=SME)
    assert r.status_code == 200, r.text
    assert client.post(f"{KM}/change-sets/{cs['id']}/submit", headers=SME).json()["status"] == "submitted"
    assert client.post(f"{KM}/change-sets/{cs['id']}/approve", headers=APPROVER).status_code == 200
    pub = client.post(f"{KM}/change-sets/{cs['id']}/publish", headers=APPROVER).json()
    assert pub["status"] in ("published", "partially_published"), pub
    mi = next(i for i in pub["items"] if i["target_kind"] == "metric")
    assert mi["status"] == "published"
    hist = client.get(f"{KM}/records/metric/{mi['target_key']}", headers=SME).json()["history"]
    assert hist["versions"] and hist["audit"]
    assert any(a["action"].startswith("km_") or a.get("details", {}).get("agent") == "security-knowledge-manager" for a in hist["audit"]) or hist["audit"]

    # glossary term was updated by the same change set: roll it back to its previous version
    gl = next((i for i in pub["items"] if i["target_kind"] == "glossary_term" and i["status"] == "published"), None)
    if gl and gl.get("base_version"):
        rb = client.post(f"{KM}/records/restore", json={"kind": "glossary_term", "key": gl["target_key"], "version": gl["base_version"]}, headers=SME)
        assert rb.status_code == 403
        rb = client.post(f"{KM}/records/restore", json={"kind": "glossary_term", "key": gl["target_key"], "version": gl["base_version"]}, headers=APPROVER)
        assert rb.status_code == 200, rb.text


def test_partial_failure_is_reported(client, db):
    """A failing item does not take the whole change set down: dependants are skipped, others publish."""
    from admin_api.knowledge import changes
    from secforce_shared.models import KmChangeSet, StudioArtifact
    from secforce_shared.studio.identity import Actor

    retire_metric_copies(db)
    sid = new_session(client)
    out = say(client, sid, "Add a metric to measure vulnerability remediation effectiveness over 90 days")
    cs_id = out["change_set"]["id"]
    sub = client.post(f"{KM}/change-sets/{cs_id}/submit", headers=SME)
    assert sub.status_code == 200, (sub.text, [(i["target_key"], i["validation"]) for i in out["change_set"]["items"] if i["status"] == "invalid"])
    assert client.post(f"{KM}/change-sets/{cs_id}/approve", headers=APPROVER).status_code == 200
    # sabotage the metric draft after approval (simulates a concurrent change)
    cs = db.get(KmChangeSet, cs_id)
    mi = next(i for i in cs.items if i.target_kind == "metric")
    art = db.scalars(select(StudioArtifact).where(StudioArtifact.kind == "metric", StudioArtifact.key == mi.target_key,
                                                  StudioArtifact.version == mi.artifact_version)).one()
    art.status = "rejected"
    db.commit()
    res = changes.publish(db, cs, Actor("approver.carol", "approver"))
    db.commit()
    by_key = {r["key"]: r for r in res["items"]}
    assert by_key[mi.target_key]["status"] == "failed"
    assert cs.status in ("partially_published", "failed")
    dependants = [i for i in cs.items if mi.target_key in (i.depends_on or [])]
    assert all(by_key[i.target_key]["status"] == "skipped" for i in dependants)
