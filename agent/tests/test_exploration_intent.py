"""Unit tests: recognising exploration requests and resolving conversational references (no database)."""
from secforce_agent.exploration.intent import detect, focus_from_view

APPS = {"APP001": "Payments Hub", "APP004": "Trade Workbench", "APP007": "Advisor API", "APP009": "Policy Tracker",
        "APP010": "Policy Engine", "APP011": "Advisor Hub"}
UNITS = ["Retail Banking", "Insurance", "Corporate Banking"]
RANKED = {"entity_type": "application", "ids": ["APP001", "APP004", "APP007", "APP009"], "names": [], "view": "ranked_table"}


def test_top_n_by_security_concern():
    r = detect("Show me the top four applications with the highest security concerns.", APPS, UNITS)
    assert (r.action, r.lens, r.limit) == ("rank", "risk", 4)


def test_top_not_remediated_uses_remediation_lens():
    r = detect("Show me the top applications across the enterprise that are not getting remediated", APPS, UNITS)
    assert (r.action, r.lens, r.limit, r.business_unit) == ("rank", "remediation", 10, None)


def test_rank_within_business_unit():
    r = detect("Top 5 riskiest applications in Insurance", APPS, UNITS)
    assert (r.action, r.limit, r.business_unit) == ("rank", 5, "Insurance")


def test_compare_these_resolves_previous_answer():
    r = detect("Compare these applications and explain why they are considered high risk.", APPS, UNITS, RANKED)
    assert r.action == "compare" and r.entity_ids == RANKED["ids"] and r.lens == "risk"


def test_compare_named_and_top_n():
    assert detect("Compare Advisor API vs Policy Engine", APPS, UNITS).entity_ids == ["APP007", "APP010"]
    assert detect("Compare the top 2", APPS, UNITS, RANKED).entity_ids == ["APP001", "APP004"]


def test_drill_by_name_ordinal_and_pronoun():
    assert detect("Drill into Advisor API", APPS, UNITS).entity_ids == ["APP007"]
    assert detect("Tell me more about the second one", APPS, UNITS, RANKED).entity_ids == ["APP004"]
    profile = {"entity_type": "application", "ids": ["APP007"], "names": ["Advisor API"], "view": "entity_profile", "list_ids": RANKED["ids"]}
    assert detect("why is it ranked so high?", APPS, UNITS, profile).entity_ids == ["APP007"]
    assert detect("open the fourth one", APPS, UNITS, profile).entity_ids == ["APP009"]  # the list survives a drill-down


def test_longest_name_wins():
    assert detect("Drill into Advisor Hub", APPS, UNITS).entity_ids == ["APP011"]


def test_analytical_questions_are_left_to_the_investigation():
    assert detect("Which applications are not remediating vulnerabilities effectively?", APPS, UNITS) is None
    assert detect("Are there security incidents connected to vulnerable servers?", APPS, UNITS) is None
    assert detect("Is incident volume increasing?", APPS, UNITS, RANKED) is None


def test_profile_focus_keeps_the_list():
    view = {"type": "entity_profile", "entity_type": "application", "entity": {"id": "APP004", "name": "Trade Workbench"}}
    f = focus_from_view(view, RANKED)
    assert f["ids"] == ["APP004"] and f["list_ids"] == RANKED["ids"]
