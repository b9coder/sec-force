"""The execution trail: one ordered record of the plan, its execution (SQL and Python) and its output."""
import pytest

from secforce_agent.agents.runner import start_investigation
from secforce_agent.agents.trail import compact
from secforce_shared.models import Investigation

pytestmark = pytest.mark.integration


def test_trail_joins_plan_execution_and_output(db):
    r = start_investigation(db, mode="interactive", question="Which applications are not remediating vulnerabilities effectively?",
                            initiated_by="test")
    assert r["status"].startswith("completed") and r["has_trail"]
    t = db.get(Investigation, r["investigation_id"]).trail
    keys = [s["key"] for s in t["stages"]]
    # stages run in the order the agent works, from the question to the answer
    assert keys == ["understand", "domain", "context", "capabilities", "plan", "execute", "signals", "output"]
    stage = {s["key"]: s for s in t["stages"]}
    assert "Vulnerability Management" in stage["domain"]["highlights"]["domains"]
    assert "VM-001" in [c["id"] for c in stage["capabilities"]["highlights"]["selected"]]
    assert all(c["why"] for c in stage["capabilities"]["highlights"]["selected"])

    # every governed query appears exactly once: under a playbook step or under the node that ran it
    runs = stage["execute"]["highlights"]["runs"]
    in_steps = [q for run in runs for st in run["steps"] for q in st["queries"]]
    in_nodes = [q for s in t["stages"] for n in s["nodes"] for q in n["queries"]]
    assert len(in_steps) + len(in_nodes) == t["totals"]["queries"] == len(db.get(Investigation, r["investigation_id"]).queries)

    vm1 = next(run for run in runs if run["capability_id"] == "VM-001")
    sql_steps = [st for st in vm1["steps"] if st["type"] == "sql" and st["status"] == "ok"]
    assert sql_steps and all(st["queries"] and st["queries"][0]["sql"].lstrip().upper().startswith(("SELECT", "WITH")) for st in sql_steps)
    py_steps = [st for st in vm1["steps"] if st["python"] and st["status"] == "ok"]
    assert py_steps and all(st["function"] for st in py_steps)
    # the source of each registered function that ran is included once
    for st in py_steps:
        assert "def " in t["functions"][st["function"]]["source"]
    assert vm1["detection_criteria"]

    sig = stage["signals"]["highlights"]["signals"]
    assert sig and len(sig) == len(r["insights"]) and sig[0]["detection_criteria"]
    assert stage["output"]["highlights"]["narrative"] == r["narrative"]
    assert t["totals"]["python_steps"] >= len(py_steps)


def test_trail_endpoint(client, db):
    r = start_investigation(db, mode="interactive", question="Is incident volume increasing?", initiated_by="test")
    res = client.get(f"/api/investigations/{r['investigation_id']}/trail")
    assert res.status_code == 200
    body = res.json()
    assert body["investigation_id"] == r["investigation_id"] and body["stages"]
    assert client.get(f"/api/investigations/{r['investigation_id']}").json()["has_trail"] is True
    assert client.get("/api/investigations/inv_missing/trail").status_code == 404


def test_compact_bounds_outputs():
    out = compact({"rows": list(range(40)), "text": "x" * 2000, "deep": {"a": {"b": {"c": {"d": 1}}}}})
    assert out["rows"][-1] == "… 35 more" and len(out["rows"]) == 6
    assert len(out["text"]) <= 601
    assert out["deep"]["a"]["b"]["c"] == "…"


def test_exploration_answer_trail_shows_its_sql_and_pandas_steps(db):
    r = start_investigation(db, mode="interactive", question="Show me the top four applications with the highest security concerns",
                            initiated_by="test")
    t = db.get(Investigation, r["investigation_id"]).trail
    stage = {s["key"]: s for s in t["stages"]}
    assert {"domain", "capabilities", "execute"} <= set(stage)
    assert stage["domain"]["highlights"]["domains"] == ["Vulnerability Management"]
    run = stage["execute"]["highlights"]["runs"][0]
    assert run["capability_id"] == "explore"
    sql = [st for st in run["steps"] if st["type"] == "sql"]
    py = [st for st in run["steps"] if st["python"]]
    assert sql and all(st["queries"][0]["sql"] for st in sql) and py
    assert all("def " in t["functions"][st["function"]]["source"] for st in py)
    assert len(sql) == t["totals"]["queries"] - sum(len(n["queries"]) for s in t["stages"] for n in s["nodes"])
