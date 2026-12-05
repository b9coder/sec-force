"""The seven knowledge-management components the Security Knowledge Manager governs, and where each one lives.

Nothing here stores knowledge. Each component maps onto the existing source of truth:

| Component                              | Record kinds                                        | Lives in                                        |
|----------------------------------------|-----------------------------------------------------|-------------------------------------------------|
| Security Context                       | security_context                                    | studio_artifacts (registry)                     |
| Ontology and Semantic Knowledge        | ontology_entity, ontology_attribute,                | ontology_* tables (staged by the change set and |
|                                        | ontology_relationship, glossary_term                | applied on publish); glossary in the registry   |
| Metrics and Business Rules             | metric                                              | registry                                        |
| Analytical Intelligence Catalog        | capability (live) / capability_revision (drafts)    | capabilities + registry revisions               |
| Analytical Playbooks                   | playbook (live) / playbook_revision (drafts)        | playbooks + registry revisions                  |
| Data Access and Query Registry         | query_template, data_source (+ relationship SQL)    | registry (+ relationship_implementations)       |
| Agent Policies and Output Contracts    | policy, output_schema                               | registry                                        |

Adding a security domain (IAM, TPRM, ...) needs no change here: domains are data.
"""
from __future__ import annotations

from typing import Any

from secforce_shared.studio import registry

COMPONENTS: dict[str, dict[str, Any]] = {
    "security_context": {
        "label": "Security Context", "kinds": ["security_context"],
        "help": "What security findings mean: definitions, classification criteria, prioritisation rules, guidance, exceptions.",
        "keywords": ["security context", "definition", "define", "constitutes", "classif", "criteria", "considered", "what counts as",
                     "prioriti", "exception", "guidance", "interpret", "risk-elevating", "risk elevating"],
    },
    "ontology": {
        "label": "Ontology and Semantic Knowledge", "kinds": ["ontology_entity", "ontology_attribute", "ontology_relationship", "glossary_term"],
        "help": "Entities, attributes, relationships and the business glossary the agents use to understand questions.",
        "keywords": ["ontology", "entity", "entities", "attribute", "relationship", "glossary", "synonym", "data model", "semantic"],
    },
    "metrics": {
        "label": "Metrics and Business Rules", "kinds": ["metric"],
        "help": "Registered calculations: formula, time window, dimensions, filters, minimum sample and validation rules.",
        "keywords": ["metric", "measure", "kpi", "rate", "formula", "calculation", "effectiveness", "mttr", "percentage", "ratio", "threshold"],
    },
    "analytical_catalog": {
        "label": "Analytical Intelligence Catalog", "kinds": ["capability", "capability_revision"],
        "help": "Reusable analytical capabilities: objective, required entities, metrics, criteria, evidence and outputs.",
        "keywords": ["analytical capability", "analysis capability", "capability", "capabilities", "detect", "identify applications",
                     "identify", "find applications", "analysis to", "investigation capability", "catalog"],
    },
    "playbooks": {
        "label": "Analytical Playbooks", "kinds": ["playbook", "playbook_revision"],
        "help": "How an investigation runs: ordered, typed steps with dependencies and validation.",
        "keywords": ["playbook", "workflow", "steps", "investigating", "investigation workflow", "methodology", "procedure", "runbook"],
    },
    "data_access": {
        "label": "Data Access and Query Registry", "kinds": ["query_template", "data_source"],
        "help": "Approved parameterised queries, data sources and the retrieval methods behind relationships.",
        "keywords": ["query", "queries", "data source", "data access", "retrieve", "sql", "table", "dataset"],
    },
    "policies": {
        "label": "Agent Policies and Output Contracts", "kinds": ["policy", "output_schema"],
        "help": "Guardrails the agents must respect and the shape every answer must conform to.",
        "keywords": ["policy", "policies", "guardrail", "output contract", "output schema", "contract", "approval required", "sensitivity"],
    },
}

KIND_COMPONENT: dict[str, str] = {k: c for c, meta in COMPONENTS.items() for k in meta["kinds"]}

KIND_LABELS: dict[str, str] = {
    "security_context": "Security context definition", "ontology_entity": "Ontology entity", "ontology_attribute": "Ontology attribute",
    "ontology_relationship": "Ontology relationship", "glossary_term": "Business glossary term", "metric": "Metric",
    "capability": "Analytical capability", "capability_revision": "Analytical capability", "playbook": "Playbook",
    "playbook_revision": "Playbook", "query_template": "Approved query", "data_source": "Data source", "policy": "Agent policy",
    "output_schema": "Output contract",
}

# Kinds whose drafts are registry versions; the rest are staged in the change set and applied on publish.
STAGED_KINDS = {"ontology_entity", "ontology_attribute", "ontology_relationship"}

# Live record kind -> the registry kind its drafts use.
DRAFT_KIND = {"capability": "capability_revision", "playbook": "playbook_revision"}

# Dependency-aware publish order (lower first): what others reference is published before what references it.
PUBLISH_ORDER = {
    "ontology_entity": 0, "ontology_attribute": 1, "ontology_relationship": 2, "data_source": 3, "glossary_term": 4,
    "security_context": 5, "metric": 6, "query_template": 7, "output_schema": 8, "policy": 9, "playbook_revision": 10,
    "capability_revision": 11,
}


def available_kinds() -> set[str]:
    """Kinds this installation supports (security_context only exists once Security Context Management is installed)."""
    return set(registry.KINDS) | STAGED_KINDS | {"capability", "playbook"}


def component_of(kind: str) -> str:
    return KIND_COMPONENT.get(kind, "ontology")


def draft_kind(kind: str) -> str:
    return DRAFT_KIND.get(kind, kind)


def live_kind(kind: str) -> str:
    return {"capability_revision": "capability", "playbook_revision": "playbook"}.get(kind, kind)


def describe() -> list[dict[str, Any]]:
    avail = available_kinds()
    return [{"key": k, "label": v["label"], "help": v["help"], "kinds": [x for x in v["kinds"] if x in avail],
             "enabled": any(x in avail for x in v["kinds"])} for k, v in COMPONENTS.items()]
