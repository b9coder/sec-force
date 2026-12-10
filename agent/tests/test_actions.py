"""Actions Catalog: governed actions proposed for the outcomes a signal shows (proposals only, nothing executed)."""
import pytest

from secforce_agent.agents.prompts.templates import template_narrative
from secforce_agent.analytics import actions as catalog
from secforce_agent.analytics.runner import capability_to_dict, run_capability
from secforce_agent.metadata import meta

pytestmark = pytest.mark.integration


def _run(db, cap_id, actions=None):
    return run_capability(db, capability_to_dict(meta(db).capability(cap_id)), actions=actions)


def test_published_catalog_is_loaded_from_the_domain_packs(db):
    keys = {a["key"] for a in catalog.published_actions(db)}
    assert {"vm.emergency_patch_kev", "vm.sla_recovery_plan", "soc.tune_detection_rule", "tpr.escalate_overdue_actions",
            "iam.privileged_access_review"} <= keys


def test_kev_findings_get_the_emergency_patch_action_for_exactly_those_records(db):
    s = _run(db, "VM-030")["signals"][0]
    acts = {a["key"]: a for a in s["proposed_actions"]}
    kev = acts["vm.emergency_patch_kev"]
    rows = s["evidence"]["rows"]
    assert kev["targets"] == sum(1 for r in rows if r["kev_listed"] == 1) and kev["targets"] >= 1
    assert "meet 'kev_listed == 1'" in kev["why"] and kev["owner_role"] == "Application owner" and kev["approval"] == "change_approval"
    first_kev = next(r for r in rows if r["kev_listed"] == 1)
    assert kev["proposals"][0].startswith(f"Patch {first_kev['cve_id']} on '{first_kev['application']}' within 7 days")
    assert len(s["proposed_actions"]) <= catalog.MAX_PER_SIGNAL
    assert s["proposed_actions"][0]["key"] == "vm.emergency_patch_kev"  # highest priority first


def test_capability_scoped_actions_and_conditions_on_missing_columns(db):
    s = _run(db, "VM-003")["signals"][0]
    assert [a["key"] for a in s["proposed_actions"]] == ["vm.sla_recovery_plan"]  # KEV actions need columns VM-003 does not have
    s = _run(db, "SOC-005")["signals"][0]
    assert [a["key"] for a in s["proposed_actions"]] == ["soc.tune_detection_rule"]


def test_a_draft_action_under_test_and_exclusions(db):
    draft = {"key": "t.patch", "version": 1, "name": "Patch", "domain": "vulnerability", "template": "Patch {cve_id}",
             "when": {"condition": "kev_listed == 1", "min_matches": 1}, "owner_role": "x", "priority": 50}
    s = _run(db, "VM-030", actions=[draft])["signals"][0]
    assert [a["key"] for a in s["proposed_actions"]] == ["t.patch"]  # only the given definitions, not the published catalog
    excluded = {**draft, "exclude": "kev_listed == 1"}
    assert not _run(db, "VM-030", actions=[excluded])["signals"][0].get("proposed_actions")
    other_domain = {**draft, "domain": "soc"}
    assert not _run(db, "VM-030", actions=[other_domain])["signals"][0].get("proposed_actions")
    severe = {**draft, "when": {**draft["when"], "min_severity": "critical"}}
    sig = _run(db, "VM-030", actions=[severe])["signals"][0]
    assert bool(sig.get("proposed_actions")) == (sig["severity"] == "critical")


def test_the_answer_lists_proposed_actions_as_proposals(db):
    s = _run(db, "VM-030")["signals"][0]
    text = template_narrative("q", [{**s, "classification": "confirmed"}], "interactive")
    assert "**Proposed actions** (Actions Catalog; proposals only, nothing has been carried out)" in text
    assert "*Application owner, within 7 days, needs change approval.*" in text


def test_actions_are_governed_registry_items(client, admin_db):
    sme = {"X-SecForce-User": "sme.alice", "X-SecForce-Role": "sme"}
    body = {"key": "vm.test.action", "name": "Test action", "domain": "vulnerability",
            "spec": {"action_type": "explode", "template": "", "when": {"capabilities": ["VM-999"], "condition": "a.b == 1"}}}
    r = client.post("/api/studio/action", json=body, headers=sme)
    assert r.status_code == 201, r.text
    base = "/api/studio/action/vm.test.action"
    v = client.post(f"{base}/versions/1/validate", headers=sme).json()
    errs = " ".join(v["errors"])
    assert not v["ok"] and "template" in errs and "action_type" in errs and "VM-999" in errs and "Attribute" in errs
    good = {"action_type": "remediate", "template": "Patch {cve_id} on '{application}'", "owner_role": "Application owner",
            "when": {"capabilities": ["VM-030"], "condition": "kev_listed == 1"}}
    assert client.put(f"{base}/versions/1", json={"spec": good}, headers=sme).status_code == 200
    assert client.post(f"{base}/versions/1/validate", headers=sme).json()["ok"]
    t = client.post(f"{base}/versions/1/test", json={"params": {}}, headers=sme).json()
    assert t["ok"] and t["output"]["runs"][0]["proposals"], t
    from secforce_shared.models import StudioArtifact

    admin_db.query(StudioArtifact).filter_by(kind="action", key="vm.test.action").delete()
    admin_db.commit()
