from secforce_agent.analytics.scoring import score_signal


def test_severity_and_confidence_are_independent():
    strong_low = score_signal({"severity": "low", "deviation_z": 3.5, "persistence": 1.0, "completeness": 1.0, "sample_size": 50, "min_sample": 5})
    weak_crit = score_signal({"severity": "critical", "deviation_z": 0.2, "persistence": 0.1, "completeness": 0.4, "sample_size": 2, "min_sample": 5})
    assert strong_low["confidence"] > weak_crit["confidence"]
    assert weak_crit["components"]["security_severity"] > strong_low["components"]["security_severity"]


def test_priority_increases_with_severity():
    base = {"deviation_z": 2, "persistence": 0.7, "completeness": 1, "sample_size": 30, "min_sample": 5, "trend_change_pct": 0.5}
    assert score_signal({**base, "severity": "critical"})["priority"] > score_signal({**base, "severity": "low"})["priority"]


def test_hypotheses_are_capped():
    r = score_signal({"severity": "high", "deviation_z": 4, "persistence": 1, "completeness": 1, "sample_size": 100, "kind": "hypothesis"})
    assert r["confidence"] <= 0.45


def test_components_bounded():
    r = score_signal({"severity": "critical", "business_impact": 5, "deviation_z": 99, "persistence": 3, "completeness": -1, "trend_change_pct": 12})
    assert all(0 <= v <= 1 for v in r["components"].values())
    assert 0 <= r["priority"] <= 100
