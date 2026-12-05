import pytest

from secforce_agent.analytics.expressions import ExpressionError, evaluate, render


def test_arithmetic_and_comparisons():
    names = {"a": 10, "b": 4, "rate": 0.3}
    assert evaluate("a / b", names) == 2.5
    assert evaluate("a > 5 and rate < 0.45", names) is True
    assert evaluate("(a - b) * 2 >= 12", names) is True


def test_missing_values_are_safe():
    assert evaluate("x > 3", {"x": None}) in (False, None)


@pytest.mark.parametrize("expr", [
    "__import__('os').system('id')",
    "open('/etc/passwd').read()",
    "a.__class__",
    "[x for x in range(10)]",
    "lambda: 1",
])
def test_rejects_unsafe_constructs(expr):
    with pytest.raises(ExpressionError):
        evaluate(expr, {"a": 1})


def test_render_templates():
    out = render("{count} apps, worst {top.name} at {top.rate:.0%}", {"count": 3, "top": {"name": "Payments Hub", "rate": 0.125}})
    assert out == "3 apps, worst Payments Hub at 12%"


def test_render_does_not_allow_attribute_access():
    assert render("{x.__class__}", {"x": 1}) == "{x.__class__}"
    assert render("{missing}", {}) == "{missing}"
