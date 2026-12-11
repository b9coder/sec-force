"""Follow-ups in a conversation that already shows signals: naming something from a signal does not make a question a
drill-down into it. Records requests get records, new analyses get capabilities, and only questions about the signal
investigate it. The language model decides when available; rules check it and decide alone otherwise."""
import pytest

from secforce_agent.agents.llm import FollowUp, LLMClient, Understanding
from secforce_agent.investigation import follow_up
from tests.test_signal_investigation import _ask, _seed

pytestmark = pytest.mark.integration


def _records(result):
    return next((v for v in (result.get("analysis") or {}).get("views") or [] if v.get("kind") == "records"), None)


@pytest.fixture
def convo(db, admin_db, client):
    cid, r, by = _seed(db, admin_db, client, "follow-ups")
    apps = by["VM-001"]
    name = apps["affected_entities"][0]["name"]
    return cid, apps, name


def test_rules_send_record_requests_to_records_and_questions_to_the_signal(client, convo):
    cid, apps, name = convo
    # "these" right after the signal: every application of the signal (not only the few its card lists), as records
    t = _ask(client, cid, "show me all the vulns for these applications")
    tv = _records(t)
    assert not t.get("drilldown") and tv and tv["entity"] == "vulnerability" and len(tv["anchor"]["ids"]) == apps["affected_count"]
    # the screenshot: "show me all vulns for risk service" after a signal about that application
    a = _ask(client, cid, f"show me all vulns for {name.lower()}")
    v = _records(a)
    assert not a.get("drilldown") and v and v["entity"] == "vulnerability" and v["anchor"]["entity"] == "application"
    assert name in v["anchor"]["names"] and v["row_count"] > 0
    # the same application, asked about: the signal drill-down
    d = _ask(client, cid, f"Tell me more about {name}")
    assert d.get("drilldown") and d["drilldown"]["signal"]["title"] == apps["title"]


def test_needs_attention_is_an_analysis_not_every_record(client):
    conv = client.post("/api/chat/conversations", json={}).json()["id"]
    a = _ask(client, conv, "show me apps which require immediate attention from vuln perspective")
    assert _records(a) is None and a["capabilities"], "ranked by capabilities, not a list of all applications"


def _model(kind, signal=None, confidence="high"):
    def understand(self, question, domains, capabilities, entities, conversation=None):
        u = Understanding(intent="question", follow_up=FollowUp(kind=kind, signal=signal, confidence=confidence, why="test") if conversation else None)
        return u
    return understand


def test_the_model_decides_and_the_rules_check_it(db, convo, monkeypatch):
    from secforce_agent.agents.runner import _runtime
    from secforce_agent.investigation import runner as si

    cid, apps, name = convo
    rt = _runtime(db, None)
    q = f"what is going on with {name}"
    res = si.route(db, q, {}, cid)
    assert res and res.get("signals")
    monkeypatch.setattr(LLMClient, "understand", _model("records"))
    d = follow_up.decide(db, rt, q, res)
    assert d["path"] == "pipeline" and d["kind"] == "records" and d["decided_by"] == "language model"
    # a signal number outside the conversation is not used; the rules' pick stands
    monkeypatch.setattr(LLMClient, "understand", _model("signal", signal=99))
    assert follow_up.decide(db, rt, q, res)["resolution"]["signals"][0]["id"] == apps["id"]
    # low confidence: the rules decide ("what is going on" refers to the signal)
    monkeypatch.setattr(LLMClient, "understand", _model("records", confidence="low"))
    d = follow_up.decide(db, rt, q, res)
    assert d["path"] == "signal" and d["decided_by"] == "rules"
    # the signal's own card or title quoted back never asks the model
    monkeypatch.setattr(LLMClient, "understand", lambda *a, **k: pytest.fail("model called for an explicit signal"))
    assert follow_up.decide(db, rt, f'Investigate "{apps["title"]}"', {**res, "reason": "named by its title"})["path"] == "signal"


def test_conversation_text_numbers_the_signals(convo, db):
    from secforce_agent.investigation.resolve import conversation_signals
    from secforce_shared.ontology.service import OntologyService

    cid, apps, name = convo
    text = follow_up.conversation_text(conversation_signals(db, OntologyService(db), cid))
    assert text.startswith("1. ") and name in text


def test_follow_up_evaluation_passes_with_the_rules(db):
    from secforce_agent.agents import follow_up_eval

    ev = follow_up_eval.evaluate(db, llm="off")
    print(follow_up_eval.report(ev))
    assert ev["scored"] == ev["cases"] - 2 and ev["passed"] == ev["scored"], follow_up_eval.report(ev)
