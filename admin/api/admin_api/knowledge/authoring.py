"""Intent decomposition, knowledge discovery and structured record generation for the Knowledge Manager.

Everything here is deterministic and grounded in the registry: generated records start from the closest existing
record (template reuse) and the ontology, and every field carries its provenance:

    user      stated by the SME in this conversation
    existing  copied from an existing approved record or the ontology (with its key)
    agent     recommended by the Knowledge Manager (never treated as approved until a human approves it)

The live LLM, when configured, only refines intent and criteria extraction; the rules below always run and decide.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from admin_api.knowledge.components import COMPONENTS, available_kinds
from admin_api.knowledge.index import KnowledgeIndex, Record, norm_name, tokens
from secforce_shared.models import Capability, Domain
from secforce_shared.ontology.service import OntologyService

DOMAIN_PREFIX = {"vulnerability": "vm", "soc": "soc", "third_party": "tprm", "iam": "iam"}
VALUE_WORDS = ["critical", "high", "medium", "low", "production", "prod", "staging", "development", "tier 0", "tier 1", "tier 2", "tier 3",
               "confidential", "restricted", "internal", "public", "open", "closed", "active", "escalated", "pci", "pii", "external", "internal"]
EXPOSURE_ATTRS = {"internet_facing", "exposed", "external", "public_facing", "dmz"}
CRITICALITY_CONCEPT = ("critical", "crown jewel", "tier 0", "business-critical", "business critical", "important application", "criticality")

OPS = [
    ("review", r"\b(review|audit|health|assess|identify gaps|gaps in|knowledge health)\b"),
    ("duplicates", r"\b(duplicate|duplicated|conflicting|conflicts?|overlapping|overlap)\b"),
    ("consistency", r"\b(consistent|consistency|inconsisten\w*|align(ed)?)\b"),
    ("improve", r"\b(improve|enhance|strengthen|extend|add (?:\w+ ){0,3}(?:steps?|validation) to|include additional)\b"),
    ("update", r"\b(update|change|modify|revise|edit)\b"),
    ("create", r"\b(create|define|add|new|build|set up|make|introduce|draft|want to identify|need to identify|constitutes|measure)\b"),
    ("explain", r"\b(what is|what are|explain|show me|list|describe|tell me about|which)\b"),
]
WORKFLOW = [
    ("submit", r"^\s*(please\s+)?(submit|send)( it| this| the change set| them)?( for (approval|review))?\b"),
    ("publish", r"^\s*(please\s+)?(publish|approve and publish|go live)\b"),
    ("approve", r"^\s*(please\s+)?approve\b"),
    ("discard", r"^\s*(please\s+)?(discard|cancel|abandon|drop) (it|this|the change set|the plan|the draft)"),
    ("status", r"\b(status of|where is|what happened to) (my|the) (change|change set|draft)"),
]
CHOICES = [
    ("create_distinct", r"\b(distinct|separate|different|differentiated|new one|scoped|create (a )?new)\b"),
    ("extend_existing", r"\b(extend|add to (the )?existing|augment)\b"),
    ("revise_existing", r"\b(revise|replace|change the existing|update the existing)\b"),
    ("reuse", r"\b(reuse|use the existing|use existing|keep the existing)\b"),
    ("risk_factor", r"\b(risk[- ]elevating|risk factor|elevat\w* (the )?(risk|priority)|as a factor)\b"),
]


def snake(text: str, n: int = 6) -> str:
    words = [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in ("a", "an", "the", "of", "for", "to", "with")]
    return "_".join(words[:n]) or "item"


def title_case(text: str) -> str:
    small = {"a", "an", "the", "of", "for", "to", "with", "and", "or", "in", "on", "by"}
    words = text.strip().split()
    return " ".join(w if (i and w.lower() in small) else (w[:1].upper() + w[1:]) for i, w in enumerate(words))


@dataclass
class Intent:
    operation: str
    components: list[str]
    subject: str
    domain: str | None
    entities: list[str] = field(default_factory=list)
    target: dict[str, str] | None = None
    choice: str | None = None
    workflow: str | None = None
    reasoning: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"operation": self.operation, "components": self.components, "subject": self.subject, "domain": self.domain,
                "entities": self.entities, "target": self.target, "choice": self.choice, "workflow": self.workflow, "reasoning": self.reasoning}


# ----------------------------------------------------------------------------- intent
def detect_domain(db: Session, text: str, entities: list[str], onto: OntologyService) -> str | None:
    low = f" {text.lower()} "
    best, score = None, 0
    for d in db.scalars(select(Domain).where(Domain.enabled.is_(True))):
        s = sum(2 if " " in k and k in low else (1 if f" {k} " in low else 0) for k in (d.keywords or []))
        s += 3 if d.name.lower() in low or f" {d.key} " in low else 0
        if s > score:
            best, score = d.key, s
    if best:
        return best
    for e in entities:
        ent = onto.entity(e)
        if ent is not None:
            return ent.domain
    return None


def extract_subject(text: str, operation: str, component: str | None) -> str:
    t = text.strip().rstrip("?.!")
    m = re.search(r"[\"“']([^\"”']{3,80})[\"”']", t)
    if m:
        return m.group(1).strip()
    m = re.search(r"\b(?:called|named|titled)\s+([A-Za-z0-9][\w \-/]{2,80})", t)
    if m:
        return re.split(r"\b(?:that|which|to|based|for|with)\b", m.group(1))[0].strip()
    pats = [
        r"what (?:constitutes|makes|counts as|is considered)\s+(?:a|an|the)?\s*(.+)",
        r"\b(?:create|add|write|draft|make)\s+(?:a|an|the|new|our)?\s*(?:new\s+)?([\w\- ]{3,60}?)\s+(?:security context\s+)?definition\b",
        r"\bdefin(?:e|ition)(?: of| for)?\s+(?:a|an|the)?\s*(.+?)(?:\s+based on|\s+using|\s+where|\s+as\b|$)",
        r"\bmetric (?:to measure|for|measuring|that measures)\s+(.+)",
        r"\bmeasure\s+(.+)",
        r"\bcapability (?:to|that|which)\s+(?:identify|identifies|find|finds|detect|detects)\s+(.+)",
        r"\b(?:identify|find|detect)\s+(.+)",
        r"\bplaybook (?:for|to)\s+(?:investigat\w*|analy\w*|handl\w*)?\s*(.+)",
        r"\bsecurity context definition for\s+(.+)",
        r"\b(?:improve|update|revise|extend)\s+(?:this|the|my|our)?\s*(?:existing)?\s*(.+?)(?:\s+to\s+include|\s+with|\s+so\b|$)",
        r"\breview (?:my|our|the|all)?\s*(?:existing)?\s*(.+?)(?:\s+and\b|$)",
    ]
    for p in pats:
        m = re.search(p, t, re.I)
        if m:
            s = m.group(1).strip()
            if re.fullmatch(r"(new\s+)?(security context|security|context)", s, re.I):
                continue
            s = re.sub(r"^(a|an|the)\s+", "", s, flags=re.I)
            s = re.sub(r"\s+(in|across) (the )?(system|registry|catalog)$", "", s, flags=re.I)
            s = re.sub(r"\s+(over|in|within|for|across) (a |the )?(last |past |rolling )?\d+[- ]?(day|week|month|quarter)s?( window| period)?$", "", s, flags=re.I)
            return s[:90]
    return t[:90]


def decompose(db: Session, message: str, idx: KnowledgeIndex, llm: Any = None, pending: dict[str, Any] | None = None) -> Intent:
    low = message.lower().strip()
    for name, pat in WORKFLOW:
        if re.search(pat, low):
            return Intent("workflow", [], "", None, workflow=name, reasoning=f"workflow command: {name}")
    choice = next((name for name, pat in CHOICES if re.search(pat, low)), None)
    op = next((name for name, pat in OPS if re.search(pat, low)), "create" if pending else "explain")
    comps = [c for c, meta in COMPONENTS.items() if any(k in low for k in meta["keywords"])]
    # the most specific mention wins the lead
    lead_rules = [("playbook", "playbooks"), ("metric", "metrics"), ("analytical capability", "analytical_catalog"),
                  ("analysis capability", "analytical_catalog"), ("capability", "analytical_catalog"), ("security context", "security_context"),
                  ("ontology", "ontology"), ("glossary", "ontology"), ("query", "data_access"), ("data source", "data_access"),
                  ("polic", "policies"), ("output contract", "policies"), ("output schema", "policies")]
    lead = next((c for w, c in lead_rules if w in low), None)
    if lead is None and re.search(r"\b(constitutes|define|definition|classif|criteria|considered|what counts)\b", low):
        lead = "security_context"
    if lead is None and op == "create" and re.search(r"\b(identify|detect|find)\b", low):
        lead = "analytical_catalog"
    if lead is None and comps:
        lead = comps[0]
    if lead:
        comps = [lead] + [c for c in comps if c != lead]
    if llm is not None and getattr(llm, "is_live", False) and op not in ("workflow",):
        from admin_api.knowledge.components import describe

        out = llm.intent(message, describe())
        if out is not None:
            if out.components and not lead:
                comps = [c for c in out.components if c in COMPONENTS] or comps
            if out.operation in dict(OPS) and op == "explain":
                op = out.operation
    subject = extract_subject(message, op, comps[0] if comps else None)
    if pending and (choice or (op in ("create", "explain") and not re.search(r"\b(create|define|add|new|build|playbook|metric|capability)\b", low))):
        op, comps, subject = pending.get("operation", "create"), pending.get("components") or comps, pending.get("subject") or subject
    onto = OntologyService(db)
    ents = [m.key for m in onto.resolve_terms(subject + " " + message, limit=4) if m.score >= 0.4]
    subj = onto.resolve_subject(subject)
    if subj and subj.key not in ents:
        ents.insert(0, subj.key)
    elif subj:
        ents.remove(subj.key)
        ents.insert(0, subj.key)
    domain = (pending or {}).get("domain") or detect_domain(db, message, ents, onto)
    target = None
    if op in ("improve", "update"):
        kinds = {"playbooks": ["playbook"], "metrics": ["metric"], "analytical_catalog": ["capability"], "security_context": ["security_context"],
                 "ontology": ["glossary_term", "ontology_entity"], "data_access": ["query_template"], "policies": ["policy", "output_schema"]}
        hits = idx.search(subject, kinds=kinds.get(comps[0] if comps else "", None), limit=1, min_score=0.15)
        if hits:
            target = {"kind": hits[0]["kind"], "key": hits[0]["key"], "name": hits[0]["name"]}
    return Intent(op, comps or ["security_context"], title_case(subject) if op in ("create",) else subject, domain, ents, target, choice,
                  reasoning=f"operation '{op}' from the wording; components {comps or ['none named']}; subject '{subject}'; "
                            f"entities {ents or 'none'}; domain {domain or 'not determined'}")


# ----------------------------------------------------------------------------- discovery
def discover(idx: KnowledgeIndex, intent: Intent, message: str) -> dict[str, Any]:
    """Relevant existing knowledge in every component, before anything is proposed."""
    q = f"{intent.subject} {message}"
    out: dict[str, Any] = {"by_component": {}, "entities": []}
    for comp, meta in COMPONENTS.items():
        kinds = [k for k in meta["kinds"] if k in available_kinds() and k not in ("capability_revision", "playbook_revision", "ontology_attribute")]
        hits = idx.search(q, kinds=kinds, domain=intent.domain, limit=5, min_score=0.12)
        if comp == "ontology":
            hits = [h for h in hits if h["kind"] != "ontology_entity" or h["key"] in intent.entities] + \
                   [idx.entity(e).summary() for e in intent.entities if idx.entity(e) and all(h["key"] != e for h in hits)]
        out["by_component"][comp] = hits
    for e in intent.entities:
        rec = idx.entity(e)
        if rec:
            out["entities"].append({"key": e, "name": rec.name, "attributes": [a["name"] for a in rec.spec.get("attributes") or []]})
    same = [r for r in idx.records if norm_name(intent.subject) and (norm_name(r.name) == norm_name(intent.subject)
                                                                       or any(norm_name(s) == norm_name(intent.subject) for s in r.synonyms))]
    out["same_concept"] = [r.summary() for r in same]
    return out


# ----------------------------------------------------------------------------- criteria (security context)
def neighbours(onto: OntologyService, entity: str) -> list[str]:
    out = []
    for r in onto.relationships(active_only=True):
        if r.source_entity == entity and r.target_entity not in out:
            out.append(r.target_entity)
        elif r.target_entity == entity and r.source_entity not in out:
            out.append(r.source_entity)
    return out


def _attr_list(onto: OntologyService, key: str) -> list[dict[str, Any]]:
    e = onto.entity(key)
    return [{"name": a.name, "type": a.data_type, "description": a.description, "synonyms": a.synonyms or [], "important": a.is_important}
            for a in (e.attributes if e else [])]


def parse_criteria(text: str, entity: str, onto: OntologyService, llm: Any = None) -> dict[str, Any]:
    """Turn the SME's stated criteria into a structured condition tree, using only ontology attributes.

    Returns {"conditions": {...} | None, "unmapped": [clauses the data model cannot express], "match": "any"|"all"|None}.
    """
    low = f" {text.lower()} "
    match = None
    if re.search(r"\b(any of|either|alternative|alternatives|any one|at least one)\b", low) or " or " in low:
        match = "any"
    if re.search(r"\b(all of|mandatory|must all|every one|both)\b", low):
        match = "all"
    if match is None and " and " in low:
        match = "all"
    rels = {n: _attr_list(onto, n) for n in neighbours(onto, entity)}
    own = _attr_list(onto, entity)
    if llm is not None and getattr(llm, "is_live", False):
        out = llm.criteria(text, entity, own, rels)
        if out is not None and out.rules:
            ok_rules = [r for r in out.rules if r.get("attribute") and (r.get("entity") in (None, entity) and any(a["name"] == r["attribute"] for a in own)
                                                                         or any(a["name"] == r["attribute"] for a in rels.get(r.get("entity") or "", [])))]
            if ok_rules:
                return {"conditions": {"match": out.match or match or "any", "rules": ok_rules}, "unmapped": out.unmapped, "match": out.match or match}
    clauses = [c.strip() for c in re.split(r"\s*(?:;|,|\bor\b|\band\b|\balternatively\b)\s*", text, flags=re.I) if c.strip()]
    rules, unmapped = [], []
    ent_names = {entity: [entity.replace("_", " ")]}
    for n in rels:
        e = onto.entity(n)
        ent_names[n] = [n.replace("_", " "), *(s.lower() for s in ((e.synonyms if e else []) or [])), (e.name.lower() if e else n)]
    for clause in clauses:
        cl = f" {clause.lower()} "
        if len(tokens(clause)) == 0 or re.fullmatch(r"\s*(any|all|either|both|mandatory|alternatives?)\s*", clause.lower()):
            continue
        rule = None
        named = [(k, v) for k, v in rels.items() if any(f" {nm}" in cl for nm in ent_names.get(k, []))]
        # a clause that names a related entity ("supports a business service whose criticality ...") is about that entity
        for ent_key, attrs in named + [(entity, own)]:
            for a in sorted(attrs, key=lambda x: -x["important"]):
                names = [a["name"].replace("_", " "), a["name"].replace("_", "-"), a["name"], *[s.lower() for s in a["synonyms"]]]
                hit = next((nm for nm in names if nm and re.search(rf"(?<![a-z]){re.escape(nm)}(?![a-z])", cl)), None)
                if not hit:
                    continue
                neg = bool(re.search(r"\b(not|no|isn't|is not|non)\b", cl))
                if a["type"] in ("boolean", "bool"):
                    rule = {"attribute": a["name"], "operator": "is_false" if neg else "is_true"}
                elif a["type"] in ("number", "integer", "float", "numeric"):
                    m = re.search(r"(>=|<=|>|<|at least|above|over|more than|below|under|less than)\s*(\d+(?:\.\d+)?)", cl)
                    if m:
                        op = {">=": "gte", "at least": "gte", "<=": "lte", ">": "gt", "above": "gt", "over": "gt", "more than": "gt",
                              "<": "lt", "below": "lt", "under": "lt", "less than": "lt"}[m.group(1)]
                        rule = {"attribute": a["name"], "operator": op, "value": float(m.group(2))}
                else:
                    vals = [v for v in VALUE_WORDS if re.search(rf"(?<![a-z]){re.escape(v)}(?![a-z])", cl.replace(hit, " "))]
                    if not vals and ent_key != entity:
                        vals = [v for v in VALUE_WORDS if f" {v} " in cl]
                    if vals:
                        rule = {"attribute": a["name"], "operator": ("not_in" if neg else "in") if len(vals) > 1 else ("neq" if neg else "eq"),
                                "value": vals if len(vals) > 1 else vals[0]}
                if rule:
                    if ent_key != entity:
                        rule["entity"] = ent_key
                    break
            if rule:
                break
        if rule is None:
            # "critical business service" style: a value word next to a related entity name, attribute named like the value family
            for k, attrs in rels.items():
                if any(f" {nm}" in cl for nm in ent_names.get(k, [])):
                    crit = next((a for a in attrs if a["name"] in ("criticality", "tier", "classification", "severity")), None)
                    vals = [v for v in VALUE_WORDS if f" {v} " in cl]
                    if crit and vals:
                        rule = {"entity": k, "attribute": crit["name"], "operator": "eq" if len(vals) == 1 else "in", "value": vals[0] if len(vals) == 1 else vals}
                        break
        if rule:
            if rule not in rules:
                rules.append(rule)
        else:
            unmapped.append(clause)
    if not rules:
        return {"conditions": None, "unmapped": unmapped, "match": match}
    return {"conditions": {"match": match or "any", "rules": rules} if len(rules) > 1 else {"match": "all", "rules": rules},
            "unmapped": unmapped, "match": match}


def describe_conditions(cond: dict[str, Any] | None) -> str:
    if not cond:
        return ""
    try:
        from secforce_shared.security_context import describe_rule

        return describe_rule(cond).strip("()")
    except Exception:  # pragma: no cover - before Security Context is installed
        return str(cond)


# ----------------------------------------------------------------------------- shared helpers for builders
@dataclass
class Draft:
    """A proposed plan item (becomes a change-set item)."""
    component: str
    target_kind: str
    target_key: str
    action: str
    title: str
    reason: str
    proposed: dict[str, Any] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    base_version: int | None = None

    def as_item(self) -> dict[str, Any]:
        return {"component": self.component, "target_kind": self.target_kind, "target_key": self.target_key, "action": self.action,
                "title": self.title, "reason": self.reason, "proposed": self.proposed, "provenance": self.provenance, "depends_on": self.depends_on,
                "base_version": self.base_version}


def reuse(rec: Record, reason: str) -> Draft:
    from admin_api.knowledge.components import component_of

    return Draft(component_of(rec.kind), rec.kind, rec.key, "reuse", f"Reuse {rec.name}", reason,
                 {"name": rec.name, "domain": rec.domain, "description": rec.description}, {"*": f"existing:{rec.kind}:{rec.key}"})


def prefix(domain: str | None) -> str:
    return DOMAIN_PREFIX.get(domain or "", (domain or "shared")[:4])


def unique_key(idx: KnowledgeIndex, kind: str, base: str) -> str:
    key, n = base, 2
    while idx.find(kind, key) is not None or idx.versions.get(f"{kind}:{key}"):
        key = f"{base}_{n}"
        n += 1
    return key


def next_capability_id(db: Session, idx: KnowledgeIndex, domain: str) -> str:
    pre = {"vulnerability": "VM", "soc": "SOC", "third_party": "TPR"}.get(domain, re.sub(r"[^A-Z]", "", domain.upper())[:4] or "CAP")
    nums = [int(m.group(1)) for c in db.scalars(select(Capability.id)) if (m := re.match(rf"^{pre}-(\d+)$", c))]
    nums += [int(m.group(1)) for k in idx.versions if k.startswith("capability_revision:") and (m := re.match(rf"^{pre}-(\d+)$", k.split(":", 1)[1]))]
    return f"{pre}-{(max(nums) if nums else 0) + 1:03d}"


def verify_entities(idx: KnowledgeIndex, entities: list[str]) -> list[Draft]:
    out = []
    for e in entities:
        rec = idx.entity(e)
        if rec:
            d = reuse(rec, f"The {rec.name} entity exists in the ontology ({len(rec.spec.get('attributes') or [])} attributes).")
            d.action, d.title = "verify", f"Validate the {rec.name} entity exists in the ontology"
            out.append(d)
    return out


# ----------------------------------------------------------------------------- builders
def build_security_context(db: Session, idx: KnowledgeIndex, intent: Intent, facts: dict[str, Any], who: Any, llm: Any = None) -> dict[str, Any]:
    onto = OntologyService(db)
    entity = intent.entities[0] if intent.entities else None
    subject = facts.get("subject") or intent.subject
    questions, recs = [], []
    same = [idx.find(r["kind"], r["key"]) for r in discover(idx, intent, subject)["same_concept"]]
    same = [r for r in same if r and r.kind in ("security_context", "glossary_term")]
    if entity is None:
        questions.append({"id": "entity", "question": f"Which security entity is '{subject}' about (for example application, server, vulnerability)?",
                          "why": "A definition must apply to an ontology entity so agents can classify records with it."})
        return {"items": [], "questions": questions, "recommendations": recs, "same_concept": [r.summary() for r in same]}
    ent = onto.entity(entity)
    criteria_text = facts.get("criteria") or ""
    if not criteria_text:  # "... based on internet-facing status": the request itself states the criterion
        m = re.search(r"\b(?:based on|defined by|determined by|using|where|when)\s+(.{3,200})$", (facts.get("text") or "").strip().rstrip(".?!"), re.I)
        if m and parse_criteria(m.group(1), entity, onto)["conditions"]:
            criteria_text = facts["criteria"] = m.group(1)
    if not criteria_text:
        implied = re.sub(rf"\b({'|'.join(re.escape(s.lower()) for s in [ent.name, *(ent.synonyms or [])] if s)})s?\b", "", subject.lower()).strip()
        if implied and parse_criteria(implied, entity, onto)["conditions"]:
            criteria_text = implied  # "internet-facing applications": the subject itself states the criterion
            facts.setdefault("criteria_source", "subject")
    parsed = parse_criteria(criteria_text, entity, onto, llm) if criteria_text else {"conditions": None, "unmapped": [], "match": None}
    attrs = [a for a in _attr_list(onto, entity) if a["important"]]
    rel_attrs = {n: [a for a in _attr_list(onto, n) if a["name"] in ("criticality", "tier", "classification", "data_classification")] for n in neighbours(onto, entity)}
    candidates = [f"{entity}.{a['name']}" for a in attrs] + [f"{n}.{a['name']}" for n, xs in rel_attrs.items() for a in xs]
    if not parsed["conditions"]:
        existing_txt = "; ".join(f"'{r.name}' ({r.status} {r.kind.replace('_', ' ')}): {(r.spec.get('definition') or r.description)[:160]}" for r in same)
        questions.append({"id": "criteria", "question": f"What criteria make {'an' if entity[0] in 'aeiou' else 'a'} {ent.name.lower()} '{subject}'?",
                          "why": "I will not invent enterprise policy: the classification criteria must come from you or an approved source.",
                          "suggestions": candidates[:8], "existing": existing_txt})
    if parsed["conditions"] and len(parsed["conditions"].get("rules") or []) > 1 and not (parsed["match"] or facts.get("match")):
        questions.append({"id": "match", "question": "Are these criteria mandatory (all must hold) or alternatives (any one is enough)?",
                          "why": "This changes which records are classified.", "suggestions": ["all must hold", "any one is enough"]})
    if not facts.get("scope"):
        questions.append({"id": "scope", "question": f"Is this definition specific to {intent.domain or 'this domain'}, or shared across security domains?",
                          "why": "Shared definitions are used by every domain's agent.", "suggestions": ["domain-specific", "shared across domains"],
                          "optional": True, "default": "domain-specific"})
    if parsed["unmapped"]:
        recs.append({"type": "data_gap", "message": f"The ontology has no attribute for: {', '.join(parsed['unmapped'])}. Agents will report this "
                     "as missing data unless the attribute is added.", "options": [{"action": "add_attribute", "label": "Plan an ontology attribute"}]})
    blocking_q = [q for q in questions if not q.get("optional")]
    if blocking_q:
        return {"items": [], "questions": questions, "recommendations": recs, "same_concept": [r.summary() for r in same], "candidates": candidates}
    cond = parsed["conditions"]
    if facts.get("match") in ("any", "all") and cond:
        cond["match"] = facts["match"]
    used = {r.get("attribute") for r in cond.get("rules") or []}
    label_base = snake(subject, 5)
    category = "classification_criteria"
    effect = None
    term = title_case(subject)
    if intent.choice == "risk_factor" or facts.get("risk_factor"):
        category, label_base = "risk_prioritization", f"{snake(subject, 4)}_exposure_factor"
        term = f"{title_case(subject)} exposure factor"
        effect = {"action": "elevate_priority", "points": 10}
    # Design guidance: exposure is not criticality
    if any(w in subject.lower() for w in CRITICALITY_CONCEPT) and used and used <= EXPOSURE_ATTRS and category != "risk_prioritization":
        recs.append({"type": "design", "severity": "warning",
                     "message": f"{', '.join(sorted(used)).replace('_', '-')} status is available in the ontology, but exposure alone may not establish "
                                f"business criticality. Would you like to define it as a risk-elevating factor while keeping separate "
                                f"{ent.name.lower()} criticality criteria?",
                     "options": [{"action": "risk_factor", "label": "Make it a risk-elevating factor"},
                                 {"action": "create_distinct", "label": "Keep it as the criticality definition"}]})
    scope_shared = "shared" in str(facts.get("scope", "")).lower() or "across" in str(facts.get("scope", "")).lower()
    domain = "shared" if scope_shared else (intent.domain or ent.domain)
    existing_label = [r for r in same if r.kind == "security_context"]
    action, key, base_version = "create", None, None
    keep_name = None
    if intent.choice in ("extend_existing", "revise_existing") and existing_label:
        # the definition that owns the classification is the one to change
        target = next((r for r in existing_label if (r.spec.get("classification") or {}).get("label")), existing_label[0])
        keep_name = target.name
        action, key, base_version = "update", target.key, target.published_version
        if intent.choice == "extend_existing" and target.spec.get("conditions"):
            cond = {"match": "any", "rules": [target.spec["conditions"], cond]}
        label_base = (target.spec.get("classification") or {}).get("label") or label_base
        term = (target.spec.get("classification") or {}).get("term") or term
    if intent.choice == "create_distinct" and existing_label and category != "risk_prioritization":
        label_base = f"{snake(subject, 4)}_{'_'.join(sorted(used))[:30]}" if used else f"{label_base}_variant"
        term = f"{title_case(subject)} ({', '.join(sorted(u.replace('_', '-') for u in used))})" if used else f"{title_case(subject)} (variant)"
    key = key or unique_key(idx, "security_context", f"{prefix(domain if domain != 'shared' else intent.domain)}.{'rule' if category == 'risk_prioritization' else 'criteria'}.{label_base}")
    definition = (f"{'An' if ent.name[0].lower() in 'aeiou' else 'A'} {ent.name.lower()} is {term} when "
                  f"{describe_conditions(cond)}." if category != "risk_prioritization" else
                  f"Raise remediation priority for {ent.name.lower()}s when {describe_conditions(cond)}. This is a risk-elevating factor and does "
                  f"not by itself make {'an' if ent.name[0].lower() in 'aeiou' else 'a'} {ent.name.lower()} critical.")
    refs = [r.key for r in same if r.kind == "security_context" and r.key != key and r.status not in ("rejected", "superseded", "retired")]
    spec = {"category": category, "definition": definition, "applies_to": {"entity": entity, "related": sorted({r["entity"] for r in cond["rules"] if r.get("entity")})},
            "scope": {"domains": [] if scope_shared else [domain], "notes": facts.get("scope") or "domain-specific (default)"},
            "conditions": cond, "keywords": sorted({*tokens(subject)} - {"a", "an"})[:6], "references": refs,
            "source": f"Stated by {getattr(who, 'user', 'an SME')} in the AI Knowledge Manager on {date.today().isoformat()}", "sample": False}
    if category != "risk_prioritization":
        spec["classification"] = {"label": label_base, "term": term}
    if effect:
        spec["effect"] = effect
    prov = {"conditions": "user", "definition": "agent: composed from the criteria you stated", "applies_to": f"existing:ontology_entity:{entity}",
            "classification": "agent: suggested name", "scope": "user" if facts.get("scope") else "agent: default (domain-specific)",
            "source": "agent", "match": "user" if (parsed["match"] or facts.get("match")) else "agent: default"}
    items = verify_entities(idx, [entity] + [r["entity"] for r in cond["rules"] if r.get("entity")])
    sc = Draft("security_context", "security_context", key, action, f"{'Update' if action == 'update' else 'Create'} security context: {term}",
               "The definition you asked for; conditions are built only from attributes that exist in the ontology.",
               {"name": keep_name or (term if category != "risk_prioritization" else f"{title_case(subject)} (risk-elevating factor)"), "domain": domain,
                "description": definition, "spec": spec}, prov, [i.target_key for i in items], base_version)
    for g in [r for r in same if r.kind == "glossary_term" and r.is_live]:
        recs.append({"type": "alignment", "message": f"The business glossary already defines '{g.name}' ({g.key}): \"{(g.spec.get('definition') or '')[:180]}\". "
                     "Validation compares the two; align the glossary wording once this definition is approved.",
                     "related": {"kind": g.kind, "key": g.key}})
    return {"items": items + [sc], "questions": questions, "recommendations": recs, "same_concept": [r.summary() for r in same], "candidates": candidates}


def _metric_value(subject: str) -> tuple[str, dict[str, Any], str]:
    s = subject.lower()
    if "effective" in s or "keep" in s and "pace" in s:
        return ("ROUND(CAST(COUNT(*) FILTER (WHERE v.remediated_at >= :since AND v.remediated_at < :until) AS numeric) / "
                "NULLIF(COUNT(*) FILTER (WHERE v.detected_at >= :since AND v.detected_at < :until), 0), 4)",
                {"time_mode": "none", "unit": "ratio", "format": "pct", "higher_is_better": True, "aggregation": "ratio",
                 "validation_rules": [{"check": "range", "min": 0, "max": 20}, {"check": "min_rows", "value": 1}]},
                "Vulnerabilities remediated in the window divided by vulnerabilities detected in the window (risk-accepted excluded). "
                "Above 1.0 means remediation is outpacing inflow; below 1.0 means the backlog is growing.")
    if any(w in s for w in ("time", "days", "mttr", "duration", "speed", "velocity")):
        return ("ROUND(CAST(AVG(EXTRACT(EPOCH FROM (v.remediated_at - v.detected_at)) / 86400) AS numeric), 1)",
                {"unit": "days", "format": "days", "higher_is_better": False, "aggregation": "mean", "time_column": "v.remediated_at",
                 "validation_rules": [{"check": "range", "min": 0, "max": 3650}]},
                "Average days from detection to remediation for vulnerabilities remediated in the window.")
    if any(w in s for w in ("count", "number", "exposure", "backlog")):
        return ("COUNT(*) FILTER (WHERE v.remediated_at IS NULL)",
                {"unit": "count", "format": "int", "higher_is_better": False, "aggregation": "count", "validation_rules": [{"check": "range", "min": 0}]},
                "Number of open vulnerabilities in scope.")
    return ("ROUND(AVG(CASE WHEN v.remediated_at IS NOT NULL THEN 1.0 ELSE 0.0 END), 4)",
            {"unit": "ratio", "format": "pct", "higher_is_better": True, "aggregation": "ratio", "validation_rules": [{"check": "range", "min": 0, "max": 1}]},
            "Share of in-scope vulnerabilities that have been remediated.")


def build_metric(db: Session, idx: KnowledgeIndex, intent: Intent, facts: dict[str, Any], who: Any, llm: Any = None) -> dict[str, Any]:
    subject = facts.get("subject") or intent.subject
    name = title_case(re.sub(r"^(?:the|a|an)\s+", "", subject))
    hits = idx.search(subject, kinds=["metric"], domain=intent.domain, limit=6, min_score=0.1)
    related = [idx.get("metric", h["key"]) for h in hits]
    related = [r for r in related if r]
    template = next((r for r in related if r.is_live and r.spec.get("from")), None) or next((r for r in idx.by_kind("metric") if r.is_live and r.domain == intent.domain), None)
    items: list[Draft] = []
    recs: list[dict[str, Any]] = []
    if template is None:
        return {"items": [], "questions": [{"id": "source", "question": "Which data (entity) should this metric be computed over?",
                                            "why": "No existing metric in this domain can serve as a template."}], "recommendations": []}
    value, shape, method = _metric_value(subject)
    window = facts.get("window_days") or _window_from(facts.get("text", "")) or 90
    ents = sorted(set(template.spec.get("required_entities") or []) | set(intent.entities[:2]))
    spec = {k: template.spec.get(k) for k in ("from", "where", "subject_column", "dimensions", "filters", "min_sample") if template.spec.get(k) is not None}
    spec.update({"definition": f"{name}: {method}", "methodology": method, "value": value, "time_window_days": window,
                 "required_entities": ents, "time_column": template.spec.get("time_column") or "v.detected_at", **shape})
    if shape.get("time_column"):
        spec["time_column"] = shape["time_column"]
    spec["required_attributes"] = [f"vulnerability.{c}" for c in ("detected_at", "remediated_at") if f"v.{c}" in value or c in method] if "vulnerability" in ents else []
    key = unique_key(idx, "metric", snake(name, 5))
    prov = {"from": f"existing:metric:{template.key}", "dimensions": f"existing:metric:{template.key}", "filters": f"existing:metric:{template.key}",
            "where": f"existing:metric:{template.key}", "value": "agent: proposed formula", "time_window_days": "user" if facts.get("window_days") or _window_from(facts.get("text", "")) else "agent: default 90 days",
            "definition": "agent", "validation_rules": "agent"}
    items += verify_entities(idx, ents)
    for r in related[:3]:
        if r.is_live:
            recs.append({"type": "related", "message": f"Existing metric '{r.name}' ({r.key}): {(r.spec.get('definition') or '')[:160]}",
                         "related": {"kind": "metric", "key": r.key}})
    m = Draft("metrics", "metric", key, "create", f"Create metric: {name}", "No published metric computes this measure; the formula reuses the "
              f"population, joins, dimensions and filters of '{template.name}'.", {"name": name, "domain": intent.domain, "description": method, "spec": spec},
              prov, [i.target_key for i in items])
    items.append(m)
    gloss = idx.search(subject, kinds=["glossary_term"], domain=intent.domain, limit=1, min_score=0.3)
    if gloss:
        g = idx.get("glossary_term", gloss[0]["key"])
        if g and g.is_live and key not in (g.spec.get("related_metrics") or []):
            gspec = {**g.spec, "related_metrics": [*(g.spec.get("related_metrics") or []), key]}
            items.append(Draft("ontology", "glossary_term", g.key, "update", f"Link '{name}' from the glossary term '{g.name}'",
                               f"Analysts who say '{g.name.lower()}' should reach the new metric too.",
                               {"name": g.name, "domain": g.domain, "description": g.description, "spec": gspec},
                               {"related_metrics": "agent: adds the new metric", "*": f"existing:glossary_term:{g.key}"}, [key], g.published_version))
    questions = []
    if not facts.get("window_days") and not _window_from(facts.get("text", "")):
        questions.append({"id": "window", "question": "I proposed a 90-day window. Should it be different (30, 90, 180 days)?", "optional": True,
                          "why": "The window changes how quickly the metric reacts.", "suggestions": ["30 days", "90 days", "180 days"]})
    return {"items": items, "questions": questions, "recommendations": recs}


def _window_from(text: str) -> int | None:
    m = re.search(r"(\d+)\s*(day|week|month)", (text or "").lower())
    if m:
        return int(m.group(1)) * {"day": 1, "week": 7, "month": 30}[m.group(2)]
    if "quarter" in (text or "").lower():
        return 90
    return None


def build_capability(db: Session, idx: KnowledgeIndex, intent: Intent, facts: dict[str, Any], who: Any, llm: Any = None) -> dict[str, Any]:
    subject = facts.get("subject") or intent.subject
    name = title_case(subject[0].upper() + subject[1:] if subject else "New capability")
    domain = intent.domain or "vulnerability"
    hits = [h for h in idx.search(f"{subject} {facts.get('text', '')}", kinds=["capability"], domain=domain, limit=5, min_score=0.1)]
    caps = [idx.get("capability", h["key"]) for h in hits]
    caps = [c for c in caps if c]
    probe = f"{subject} {facts.get('text', '')}"
    # the closest existing capability by meaning (live records first), not just the first search hit
    caps.sort(key=lambda c: (c.is_live, idx.similarity(probe, c.text())), reverse=True)
    template = caps[0] if caps else None
    recs, questions = [], []
    items: list[Draft] = []
    ents = sorted(set(intent.entities) | set((template.spec.get("required_entities") if template else []) or []))
    items += verify_entities(idx, ents)
    metrics = [idx.get("metric", h["key"]) for h in idx.search(subject, kinds=["metric"], domain=domain, limit=3, min_score=0.2)]
    metrics = [m for m in metrics if m and m.is_live]
    for m in metrics[:2]:
        items.append(reuse(m, f"Measures part of this capability: {(m.spec.get('definition') or '')[:140]}"))
    rels = (template.spec.get("required_relationships") if template else []) or []
    for rk in rels:
        r = idx.get("ontology_relationship", rk)
        if r:
            d = reuse(r, "Data access: the relationship (with its read-only SQL implementation) the capability traverses.")
            d.action, d.title = "verify", f"Validate data access for {rk}"
            items.append(d)
    if template and template.spec.get("playbook_key"):
        pb = idx.get("playbook", template.spec["playbook_key"])
        if pb:
            items.append(reuse(pb, f"'{pb.name}' runs this kind of analysis; the new capability parameterises it."))
    out_schema = idx.get("output_schema", "security_signal")
    if out_schema:
        d = reuse(out_schema, "Output contract the capability's signals must conform to.")
        d.action, d.title = "verify", "Validate the expected output contract (security_signal)"
        items.append(d)
    top_score = next((h["score"] for h in hits if template and h["key"] == template.key), 0)
    runner_up = max([h["score"] for h in hits if template and h["key"] != template.key] or [0])
    # strong: the subject itself is close to the capability, or the capability clearly dominates the search
    strong = template is not None and (idx.similarity(subject, template.text()) >= 0.22 or top_score >= 0.45
                                       or (top_score >= 0.25 and top_score >= 1.5 * runner_up))
    if strong and intent.choice not in ("create_distinct",) and not facts.get("distinct"):
        recs.append({"type": "reuse", "severity": "warning",
                     "message": f"The catalog already has {template.key} '{template.name}': {template.description} "
                                f"(criteria: {template.spec.get('detection_criteria') or 'n/a'}). It may already answer this request.",
                     "options": [{"action": "reuse", "label": f"Reuse {template.key}"},
                                 {"action": "create_distinct", "label": "Create a distinct capability"}],
                     "related": {"kind": "capability", "key": template.key}})
        items.insert(0, reuse(template, "Closest existing capability: reuse it unless you need a different analysis."))
        return {"items": items, "questions": [{"id": "reuse_or_distinct", "question": f"Should I reuse {template.key} '{template.name}', or create a distinct "
                                                "capability? If distinct, what should it detect differently?", "why": "Duplicate capabilities give agents "
                                                "two competing answers to the same question.", "suggestions": [f"Reuse {template.key}", "Create a distinct capability"]}],
                "recommendations": recs, "awaiting_choice": True}
    if template is None:
        questions.append({"id": "template", "question": "Which existing capability or playbook is closest to the analysis you want?",
                          "why": "New capabilities reuse a playbook so they are executable."})
        return {"items": items, "questions": questions, "recommendations": recs}
    cid = next_capability_id(db, idx, domain)
    spec = {k: v for k, v in template.spec.items() if k not in ("approval_status", "status", "default_severity", "owner")}
    crit = facts.get("criteria") or (template.spec.get("detection_criteria") or "")
    diagnostic = bool(re.search(r"\b(deteriorat\w*|why|declin\w*|worsen\w*)\b", subject.lower()))
    spec.update({"name": name, "domain": domain, "description": f"Identifies {subject[0].lower() + subject[1:]}." if subject else template.description,
                 "business_objective": facts.get("objective") or f"Give SMEs a reusable analysis for: {subject}.",
                 "detection_criteria": crit, "keywords": sorted(set(tokens(subject)))[:10], "example_questions": [facts.get("text") or f"Which {subject}?"],
                 "required_metrics": [m.key for m in metrics[:2]], "output_schema": "security_signal" if out_schema else spec.get("output_schema"),
                 "category": "diagnostic" if diagnostic else (spec.get("category") or "descriptive"), "status": "active",
                 "validation_criteria": spec.get("validation_criteria") or ["at least 3 records support each flagged entity"],
                 "follow_ups": [template.key]})
    if facts.get("criteria_expr"):
        spec["parameters"] = {**(spec.get("parameters") or {}), "criteria": facts["criteria_expr"]}
    prov = {"parameters": f"existing:capability:{template.key}", "playbook_key": f"existing:capability:{template.key}",
            "required_relationships": f"existing:capability:{template.key}", "detection_criteria": "user" if facts.get("criteria") else f"existing:capability:{template.key}",
            "name": "agent: from your wording", "description": "agent", "required_metrics": "agent: matched published metrics",
            "output_schema": "agent: standard signal contract", "follow_ups": f"agent: the related {template.key}"}
    deps = [i.target_key for i in items]
    items.append(Draft("analytical_catalog", "capability", cid, "create", f"Create analytical capability {cid}: {name}",
                       f"Only this capability is missing; it reuses {template.key}'s playbook and parameters, existing entities and metrics.",
                       {"name": name, "domain": domain, "description": spec["description"], "spec": spec}, prov, deps))
    return {"items": items, "questions": questions, "recommendations": recs}


def build_playbook(db: Session, idx: KnowledgeIndex, intent: Intent, facts: dict[str, Any], who: Any, llm: Any = None) -> dict[str, Any]:
    subject = facts.get("subject") or intent.subject
    domain = intent.domain or "vulnerability"
    name = title_case(f"Investigate {re.sub(r'^(investigat\w*|analy\w*)\s+', '', subject, flags=re.I)}")
    q = f"{subject} remediation trend" if "remediat" in subject.lower() else subject
    caps = [idx.get("capability", h["key"]) for h in idx.search(q, kinds=["capability"], domain=domain, limit=4, min_score=0.12)]
    caps = [c for c in caps if c and c.is_live][:3]
    metrics = [idx.get("metric", h["key"]) for h in idx.search(q, kinds=["metric"], domain=domain, limit=5, min_score=0.1)]
    metrics = [m for m in metrics if m and m.is_live][:4]
    queries = [idx.get("query_template", h["key"]) for h in idx.search(f"{q} monthly flow history profile", kinds=["query_template"], domain=domain, limit=4, min_score=0.08)]
    queries = [x for x in queries if x and x.is_live and not any(p.get("required") for p in x.spec.get("parameters") or [])][:2]
    items: list[Draft] = []
    for c in caps:
        items.append(reuse(c, f"Relevant analytical capability: {c.description[:140]}"))
    for m in metrics:
        items.append(reuse(m, f"Registered metric the playbook computes: {(m.spec.get('definition') or '')[:120]}"))
    for x in queries:
        d = reuse(x, "Approved query used for retrieval (data access is pre-validated).")
        items.append(d)
    steps: list[dict[str, Any]] = []
    for x in queries:
        sid = snake(x.key.split(".")[-1], 4)
        steps.append({"id": sid, "type": "query", "name": x.name, "query_key": x.key, "output": sid})
    if steps:
        steps.append({"id": "data_quality", "type": "validate", "name": "Validate data sufficiency", "input": steps[0]["output"],
                      "rules": {"min_rows": 3, "min_completeness": 0.8}, "depends_on": [steps[0]["id"]]})
    for m in metrics:
        steps.append({"id": f"m_{snake(m.key, 3)}", "type": "metric", "name": f"{m.name} (registered metric)", "metric_key": m.key,
                      "window_days": m.spec.get("time_window_days") or 90, "output": f"m_{snake(m.key, 3)}", "optional": True})
    steps.append({"id": "hypotheses", "type": "llm", "name": "Generate hypotheses (labelled, never findings)", "input": steps[0]["output"] if steps else "metrics"})
    spec = {"name": name, "domain": domain, "description": f"Dependency-aware investigation of {subject.lower()}.",
            "instructions": "Retrieve history with approved queries, check data sufficiency, compute the registered metrics, compare them, then "
                            "form hypotheses. Hypotheses are labelled and never reported as findings.",
            "steps": steps, "parameters": {"lookback_days": facts.get("window_days") or 180}, "is_template": False}
    key = unique_key(idx, "playbook", snake(name, 6))
    prov = {"steps": "agent: composed from existing approved queries and metrics", "instructions": "agent", "parameters.lookback_days":
            "user" if facts.get("window_days") else "agent: default 180 days"}
    items.append(Draft("playbooks", "playbook", key, "create", f"Create playbook: {name}",
                       f"Orchestrates {len(queries)} approved quer{'y' if len(queries) == 1 else 'ies'} and {len(metrics)} registered metric(s) the relevant "
                       f"capabilities already rely on.", {"name": name, "domain": domain, "description": spec["description"], "spec": spec}, prov,
                       [i.target_key for i in items if i.target_kind in ("metric", "query_template")]))
    recs = []
    if caps:
        recs.append({"type": "next_step", "message": f"To run this playbook from chat, a capability must reference it. {caps[0].key} '{caps[0].name}' is the "
                     "closest; you can point a new or revised capability at the playbook once it is published."})
    return {"items": items, "questions": [], "recommendations": recs}


def build_improve_playbook(db: Session, idx: KnowledgeIndex, intent: Intent, facts: dict[str, Any], who: Any, llm: Any = None) -> dict[str, Any]:
    target = idx.get("playbook", (intent.target or {}).get("key", "")) if intent.target else None
    if target is None:
        hits = idx.search(intent.subject, kinds=["playbook"], limit=1, min_score=0.1)
        target = idx.get("playbook", hits[0]["key"]) if hits else None
    if target is None:
        return {"items": [], "questions": [{"id": "target", "question": "Which playbook should I improve?", "why": "I could not match one by name."}],
                "recommendations": []}
    steps = [dict(s) for s in target.spec.get("steps") or []]
    validated_inputs = {s.get("input") for s in steps if s.get("type") == "validate"}
    new_steps, added = [], []
    for s in steps:
        new_steps.append(s)
        out = s.get("output") or s.get("id")
        if s.get("type") in ("sql", "query", "relationship") and out not in validated_inputs and not s.get("optional"):
            v = {"id": f"validate_{s['id']}", "type": "validate", "name": f"Validate {s.get('name', s['id']).lower()}", "input": out,
                 "rules": {"min_rows": 1, "min_completeness": 0.8}, "depends_on": [s["id"]]}
            new_steps.append(v)
            added.append(v["id"])
    if not any(s.get("type") == "output" for s in new_steps) and not any(s.get("type") == "validate" for s in steps):
        pass
    spec = {**target.spec, "steps": new_steps}
    items = [Draft("playbooks", "playbook", target.key, "update", f"Improve playbook: {target.name}",
                   f"Adds {len(added)} validation step(s) after retrieval steps that had none: {', '.join(added) or 'none needed'}.",
                   {"name": target.name, "domain": target.domain, "description": target.description, "spec": spec},
                   {"steps": f"existing:playbook:{target.key} + agent: {len(added)} validation step(s)", "*": f"existing:playbook:{target.key}"},
                   [], target.published_version)]
    recs = [] if added else [{"type": "info", "message": f"Every retrieval step in '{target.name}' is already validated."}]
    users = [u for u in idx.dependencies("playbook", target.key)["used_by"]]
    if users:
        recs.append({"type": "impact", "message": f"Used by {len(users)} capability(ies): {', '.join(u['key'] for u in users[:6])}. They pick up the new "
                     "version only after it is approved and published."})
    return {"items": items, "questions": [], "recommendations": recs}


BUILDERS = {"security_context": build_security_context, "metrics": build_metric, "analytical_catalog": build_capability, "playbooks": build_playbook}


def generate_knowledge_record(db: Session, idx: KnowledgeIndex, intent: Intent, facts: dict[str, Any], who: Any, llm: Any = None) -> dict[str, Any]:
    if intent.operation in ("improve", "update") and (intent.components[:1] == ["playbooks"] or (intent.target or {}).get("kind") == "playbook"):
        return build_improve_playbook(db, idx, intent, facts, who, llm)
    comp = intent.components[0] if intent.components else "security_context"
    if comp == "security_context" and "security_context" not in available_kinds():
        return {"items": [], "questions": [], "recommendations": [{"type": "unavailable", "message": "Security Context Management is not installed here."}]}
    fn = BUILDERS.get(comp)
    if fn is None:
        return {"items": [], "questions": [], "recommendations": [{"type": "unsupported", "message": f"Conversational authoring for "
                f"{COMPONENTS[comp]['label']} is not available yet; I can review, search and validate it, and you can edit it in its module."}]}
    return fn(db, idx, intent, facts, who, llm)
