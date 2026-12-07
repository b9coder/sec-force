"""Evidence-backed signal investigation: the acceptance scenarios, end to end through the chat API on the sample data.

One conversation starts from an analysis with three independent signals (applications, components, servers). The user
then investigates them in any order, returns to an earlier branch, compares, pivots to related entities, links two
signals, inspects the evidence and the supporting records, and meets an ambiguous reference and a changed finding.
"""
import pytest

from secforce_agent.agents.runner import start_investigation
from secforce_shared.models import Insight, Investigation, InvestigationBranch, Message, SignalEvidence, SignalLink
from secforce_shared.testing import sse_events

pytestmark = pytest.mark.integration

CAPS = ["VM-001", "VM-021", "VM-017"]  # applications, components, servers


def _seed(db, admin_db, client, title="investigation"):
    from chat_api.routers.agent import _message_meta

    cid = client.post("/api/chat/conversations", json={"title": title}).json()["id"]
    r = start_investigation(db, mode="interactive", question="Which applications, components and servers are slow to remediate?",
                            capability_ids=CAPS, conversation_id=cid, initiated_by="test")
    admin_db.add(Message(conversation_id=cid, role="user", content="Which applications, components and servers are slow to remediate?"))
    admin_db.add(Message(conversation_id=cid, role="assistant", content=r["narrative"], investigation_id=r["investigation_id"], meta=_message_meta(r)))
    admin_db.commit()
    by = {i["capability_id"]: i for i in r["insights"]}
    return cid, r, by


def _ask(client, cid, q, **kw):
    ev = sse_events(client.post(f"/api/chat/conversations/{cid}/messages", json={"content": q, **kw}))
    errs = [d for e, d in ev if e == "error"]
    assert not errs, errs
    return next(d for e, d in ev if e == "result")


def test_progressive_investigation_of_independent_signals(db, admin_db, client):
    cid, r, by = _seed(db, admin_db, client)
    apps, comps, srvs = by["VM-001"], by["VM-021"], by["VM-017"]

    # 1. three independent signals, each with an evidence package that can reproduce it
    for s in (apps, comps, srvs):
        p = db.query(SignalEvidence).filter(SignalEvidence.signal_id == s["id"]).one()
        assert p.entities and p.fingerprint and p.record_ref.get("metric") and p.detection["capability_id"] == s["capability_id"]
        assert p.versions["capability"]["id"] == s["capability_id"] and p.versions["ontology"] and p.queries
        assert p.statements["facts"] and p.statements["questions"]
    assert db.query(SignalEvidence).filter(SignalEvidence.signal_id == comps["id"]).one().entity_key == "vulnerability.component"
    # every flagged entity is kept, not only the top ones the signal card lists ("18 applications", 6 listed)
    pa = db.query(SignalEvidence).filter(SignalEvidence.signal_id == apps["id"]).one()
    assert apps["affected_count"] > len(apps["affected_entities"]) and len(pa.entities) == apps["affected_count"]

    # 2. applications first: their own branch, a visible plan, per-application measures against all applications
    a1 = _ask(client, cid, "Tell me more about these applications")
    d1 = a1["drilldown"]
    assert d1["signal"]["id"] == apps["id"] and d1["mode"] == "profile" and a1["status"].startswith("completed")
    assert d1["signal"]["entity_count"] == apps["affected_count"]
    assert d1["revalidation"]["status"] == "reproduced"  # first visit re-runs the detection on the original window
    kinds = [s["kind"] for s in d1["plan"]]
    assert kinds.count("measure") >= 5 and "python" in kinds and all(s["status"] in ("completed", "skipped") for s in d1["plan"])
    assert d1["sections"]["facts"] and "Observed in the data" in a1["narrative"]
    app_branch = d1["branch"]["id"]

    # 3. then the components, without losing the application branch
    a2 = _ask(client, cid, "Now investigate the three components")
    d2 = a2["drilldown"]
    assert d2["signal"]["id"] == comps["id"] and d2["branch"]["id"] != app_branch
    assert {b["signal_id"] for b in a2["branches"]} == {apps["id"], comps["id"]}

    # 4. then the servers
    a3 = _ask(client, cid, "What is happening with those servers?")
    assert a3["drilldown"]["signal"]["id"] == srvs["id"]

    # 5. back to the applications with a contextual follow-up: same branch, second turn
    a4 = _ask(client, cid, "How is the remediation of these applications trending?")
    d4 = a4["drilldown"]
    assert d4["signal"]["id"] == apps["id"] and d4["branch"]["id"] == app_branch and d4["branch"]["turns"] == 2
    trend = [t for t in d4["tables"] if t["kind"] == "trend"]
    assert trend and len(trend[0]["rows"]) >= 3 and d4["revalidation"] is None  # not re-checked on every turn

    # a bare pronoun continues the branch the user is in
    a4b = _ask(client, cid, "Why are they flagged?")
    assert a4b["drilldown"]["signal"]["id"] == apps["id"] and a4b["drilldown"]["mode"] == "explain"
    assert any("Criteria" in f for f in a4b["drilldown"]["sections"]["facts"])

    # 6. compare two of the affected applications by name
    names = [e["name"] for e in apps["affected_entities"][:2]]
    a5 = _ask(client, cid, f"Compare these two applications: {names[0]} and {names[1]}")
    d5 = a5["drilldown"]
    assert d5["mode"] == "compare" and {e["name"] for e in d5["signal"]["entities"]} == set(names)
    assert d5["sections"]["interpretations"]

    # 7. related components and servers, from the data (many-to-many), with overlap against the other signals
    a6 = _ask(client, cid, "Which components and servers are related to the affected applications?")
    d6 = a6["drilldown"]
    assert d6["signal"]["id"] == apps["id"] and d6["mode"] == "related"
    rel = {t["target"]: t for t in d6["tables"] if t["kind"] == "related"}
    assert {"vulnerability.component", "server"} <= set(rel) and rel["server"]["total"] > 0 and rel["vulnerability.component"]["total"] > 0
    assert any(r.get("flagged_in") for r in rel["vulnerability.component"]["rows"]) or any(r.get("flagged_in") for r in rel["server"]["rows"])
    overlaps = db.query(SignalLink).filter(SignalLink.from_signal_id == apps["id"], SignalLink.kind == "overlaps").all()
    assert overlaps and all(l.basis.get("causal") is False for l in overlaps)

    # linking two signals: association, never causation
    a7 = _ask(client, cid, "Are these servers contributing to the application remediation delays?")
    d7 = a7["drilldown"]
    assert d7["mode"] == "relation" and d7["signal"]["id"] == apps["id"] and d7["others"][0]["id"] == srvs["id"]
    assert any(l["kind"] == "associated_with" and l["basis"]["causal"] is False for l in d7["links"])
    assert "cause" not in " ".join(d7["sections"]["facts"]).lower()

    # 8. deeper investigation discovered new signals, linked to their parent, in the branch, each with its own evidence
    kids = db.query(Insight).filter(Insight.parent_id == apps["id"]).all()
    assert kids and all(k.branch_id == app_branch and k.root_investigation_id == r["investigation_id"] for k in kids)
    for k in kids:
        assert db.query(SignalLink).filter(SignalLink.from_signal_id == k.id, SignalLink.to_signal_id == apps["id"], SignalLink.kind == "child_of").one()
        pk = db.query(SignalEvidence).filter(SignalEvidence.signal_id == k.id).one()
        assert pk.detection["type"] == "investigation" and pk.detection["parent_signal_id"] == apps["id"]
    detail = client.get(f"/api/signals/{apps['id']}").json()
    assert {c["id"] for c in detail["children"]} == {k.id for k in kids} and detail["evidence"]["fingerprint"]

    # 9. exactly which data and criteria support a finding: the evidence package and the supporting records, paged
    ev = detail["evidence"]
    assert ev["detection"]["criteria"] and ev["provenance"]["data_sources"] and ev["queries"][0]["sql"]
    p1 = client.get(f"/api/signals/{apps['id']}/records", params={"page": 1, "page_size": 10}).json()
    p2 = client.get(f"/api/signals/{apps['id']}/records", params={"page": 2, "page_size": 10}).json()
    assert p1["pagination"]["total"] > 10 and len(p1["rows"]) == 10
    assert not {x["vulnerability_id"] for x in p1["rows"]} & {x["vulnerability_id"] for x in p2["rows"]}
    full = {e["name"] for e in ev["entities"]}
    assert {x["application"] for x in p1["rows"]} <= full
    rec = _ask(client, cid, "Show the supporting records for these applications")
    assert rec["drilldown"]["mode"] == "records" and rec["drilldown"]["records"]["rows"]

    # every follow-up is its own audited investigation, linked to the branch and the original analysis
    runs = db.query(Investigation).filter(Investigation.branch_id == app_branch).all()
    assert len(runs) >= 6 and all(x.mode == "drilldown" and x.parent_id == r["investigation_id"] and x.queries is not None for x in runs)
    assert client.get(f"/api/chat/conversations/{cid}/branches").json()[0]["runs"]


def test_ambiguous_reference_and_changed_evidence(db, admin_db, client):
    cid, r, by = _seed(db, admin_db, client, "ambiguity")
    # two signals about teams (VM-014 bottlenecks, VM-012 effectiveness): "these teams" is genuinely ambiguous
    teams = [i for i in r["insights"] if i.get("entity_type") == "team"]
    if len(teams) >= 2:
        a = _ask(client, cid, "Tell me more about these teams")
        assert a["status"] == "needs_clarification" and a["drilldown"]["clarify"]["options"]
        assert len(a["follow_ups"]) >= 2
        pick = _ask(client, cid, a["follow_ups"][0])  # the option quotes the signal's title
        assert pick["drilldown"]["signal"]["title"] in a["follow_ups"][0]

    # the Investigate action names the signal explicitly
    srv = by["VM-017"]
    x = _ask(client, cid, "Investigate this signal further", signal_id=srv["id"])
    assert x["drilldown"]["signal"]["id"] == srv["id"]

    # a finding whose recorded values no longer match is reported as changed, not silently replaced
    p = db.query(SignalEvidence).filter(SignalEvidence.signal_id == srv["id"]).one()
    ents = [dict(e) for e in p.entities]
    ents[0]["metrics"] = {k: (v + 1 if isinstance(v, (int, float)) else v) for k, v in ents[0]["metrics"].items()}
    p.entities, p.fingerprint = ents, "tampered"
    db.commit()
    rv = client.post(f"/api/signals/{srv['id']}/revalidate").json()
    assert rv["status"] == "changed" and rv["moved"]

    # a new, unrelated question still goes to the normal analysis pipeline
    n = _ask(client, cid, "Is incident volume increasing across the enterprise?")
    assert not n.get("drilldown")
