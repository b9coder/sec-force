"""Security Context in the agent: retrieve the published definitions relevant to a question, evaluate their structured
conditions against the data, and apply them (classification, prioritisation, interpretation, exceptions).

Nothing here hardcodes security knowledge: every definition, criterion, rule, guidance and policy comes from the
admin-managed `security_context` registry (published, effective versions only), read through the metadata API.
"""
from secforce_agent.context.items import ContextItem, published_items  # noqa: F401
from secforce_agent.context.retrieval import retrieve  # noqa: F401
from secforce_agent.context.evaluate import ContextEvaluator, EvalResult  # noqa: F401
