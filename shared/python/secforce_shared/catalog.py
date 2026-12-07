"""Wire shape of catalog capabilities and playbooks, shared by the admin API, the agent and the metadata API."""
from __future__ import annotations

from typing import Any

from secforce_shared.ontology.service import OntologyService


def _iso(v: Any) -> str | None:
    if v is None:
        return None
    return v if isinstance(v, str) else v.isoformat()

def capability_to_dict(c: Any) -> dict[str, Any]:
    return {
        "id": c.id, "name": c.name, "domain": c.domain, "description": c.description, "business_objective": c.business_objective,
        "required_entities": c.required_entities or [], "required_relationships": c.required_relationships or [],
        "required_attributes": c.required_attributes or [], "methodology": c.methodology, "time_windows": c.time_windows or [],
        "dimensions": c.dimensions or [], "detection_criteria": c.detection_criteria, "playbook_key": c.playbook_key,
        "parameters": c.parameters or {}, "expected_output": c.expected_output or {}, "recommended_actions": c.recommended_actions or [],
        "keywords": c.keywords or [], "example_questions": c.example_questions or [], "priority": c.priority, "status": c.status,
        "version": c.version, "default_severity": (c.parameters or {}).get("default_severity", "medium"),
        "last_test_status": c.last_test_status, "last_test_at": _iso(c.last_test_at),
        "last_test_summary": c.last_test_summary,
        "category": c.category, "required_metrics": c.required_metrics or [], "python_requirements": c.python_requirements or {},
        "evidence_requirements": c.evidence_requirements or [], "validation_criteria": c.validation_criteria or [],
        "follow_ups": c.follow_ups or [], "output_schema": c.output_schema, "owner": c.owner or "", "approval_status": c.approval_status,
        "analytics_type": getattr(c, "analytics_type", None) or "descriptive",
        "analytics_perspectives": getattr(c, "analytics_perspectives", None) or [getattr(c, "analytics_type", None) or "descriptive"],
        "business_questions": getattr(c, "business_questions", None) or [], "history_requirements": getattr(c, "history_requirements", None) or {},
        "limitations": getattr(c, "limitations", None) or [], "confidence_requirements": getattr(c, "confidence_requirements", None) or [],
        "updated_at": _iso(c.updated_at),
    }


def playbook_to_dict(p: Any) -> dict[str, Any]:
    return {"key": p.key, "name": p.name, "domain": p.domain, "description": p.description, "instructions": p.instructions,
            "steps": p.steps or [], "parameters": p.parameters or {}, "version": p.version, "is_template": p.is_template,
            "owner": getattr(p, "owner", "") or "", "status": getattr(p, "status", "published") or "published",
            "updated_at": _iso(p.updated_at)}


def check_executable(cap: dict[str, Any], onto: OntologyService) -> list[str]:
    """Ontology-aware readiness check: inactive/missing relationships or entities block execution."""
    problems = []
    for ek in cap.get("required_entities") or []:
        if onto.entity(ek) is None:
            problems.append(f"required entity '{ek}' is not defined")
    for rk in cap.get("required_relationships") or []:
        rel = onto.relationship(rk)
        if rel is None:
            problems.append(f"required relationship '{rk}' is not defined")
        elif not rel.active:
            problems.append(f"required relationship '{rel.key}' is inactive")
        elif onto.active_implementation(rel) is None:
            problems.append(f"required relationship '{rel.key}' has no active implementation")
    return problems
