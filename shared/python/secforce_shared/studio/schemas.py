"""Output and evidence schema registry (Capability G): validate agent outputs against published schemas."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from secforce_shared.studio import registry

TYPES = {"string": str, "number": (int, float), "integer": int, "boolean": bool, "object": dict, "array": list}


def validate_payload(schema_spec: dict[str, Any], payload: dict[str, Any]) -> list[str]:
    issues = []
    for f in schema_spec.get("fields") or []:
        name, typ = f["name"], f.get("type", "string")
        val = payload.get(name)
        if val in (None, "", []):
            if f.get("required"):
                issues.append(f"missing required field '{name}'")
            continue
        t = TYPES.get(typ)
        if t and not isinstance(val, t):
            issues.append(f"field '{name}' should be {typ}")
        if f.get("enum") and val not in f["enum"]:
            issues.append(f"field '{name}' must be one of {f['enum']}")
    for rule in schema_spec.get("rules") or []:
        if rule.get("check") == "distinct_fields":
            a, b = rule["fields"]
            if a in payload and b in payload and payload[a] == payload[b] and payload[a] is not None:
                issues.append(f"'{a}' and '{b}' must be assessed separately")
    return issues


def conform(db: Session, key: str, payload: dict[str, Any]) -> dict[str, Any]:
    art = registry.published(db, "output_schema", key)
    if art is None:
        return {"schema": key, "version": None, "ok": False, "issues": [f"no published output schema '{key}'"]}
    issues = validate_payload(art.spec or {}, payload)
    return {"schema": key, "version": art.version, "ok": not issues, "issues": issues}


def validate_spec(spec: dict[str, Any]) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    fields = spec.get("fields") or []
    if not fields:
        errors.append("an output schema needs at least one field")
    names = [f.get("name") for f in fields]
    if len(names) != len(set(names)):
        errors.append("field names must be unique")
    for f in fields:
        if not f.get("name"):
            errors.append("every field needs a name")
        if f.get("type", "string") not in TYPES:
            errors.append(f"field '{f.get('name')}' has unknown type '{f.get('type')}'")
    if spec.get("type") not in ("data_retrieval", "analytical", "signal", "report"):
        warnings.append("type should be one of data_retrieval, analytical, signal, report")
    return errors, warnings
