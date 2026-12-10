"""The reusable investigation graph used by chat, autonomous discovery and scheduled jobs."""
from __future__ import annotations

from functools import lru_cache

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from secforce_agent.agents.nodes import context as sc
from secforce_agent.agents.nodes import core as n
from secforce_agent.agents.nodes import intelligence as ai
from secforce_agent.agents.state import AgentState

NODE_SEQUENCE = [
    ("understand", n.understand),
    ("classify_request", ai.classify_request),
    ("identify_domain", n.identify_domain),
    ("resolve_business_context", ai.resolve_business_context),
    ("resolve_entities", n.resolve_entities),
    ("discover_relationships", n.discover_relationships),
    ("resolve_security_context", sc.resolve_security_context),
    ("select_capabilities", n.select_capabilities),
    ("refine_capabilities", ai.refine_capabilities),
    ("validate_policies", ai.validate_policies),
    ("retrieve_playbooks", n.retrieve_playbooks),
    ("build_plan", n.build_plan),
    ("plan_analysis", ai.plan_analysis),
    ("review_plan", ai.review_plan),
    ("execute_playbooks", n.execute_playbooks),
    ("orchestrate_analysis", ai.orchestrate_analysis),
    ("ad_hoc_query", ai.guard_adhoc(n.ad_hoc_query)),
    ("compare_baselines", n.compare_baselines),
    ("discover_patterns", n.discover_patterns),
    ("validate_signals", n.validate_signals),
    ("diagnose", ai.diagnose),
    ("investigate_further", ai.investigate_further),
    ("score_and_prioritize", ai.with_requested_count(n.score_and_prioritize)),
    ("explore", n.explore),
    ("generate_findings", ai.findings_with_context(n.generate_findings)),
    ("assemble_evidence", ai.assemble_evidence),
    ("respond", n.respond),
]

NODE_TITLES = {
    "understand": "Understand the request", "classify_request": "Classify request type and complexity", "identify_domain": "Identify InfoSec domain",
    "resolve_business_context": "Resolve business terminology and metrics", "resolve_entities": "Resolve ontology entities",
    "discover_relationships": "Discover entity relationships", "resolve_security_context": "Retrieve security context", "select_capabilities": "Select analytical capabilities",
    "refine_capabilities": "Refine capabilities for the request type", "validate_policies": "Apply agent policies",
    "retrieve_playbooks": "Retrieve playbooks", "build_plan": "Build investigation plan", "plan_analysis": "Create structured analysis plan",
    "review_plan": "Plan review / approval", "execute_playbooks": "Execute playbooks",
    "orchestrate_analysis": "Orchestrate retrieval, metric, relationship and capability steps", "ad_hoc_query": "Generate and validate SQL",
    "compare_baselines": "Compare with historical baselines", "discover_patterns": "Discover cross-domain patterns",
    "validate_signals": "Validate candidate signals", "diagnose": "Diagnostic reasoning and signal discovery",
    "investigate_further": "Follow-up investigation", "score_and_prioritize": "Score and prioritise insights", "explore": "Explore the estate",
    "generate_findings": "Generate executive findings", "assemble_evidence": "Assemble evidence and lineage", "respond": "Return structured results",
}



def build_graph():
    g = StateGraph(AgentState)
    for name, fn in NODE_SEQUENCE:
        g.add_node(name, fn)
    g.add_edge(START, "understand")
    g.add_edge("understand", "classify_request")
    seq = [name for name, _ in NODE_SEQUENCE if name not in ("explore", "understand")]
    for a, b in zip(seq, seq[1:]):
        if a in ("classify_request", "review_plan", "resolve_security_context"):
            continue
        g.add_edge(a, b)
    # conversational exploration skips the capability pipeline (classification may override it)
    g.add_conditional_edges("classify_request", ai.route_after_classify, {"explore": "resolve_security_context", "identify_domain": "identify_domain"})
    # security context is retrieved on both paths: before exploration views, and after relationships for analyses
    g.add_conditional_edges("resolve_security_context", sc.route_after_context, {"explore": "explore", "select_capabilities": "select_capabilities"})
    g.add_edge("explore", "generate_findings")
    g.add_conditional_edges("review_plan", ai.route_after_review, {"execute_playbooks": "execute_playbooks", "generate_findings": "generate_findings"})
    g.add_edge("respond", END)
    return g


_checkpointer = MemorySaver()


@lru_cache
def compiled_graph():
    return build_graph().compile(checkpointer=_checkpointer)


def mermaid() -> str:
    try:
        return compiled_graph().get_graph().draw_mermaid()
    except Exception:  # pragma: no cover
        return ""


SELECTION_END = "validate_policies"  # the selection-only graph stops once capabilities are chosen, refined and checked against policy


@lru_cache
def selection_graph():
    """The first part of the investigation graph: understand the question and choose capabilities, without running them.

    Used to evaluate capability selection quickly (agents/selection_eval.py); the nodes are the same as a real investigation's.
    """
    g = StateGraph(AgentState)
    names = [n for n, _ in NODE_SEQUENCE]
    head = names[: names.index(SELECTION_END) + 1]
    for name, fn in NODE_SEQUENCE:
        if name in head or name == "explore":
            g.add_node(name, fn)
    g.add_edge(START, "understand")
    g.add_edge("understand", "classify_request")
    seq = [n for n in head if n != "understand"]
    for a, b in zip(seq, seq[1:]):
        if a in ("classify_request", "resolve_security_context"):
            continue
        g.add_edge(a, b)
    g.add_conditional_edges("classify_request", ai.route_after_classify, {"explore": "resolve_security_context", "identify_domain": "identify_domain"})
    g.add_conditional_edges("resolve_security_context", sc.route_after_context, {"explore": "explore", "select_capabilities": "select_capabilities"})
    g.add_edge("explore", END)
    g.add_edge(SELECTION_END, END)
    return g.compile()
