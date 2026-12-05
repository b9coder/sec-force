"""Integration tests: application risk model views and the conversational exploration flow."""
import pytest

from secforce_shared.data_access.executor import QueryExecutor
from secforce_agent.exploration.applications import LENSES, ApplicationRiskModel
from secforce_shared.testing import sse_events

pytestmark = pytest.mark.integration


@pytest.fixture
def model(db):
    return ApplicationRiskModel(QueryExecutor(db, max_rows=20000))


def test_rank_is_sorted_explained_and_query_backed(model):
    for lens in LENSES:
        v = model.rank(lens, 5)
        scores = [r["score"] for r in v["rows"]]
        assert len(scores) == 5 and scores == sorted(scores, reverse=True) and 0 < scores[-1] <= 100
        assert v["population"] == len(model.apps)
        for r in v["rows"]:
            assert r["drivers"] and abs(sum(r["groups"].values()) - r["score"]) < 0.6
    assert all(q["status"] == "ok" for q in model.ex.log)  # every query passed the read-only validator


def test_profile_and_comparison(model):
    top = model.rank("risk", 4)["rows"]
    p = model.profile(top[0]["id"])
    assert p["lenses"]["risk"]["rank"] == 1 and p["entity"]["name"] == top[0]["name"]
    assert len(p["trend"]) == 12 and p["kpis"] and p["signals"]
    assert len(p["vulnerabilities"]) == min(25, p["summary"]["open_vulns"])
    c = model.compare([r["id"] for r in top])
    assert [e["name"] for e in c["entities"]] == [r["name"] for r in top]
    assert all(len(row["values"]) == 4 for row in c["matrix"]) and c["chart"] and c["entities"][0]["why"]


def test_conversational_drill_down_flow(client):
    cid = client.post("/api/chat/conversations", json={"title": "exploration"}).json()["id"]

    def ask(q):
        ev = sse_events(client.post(f"/api/chat/conversations/{cid}/messages", json={"content": q}))
        assert not [d for e, d in ev if e == "error"]
        return next(d for e, d in ev if e == "result")

    r1 = ask("Show me the top four applications with the highest security concerns.")
    v1 = r1["views"][0]
    assert v1["type"] == "ranked_table" and len(v1["rows"]) == 4 and r1["narrative"] and r1["plan"]["kind"] == "exploration"
    assert v1["queries"] and all("sql" in q for q in v1["queries"])

    r2 = ask("Drill into the second one")
    assert r2["views"][0]["type"] == "entity_profile" and r2["views"][0]["entity"]["id"] == v1["rows"][1]["id"]

    r3 = ask("Show me the top applications across the enterprise that are not getting remediated")
    assert r3["views"][0]["lens"] == "remediation"

    r4 = ask("Compare these applications and explain why they are considered high risk.")
    v4 = r4["views"][0]
    assert v4["type"] == "comparison" and [e["id"] for e in v4["entities"]] == [r["id"] for r in r3["views"][0]["rows"]][:6]
    assert "explore" in [s["node"] for s in client.get(f"/api/investigations/{r4['investigation_id']}").json()["steps"]]

    # analytical questions still go through the capability pipeline, and set the focus for follow-ups
    r5 = ask("Which applications are not remediating vulnerabilities effectively?")
    assert not r5["views"] and r5["insights"] and r5["focus"]["entity_type"] == "application"
    r6 = ask("compare the top 3")
    assert r6["views"][0]["type"] == "comparison" and [e["id"] for e in r6["views"][0]["entities"]] == r5["focus"]["ids"][:3]
