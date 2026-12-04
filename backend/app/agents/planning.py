"""Request classification, business-context resolution and structured planning (Layer 6).

Everything here reads the SME-managed registries (published versions only) instead of a giant prompt:
  * classify_request    retrieval | descriptive | diagnostic | discovery | unsupported (+ complexity)
  * resolve_terms       business glossary terms in the question (synonyms included)
  * match_queries       approved query templates whose intent patterns match the question (+ parameters)
  * detect_dimension    the dimension a comparison asks for ("across application owners" -> owner)
  * build_plan_spec     a structured, persisted plan: ordered typed steps with dependencies and pinned versions
  * revise_plan_spec    natural-language plan modification (deterministic rules; LLM-assisted when live)

Rules are deterministic so behaviour is testable offline; when a live LLM is configured its intent reading
(from the understand step) is used as one more input, never as an override of policy.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AnalysisPlan, OntologyEntity, OntologyRelationship, PlanStep, StudioArtifact
from app.studio import registry

CATEGORIES = ("retrieval", "descriptive", "diagnostic", "discovery", "unsupported")

DISCOVERY = re.compile(r"\b(analy[sz]e all|identify the \d* ?(most )?(important|significant|critical) .*signals?|most (important|significant) "
                       r"(security )?signals|what should (i|we) (worry|focus)|anything unusual|unexpected patterns?|discover|top \d+ signals|"
                       r"intelligence signals)\b")
DIAGNOSTIC = re.compile(r"(^|\b)(why\b|what('?s| is) (causing|driving|behind)|root cause|explain why|reasons? (for|behind)|contribut(ing|es?) to|"
                        r"what explains)")
DESCRIPTIVE = re.compile(r"\b(compare|comparison|versus|vs\.?|across|by (team|owner|business unit|severity|criticality|component)|per (team|owner)|"
                         r"trend|over time|distribution|breakdown|how (has|have|did|does)|performance|effectiveness|benchmark|rank(ing)?)\b")
RETRIEVAL = re.compile(r"^\s*(show|list|give me|display|get|fetch|which|what are|how many|count|top \d+)\b|\btop \d+\b")
MEASURE = re.compile(r"\b(?:what is|what's|what are|calculate|compute|measure|how much is|how much)\s+(?:the\s+|our\s+|my\s+|current\s+)*"
                     r"(?P<m>[a-z][a-z \-]{2,60}?)(?=\s+(?:of|for|by|across|in|on|per|from|at|over|during|to)\b|[?.!]|$)")
STOP = {"the", "our", "my", "a", "an", "of", "for", "and", "current", "overall", "total", "average", "mean", "number", "count", "rate",
        "level", "status", "value", "amount"}
DIMENSION_WORDS = {"owner": ["application owner", "application owners", "owner", "owners"], "team": ["team", "teams"],
                   "business_unit": ["business unit", "business units", "bu", "line of business"], "severity": ["severity", "severities"],
                   "criticality": ["criticality", "critical applications vs"], "component": ["component", "components"],
                   "application": ["application", "applications", "app", "apps"], "category": ["category", "categories"],
                   "environment": ["environment", "environments"], "scanner": ["scanner", "scanners"], "rule": ["rule", "rules", "detection rules"],
                   "analyst": ["analyst", "analysts"], "tier": ["tier", "tiers"], "industry": ["industry", "industries"]}


# ----------------------------------------------------------------------------- glossary / metrics / queries
def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", (t or "").lower())).strip()


def _variants(phrase: str) -> set[str]:
    p = _norm(phrase)
    out = {p}
    if p.endswith("ies"):
        out.add(p[:-3] + "y")
    elif p.endswith("s"):
        out.add(p[:-1])
    else:
        out.add(p + "s")
    return {x for x in out if x}


def _contains(text: str, phrase: str) -> bool:
    t = f" {_norm(text)} "
    return any(f" {v} " in t for v in _variants(phrase))


def resolve_terms(db: Session, text: str, extra: list[StudioArtifact] | None = None) -> list[dict[str, Any]]:
    """Published glossary terms mentioned in the text (by name or synonym), most specific first."""
    terms = {a.key: a for a in registry.published_all(db, "glossary_term")}
    for a in extra or []:
        terms[a.key] = a
    hits = []
    for a in terms.values():
        spec = a.spec or {}
        names = [a.name, *(spec.get("synonyms") or [])]
        matched = [n for n in names if n and _contains(text, re.sub(r"\(.*?\)", "", n))]
        if matched:
            hits.append({"key": a.key, "name": a.name, "version": a.version, "definition": spec.get("definition", ""), "matched": max(matched, key=len),
                         "related_metrics": spec.get("related_metrics") or [], "related_entities": spec.get("related_entities") or [],
                         "domain": a.domain, "context": spec.get("context", "")})
    return sorted(hits, key=lambda h: -len(h["matched"]))


def resolve_metrics(db: Session, text: str, terms: list[dict[str, Any]], domains: list[str] | None = None) -> list[dict[str, Any]]:
    pub = {a.key: a for a in registry.published_all(db, "metric")}
    keys: list[str] = []
    for a in pub.values():  # direct mention of the metric name
        if _contains(text, a.name) or _contains(text, a.key.replace("_", " ")):
            keys.append(a.key)
    for t in terms:
        keys += [m for m in t["related_metrics"] if m in pub]
    out = []
    for k in dict.fromkeys(keys):
        a = pub[k]
        if domains and a.domain and a.domain not in domains:
            continue
        out.append({"key": a.key, "name": a.name, "version": a.version, "domain": a.domain, "unit": (a.spec or {}).get("unit"),
                    "dimensions": list(((a.spec or {}).get("dimensions") or {}).keys())})
    return out


def detect_dimension(text: str, available: list[str] | None = None) -> str | None:
    t = _norm(text)
    best = None
    for key, words in DIMENSION_WORDS.items():
        if available is not None and key not in available:
            continue
        for w in words:
            if re.search(rf"\b(across|by|per|between|among|for each|each)\s+(the\s+|all\s+|different\s+|our\s+)?{re.escape(w)}\b", t):
                if best is None or len(w) > len(best[1]):
                    best = (key, w)
    return best[0] if best else None


def match_queries(db: Session, text: str) -> list[dict[str, Any]]:
    """Approved query templates whose intent patterns match, with parameters extracted from the question."""
    q = (text or "").lower()
    out = []
    for a in registry.published_all(db, "query_template"):
        spec = a.spec or {}
        intent = spec.get("intent") or {}
        pat = next((p for p in intent.get("patterns") or [] if re.search(p, q)), None)
        kw = sum(1 for k in intent.get("keywords") or [] if k.lower() in q)
        if not pat and kw < 2:
            continue
        params: dict[str, Any] = {}
        declared = {p["name"]: p for p in spec.get("parameters") or []}
        m = re.search(r"\b(?:top|first|largest|biggest|worst)\s+(\d{1,3})\b", q) or re.search(r"\b(\d{1,3})\s+(?:applications|apps|vulnerabilities|owners|teams)\b", q)
        if m and "limit" in declared:
            params["limit"] = int(m.group(1))
        for name in ("severity",):
            if name in declared:
                for v in declared[name].get("allowed") or []:
                    if re.search(rf"\b{v}\b", q):
                        params[name] = v
                        break
        if "severities" in declared:
            sev = [v for v in declared["severities"].get("allowed") or [] if re.search(rf"\b{v}\b", q)]
            if sev:
                params["severities"] = sev
        out.append({"key": a.key, "name": a.name, "version": a.version, "score": (10 if pat else 0) + kw, "pattern": pat, "params": params,
                    "presentation": spec.get("presentation") or {}, "output_schema": spec.get("output_schema", "data_table")})
    return sorted(out, key=lambda x: -x["score"])


# ----------------------------------------------------------------------------- classification
def requested_count(text: str) -> int | None:
    m = re.search(r"\b(?:top|the)\s+(\d{1,2})\b", (text or "").lower())
    return int(m.group(1)) if m else None


def unknown_measure(db: Session, text: str, terms: list[dict[str, Any]], metrics: list[dict[str, Any]], known_words: set[str]) -> str | None:
    """The quantity a 'what is our X' question asks for, when nothing registered defines it."""
    m = MEASURE.search((text or "").lower())
    if not m:
        return None
    phrase = m.group("m").strip()
    words = [w for w in _norm(phrase).split() if w not in STOP]
    if not words:
        return None
    if any(_contains(phrase, t["matched"]) or _contains(t["matched"], phrase) for t in terms):
        return None
    if any(_contains(phrase, x["name"]) for x in metrics):
        return None
    if all(w in known_words or w.rstrip("s") in known_words for w in words):
        return None
    return phrase


def vocabulary(db: Session) -> set[str]:
    """Words that the ontology, glossary, metrics and catalog define (used to spot undefined measures)."""
    words: set[str] = set()
    for e in db.scalars(select(OntologyEntity)):
        for t in [e.name, e.key, *(e.synonyms or []), *[a.name for a in e.attributes]]:
            words |= set(_norm(str(t).replace("_", " ")).split())
    for a in db.scalars(select(StudioArtifact).where(StudioArtifact.kind.in_(["glossary_term", "metric"]), StudioArtifact.status == "published")):
        for t in [a.name, a.key, *((a.spec or {}).get("synonyms") or [])]:
            words |= set(_norm(str(t).replace("_", " ")).split())
    return words - STOP


def classify_request(question: str, *, mode: str, intent: str | None, explore_action: str | None, query_matches: list[dict[str, Any]],
                     terms: list[dict[str, Any]], metrics: list[dict[str, Any]], dimension: str | None, unknown: str | None) -> dict[str, Any]:
    q = (question or "").lower().strip()
    reasons: list[str] = []
    if mode in ("discovery", "scheduled"):
        cat, reasons = "discovery", [f"{mode} run"]
    elif unknown:
        cat, reasons = "unsupported", [f"asks for '{unknown}', which no registered metric, glossary term or ontology attribute defines"]
    elif DIAGNOSTIC.search(q):
        cat, reasons = "diagnostic", ["asks for the reasons behind an outcome"]
    elif DISCOVERY.search(q) or intent == "discovery":
        cat, reasons = "discovery", ["open-ended request for signals across the data"]
    elif query_matches and query_matches[0]["pattern"] and not DESCRIPTIVE.search(re.sub(r"\btop \d+\b", "", q)):
        cat, reasons = "retrieval", [f"approved query '{query_matches[0]['key']}' answers it directly"]
    elif DESCRIPTIVE.search(q) or (metrics and dimension) or explore_action == "compare":
        cat, reasons = "descriptive", ["asks to compare, trend or break down registered measures"]
        if dimension:
            reasons.append(f"dimension: {dimension}")
    elif RETRIEVAL.search(q) or explore_action in ("rank", "drilldown") or intent in ("lookup", "rank", "drilldown"):
        cat, reasons = "retrieval", ["asks for records or a ranked list"]
    else:
        cat, reasons = "descriptive", ["analytical question answered by catalog capabilities"]
    complexity = {"retrieval": "low", "descriptive": "medium", "diagnostic": "high", "discovery": "high", "unsupported": "low"}[cat]
    subtype = "comparative" if cat == "descriptive" and (dimension or re.search(r"\b(compare|versus|vs|across|benchmark)\b", q)) else None
    return {"category": cat, "subtype": subtype, "complexity": complexity, "reasons": reasons, "requested_count": requested_count(question)}


# ----------------------------------------------------------------------------- plan
def ontology_fingerprint(db: Session) -> str:
    ents = db.execute(select(func.count(OntologyEntity.id), func.max(OntologyEntity.updated_at))).one()
    rels = db.execute(select(func.count(OntologyRelationship.id), func.max(OntologyRelationship.updated_at))).one()
    return hashlib.sha1(json.dumps([list(map(str, ents)), list(map(str, rels))]).encode()).hexdigest()[:12]


def build_plan_spec(state: dict[str, Any], *, classification: dict[str, Any], context: dict[str, Any], policy: dict[str, Any],
                    playbooks: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return (steps, spec). Steps are typed and reference registry items by key + version."""
    cat = classification["category"]
    steps: list[dict[str, Any]] = []

    def add(kind: str, title: str, ref: dict[str, Any] | None = None, depends_on: list[str] | None = None, condition: str | None = None) -> str:
        sid = f"s{len(steps) + 1}"
        steps.append({"step_id": sid, "kind": kind, "title": title, "ref": ref or {}, "depends_on": depends_on or [], "condition": condition})
        return sid

    caps = state.get("capabilities") or []
    if cat == "retrieval" and context.get("query"):
        qm = context["query"]
        s = add("query", f"Run approved query '{qm['name']}'", {"kind": "query_template", "key": qm["key"], "version": qm["version"], "params": qm["params"]})
        add("validate", "Check the output against the data_table schema", {"kind": "output_schema", "key": qm.get("output_schema", "data_table")}, [s])
    elif cat == "unsupported":
        add("gap", "Record the capability gap for SME review", {"missing": context.get("unknown_measure")})
        add("respond", "Explain the limitation and point to related registered metrics", {"metrics": [m["key"] for m in context.get("metrics", [])]})
    else:
        metric_steps = []
        dreq = state.get("data_request")
        if dreq:
            a = dreq.get("anchor")
            rec = add("query", f"Retrieve the requested {dreq['target_name'].lower()} records"
                      + (f" for {a['entity']} {', '.join(list(dict.fromkeys(a['names']))[:3])}" if a else ""),
                      {"kind": "records", "key": "records", "entity": dreq["target"], "anchor": a and {k: a[k] for k in ("entity", "ids")},
                       "path": [p["relationship"] for p in (a or {}).get("path", [])], "filters": dreq.get("filters") or []})
            add("validate", "Check the records against the data_table schema", {"kind": "output_schema", "key": "data_table"}, [rec])
            metric_steps.append(rec)
        if cat == "descriptive" and context.get("metrics") and context.get("dimension"):
            for m in context["metrics"][:3]:
                if context["dimension"] in m["dimensions"]:
                    metric_steps.append(add("metric", f"Compute {m['name']} by {context['dimension'].replace('_', ' ')}",
                                            {"kind": "metric", "key": m["key"], "version": m["version"], "dimension": context["dimension"]}))
        cap_steps = []
        for c in caps:
            pb = playbooks.get(c.get("playbook_key") or "") or {}
            cap_steps.append(add("capability", f"{c['id']} {c['name']}", {"kind": "capability", "key": c["id"], "version": c.get("version"),
                                                                           "playbook": pb.get("key"), "playbook_version": pb.get("version"),
                                                                           "uses_python": bool((c.get("python_requirements") or {}).get("needed")),
                                                                           "approval_steps": [s.get("id") for s in pb.get("steps", []) if s.get("type") == "approval"]}))
        if cat == "diagnostic":
            add("relationship", "Explore related servers, owners and teams of the subject", {"relationships": [r["key"] for r in state.get("relationships", [])[:6]]},
                cap_steps[:1])
        if cat == "discovery":
            py = add("python", "Cross-signal pattern analysis in the secure sandbox (entities flagged by several analyses)",
                     {"kind": "sandbox", "purpose": "cross_signal_patterns"}, cap_steps)
            add("capability", "Follow-up investigations of the strongest signals (within budget)", {"kind": "follow_up", "dynamic": True}, [py],
                condition="remaining budget and a top signal recommends a follow-up")
        if cat == "diagnostic":
            add("capability", "Follow-up investigations of supported factors (within budget)", {"kind": "follow_up", "dynamic": True}, cap_steps,
                condition="a supported factor recommends a follow-up capability")
        dep = metric_steps + cap_steps
        ds = state.get("domain_scope") or {}
        if ds.get("mode") == "cross" and cap_steps:
            names = [(ds.get("names") or {}).get(d, d) for d in ds.get("domains") or []]
            dep.append(add("relationship", f"Correlate findings across {', '.join(names)}: follow ontology relationships from flagged entities "
                           "into the other domains and check which linked records those domains' own analyses flagged",
                           {"kind": "cross_domain", "domains": ds.get("domains")}, cap_steps))
        if not dep and state.get("entities") and policy.get("allow_adhoc_sql", True):
            dep = [add("sql", "Exploratory governed SQL (no capability matched)", {"kind": "adhoc"})]
        v = add("validate", "Validate signals (evidence, confidence, completeness) and output schemas", {}, dep)
        add("llm", "Write the evidence-backed answer (findings vs hypotheses kept separate)", {}, [v])
    spec = {
        "objective": context.get("objective") or state.get("question", ""),
        "scope": {"domains": [d["key"] for d in state.get("domains", [])], "primary_domain": state.get("primary_domain"),
                  "domain_scope": {k: (state.get("domain_scope") or {}).get(k) for k in ("mode", "requested_by", "reason", "suggested")},
                  "subject_ids": state.get("scope_ids") or [], "subject_names": context.get("subject_names") or [],
                  "time_window_days": state.get("lookback_days") or (state.get("understanding") or {}).get("time_window_days"),
                  "requested_count": classification.get("requested_count")},
        "business_terms": [{k: t[k] for k in ("key", "name", "version", "matched")} for t in context.get("terms", [])],
        "entities": [e["key"] for e in state.get("entities", [])],
        "relationships": [r["key"] for r in state.get("relationships", [])][:20],
        "metrics": [{"key": m["key"], "version": m["version"]} for m in context.get("metrics", [])],
        "dimension": context.get("dimension"),
        "capabilities": [{"id": c["id"], "name": c["name"], "version": c.get("version"), "why": c.get("selection_reason")} for c in caps],
        "playbooks": [{"key": p["key"], "version": p.get("version")} for p in playbooks.values()],
        "execution_methods": sorted({s["kind"] for s in steps}),
        "uses_python": any(s["kind"] == "python" or s["ref"].get("uses_python") for s in steps),
        "expected_outputs": context.get("expected_outputs") or [],
        "validation": ["every finding cites executed SQL and evidence rows", "severity, confidence and completeness assessed separately",
                       "hypotheses are labelled and never presented as findings", "outputs conform to the registered output schema"],
        "budget": {"max_queries": policy.get("max_queries"), "max_rows": policy.get("max_rows"), "max_capabilities": policy.get("max_capabilities"),
                   "max_python_runs": policy.get("max_python_runs"), "max_duration_seconds": policy.get("max_duration_seconds")},
    }
    return steps, spec


def pinned_versions(db: Session, state: dict[str, Any], context: dict[str, Any], playbooks: dict[str, dict[str, Any]],
                    policy: dict[str, Any]) -> dict[str, Any]:
    out = {"capabilities": {c["id"]: c.get("version") for c in state.get("capabilities") or []},
           "playbooks": {k: p.get("version") for k, p in playbooks.items()},
           "metrics": {m["key"]: m["version"] for m in context.get("metrics", [])},
           "glossary_terms": {t["key"]: t["version"] for t in context.get("terms", [])},
           "queries": {context["query"]["key"]: context["query"]["version"]} if context.get("query") else {},
           "policies": {p["key"]: p["version"] for p in policy.get("sources", [])},
           "ontology": ontology_fingerprint(db)}
    for k in ("output_schema",):
        if context.get(k):
            a = registry.published(db, "output_schema", context[k])
            out["output_schemas"] = {context[k]: a.version if a else None}
    return out


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def transition(plan: AnalysisPlan, to: str, actor: str = "agent", note: str = "") -> None:
    plan.history = list(plan.history or []) + [{"at": _now(), "from": plan.status, "to": to, "actor": actor, "note": note}]
    plan.status = to


def persist_plan(db: Session, *, investigation_id: str | None, question: str, classification: dict[str, Any], steps: list[dict[str, Any]],
                 spec: dict[str, Any], versions: dict[str, Any], policy: dict[str, Any], requires_approval: bool,
                 parent: AnalysisPlan | None = None) -> AnalysisPlan:
    plan = AnalysisPlan(investigation_id=investigation_id, question=question, category=classification["category"], complexity=classification["complexity"],
                        objective=spec.get("objective", question), spec={**spec, "classification": classification}, versions=versions,
                        policy=policy, requires_approval=requires_approval, status="draft", history=[],
                        parent_id=parent.id if parent else None, revision=(parent.revision + 1) if parent else 1)
    transition(plan, "draft", note="plan created" if not parent else f"revision of {parent.id}")
    db.add(plan)
    db.flush()
    for i, s in enumerate(steps, 1):
        db.add(PlanStep(plan_id=plan.id, seq=i, step_id=s["step_id"], kind=s["kind"], title=s["title"][:300], ref=s.get("ref") or {},
                        depends_on=s.get("depends_on") or [], condition=s.get("condition")))
    db.flush()
    return plan


def plan_to_dict(p: AnalysisPlan, with_steps: bool = True) -> dict[str, Any]:
    d = {"id": p.id, "investigation_id": p.investigation_id, "parent_id": p.parent_id, "revision": p.revision, "question": p.question,
         "category": p.category, "complexity": p.complexity, "status": p.status, "objective": p.objective, "spec": p.spec or {},
         "versions": p.versions or {}, "policy": p.policy or {}, "requires_approval": p.requires_approval, "approved_by": p.approved_by,
         "history": p.history or [], "lineage": p.lineage or {}, "created_at": p.created_at.isoformat() if p.created_at else None,
         "updated_at": p.updated_at.isoformat() if p.updated_at else None}
    if with_steps:
        d["steps"] = [{"id": s.id, "seq": s.seq, "step_id": s.step_id, "kind": s.kind, "title": s.title, "ref": s.ref or {}, "depends_on": s.depends_on or [],
                       "condition": s.condition, "status": s.status, "attempts": s.attempts, "output": s.output or {}, "error": s.error,
                       "started_at": s.started_at.isoformat() if s.started_at else None,
                       "finished_at": s.finished_at.isoformat() if s.finished_at else None, "duration_ms": s.duration_ms} for s in p.steps]
    return d


# ----------------------------------------------------------------------------- revision
class PlanRevision(BaseModel):
    add_capabilities: list[str] = Field(default_factory=list)
    remove_capabilities: list[str] = Field(default_factory=list)
    add_metrics: list[str] = Field(default_factory=list)
    lookback_days: int | None = None
    disable_python: bool = False
    note: str = ""


def parse_revision(db: Session, instruction: str, llm: Any = None) -> PlanRevision:
    """Natural-language plan modification -> structured revision. Deterministic rules; a live LLM may add to them."""
    t = instruction.lower()
    rev = PlanRevision(note=instruction[:500])
    ids = re.findall(r"\b([A-Z]{2,4}-[A-Z]?\d{2,3})\b", instruction)
    if re.search(r"\b(remove|drop|skip|exclude|without)\b", t):
        rev.remove_capabilities = ids
    elif ids:
        rev.add_capabilities = ids
    m = re.search(r"\b(?:last|past|over)\s+(\d{1,3})\s+(day|days|week|weeks|month|months)\b", t)
    if m:
        n = int(m.group(1))
        rev.lookback_days = n * (30 if m.group(2).startswith("month") else 7 if m.group(2).startswith("week") else 1)
    if re.search(r"\b(no|without|skip|don'?t use)\s+python\b", t):
        rev.disable_python = True
    for a in registry.published_all(db, "metric"):
        if _contains(t, a.name) and re.search(r"\b(add|include|also)\b", t):
            rev.add_metrics.append(a.key)
    if llm is not None and getattr(llm, "is_live", False) and not (rev.add_capabilities or rev.remove_capabilities or rev.lookback_days or rev.add_metrics):
        try:
            got = llm._structured(PlanRevision, "Turn the analyst's request into a structured change to an analysis plan. Use only capability ids "
                                  "of the form XX-000 that the analyst names.", instruction)
            rev = PlanRevision(**{**got.model_dump(), "note": instruction[:500]})
        except Exception:  # pragma: no cover - LLM optional
            pass
    return rev
