"""Security Context: SME-managed InfoSec domain knowledge (registry kind `security_context`).

A security context definition says what a security finding *means*: how a term is defined, how entities are
classified, what raises remediation priority, how to read a trend, and which policies and exceptions apply. Each one
is a versioned Studio registry item, so it inherits the registry's lifecycle (draft -> in_review -> approved ->
published -> superseded | retired), audit trail and four-eyes approval. Agents read only published versions whose
effective window contains today, through the admin API's metadata endpoints.

The version's `spec` holds the content:

    category        one of CATEGORIES
    definition      the definition or guidance, in plain language (always required)
    applies_to      {"entity": <ontology entity key>, "related": [<entity keys>]}: what the definition is about
    scope           {"domains": [...], "notes": "..."}: where it applies beyond the item's own domain
    classification  {"label": "critical_application", "term": "Critical Application"}: the classification it establishes
    conditions      structured, deterministic criteria (see below); optional for guidance
    effect          for risk and prioritisation rules and policies: what applying it does (see EFFECTS)
    keywords        words in a question that make it relevant (in addition to its name and entity)
    references      keys of other security context definitions it builds on
    source          where the definition comes from (policy, standard, SME workshop, sample content)
    sample          true for illustrative content that is not enterprise policy

Conditions are a tree of groups and rules evaluated with three-valued logic (true, false, unknown):

    {"match": "any" | "all", "rules": [rule | group, ...]}
    attribute rule   {"attribute": "criticality", "operator": "in", "value": ["critical"]}
    related rule     {"entity": "business_service", "attribute": "criticality", "operator": "in", "value": ["critical"]}
                     (true when any related record matches; the relationship comes from the ontology)
    classification   {"classification": "critical_application"} or {"classification": "...", "entity": "application"}
                     (another published definition's classification of the same or a related record)
    metric rule      {"metric": "backlog_growth", "operator": "gt", "value": 0} or "value": "estate_median"
                     {"metric": "count", "classifications": ["critical_vulnerability", "overdue_vulnerability"], ...}
    estate rule      {"estate": "top_share", "metric": "...", "top_n": 5, "operator": "gte", "value": 0.5}

An attribute the ontology does not have makes its rule *unavailable*: the agent reports it as missing data instead of
assuming a value. A record whose value is null makes the rule *unknown* for that record.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Iterable

KIND = "security_context"

CATEGORIES: dict[str, str] = {
    "security_definition": "Security Definitions",
    "classification_criteria": "Classification Criteria",
    "risk_prioritization": "Risk and Prioritization Rules",
    "interpretation_guidance": "Security Interpretation Guidance",
    "policy_exception": "Policies and Exceptions",
}
CATEGORY_HELP: dict[str, str] = {
    "security_definition": "The meaning of a security term, such as Critical Vulnerability or Overdue Vulnerability.",
    "classification_criteria": "Conditions used to classify applications, assets, vulnerabilities and other security entities.",
    "risk_prioritization": "Factors that raise or bound security risk and remediation priority.",
    "interpretation_guidance": "SME knowledge for reading trends, patterns, anomalies and potential security signals.",
    "policy_exception": "Approved exceptions, risk acceptances, exclusions and escalation criteria.",
}

OPERATORS: dict[str, str] = {
    "eq": "equals", "neq": "does not equal", "in": "is one of", "not_in": "is not one of",
    "gt": ">", "gte": "≥", "lt": "<", "lte": "≤",
    "is_true": "is true", "is_false": "is false", "is_null": "is empty", "not_null": "is recorded",
    "older_than_days": "is older than (days)", "before_as_of": "is before the data date", "after_as_of": "is after the data date",
    "contains": "contains",
}
NO_VALUE = {"is_true", "is_false", "is_null", "not_null", "before_as_of", "after_as_of"}
METRIC_REFS = {"estate_median", "estate_p75", "estate_p90"}
ESTATE_MEASURES = {"top_share"}

EFFECTS: dict[str, str] = {
    "elevate_priority": "Raise remediation priority (adds `points` to the ranking score when the conditions are confirmed)",
    "preserve_severity": "Guardrail: technical severity stays visible and is never lowered by context",
    "flag": "Report matching records as a potential signal or for attention",
    "exclude_from_backlog": "Exclude matching records from overdue and aged counts (severity counts are unchanged)",
    "escalate": "Recommend escalation for matching records",
    "require": "Defines what a valid record must have (used by other definitions)",
}

LIFECYCLE = ["draft", "in_review", "approved", "published"]
TERMINAL = {"superseded", "retired", "inactive", "rejected"}


# ----------------------------------------------------------------------------- dates
def parse_date(v: Any) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def is_effective(item: Any, on: date | None = None) -> bool:
    """A published version is used only inside its effective window (both ends inclusive, open when unset)."""
    on = on or date.today()
    start, end = parse_date(getattr(item, "effective_from", None)), parse_date(getattr(item, "effective_to", None))
    return (start is None or start <= on) and (end is None or on <= end)


# ----------------------------------------------------------------------------- structure
def iter_rules(cond: Any) -> Iterable[dict[str, Any]]:
    """Every leaf rule of a condition tree."""
    if not isinstance(cond, dict):
        return
    if "rules" in cond:
        for r in cond.get("rules") or []:
            yield from iter_rules(r)
    else:
        yield cond


def referenced_entities(spec: dict[str, Any]) -> set[str]:
    """Entities a definition is about or reads (its own entity, related entities and related-rule entities)."""
    at = spec.get("applies_to") or {}
    out = {at.get("entity")} | set(at.get("related") or [])
    for r in iter_rules(spec.get("conditions")):
        if r.get("entity"):
            out.add(r["entity"])
    return {e for e in out if e}


def referenced_classifications(spec: dict[str, Any]) -> set[str]:
    return {r["classification"] for r in iter_rules(spec.get("conditions")) if r.get("classification")}


def validate_structure(spec: dict[str, Any], *, entity_attributes: dict[str, set[str]] | None = None,
                       known_labels: set[str] | None = None) -> tuple[list[str], list[str]]:
    """Structural checks shared by the admin API (on validate) and tests.

    `entity_attributes` maps ontology entity keys to their attribute names: a rule on an attribute the ontology lacks
    is a warning, not an error (the definition can be written before the data exists; agents then report it missing).
    """
    errors: list[str] = []
    warnings: list[str] = []
    cat = spec.get("category")
    if cat not in CATEGORIES:
        errors.append(f"'category' must be one of: {', '.join(CATEGORIES)}")
    if not str(spec.get("definition") or "").strip():
        errors.append("'definition' (the definition or guidance text) is required")
    at = spec.get("applies_to") or {}
    ent = at.get("entity")
    if not ent:
        errors.append("'applies_to.entity' is required: which security entity this definition is about")
    ea = entity_attributes or {}
    if ent and ea and ent not in ea:
        warnings.append(f"entity '{ent}' is not mapped in the ontology yet: agents will report its data as unavailable")
    cond = spec.get("conditions")
    if cond:
        errors += _check_group(cond, ent, ea, path="conditions")
        for r in iter_rules(cond):
            e = r.get("entity") or ent
            if r.get("attribute") and ea.get(e) is not None and r["attribute"] not in ea[e]:
                warnings.append(f"'{e}.{r['attribute']}' is not an attribute in the ontology: the agent will report it as missing data")
            if r.get("classification") and known_labels is not None and r["classification"] not in known_labels:
                warnings.append(f"classification '{r['classification']}' is not established by any other security context definition")
    elif cat in ("security_definition", "classification_criteria"):
        warnings.append("no structured conditions: the agent can quote this definition but cannot classify records with it")
    label = (spec.get("classification") or {}).get("label")
    if cat in ("security_definition", "classification_criteria") and cond and not label:
        errors.append("'classification.label' is required when a definition has conditions: it names the classification they establish")
    if label and not str(label).replace("_", "").isalnum():
        errors.append("'classification.label' must be a snake_case identifier")
    eff = spec.get("effect") or {}
    if cat == "risk_prioritization" and not eff:
        errors.append("a risk or prioritisation rule needs an 'effect'")
    if eff and eff.get("action") not in EFFECTS:
        errors.append(f"'effect.action' must be one of: {', '.join(EFFECTS)}")
    if eff.get("action") == "elevate_priority":
        pts = eff.get("points")
        if not isinstance(pts, (int, float)) or not 0 < pts <= 30:
            errors.append("'effect.points' must be a number between 0 and 30 for elevate_priority")
    for k in ("keywords", "references"):
        if spec.get(k) is not None and not isinstance(spec.get(k), list):
            errors.append(f"'{k}' must be a list")
    if not spec.get("source"):
        warnings.append("no 'source': record where this definition comes from")
    return errors, warnings


def _check_group(g: Any, ent: str | None, ea: dict[str, set[str]], path: str) -> list[str]:
    if not isinstance(g, dict):
        return [f"{path} must be an object"]
    if "rules" not in g:
        return _check_rule(g, path)
    errs = []
    if g.get("match", "all") not in ("any", "all"):
        errs.append(f"{path}.match must be 'any' or 'all'")
    rules = g.get("rules")
    if not isinstance(rules, list) or not rules:
        errs.append(f"{path}.rules must be a non-empty list")
        return errs
    for i, r in enumerate(rules):
        errs += _check_group(r, ent, ea, f"{path}.rules[{i}]")
    return errs


def _check_rule(r: dict[str, Any], path: str) -> list[str]:
    kinds = [k for k in ("attribute", "classification", "metric", "estate") if k in r and not (k == "metric" and "estate" in r)]
    if len(kinds) != 1:
        return [f"{path}: a rule needs exactly one of 'attribute', 'classification', 'metric' or 'estate'"]
    if kinds[0] == "classification":
        return []
    op = r.get("operator")
    errs = []
    if op not in OPERATORS:
        errs.append(f"{path}: unknown operator '{op}'")
    elif op not in NO_VALUE and "value" not in r:
        errs.append(f"{path}: operator '{op}' needs a 'value'")
    if op in ("in", "not_in") and not isinstance(r.get("value"), list):
        errs.append(f"{path}: operator '{op}' needs a list value")
    if kinds[0] == "metric" and r.get("metric") == "count" and not r.get("classifications"):
        errs.append(f"{path}: a 'count' metric needs 'classifications'")
    if kinds[0] == "estate":
        if r["estate"] not in ESTATE_MEASURES:
            errs.append(f"{path}: estate measure must be one of {sorted(ESTATE_MEASURES)}")
        if not r.get("metric"):
            errs.append(f"{path}: an estate rule needs a 'metric'")
    return errs


def rule_kind(r: dict[str, Any]) -> str:
    if "rules" in r:
        return "group"
    for k in ("estate", "classification", "metric", "attribute"):
        if k in r:
            return k
    return "unknown"


def describe_rule(r: dict[str, Any]) -> str:
    """Plain-language text of one rule, for explanations."""
    if "rules" in r:
        joiner = " or " if r.get("match") == "any" else " and "
        return "(" + joiner.join(describe_rule(x) for x in r["rules"]) + ")"
    if r.get("classification"):
        return f"{(r.get('entity') + ' ') if r.get('entity') else ''}is {r['classification'].replace('_', ' ')}"
    op = OPERATORS.get(r.get("operator", ""), r.get("operator", ""))
    val = r.get("value")
    val_s = "" if r.get("operator") in NO_VALUE else (" " + (", ".join(map(str, val)) if isinstance(val, list) else str(val).replace("_", " ")))
    if r.get("estate"):
        return f"top {r.get('top_n', 5)} hold a share of {r['metric'].replace('_', ' ')} {op}{val_s}"
    if r.get("metric"):
        name = ("count of " + " & ".join(c.replace("_", " ") for c in r.get("classifications") or [])) if r["metric"] == "count" else r["metric"].replace("_", " ")
        return f"{name} {op}{val_s}"
    subject = f"{r['entity']}.{r['attribute']}" if r.get("entity") else r["attribute"]
    return f"{subject.replace('_', ' ')} {op}{val_s}"
