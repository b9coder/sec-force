from secforce_agent.playbooks.engine import merge_params, resolve_refs


def test_merge_precedence():
    p = merge_params({"parameters": {"top_n": 5, "windows": [30, 90]}}, {"parameters": {"top_n": 8}}, {"lookback_days": 60, "top_n": None})
    assert p == {"top_n": 8, "windows": [30, 90], "lookback_days": 60}


def test_merge_does_not_mutate_inputs():
    pb = {"parameters": {"windows": [30]}}
    p = merge_params(pb, {}, {})
    p["windows"].append(90)
    assert pb["parameters"]["windows"] == [30]


def test_resolve_refs_nested():
    scope = {"params": {"query": "SELECT 1", "n": 3}, "values": {"flagged_ids": ["A", "B"]}}
    out = resolve_refs({"q": "$params.query", "args": {"ids": "$values.flagged_ids", "n": "$params.n"}, "lit": "$$literal", "l": ["$params.n"]}, scope)
    assert out == {"q": "SELECT 1", "args": {"ids": ["A", "B"], "n": 3}, "lit": "$$literal", "l": [3]}


def test_missing_ref_is_none():
    assert resolve_refs("$params.nope", {"params": {}}) is None
