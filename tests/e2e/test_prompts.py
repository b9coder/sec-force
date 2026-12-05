"""Prompt Library: admin management, featured prompts, favorites, execution through the chat workflow, search,
authorization and lifecycle/version traceability."""
import uuid

import pytest

from secforce_shared.testing import sse_events

pytestmark = pytest.mark.integration

ADMIN = {"X-SecForce-User": "admin-ann", "X-SecForce-Role": "admin"}
SME = {"X-SecForce-User": "sme-sam", "X-SecForce-Role": "sme"}
OTHER_SME = {"X-SecForce-User": "sme-olga", "X-SecForce-Role": "sme"}
APPROVER = {"X-SecForce-User": "approver-al", "X-SecForce-Role": "approver"}
USER_A = {"X-SecForce-User": "analyst-a", "X-SecForce-Role": "analyst"}
USER_B = {"X-SecForce-User": "analyst-b", "X-SecForce-Role": "analyst"}

ORIGINAL_FEATURED = [
    "Show me the top four applications with the highest security concerns",
    "Show me the top applications across the enterprise that are not getting remediated",
    "Are there security incidents connected to vulnerable servers?",
    "Which vendors support critical business services and have deteriorating risk?",
]


def _uniq(prefix: str) -> str:
    return f"{prefix} {uuid.uuid4().hex[:8]}"


def _new_prompt(client, headers=ADMIN, **kw):
    body = {"title": _uniq("Test prompt"), "text": "Which applications have the most open critical vulnerabilities?",
            "description": "A test prompt", "domain": "vulnerability", "category": "Testing", "tags": ["test", "critical"],
            "execution_type": "retrieval"} | kw
    r = client.post("/api/admin/prompts", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def _library(client, headers=USER_A, **params):
    r = client.get("/api/prompts/library", params={"page_size": 100} | params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _restore_featured(client):
    # put the seeded featured set back so later tests (and reruns on a reused DB) see the original order
    lib = _library(client, ADMIN, q="", sort="alpha")["items"]
    by_text = {p["text"]: p["id"] for p in lib}
    client.put("/api/admin/prompts/featured/order", json={"ids": [by_text[t] for t in ORIGINAL_FEATURED]}, headers=ADMIN)


def test_seeded_featured_prompts_keep_original_wording_and_order(client):
    _restore_featured(client)
    feat = client.get("/api/prompts/featured", headers=USER_A).json()
    assert [p["text"] for p in feat["items"][:4]] == ORIGINAL_FEATURED
    assert feat["default_tab"] in ("featured", "favorites", "library")
    domains = {d["key"] for d in client.get("/api/prompts/domains", headers=USER_A).json()}
    assert {"vulnerability", "soc", "third_party", "cross_domain"} <= domains


# Scenario 1
def test_admin_creates_edits_and_publishes_a_prompt(client, db):
    p = _new_prompt(client)
    assert p["status"] == "draft" and p["version"] == 1 and p["owner"] == "admin-ann"
    from secforce_shared.models import Prompt

    assert db.get(Prompt, p["id"]) is not None  # stored in the database
    assert p["id"] not in {x["id"] for x in _library(client)["items"]}  # drafts are not in the library

    upd = client.put(f"/api/admin/prompts/{p['id']}", json={**{k: p[k] for k in ("title", "text", "domain", "category", "tags", "execution_type")},
                                                             "description": "Edited description", "change_note": "clarify"}, headers=ADMIN)
    assert upd.status_code == 200 and upd.json()["version"] == 2 and upd.json()["description"] == "Edited description"

    pub = client.post(f"/api/admin/prompts/{p['id']}/publish", headers=ADMIN)
    assert pub.status_code == 200 and pub.json()["status"] == "published" and pub.json()["published_at"]
    lib = _library(client, q=p["title"])["items"]
    assert [x["id"] for x in lib] == [p["id"]] and lib[0]["description"] == "Edited description"
    detail = client.get(f"/api/admin/prompts/{p['id']}", headers=ADMIN).json()
    assert [v["version"] for v in detail["versions"]] == [2, 1]
    assert {"create", "update", "publish"} <= {h["action"] for h in detail["history"]}


def test_invalid_prompts_are_rejected(client):
    bad = client.post("/api/admin/prompts", json={"title": "Broken", "text": "Look at {{app}} please", "domain": "nowhere"}, headers=ADMIN)
    assert bad.status_code == 422
    errors = " ".join(bad.json()["detail"]["errors"])
    assert "Unknown domain" in errors and "{{app}}" in errors


# Scenario 2
def test_featured_management_and_order(client):
    a = _new_prompt(client)
    b = _new_prompt(client)
    for p in (a, b):
        client.post(f"/api/admin/prompts/{p['id']}/publish", headers=ADMIN)
    try:
        current = [p["id"] for p in client.get("/api/prompts/featured", headers=USER_A).json()["items"]]
        r = client.put("/api/admin/prompts/featured/order", json={"ids": [b["id"], a["id"], *current[:2]]}, headers=ADMIN)
        assert r.status_code == 200
        feat = [p["id"] for p in client.get("/api/prompts/featured", headers=USER_A).json()["items"]]
        assert feat == [b["id"], a["id"], *current[:2]]

        # reorder a single prompt and unfeature another
        client.post(f"/api/admin/prompts/{a['id']}/feature", json={"featured_order": 0}, headers=ADMIN)
        client.post(f"/api/admin/prompts/{b['id']}/feature", json={"is_featured": False}, headers=ADMIN)
        feat = [p["id"] for p in client.get("/api/prompts/featured", headers=USER_A).json()["items"]]
        assert feat[0] == a["id"] and b["id"] not in feat

        # the landing page limit is honoured
        client.put("/api/admin/prompts/settings", json={"featured_limit": 2}, headers=ADMIN)
        assert len(client.get("/api/prompts/featured", headers=USER_A).json()["items"]) == 2
        # deactivated prompts disappear without changing status
        client.post(f"/api/admin/prompts/{a['id']}/feature", json={"is_active": False}, headers=ADMIN)
        assert a["id"] not in [p["id"] for p in client.get("/api/prompts/featured", headers=USER_A).json()["items"]]
    finally:
        client.put("/api/admin/prompts/settings", json={"featured_limit": 6}, headers=ADMIN)
        _restore_featured(client)


# Scenario 3 + 4
def test_favorites_persist_and_are_isolated_per_user(client):
    p = _new_prompt(client)
    client.post(f"/api/admin/prompts/{p['id']}/publish", headers=ADMIN)

    assert client.post(f"/api/prompts/{p['id']}/favorite", headers=USER_A).status_code == 201
    assert client.post(f"/api/prompts/{p['id']}/favorite", headers=USER_A).status_code == 201  # idempotent
    fav_a = client.get("/api/prompts/favorites", headers=USER_A).json()["items"]
    assert [x["id"] for x in fav_a if x["id"] == p["id"]] == [p["id"]]
    # "refresh": a fresh request still returns it, and the library marks it
    assert any(x["id"] == p["id"] and x["is_favorite"] for x in _library(client, q=p["title"])["items"])

    # user B does not see A's bookmark, and can bookmark independently
    assert p["id"] not in {x["id"] for x in client.get("/api/prompts/favorites", headers=USER_B).json()["items"]}
    assert not _library(client, USER_B, q=p["title"])["items"][0]["is_favorite"]
    assert client.post(f"/api/prompts/{p['id']}/favorite", headers=USER_B).status_code == 201
    assert p["id"] in {x["id"] for x in client.get("/api/prompts/favorites", headers=USER_B).json()["items"]}

    # search + domain filter on favorites
    assert client.get("/api/prompts/favorites", params={"q": p["title"], "domain": "soc"}, headers=USER_A).json()["items"] == []

    assert client.delete(f"/api/prompts/{p['id']}/favorite", headers=USER_A).status_code == 200
    assert p["id"] not in {x["id"] for x in client.get("/api/prompts/favorites", headers=USER_A).json()["items"]}
    assert p["id"] in {x["id"] for x in client.get("/api/prompts/favorites", headers=USER_B).json()["items"]}  # B unaffected

    # drafts / unknown prompts cannot be bookmarked
    d = _new_prompt(client)
    assert client.post(f"/api/prompts/{d['id']}/favorite", headers=USER_A).status_code == 404


# Scenario 5
def test_executing_a_prompt_runs_the_normal_agent_workflow(client, db):
    lib = _library(client, q="top four applications highest security concerns")["items"]
    p = next(x for x in lib if x["text"] == ORIGINAL_FEATURED[0])
    conv = client.post("/api/chat/conversations", json={}).json()
    resp = client.post(f"/api/prompts/{p['id']}/execute", json={"conversation_id": conv["id"], "domain": "all"}, headers=USER_A)
    assert resp.status_code == 200
    events = sse_events(resp)
    names = [e for e, _ in events]
    assert names[0] == "open" and names[1] == "prompt" and names[-1] == "done" and "result" in names
    assert "investigation" in names
    result = dict(events)["result"]
    assert result["investigation_id"] and result["status"] in ("completed", "completed_with_errors", "awaiting_approval")

    msgs = client.get(f"/api/chat/conversations/{conv['id']}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["content"] == ORIGINAL_FEATURED[0]  # the prompt text itself went to the agent
    assert msgs[0]["meta"]["prompt"]["id"] == p["id"] and msgs[0]["meta"]["prompt"]["version"] == p["version"]

    inv = client.get(f"/api/investigations/{result['investigation_id']}").json()
    assert inv["question"] == ORIGINAL_FEATURED[0] and inv["conversation_id"] == conv["id"]
    assert len(inv["steps"]) > 5  # the full LangGraph workflow ran: interpret, resolve, select, plan, execute ...

    from secforce_shared.models import PromptUsage
    from sqlalchemy import select

    u = db.scalar(select(PromptUsage).where(PromptUsage.conversation_id == conv["id"]))
    assert u.prompt_id == p["id"] and u.user_id == "analyst-a" and u.prompt_version == p["version"]
    assert u.investigation_id == result["investigation_id"] and u.outcome == result["status"]


def test_execute_without_conversation_creates_one_and_resolves_variables(client):
    p = next(x for x in _library(client, q="Analyze application security posture")["items"] if x["variables"])
    missing = client.post(f"/api/prompts/{p['id']}/execute", json={"variables": {}}, headers=USER_A)
    assert missing.status_code == 422 and "Application" in " ".join(missing.json()["detail"]["errors"])
    bad = client.post(f"/api/prompts/{p['id']}/resolve", json={"variables": {"application_name": "X", "time_period": "3 decades"}}, headers=USER_A)
    assert bad.status_code == 422
    prev = client.post(f"/api/prompts/{p['id']}/resolve", json={"variables": {"application_name": "Policy {{x}} Engine\n"}}, headers=USER_A).json()
    assert prev["text"] == "Analyze the security posture of Policy x Engine over the last 90 days."  # default + sanitised

    resp = client.post(f"/api/prompts/{p['id']}/execute", json={"variables": {"application_name": "Policy Engine", "time_period": "30 days"}}, headers=USER_A)
    events = sse_events(resp)
    prompt_ev = dict(events)["prompt"]
    assert prompt_ev["conversation_id"].startswith("conv_")
    assert prompt_ev["text"] == "Analyze the security posture of Policy Engine over the last 30 days."
    msgs = client.get(f"/api/chat/conversations/{prompt_ev['conversation_id']}").json()["messages"]
    assert msgs[0]["content"] == prompt_ev["text"]


# Scenario 6
def test_search_filters_and_pagination(client):
    tag = f"zz{uuid.uuid4().hex[:6]}"
    made = [
        _new_prompt(client, title=f"Alpha {tag}", domain="vulnerability", category="Remediation", tags=[tag]),
        _new_prompt(client, title=f"Beta {tag}", domain="soc", category="Detection quality", tags=[tag], description=f"desc {tag}"),
        _new_prompt(client, title=f"Gamma {tag}", domain="soc", category="Remediation", tags=[tag], execution_type="diagnostic"),
    ]
    for p in made:
        client.post(f"/api/admin/prompts/{p['id']}/publish", headers=ADMIN)

    assert {x["title"] for x in _library(client, q=tag)["items"]} == {p["title"] for p in made}  # by tag
    assert [x["title"] for x in _library(client, q=f"Beta {tag}")["items"]] == [f"Beta {tag}"]  # by title
    assert [x["title"] for x in _library(client, q=f"desc {tag}")["items"]] == [f"Beta {tag}"]  # by description
    assert {x["title"] for x in _library(client, q=tag, domain="soc")["items"]} == {f"Beta {tag}", f"Gamma {tag}"}
    assert [x["title"] for x in _library(client, q=tag, domain="soc", category="Remediation")["items"]] == [f"Gamma {tag}"]  # combined
    assert [x["title"] for x in _library(client, q=tag, execution_type="diagnostic")["items"]] == [f"Gamma {tag}"]
    assert [x["title"] for x in _library(client, q=tag, domain="vulnerability,soc", sort="alpha")["items"]] == [f"Alpha {tag}", f"Beta {tag}", f"Gamma {tag}"]

    p1 = _library(client, q=tag, sort="alpha", page_size=2, page=1)
    p2 = _library(client, q=tag, sort="alpha", page_size=2, page=2)
    assert p1["total"] == 3 and p1["pages"] == 2 and len(p1["items"]) == 2 and [x["title"] for x in p2["items"]] == [f"Gamma {tag}"]
    assert any(c["key"] == "Detection quality" for c in client.get("/api/prompts/categories", headers=USER_A).json())

    admin = client.get("/api/admin/prompts", params={"q": tag, "domain": "soc", "status": "published", "sort": "title"}, headers=ADMIN).json()
    assert [x["title"] for x in admin["items"]] == [f"Beta {tag}", f"Gamma {tag}"] and "facets" in admin


# Scenario 7
def test_authorization_is_enforced_by_the_api(client):
    body = {"title": "Sneaky prompt", "text": "Delete everything", "domain": "soc"}
    assert client.post("/api/admin/prompts", json=body, headers=USER_A).status_code == 403
    assert client.get("/api/admin/prompts", headers=USER_A).status_code == 403
    assert client.get("/api/admin/prompts/analytics", headers=USER_A).status_code == 403
    assert client.post("/api/admin/prompts", json=body, headers={"X-SecForce-Role": "superuser"}).status_code == 400  # unknown role

    pub = next(x for x in _library(client)["items"] if x["is_featured"])
    assert client.put(f"/api/admin/prompts/{pub['id']}", json=body, headers=USER_A).status_code == 403
    assert client.post(f"/api/admin/prompts/{pub['id']}/archive", headers=USER_A).status_code == 403
    assert client.post(f"/api/admin/prompts/{pub['id']}/feature", json={"is_featured": False}, headers=USER_A).status_code == 403
    assert client.post(f"/api/admin/prompts/{pub['id']}/feature", json={"is_featured": False}, headers=SME).status_code == 403
    assert client.put("/api/admin/prompts/featured/order", json={"ids": []}, headers=APPROVER).status_code == 403
    assert client.put("/api/admin/prompts/settings", json={"featured_limit": 1}, headers=SME).status_code == 403

    # sme: creates and edits its own drafts, submits them, cannot publish or edit others'
    mine = _new_prompt(client, SME)
    assert mine["owner"] == "sme-sam"
    assert client.put(f"/api/admin/prompts/{mine['id']}", json={**body, "text": "Which rules are noisiest?"}, headers=OTHER_SME).status_code == 403
    assert client.put(f"/api/admin/prompts/{mine['id']}", json={**body, "text": "Which rules are noisiest?"}, headers=SME).status_code == 200
    assert client.post(f"/api/admin/prompts/{mine['id']}/publish", headers=SME).status_code == 403
    assert client.post(f"/api/admin/prompts/{mine['id']}/submit", headers=SME).json()["approval_status"] == "pending"
    assert client.post(f"/api/admin/prompts/{mine['id']}/publish", headers=APPROVER).json()["status"] == "published"
    assert client.put(f"/api/admin/prompts/{mine['id']}", json=body, headers=SME).status_code == 409  # published: sme cannot edit
    scoped = client.get("/api/admin/prompts/analytics", headers=SME).json()
    assert scoped["scope"] == "owned" and all(r["id"] != pub["id"] for r in scoped["prompts"])

    # draft and archived prompts are hidden from users
    draft = _new_prompt(client)
    arch = _new_prompt(client)
    client.post(f"/api/admin/prompts/{arch['id']}/publish", headers=ADMIN)
    client.post(f"/api/admin/prompts/{arch['id']}/archive", headers=ADMIN)
    ids = {x["id"] for x in _library(client, ADMIN)["items"]}
    assert draft["id"] not in ids and arch["id"] not in ids
    assert client.get(f"/api/prompts/{draft['id']}", headers=USER_A).status_code == 404
    assert client.post(f"/api/prompts/{arch['id']}/execute", json={}, headers=USER_A).status_code == 404

    # restricted visibility follows the caller's role
    restricted = _new_prompt(client, visibility="roles", audience_roles=["approver"])
    client.post(f"/api/admin/prompts/{restricted['id']}/publish", headers=ADMIN)
    assert restricted["id"] not in {x["id"] for x in _library(client, USER_A, q=restricted["title"])["items"]}
    assert restricted["id"] in {x["id"] for x in _library(client, APPROVER, q=restricted["title"])["items"]}


# Scenario 8
def test_lifecycle_republish_and_version_traceability(client, db):
    p = _new_prompt(client, text="Which teams have the most overdue critical vulnerabilities?")
    client.post(f"/api/admin/prompts/{p['id']}/publish", headers=ADMIN)
    r1 = client.post(f"/api/prompts/{p['id']}/execute", json={}, headers=USER_A)
    conv1 = dict(sse_events(r1))["prompt"]["conversation_id"]

    # unpublish, edit, republish
    assert client.post(f"/api/admin/prompts/{p['id']}/unpublish", headers=ADMIN).json()["status"] == "draft"
    assert p["id"] not in {x["id"] for x in _library(client)["items"]}
    edited = client.put(f"/api/admin/prompts/{p['id']}", json={"title": p["title"], "text": "Which teams have the most overdue high or critical vulnerabilities?",
                                                                "domain": "vulnerability", "category": "Testing", "execution_type": "retrieval",
                                                                "change_note": "include high"}, headers=ADMIN).json()
    assert edited["version"] == 2
    client.post(f"/api/admin/prompts/{p['id']}/publish", headers=ADMIN)
    live = client.get(f"/api/prompts/{p['id']}", headers=USER_A).json()
    assert live["version"] == 2 and "high or critical" in live["text"]

    r2 = client.post(f"/api/prompts/{p['id']}/execute", json={}, headers=USER_A)
    conv2 = dict(sse_events(r2))["prompt"]["conversation_id"]
    m1 = client.get(f"/api/chat/conversations/{conv1}").json()["messages"][0]
    m2 = client.get(f"/api/chat/conversations/{conv2}").json()["messages"][0]
    assert m1["meta"]["prompt"]["version"] == 1 and "high or critical" not in m1["content"]
    assert m2["meta"]["prompt"]["version"] == 2 and "high or critical" in m2["content"]

    detail = client.get(f"/api/admin/prompts/{p['id']}", headers=ADMIN).json()
    assert sorted(e["version"] for e in detail["recent_executions"]) == [1, 2]
    v1 = next(v for v in detail["versions"] if v["version"] == 1)
    assert v1["snapshot"]["text"] == "Which teams have the most overdue critical vulnerabilities?"

    # archive -> reactivate -> publish; published or used prompts cannot be deleted
    assert client.post(f"/api/admin/prompts/{p['id']}/archive", headers=ADMIN).json()["status"] == "archived"
    assert client.post(f"/api/admin/prompts/{p['id']}/reactivate", headers=ADMIN).json()["status"] == "draft"
    assert client.delete(f"/api/admin/prompts/{p['id']}", headers=ADMIN).status_code == 409
    throwaway = _new_prompt(client)
    assert client.delete(f"/api/admin/prompts/{throwaway['id']}", headers=ADMIN).status_code == 204


def test_usage_analytics(client):
    a = client.get("/api/admin/prompts/analytics", headers=ADMIN).json()
    assert a["scope"] == "all" and a["totals"]["executions"] >= 1
    assert a["top_prompts"] and a["top_prompts"][0]["uses"] >= a["top_prompts"][-1]["uses"]
    assert len(a["over_time"]) == 30 and sum(d["executions"] for d in a["over_time"]) == a["totals"]["executions"]
    assert any(r["uses"] == 0 for r in a["low_usage"])
    dom = client.get("/api/admin/prompts/analytics", params={"domain": "third_party"}, headers=ADMIN).json()
    assert all(r["domain"] == "third_party" for r in dom["prompts"])
    future = client.get("/api/admin/prompts/analytics", params={"from": "2030-01-01", "to": "2030-01-05"}, headers=ADMIN).json()
    assert future["totals"]["executions"] == 0 and len(future["over_time"]) == 5


def test_variable_substitution_unit():
    from secforce_shared.prompts.service import PromptError, placeholders, resolve

    p = {"text": "Look at {{ app }} for {{days}} days", "variables": [{"name": "app", "required": True}, {"name": "days", "type": "number", "default": "30"}]}
    assert placeholders(p["text"]) == ["app", "days"]
    assert resolve(p, {"app": "  Billing  Hub "})[0] == "Look at Billing Hub for 30 days"
    with pytest.raises(PromptError):
        resolve(p, {"app": "x", "days": "many"})
    with pytest.raises(PromptError):
        resolve(p, {})
