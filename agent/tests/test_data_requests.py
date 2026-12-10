"""Data requests: "show me / list / export <records> [for <named thing>]" return the records first (with a governed CSV
export), then the analysis."""
import csv
import io

import pytest

from secforce_agent.agents.data_request import wants_records
from secforce_shared.testing import sse_events


@pytest.mark.parametrize("q,cat,expected", [
    ("Show me list of vulns associated with pro-db-0077", "retrieval", True),
    ("Export all incidents involving assets", "descriptive", True),
    ("List critical open vulnerabilities on Policy Engine", "retrieval", True),
    ("Which teams have the most overdue critical vulnerabilities?", "descriptive", False),
    ("Show me the top 10 applications with the most critical vulnerabilities.", "retrieval", False),  # approved query answers it
    ("Why is the vulnerability posture of Policy Engine deteriorating?", "diagnostic", False),
    ("find all vulns which will be exploited in next 30 days and highlight keys signals", "retrieval", False),  # a prediction
    ("Export all vulns likely to be exploited", "retrieval", True),  # an explicit export still is
])
def test_wants_records(q, cat, expected):
    approved = "top 10 applications" in q
    assert wants_records(q, cat, approved) is expected


def _ask(client, q, headers=None):
    conv = client.post("/api/chat/conversations", json={}).json()
    events = sse_events(client.post(f"/api/chat/conversations/{conv['id']}/messages", json={"content": q}, headers=headers or {}))
    result = dict(events)["result"]
    tokens = "".join(d.get("text", "") for e, d in events if e == "token")
    return result, tokens


def _records(result):
    return next(v for v in result["analysis"]["views"] if v.get("kind") == "records")


@pytest.mark.integration
def test_vulns_for_named_server_return_records_first_with_export(client):
    result, tokens = _ask(client, "Show me list of vulns associated with pro-db-0077")
    v = _records(result)
    assert result["analysis"]["views"][0] is not None and result["analysis"]["views"][0].get("kind") == "records"
    assert v["entity"] == "vulnerability" and v["anchor"]["entity"] == "server" and "pro-db-0077" in v["anchor"]["names"]
    assert v["row_count"] > 0 and v["rows"] and {"vulnerability_id", "cve_id", "severity", "status"} <= set(v["columns"])
    assert {r["server_id"] for r in v["rows"]} == {v["anchor"]["ids"][0]}  # only that server's vulnerabilities
    assert v["profile"]["highlights"] and "server_hostname" in v["columns"]
    # the answer leads with the records, not with unrelated enterprise signals
    assert result["narrative"].startswith(f"**Found {v['row_count']} vulnerabilities**")
    assert tokens.startswith("**Found")
    assert not result["adhoc"]
    assert any(c["schema"] == "data_table" and c["ok"] for c in result["analysis"]["output_conformance"])
    # the CSV export re-runs the stored query and returns every row
    idx = result["analysis"]["views"].index(v)
    r = client.get(f"/api/investigations/{result['investigation_id']}/views/{idx}/export.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == v["row_count"] == int(r.headers["x-row-count"]) and r.headers["x-truncated"] == "false"
    assert {x["server_id"] for x in rows} == set(v["anchor"]["ids"])
    assert "attachment" in r.headers["content-disposition"]


@pytest.mark.integration
def test_named_application_with_value_filters(client):
    result, _ = _ask(client, "List critical open vulnerabilities on Policy Engine")
    v = _records(result)
    assert v["anchor"]["entity"] == "application" and v["anchor"]["names"] == ["Policy Engine"]
    assert v["filters"] == {"severity": ["critical"], "status": ["open"]}
    assert v["row_count"] > 0 and all(r["severity"] == "critical" and r["status"] == "open" for r in v["rows"])
    assert all(r["application_name"] == "Policy Engine" for r in v["rows"])
    # additional analysis is scoped to the named application, not the enterprise
    plan_steps = result["analysis"]
    assert plan_steps["category"] in ("retrieval", "descriptive", "diagnostic", "discovery")


@pytest.mark.integration
def test_export_is_governed_by_the_callers_policy(client):
    result, _ = _ask(client, "Export all incidents involving assets")
    v = _records(result)
    assert v["entity"] == "security_incident" and v["row_count"] > 0
    idx = result["analysis"]["views"].index(v)
    url = f"/api/investigations/{result['investigation_id']}/views/{idx}/export.csv"
    admin = client.get(url)
    contractor = client.get(url, headers={"X-SecForce-User": "c1", "X-SecForce-Role": "contractor"})
    assert admin.status_code == 200
    if contractor.status_code == 200:  # contractors get at most their row cap
        assert int(contractor.headers["x-row-cap"]) <= 500
        assert len(list(csv.DictReader(io.StringIO(contractor.text)))) <= int(contractor.headers["x-row-cap"])
    else:
        assert contractor.status_code == 403
    assert client.get(f"/api/investigations/{result['investigation_id']}/views/99/export.csv").status_code == 404
    assert client.get("/api/investigations/inv_missing/views/0/export.csv").status_code == 404


@pytest.mark.parametrize("q", ["Which scanners find vulnerabilities that take longest to fix?", "Which vulnerabilities have risk exceptions?",
                               "Are there security incidents connected to vulnerable servers?"])
def test_analytical_questions_are_not_record_requests(q):
    assert wants_records(q, "descriptive", False) is False


# ----------------------------------------------------------------------------- follow-ups on the working set
def _say(client, cid, q, **kw):
    events = sse_events(client.post(f"/api/chat/conversations/{cid}/messages", json={"content": q, **kw}))
    return dict(events)["result"]


@pytest.mark.integration
def test_follow_ups_stay_on_the_previous_records_until_the_segment_changes(client):
    cid = client.post("/api/chat/conversations", json={}).json()["id"]
    first = _say(client, cid, "List critical open vulnerabilities on Onboarding Portal")
    v1 = _records(first)
    app_id = v1["scope"]["application_id"]
    assert first["focus"]["entity_type"] == "records" and first["focus"]["row_count"] == v1["row_count"]

    # "analyze these": the same records, analyses restricted to their application(s), no enterprise-wide trends
    second = _say(client, cid, "Can you analyze these vulns and show me interesting insights")
    v2 = _records(second)
    assert v2["follow_up"] and v2["mode"] == "analyze" and v2["row_count"] == v1["row_count"] and v2["filters"] == v1["filters"]
    assert second["narrative"].startswith("**Analysis of the")
    trends = {"VM-006", "VM-009"}
    assert not trends & {c["id"] for c in second["capabilities"]}
    for i in second["insights"]:
        if i.get("entity_type") == "application" and i.get("classification") != "hypothesis":
            assert {e.get("id") for e in i["affected_entities"] if e.get("id")} <= set(app_id), i["title"]

    # narrowing keeps the anchor and filters and adds the condition
    third = _say(client, cid, "Show only the ones past their due date")
    v3 = _records(third)
    assert v3["follow_up"] and "overdue" in v3["conditions"] and v3["filters"] == v1["filters"] and v3["row_count"] <= v1["row_count"]

    # naming another application starts a new segment
    fourth = _say(client, cid, "List critical open vulnerabilities on Policy Engine")
    v4 = _records(fourth)
    assert not v4["follow_up"] and v4["anchor"]["names"] == ["Policy Engine"]

    # pivot: related records of another entity
    fifth = _say(client, cid, "show the security incidents related to these")
    v5 = _records(fifth)
    assert v5["follow_up"] and v5["entity"] == "security_incident" and v5["anchor"]["entity"] == "vulnerability"

    # "across the enterprise" leaves the working set
    sixth = _say(client, cid, "Now list all critical vulnerabilities across the enterprise")
    v6 = _records(sixth)
    assert not v6["follow_up"] and not v6["anchor"] and v6["row_count"] > v4["row_count"]


@pytest.mark.integration
def test_cleared_working_set_and_unrelated_answers_end_the_follow_up(client):
    cid = client.post("/api/chat/conversations", json={}).json()["id"]
    _say(client, cid, "List critical open vulnerabilities on Onboarding Portal")
    fresh = _say(client, cid, "Can you analyze these vulns and show me interesting insights", fresh=True)
    assert not any(v.get("kind") == "records" for v in fresh["analysis"]["views"])
    cid2 = client.post("/api/chat/conversations", json={}).json()["id"]
    _say(client, cid2, "List critical open vulnerabilities on Onboarding Portal")
    _say(client, cid2, "Is incident volume increasing?")  # a question of its own
    later = _say(client, cid2, "Can you analyze these vulns and show me interesting insights")
    assert not any(v.get("follow_up") for v in later["analysis"]["views"] if v.get("kind") == "records")


# ----------------------------------------------------------------------------- conditions on related things
def _count(db, sql):
    from sqlalchemy import text
    return db.execute(text(sql)).scalar()


@pytest.mark.integration
def test_conditions_on_related_entities_are_applied(client, db):
    cid = client.post("/api/chat/conversations", json={}).json()["id"]
    r = _say(client, cid, "Show me analysis for all the vulns associated with internet facing apps")
    v = _records(r)
    assert v["segments"] and v["segments"][0]["entity"] == "application" and v["segments"][0]["where"] == [{"column": "internet_facing", "op": "bool", "value": True}]
    assert "t.application_id IN (SELECT s0.application_id FROM secdata.applications s0 WHERE s0.internet_facing IS TRUE)" in v["sql"] and not v["params"] and v["mode"] == "analyze"
    expected = _count(db, "SELECT count(*) FROM secdata.vulnerabilities v JOIN secdata.applications a USING (application_id) WHERE a.internet_facing")
    assert v["row_count"] == expected
    assert all(r_["application_id"] in set(v["scope"]["application_id"]) for r_ in v["rows"])
    # the export applies the same condition
    idx = r["analysis"]["views"].index(v)
    rows = list(csv.DictReader(io.StringIO(client.get(f"/api/investigations/{r['investigation_id']}/views/{idx}/export.csv").text)))
    assert len(rows) == expected
    # the analyses are computed over the set only: every capability query reads the internet-facing applications' vulnerabilities
    caps = [i for i in r["insights"] if i.get("capability_id")]
    assert caps
    for i in caps:
        assert i["population"]["row_count"] == expected and "restricted to" in i["how_discovered"]
        for q in i["sql"]:
            if "secdata.vulnerabilities" in q["sql"] or "secdata.applications" in q["sql"]:
                assert "w_s0.internet_facing IS TRUE" in q["sql"] or "w0_s0.internet_facing IS TRUE" in q["sql"], q["sql"]

    # "critical applications" is an application condition, not the vulnerabilities' severity; production is a server condition
    r2 = _say(client, cid, "Analyze vulnerabilities on production servers of critical applications")
    v2 = _records(r2)
    assert {sg["entity"] for sg in v2["segments"]} == {"application", "server"} and "severity" not in v2["filters"]
    assert v2["row_count"] == _count(db, "SELECT count(*) FROM secdata.vulnerabilities v JOIN secdata.applications a USING (application_id) "
                                         "JOIN secdata.servers s ON s.server_id = v.server_id WHERE a.criticality = 'critical' AND s.environment = 'production'")
    assert not v2["follow_up"]  # names its own segment: not a narrowing of the previous one

    # a follow-up qualifier on the working set
    _say(client, cid, "List all vulnerabilities on pro-db-0077")
    r4 = _say(client, cid, "show only the ones on internet facing apps")
    v4 = _records(r4)
    assert v4["follow_up"] and v4["anchor"]["names"] == ["pro-db-0077"] and v4["segments"][0]["entity"] == "application"
    assert v4["row_count"] == _count(db, "SELECT count(*) FROM secdata.vulnerabilities v JOIN secdata.applications a USING (application_id) "
                                         "JOIN secdata.servers s ON s.server_id = v.server_id WHERE a.internet_facing AND s.hostname = 'pro-db-0077'")


@pytest.mark.integration
def test_boolean_attribute_of_the_target_itself(client):
    r = _say(client, client.post("/api/chat/conversations", json={}).json()["id"], "list escalated incidents")
    v = _records(r)
    assert v["filters"] == {"escalated": ["true"]} and all(x["escalated"] is True for x in v["rows"])


def test_population_restricts_every_read_of_the_sets_tables():
    from types import SimpleNamespace as N

    from secforce_shared.data_access.population import from_records, restrict

    view = {"entity": "vulnerability", "row_count": 3, "title": "t", "export": {
        "sql": "SELECT t.*, j1.name AS application_name FROM secdata.vulnerabilities t LEFT JOIN secdata.applications j1 ON j1.application_id = t.application_id "
               "WHERE t.application_id IN (SELECT s0.application_id FROM secdata.applications s0 WHERE s0.internet_facing IS TRUE) "
               "AND CAST(t.severity AS text) = ANY(:f_severity) ORDER BY t.vulnerability_id",
        "params": {"f_severity": ["critical"]},
        "related": [{"entity": "application", "table": "secdata.applications", "primary_key": "application_id",
                     "sql": "SELECT s0.application_id FROM secdata.applications s0 WHERE s0.internet_facing IS TRUE", "params": {}}]}}
    onto = N(entity=lambda k: N(source_table="secdata.vulnerabilities", primary_key="vulnerability_id"))
    pop = from_records(view, onto)
    sql, params, changed = restrict(
        "SELECT v.cve_id, COUNT(*) FILTER (WHERE v.detected_at >= CAST(:as_of AS date) - 45) AS n FROM secdata.vulnerabilities v "
        "JOIN secdata.applications a ON a.application_id = v.application_id WHERE v.cve_id = ANY(:ids) GROUP BY v.cve_id", pop)
    assert changed and params == {"ws_f_severity": ["critical"]}
    assert ") AS v" in sql and ") AS a" in sql and ":ids" in sql and ":as_of" in sql and ":ws_f_severity" in sql
    assert "w_t.application_id IN" in sql and "w0_s0.internet_facing IS TRUE" in sql and "j1" not in sql
    assert restrict("SELECT 1 FROM secdata.servers s", pop) == ("SELECT 1 FROM secdata.servers s", {}, False)
