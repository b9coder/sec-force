"""Agent policies and guardrails (Layer 5).

Policies are published registry items (kind `policy`) at four levels: platform, domain, capability and role.
`effective_policy` merges every applicable published policy so that the most restrictive value always wins:
numeric limits take the minimum, permissions (`allow_*`, `python.enabled`) are AND-ed, approval requirements are
OR-ed, allow-lists intersect and deny-lists union. Enforcement happens in code (planner, executor limits, sandbox,
ad-hoc SQL guard, email) and never depends on what the LLM proposes.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from sqlalchemy.orm import Session

from secforce_shared.studio import registry

BASELINE: dict[str, Any] = {
    "allowed_domains": None,  # None = all enabled domains
    "denied_entities": [],
    "denied_attributes": [],
    "max_sensitivity": "restricted",
    "max_queries": 80,
    "max_rows": 5000,
    "max_capabilities": 12,
    "max_duration_seconds": 600,
    "max_python_runs": 6,
    "python": {"enabled": True, "allow_llm_generated": False, "timeout_seconds": 30, "memory_mb": 1024,
               "allowed_libraries": ["pandas", "numpy", "math", "statistics", "json", "collections", "itertools", "datetime", "functools", "re"]},
    "allow_adhoc_sql": True,
    "require_approval_for": [],  # request categories: retrieval | descriptive | diagnostic | discovery
    "external_communication": {"email": True},
    "actions": "recommend_only",  # recommend_only | executable
    "allowed_roles": None,  # None = every role
}
SENSITIVITY = ["public", "internal", "confidential", "restricted"]
_MIN = ("max_queries", "max_rows", "max_capabilities", "max_duration_seconds", "max_python_runs")


def _merge(base: dict[str, Any], rules: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(base)
    for k, v in (rules or {}).items():
        if v is None:
            continue
        if k in _MIN:
            out[k] = min(int(out.get(k) or v), int(v))
        elif k == "allowed_domains" or k == "allowed_roles":
            out[k] = list(v) if out.get(k) is None else [d for d in out[k] if d in v]
        elif k in ("denied_entities", "denied_attributes"):
            out[k] = sorted(set(out.get(k) or []) | set(v))
        elif k == "require_approval_for":
            out[k] = sorted(set(out.get(k) or []) | set(v))
        elif k == "allow_adhoc_sql":
            out[k] = bool(out.get(k, True)) and bool(v)
        elif k == "max_sensitivity":
            cur = out.get(k, "restricted")
            out[k] = cur if SENSITIVITY.index(cur) <= SENSITIVITY.index(v) else v
        elif k == "python":
            p = dict(out.get("python") or {})
            for pk, pv in v.items():
                if pk == "enabled" or pk == "allow_llm_generated":
                    p[pk] = bool(p.get(pk, True)) and bool(pv)
                elif pk in ("timeout_seconds", "memory_mb"):
                    p[pk] = min(int(p.get(pk) or pv), int(pv))
                elif pk == "allowed_libraries":
                    p[pk] = [m for m in (p.get(pk) or pv) if m in pv]
                else:
                    p[pk] = pv
            out["python"] = p
        elif k == "external_communication":
            e = dict(out.get(k) or {})
            for ek, ev in v.items():
                e[ek] = (bool(e.get(ek, True)) and bool(ev)) if isinstance(ev, bool) else ev
            out[k] = e
        elif k == "actions":
            out[k] = "recommend_only" if "recommend_only" in (out.get(k), v) else v
        else:
            out[k] = v
    return out


def applicable(db: Session, *, domains: list[str] | None = None, capability_ids: list[str] | None = None,
               role: str | None = None) -> list[dict[str, Any]]:
    out = []
    for p in registry.published_all(db, "policy"):
        spec = p.spec or {}
        scope, target = spec.get("scope", "platform"), spec.get("target")
        if (scope == "platform" or (scope == "domain" and target in (domains or [])) or (scope == "capability" and target in (capability_ids or []))
                or (scope == "role" and role and target == role)):
            out.append({"key": p.key, "version": p.version, "name": p.name, "scope": scope, "target": target, "rules": spec.get("rules") or {}})
    order = {"platform": 0, "domain": 1, "capability": 2, "role": 3}
    return sorted(out, key=lambda x: order.get(x["scope"], 9))


def effective_policy(db: Session, *, domains: list[str] | None = None, capability_ids: list[str] | None = None,
                     role: str | None = None) -> dict[str, Any]:
    pols = applicable(db, domains=domains, capability_ids=capability_ids, role=role)
    eff = deepcopy(BASELINE)
    for p in pols:
        eff = _merge(eff, p["rules"])
    eff["sources"] = [{"key": p["key"], "version": p["version"], "scope": p["scope"], "target": p["target"]} for p in pols]
    return eff


def capability_policy(db: Session, cap_id: str, domain: str, role: str | None) -> dict[str, Any]:
    return effective_policy(db, domains=[domain], capability_ids=[cap_id], role=role)


def check_capability(eff: dict[str, Any], cap: dict[str, Any]) -> str | None:
    """Return a reason when the effective policy forbids running a capability, else None."""
    if eff.get("allowed_domains") is not None and cap.get("domain") not in eff["allowed_domains"]:
        return f"domain '{cap.get('domain')}' is not permitted by policy"
    denied = set(eff.get("denied_entities") or [])
    hit = denied & set(cap.get("required_entities") or [])
    if hit:
        return f"uses entity {', '.join(sorted(hit))} which policy denies"
    attrs = set(eff.get("denied_attributes") or [])
    hit = attrs & set(cap.get("required_attributes") or [])
    if hit:
        return f"uses attribute {', '.join(sorted(hit))} which policy denies"
    return None


def check_role(eff: dict[str, Any], role: str | None) -> str | None:
    allowed = eff.get("allowed_roles")
    if allowed is not None and (role or "analyst") not in allowed:
        return f"role '{role}' is not authorised to run investigations"
    return None


def validate_spec(spec: dict[str, Any]) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    scope = spec.get("scope", "platform")
    if scope not in ("platform", "domain", "capability", "role"):
        errors.append("scope must be platform, domain, capability or role")
    if scope != "platform" and not spec.get("target"):
        errors.append(f"a {scope} policy needs a target")
    rules = spec.get("rules") or {}
    unknown = set(rules) - set(BASELINE)
    if unknown:
        errors.append(f"unknown rule(s): {', '.join(sorted(unknown))}")
    for k in _MIN:
        if k in rules and (not isinstance(rules[k], int) or rules[k] < 0):
            errors.append(f"{k} must be a non-negative integer")
    if rules.get("max_sensitivity") and rules["max_sensitivity"] not in SENSITIVITY:
        errors.append(f"max_sensitivity must be one of {SENSITIVITY}")
    bad = set(rules.get("require_approval_for") or []) - {"retrieval", "descriptive", "diagnostic", "discovery"}
    if bad:
        errors.append(f"require_approval_for has unknown categories: {', '.join(sorted(bad))}")
    libs = (rules.get("python") or {}).get("allowed_libraries")
    if libs:
        extra = set(libs) - set(BASELINE["python"]["allowed_libraries"])
        if extra:
            errors.append(f"libraries not approved for the sandbox image: {', '.join(sorted(extra))}")
    if (rules.get("python") or {}).get("allow_llm_generated"):
        warnings.append("allows executing LLM-generated Python (still sandboxed and statically checked)")
    return errors, warnings
