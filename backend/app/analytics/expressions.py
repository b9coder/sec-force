"""Safe expression evaluation and template rendering for metadata-driven logic.

Capability criteria (e.g. ``remediation_rate < 0.45 and total_vulns >= 6``) and playbook
conditions are user-editable, so they are evaluated with a restricted AST interpreter rather
than eval()/DataFrame.query().
"""
from __future__ import annotations

import ast
import math
import operator
import re
from typing import Any

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Mod: operator.mod, ast.Pow: operator.pow, ast.FloorDiv: operator.floordiv}
_CMP = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
        ast.Eq: operator.eq, ast.NotEq: operator.ne,
        ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}
_FUNCS = {"abs": abs, "min": min, "max": max, "round": round, "len": len, "float": float, "int": int,
          "log": math.log, "sqrt": math.sqrt}


class ExpressionError(ValueError):
    pass


def _is_missing(v: Any) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


def evaluate(expr: str, names: dict[str, Any]) -> Any:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        raise ExpressionError(f"Invalid expression '{expr}': {e.msg}") from e
    return _eval(tree.body, names)


def _eval(node: ast.AST, names: dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in ("True", "False", "None"):
            return {"True": True, "False": False, "None": None}[node.id]
        if node.id not in names:
            raise ExpressionError(f"Unknown field '{node.id}'")
        return names[node.id]
    if isinstance(node, ast.BoolOp):
        vals = (_eval(v, names) for v in node.values)
        if isinstance(node.op, ast.And):
            return all(bool(v) and not _is_missing(v) for v in vals)
        return any(bool(v) and not _is_missing(v) for v in vals)
    if isinstance(node, ast.UnaryOp):
        v = _eval(node.operand, names)
        if isinstance(node.op, ast.Not):
            return not v
        if isinstance(node.op, ast.USub):
            return -v
        if isinstance(node.op, ast.UAdd):
            return +v
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        a, b = _eval(node.left, names), _eval(node.right, names)
        if _is_missing(a) or _is_missing(b):
            return None
        try:
            return _BIN[type(node.op)](a, b)
        except ZeroDivisionError:
            return None
    if isinstance(node, ast.Compare):
        left = _eval(node.left, names)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval(comp, names)
            if type(op) not in _CMP:
                raise ExpressionError("Unsupported comparison")
            if (_is_missing(left) or _is_missing(right)) and type(op) not in (ast.Eq, ast.NotEq, ast.In, ast.NotIn):
                return False
            if not _CMP[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [_eval(e, names) for e in node.elts]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
        return _FUNCS[node.func.id](*[_eval(a, names) for a in node.args])
    if isinstance(node, ast.IfExp):
        return _eval(node.body, names) if _eval(node.test, names) else _eval(node.orelse, names)
    raise ExpressionError(f"Unsupported expression element: {type(node).__name__}")


_TPL = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)(?::([^{}]+))?\}")


def render(template: str, values: dict[str, Any]) -> str:
    """Render ``{name}``, ``{top.name}`` and ``{value:.0%}`` placeholders without str.format's attribute access."""

    def sub(m: re.Match) -> str:
        path, fmt = m.group(1), m.group(2)
        cur: Any = values
        for part in path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return m.group(0)
        if _is_missing(cur):
            return "n/a"
        if fmt:
            try:
                return format(cur, fmt)
            except (ValueError, TypeError):
                return str(cur)
        if isinstance(cur, float):
            return f"{cur:,.2f}".rstrip("0").rstrip(".")
        return str(cur)

    return _TPL.sub(sub, template or "")
