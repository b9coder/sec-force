"""Switching off managed knowledge: a whole kind (Settings → Knowledge the agent uses), a playbook, or a domain."""
import pytest

from secforce_agent.analytics import actions as action_catalog
from secforce_agent.metadata import meta
from secforce_shared import settings_service
from secforce_shared.models import InvestigationStep
from secforce_shared.studio import registry

pytestmark = pytest.mark.integration
ADMIN = {"X-SecForce-User": "admin.a", "X-SecForce-Role": "admin"}


@pytest.fixture
def knowledge(admin_db):
    def set_(**values):
        settings_service.update_section(admin_db, "knowledge", values)
    yield set_
    settings_service.update_section(admin_db, "knowledge", dict(settings_service.DEFAULT_SETTINGS["knowledge"]))


def _reason(db, cap_id):
    c = meta(db).capability(cap_id)
    return c.status, getattr(c, "inactive_reason", None)


def test_switching_off_a_registry_kind_hides_every_item_of_it_from_the_agent(db, knowledge):
    assert action_catalog.published_actions(db) and registry.published_all(db, "glossary_term")
    knowledge(use_actions_catalog=False, use_business_glossary=False)
    assert action_catalog.published_actions(db) == [] and registry.published_all(db, "glossary_term") == []
    assert registry.published_all(db, "metric")  # other kinds are unaffected


def test_switching_off_the_catalog_answers_with_data_queries(db, knowledge):
    from secforce_agent.agents.runner import start_investigation

    knowledge(use_analytical_catalog=False)
    assert meta(db).active_capabilities() == []
    assert _reason(db, "VM-030") == ("inactive", "the analytical catalog is switched off in Settings")
    r = start_investigation(db, mode="interactive", question="Which teams consistently miss remediation SLAs?", initiated_by="test")
    step = db.query(InvestigationStep).filter_by(investigation_id=r["investigation_id"], node="select_capabilities").one()
    assert not r["capabilities"] and "analytical catalog is switched off" in step.summary


def test_metric_switch_takes_capabilities_whose_playbooks_compute_metrics_with_it(db, knowledge):
    knowledge(use_metric_registry=False)
    status, why = _reason(db, "VM-D01")  # the posture diagnosis playbook computes a registered metric
    assert status == "inactive" and "metric registry is switched off" in why
    assert _reason(db, "VM-030")[0] == "active"


def test_deactivating_a_playbook_or_a_domain(db, client):
    pb = meta(db).capability("VM-030").playbook_key
    r = client.post(f"/api/playbooks/{pb}/status/inactive", headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "inactive"
    try:
        assert _reason(db, "VM-030") == ("inactive", f"its playbook '{pb}' is inactive")
    finally:
        client.post(f"/api/playbooks/{pb}/status/published", headers=ADMIN)
    assert _reason(db, "VM-030")[0] == "active"
    assert client.post("/api/domains/soc/enabled", json={"enabled": False}, headers=ADMIN).json()["enabled"] is False
    try:
        assert "soc" not in {d.key for d in meta(db).enabled_domains()}
        assert _reason(db, "SOC-001") == ("inactive", "the Security Operations (SOC) domain is disabled")
        assert not [c for c in meta(db).active_capabilities() if c.domain == "soc"]
    finally:
        client.post("/api/domains/soc/enabled", json={"enabled": True}, headers=ADMIN)
    assert client.post("/api/domains/soc/enabled", json={"enabled": False}, headers={"X-SecForce-Role": "analyst"}).status_code == 403
