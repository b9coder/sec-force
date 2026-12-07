"""API integration tests: the definition-of-done flows exercised over HTTP."""
import time

import pytest

from secforce_shared.testing import sse_events

pytestmark = pytest.mark.integration


def test_health(client):
    r = client.get("/api/health").json()
    assert r["status"] == "ok" and r["database"] == "ok" and r["dataset_as_of"] == "2026-12-03"


def test_dashboard_is_data_driven(client):
    d = client.get("/api/dashboard").json()
    assert d["kpis"]["open_vulns"] > 0
    assert len(d["charts"]["vuln_backlog"]) > 5
    soc = client.get("/api/dashboard?domain=soc").json()
    assert "incident_volume" in soc["charts"] and "vuln_backlog" not in soc["charts"]


def test_custom_entity_relationship_and_chat(client):
    # idempotent when the test DB is reused
    for r in client.get("/api/ontology/relationships?entity=risk_exception").json():
        client.delete(f"/api/ontology/relationships/{r['id']}")
    client.delete("/api/ontology/entities/risk_exception")

    # 1. onboard an unmapped table as a new entity
    tables = {t["table"]: t for t in client.get("/api/ontology/tables").json()}
    assert "secdata.risk_exceptions" in tables and not tables["secdata.risk_exceptions"]["entity"]
    r = client.post("/api/ontology/entities", json={"name": "Risk Exception", "domain": "vulnerability", "source_table": "secdata.risk_exceptions",
                                                     "primary_key": "exception_id", "synonyms": ["exception", "risk acceptance", "waiver"]})
    assert r.status_code == 201, r.text
    assert len(r.json()["attributes"]) >= 5

    # 2. unsafe implementation SQL is rejected
    bad = {"name": "HAS_EXCEPTION", "source_entity": "vulnerability", "target_entity": "risk_exception", "domain": "vulnerability",
           "implementation": {"query_template": "DELETE FROM secdata.risk_exceptions", "source_key": "vulnerability_id", "target_key": "exception_id"}}
    assert client.post("/api/ontology/relationships", json=bad).status_code == 422
    assert client.post("/api/ontology/relationships/validate", json={"query_template": "SELECT * FROM public.app_settings"}).json()["ok"] is False

    # 3. a valid query-backed relationship
    good = dict(bad, implementation={"query_template": "SELECT x.vulnerability_id, x.exception_id FROM secdata.risk_exceptions x",
                                     "source_key": "vulnerability_id", "target_key": "exception_id"})
    rel = client.post("/api/ontology/relationships", json=good)
    assert rel.status_code == 201, rel.text
    rel = rel.json()
    assert rel["key"] == "vulnerability.has_exception.risk_exception"
    graph = client.get("/api/ontology/graph").json()
    assert any(e["key"] == rel["key"] for e in graph["edges"])
    ex = client.post(f"/api/ontology/relationships/{rel['id']}/execute", json={"limit": 5}).json()
    assert ex["row_count"] > 0

    # 4. the agent uses the new entity and relationship
    conv = client.post("/api/chat/conversations", json={}).json()
    resp = client.post(f"/api/chat/conversations/{conv['id']}/messages", json={"content": "Which vulnerabilities have risk exceptions?"})
    events = sse_events(resp)
    names = [e for e, _ in events]
    assert names[0] == "open" and names[-1] == "done" and "result" in names
    result = dict(events)["result"]
    assert "risk_exception" in {e["key"] for e in result["entities"]}
    assert result["adhoc"] and result["adhoc"]["row_count"] > 0
    msgs = client.get(f"/api/chat/conversations/{conv['id']}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]


def _publish_revision(client, kind, key, version):
    base = f"/api/studio/{kind}/{key}/versions/{version}"
    assert client.post(f"{base}/validate").json()["ok"]
    assert client.post(f"{base}/submit").status_code == 200
    assert client.post(f"{base}/approve", json={"note": "ok"}).status_code == 200
    r = client.post(f"{base}/publish")
    assert r.status_code == 200, r.text
    return r.json()


def test_capability_edit_versioning_and_test(client):
    cap = client.get("/api/capabilities/VM-002").json()
    body = {k: cap[k] for k in ("name", "domain", "description", "business_objective", "required_entities", "required_relationships", "required_attributes",
                                "methodology", "time_windows", "dimensions", "detection_criteria", "playbook_key", "parameters", "expected_output",
                                "recommended_actions", "keywords", "example_questions", "priority", "status")}
    body["priority"] = 77
    # a published capability is not edited in place: the change becomes a draft revision that must be reviewed
    upd = client.put("/api/capabilities/VM-002", json=body | {"change_note": "raise priority"})
    assert upd.status_code == 202 and upd.json()["governed"]
    rev = upd.json()["revision"]
    assert client.get("/api/capabilities/VM-002").json()["priority"] == cap["priority"]  # live definition untouched
    _publish_revision(client, "capability_revision", "VM-002", rev["version"])
    live = client.get("/api/capabilities/VM-002").json()
    assert live["version"] == cap["version"] + 1 and live["priority"] == 77
    restored = client.post(f"/api/capabilities/VM-002/versions/{cap['version']}/restore")
    assert restored.status_code == 202
    _publish_revision(client, "capability_revision", "VM-002", restored.json()["revision"]["version"])
    assert client.get("/api/capabilities/VM-002").json()["priority"] == cap["priority"]
    assert client.post("/api/capabilities/VM-002/status/inactive").json()["status"] == "inactive"
    assert client.post("/api/capabilities/VM-002/status/active").json()["status"] == "active"
    t = client.post("/api/capabilities/VM-002/test", json={}).json()
    assert t["status"] in ("ok", "no_signal") and t["steps"]
    usage = client.get("/api/capabilities/VM-002/usage").json()
    assert usage["depends_on"]["playbook"] == cap["playbook_key"] and len(usage["revisions"]) >= 2


def test_capabilities_filter_by_analytical_perspective(client):
    every = client.get("/api/capabilities?domain=vulnerability").json()
    assert {c["analytics_type"] for c in every} == {"descriptive", "diagnostic", "predictive", "prescriptive"}
    pred = client.get("/api/capabilities?domain=vulnerability&analytics_type=predictive").json()
    ids = {c["id"] for c in pred}
    assert {"VM-022", "VM-023", "VM-024", "VM-025"} <= ids
    # a capability is listed under every perspective it supports, not only its primary one
    assert all("predictive" in c["analytics_perspectives"] for c in pred)
    presc = {c["id"] for c in client.get("/api/capabilities?analytics_type=prescriptive").json()}
    assert {"VM-026", "VM-029", "VM-022", "VM-013"} <= presc  # VM-022 and VM-013 support it as a secondary perspective
    cap = client.get("/api/capabilities/VM-022").json()
    for k in ("business_questions", "history_requirements", "limitations", "confidence_requirements", "follow_ups"):
        assert cap[k], k


def test_playbook_create_and_edit(client):
    client.delete("/api/playbooks/exception_hygiene_review")
    src = client.get("/api/playbooks/ranked_entity_analysis").json()
    pb = client.post("/api/playbooks", json={"name": "Exception hygiene review", "domain": "vulnerability", "steps": src["steps"],
                                             "parameters": src["parameters"]})
    assert pb.status_code == 201, pb.text
    pb = pb.json()
    steps = pb["steps"] + [{"id": "extra_check", "type": "condition", "name": "Any rows?", "expression": "flagged_count > 0", "else": "stop"}]
    upd = client.put(f"/api/playbooks/{pb['key']}", json={"name": pb["name"], "domain": pb["domain"], "steps": steps, "parameters": pb["parameters"]})
    assert upd.status_code == 200 and upd.json()["steps"][-1]["id"] == "extra_check"
    bad = client.put(f"/api/playbooks/{pb['key']}", json={"name": pb["name"], "steps": [{"id": "x", "type": "shell"}]})
    assert bad.status_code == 422


def test_scheduled_job_run_and_email_preview(client):
    job = client.post("/api/jobs", json={"name": "Weekly VM report", "domain": "vulnerability", "capability_ids": ["VM-001", "VM-005"],
                                         "frequency": "weekly", "schedule": {"day_of_week": "mon", "time": "08:00"}, "timezone": "America/New_York",
                                         "recipients": ["ciso@example.com"], "lookback_days": 90})
    assert job.status_code == 201, job.text
    job = job.json()
    assert job["next_run_at"] and "Mon" in job["schedule_description"]
    assert client.post("/api/jobs", json={"name": "bad tz", "domain": "soc", "timezone": "Mars/Base"}).status_code == 422

    run_id = client.post(f"/api/jobs/{job['id']}/run").json()["run_id"]
    for _ in range(120):
        run = client.get(f"/api/jobs/runs/{run_id}").json()
        if run["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.5)
    assert run["status"] == "succeeded", run
    assert run["signals_found"] > 0 and run["email_id"] and run["investigation_id"]

    preview = client.post(f"/api/jobs/{job['id']}/preview-email").json()
    assert "<html" in preview["html"].lower() and "Weekly VM report" in preview["html"]
    email = client.get(f"/api/email/{run['email_id']}").json()
    assert email["mode"] == "dev" and email["recipients"] == ["ciso@example.com"]
    assert client.post("/api/email/test", json={"recipients": ["sec@example.com"]}).status_code == 201

    inv = client.get(f"/api/investigations/{run['investigation_id']}").json()
    assert inv["mode"] == "scheduled" and inv["steps"] and inv["queries"] and inv["insights"]


def test_feedback(client):
    ins = client.get("/api/insights?limit=1").json()[0]
    assert client.post(f"/api/insights/{ins['id']}/feedback", json={"rating": "useful"}).status_code == 201
    assert client.post(f"/api/insights/{ins['id']}/feedback", json={"rating": "meh"}).status_code == 422


def test_settings_never_expose_secrets(client):
    s = client.get("/api/settings").json()
    blob = str(s).lower()
    assert "secforce:secforce" not in blob and "secforce_reader:secforce_reader" not in blob
    r = client.put("/api/settings/llm", json={"values": {"anthropic_api_key": "sk-ant-should-not-store", "temperature": 0.2}})
    assert r.status_code == 200
    assert "sk-ant" not in str(client.get("/api/settings").json())


def test_explorer_query_preview_is_governed(client):
    ok = client.post("/api/explorer/query", json={"sql": "SELECT name, criticality FROM secdata.applications"}).json()
    assert ok["ok"] and ok["row_count"] == 100
    blocked = client.post("/api/explorer/query", json={"sql": "SELECT * FROM public.app_settings"}).json()
    assert not blocked["ok"]
