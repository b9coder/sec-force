"""Capability-selection checks of an evaluation case, shared by full evaluation runs (admin) and selection-only runs (agent).

Expected keys (in an `eval_case`'s `expected`):
  capabilities_first: [ids]  the first directly selected capability (not a complementary one) is one of these
  capabilities_any:   [ids]  at least one of these is selected
  capabilities_none:  [ids]  none of these is selected
  no_capability: true        no capability is selected directly (a data query, records or an approved query answers it)
  needs_llm: true            the case depends on a language model's judgement; keyword matching alone is not expected to pass it
"""
from __future__ import annotations

from typing import Any

SELECTION_KEYS = ("capabilities_first", "capabilities_any", "capabilities_none", "no_capability")


def is_selection_case(expected: dict[str, Any]) -> bool:
    return any(k in (expected or {}) for k in SELECTION_KEYS)


def _check(name: str, passed: bool, expected: Any, actual: Any, observation: str | None = "wrong_capability") -> dict[str, Any]:
    return {"check": name, "passed": bool(passed), "expected": expected, "actual": actual, "observation": observation}


def check_selection(expected: dict[str, Any], capabilities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Checks for the capabilities an investigation selected (dicts with `id` and optional `complementary`)."""
    e = expected or {}
    ids = [c["id"] for c in capabilities]
    direct = [c["id"] for c in capabilities if not c.get("complementary")]
    out = []
    if "capabilities_first" in e:
        first = direct[0] if direct else None
        out.append(_check("expected capability selected first", first in e["capabilities_first"], e["capabilities_first"], first or "none"))
    if "capabilities_any" in e:
        out.append(_check("expected capability selected", bool(set(e["capabilities_any"]) & set(ids)), e["capabilities_any"], ids))
    if "capabilities_none" in e:
        bad = sorted(set(e["capabilities_none"]) & set(ids))
        out.append(_check("no unnecessary capability", not bad, f"none of {e['capabilities_none']}", bad or ids))
    if e.get("no_capability"):
        out.append(_check("no capability forced onto the question", not direct, "none selected", direct))
    return out
