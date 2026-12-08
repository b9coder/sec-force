"""Drillable figures: every number of an exploration view opens as exactly the records behind it."""
import pytest

from secforce_agent.agents import drill
from secforce_agent.exploration.applications import ApplicationRiskModel
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.testing import sse_events

pytestmark = pytest.mark.integration

FIGURES = [
    {"id": "application:APP024:open_critical", "factor": "open_critical", "count": 6, "entity_id": "APP024", "entity_name": "Advisor API",
     "noun": "open critical vulnerabilities", "target": "vulnerability"},
    {"id": "application:APP024:aged_90", "factor": "aged_90", "count": 6, "entity_id": "APP024", "entity_name": "Advisor API",
     "noun": "critical/high vulnerabilities open more than 90 days", "target": "vulnerability"},
    {"id": "application:APP024:overdue", "factor": "overdue", "count": 8, "entity_id": "APP024", "entity_name": "Advisor API",
     "noun": "open vulnerabilities past their SLA", "target": "vulnerability"},
    {"id": "application:APP024:open_findings", "factor": "open_findings", "count": 0, "entity_id": "APP024", "entity_name": "Advisor API",
     "noun": "open critical/high security findings", "target": "security_finding"},
]


@pytest.mark.parametrize("q, expected", [
    ("show 6 open critical vulns mentioned above", "open_critical"),
    ("list the six critical vulnerabilities", "open_critical"),
    ("show the 8 overdue ones", "overdue"),
    ("which vulnerabilities are past their SLA?", "overdue"),
    ("show the 6 vulns open for more than 90 days", "aged_90"),
    ("show me those aged critical/high vulnerabilities", "aged_90"),
])
def test_follow_ups_match_the_figure_they_mean(q, expected):
    f = drill.match(q, FIGURES)
    assert f and f["factor"] == expected, q


@pytest.mark.parametrize("q", ["show 7 open critical vulns", "show all incidents", "what is the remediation rate?"])
def test_no_figure_when_the_count_or_words_do_not_fit(q):
    assert drill.match(q, FIGURES) is None


def _records(result):
    return next(v for v in result["analysis"]["views"] if v and v.get("kind") == "records")


@pytest.fixture
def model(db):
    return ApplicationRiskModel(QueryExecutor(db, max_rows=20000))


def test_every_profile_number_opens_as_its_records(model, db):
    """For the most concerning applications, every figure's selection returns exactly the records it counted."""
    from secforce_agent.agents import data_request as dr
    from secforce_shared.ontology.service import OntologyService

    onto = OntologyService(db)
    checked = set()
    for app in model.rank("risk", 3)["rows"] + model.rank("remediation", 3)["rows"]:
        view = model.profile(app["id"])
        figs = drill.attach_to_view(view, model)
        assert {f["factor"] for f in figs} >= {"open_critical", "aged_90", "overdue", "sla_breach_rate", "remediation_rate", "mttr_days"}
        assert all(k.get("drill") for k in view["kpis"] if k["key"] in drill.APPLICATION_FIGURES)
        for f in figs:
            spec = drill.spec_for(onto, f)
            assert spec, f["factor"]
            rec = dr.execute(onto, model.ex, spec, policy={"max_rows": 5000}, as_of=model.as_of)
            r = drill.reconcile(rec, spec["figure"])
            assert r["matches"], (app["name"], f["factor"], r["text"], r["added"], r["removed"])
            checked.add(f["factor"])
    assert "open_findings" in checked


def test_ranking_and_comparison_cells_are_drillable(model):
    rank = model.rank("risk", 4)
    drill.attach_to_view(rank, model)
    r = rank["rows"][0]
    assert set(r["drill"]) == {c["key"] for c in rank["columns"] if c["key"] in drill.APPLICATION_FIGURES}
    assert r["drill"]["open_critical"]["question"] == f"Show the {r['metrics']['open_critical']} open critical vulnerabilities of {r['name']}"
    comp = model.compare([x["id"] for x in rank["rows"][:2]])
    drill.attach_to_view(comp, model)
    row = next(m for m in comp["matrix"] if m["factor"] == "overdue")
    assert len(row["drill"]) == 2 and all(d and d["count"] == v for d, v in zip(row["drill"], row["values"]))


def test_follow_up_opens_the_number_from_the_previous_answer(client):
    """The reported case: after a drill-down, "show 6 open critical vulns mentioned above" lists that application's
    6, not every open critical vulnerability in the estate."""
    cid = client.post("/api/chat/conversations", json={"title": "drill"}).json()["id"]

    def ask(q):
        ev = sse_events(client.post(f"/api/chat/conversations/{cid}/messages", json={"content": q}))
        assert not [d for e, d in ev if e == "error"]
        return next(d for e, d in ev if e == "result")

    p = ask("Drill into Advisor API")["views"][0]
    kpi = next(k for k in p["kpis"] if k["key"] == "open_critical")
    n = kpi["value"]
    assert kpi["drill"]["count"] == n

    r = ask(f"show {n} open critical vulns mentioned above")
    v = _records(r)
    assert v["row_count"] == n and v["anchor"]["names"] == ["Advisor API"]
    assert {row["severity"] for row in v["rows"]} == {"critical"} and {row["status"] for row in v["rows"]} == {"open"}
    assert v["drill"]["matches"] and f"These are the {n} open critical vulnerabilities of Advisor API" in r["narrative"]

    # another number of the same profile, after the first drill: still resolvable
    overdue = next(k for k in p["kpis"] if k["key"] == "overdue")
    r2 = ask(overdue["drill"]["question"])
    v2 = _records(r2)
    assert v2["row_count"] == overdue["value"] and v2["drill"]["matches"]

    # no number, but a reference back: stays on the application
    ask("Drill into Advisor API")
    r3 = ask("list its high vulnerabilities")
    v3 = _records(r3)
    assert v3["anchor"]["names"] == ["Advisor API"] and {row["severity"] for row in v3["rows"]} <= {"high"}
    assert "Kept on Advisor API" in r3["narrative"]
