from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class AgentState(TypedDict, total=False):
    # inputs
    mode: str  # interactive | discovery | scheduled | test
    question: str
    pre_understanding: dict[str, Any]  # the follow-up decision's understanding, reused so the model is called once
    perspectives: list[str]  # analytical perspectives the question asks for (agents/perspectives.py)
    requested_domains: list[str]
    requested_capabilities: list[str]
    lookback_days: int | None
    scope_ids: list[str] | None
    context: dict[str, Any]  # conversation context, e.g. {"focus": entities shown by the previous answer}
    # reasoning outputs
    understanding: dict[str, Any]
    domains: list[dict[str, Any]]
    primary_domain: str | None  # domain of the question's subject; its analyses lead, others are cross-domain context
    subject_entity: str | None
    domain_scope: dict[str, Any] | None  # single | cross, which domains, who asked for it and why (agents/domain_scope.py)
    cross_domain_suggestions: list[dict[str, Any]]  # domains the findings connect to, offered for the user to approve
    entities: list[dict[str, Any]]
    relationships: list[dict[str, Any]]
    capabilities: list[dict[str, Any]]
    blocked_capabilities: list[dict[str, Any]]
    playbooks: list[dict[str, Any]]
    plan: dict[str, Any]
    approved: bool
    results: list[dict[str, Any]]
    adhoc: dict[str, Any] | None
    signals: list[dict[str, Any]]
    insights: list[dict[str, Any]]
    grouping: dict[str, Any] | None  # grouping the question asks for ("which components") and whether a capability covers it
    explore: dict[str, Any] | None  # exploration request (rank / drilldown / compare), when the question is one
    views: list[dict[str, Any]]  # structured views for the UI: ranked tables, profiles, comparisons
    focus: dict[str, Any] | None  # entities this answer is about, for follow-up references
    narrative: str
    # agent intelligence (governed knowledge layers)
    request_class: dict[str, Any]  # retrieval | descriptive | diagnostic | discovery | unsupported, with complexity and reasons
    business_context: dict[str, Any]  # glossary terms, registered metrics, approved query, subject, expected outputs
    policy: dict[str, Any]  # effective (merged) agent policy for this request
    analysis_plan: dict[str, Any]  # persisted AnalysisPlan reference
    retrieval: dict[str, Any] | None  # approved-query result
    data_request: dict[str, Any] | None  # "show me / list / export <records> [for <named thing>]": target, anchor, filters
    scope_by_column: dict[str, list[str]] | None  # working-set ids per column (application_id, server_id, cve_id…) for scoped analyses
    records: dict[str, Any] | None  # the retrieved records view (data_table, kind=records) with its export spec
    metric_results: list[dict[str, Any]]
    analysis_views: list[dict[str, Any]]
    diagnosis: dict[str, Any] | None
    lineage: list[dict[str, Any]]
    security_context: dict[str, Any] | None  # published security context selected for this question (nodes/context.py)
    security_context_applied: dict[str, Any] | None  # what was applied and cited, with missing data
    analysis: dict[str, Any]  # summary for the UI: plan, versions, schema conformance, lineage
    follow_ups: list[str]
    # accumulated
    trace: Annotated[list[dict[str, Any]], operator.add]
    errors: Annotated[list[str], operator.add]
    queries: Annotated[list[dict[str, Any]], operator.add]
