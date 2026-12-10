"""Per-kind validation, testing and publish behaviour for registry items."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.models import Capability, CapabilityVersion, Domain, OntologyEntity, Playbook, PlaybookVersion, StudioArtifact
from secforce_shared.studio import metrics, policies, queries, registry, schemas

CAPABILITY_FIELDS = ["name", "domain", "description", "business_objective", "required_entities", "required_relationships", "required_attributes",
                     "methodology", "time_windows", "dimensions", "detection_criteria", "playbook_key", "parameters", "expected_output",
                     "recommended_actions", "keywords", "example_questions", "priority", "status", "category", "required_metrics",
                     "python_requirements", "evidence_requirements", "validation_criteria", "follow_ups", "output_schema", "owner",
                     "analytics_type", "analytics_perspectives", "business_questions", "history_requirements", "limitations", "confidence_requirements"]
PLAYBOOK_FIELDS = ["name", "domain", "description", "instructions", "steps", "parameters", "is_template", "owner"]
CATEGORIES = ["retrieval", "descriptive", "comparative", "diagnostic", "discovery"]


def capability_spec(c: Capability) -> dict[str, Any]:
    return {f: getattr(c, f) for f in CAPABILITY_FIELDS}


def playbook_spec(p: Playbook) -> dict[str, Any]:
    return {f: getattr(p, f) for f in PLAYBOOK_FIELDS}


# ----------------------------------------------------------------------------- validation
def validate(db: Session, a: StudioArtifact) -> tuple[list[str], list[str], dict[str, Any]]:
    spec = a.spec or {}
    if a.domain and a.domain != "shared" and not db.get(Domain, a.domain):
        return [f"unknown domain '{a.domain}'"], [], {}
    fn = {"glossary_term": _v_glossary, "metric": _v_metric, "query_template": _v_query, "data_source": _v_source, "policy": _v_policy,
          "output_schema": _v_schema, "eval_case": _v_eval, "capability_revision": _v_capability, "playbook_revision": _v_playbook,
          "security_context": _v_security_context, "action": _v_action}[a.kind]
    return fn(db, a, spec)


def _v_security_context(db, a, spec):
    from secforce_shared import security_context as sc
    from secforce_shared.ontology.service import OntologyService

    attrs = {e.key: {x.name for x in e.attributes} for e in OntologyService(db).entities()}
    labels: dict[str, str] = {}
    for other in db.scalars(select(StudioArtifact).where(StudioArtifact.kind == sc.KIND, StudioArtifact.status.notin_(("retired", "superseded", "rejected")))):
        lab = ((other.spec or {}).get("classification") or {}).get("label")
        if lab and other.key != a.key:
            labels[lab] = other.key
    errors, warnings = sc.validate_structure(spec, entity_attributes=attrs, known_labels=set(labels) | {((spec.get("classification") or {}).get("label"))})
    lab = (spec.get("classification") or {}).get("label")
    if lab and lab in labels:
        errors.append(f"classification '{lab}' is already established by '{labels[lab]}': one definition per classification")
    for ref in spec.get("references") or []:
        if not db.scalar(select(StudioArtifact.id).where(StudioArtifact.kind == sc.KIND, StudioArtifact.key == ref)):
            warnings.append(f"referenced definition '{ref}' does not exist")
    if spec.get("sample"):
        warnings.append("marked as sample content: illustrative, not enterprise policy; review before approving")
    if a.effective_to and a.effective_to < datetime.now(timezone.utc).date():
        warnings.append("the effective end date has passed: agents will not use this version even when published")
    missing = sorted({f"{r.get('entity') or (spec.get('applies_to') or {}).get('entity')}.{r['attribute']}" for r in sc.iter_rules(spec.get("conditions"))
                      if r.get("attribute") and attrs.get(r.get("entity") or (spec.get("applies_to") or {}).get("entity")) is not None
                      and r["attribute"] not in attrs[r.get("entity") or (spec.get("applies_to") or {}).get("entity")]})
    return errors, warnings, {"unavailable_attributes": missing, "classification": lab}


def _v_glossary(db, a, spec):
    errors, warnings = [], []
    if not spec.get("definition"):
        errors.append("'definition' is required")
    syn = [s.lower() for s in spec.get("synonyms") or []]
    clashes = []
    for other in registry.published_all(db, "glossary_term"):
        if other.key == a.key:
            continue
        theirs = {other.name.lower(), *[s.lower() for s in (other.spec or {}).get("synonyms") or []]}
        hit = theirs & ({a.name.lower(), *syn})
        if hit:
            clashes.append(f"'{', '.join(sorted(hit))}' already means '{other.name}'")
    if clashes:
        errors.append("ambiguous terminology: " + "; ".join(clashes))
    for m in spec.get("related_metrics") or []:
        if registry.published(db, "metric", m) is None:
            warnings.append(f"related metric '{m}' is not published")
    for e in spec.get("related_entities") or []:
        if not db.scalar(select(OntologyEntity).where(OntologyEntity.key == e)):
            errors.append(f"related entity '{e}' is not in the ontology")
    return errors, warnings, {}


def _v_metric(db, a, spec):
    errors, warnings, details = metrics.validate_spec(db, spec)
    from secforce_shared.studio.metric_service import validate_contract

    e2, w2 = validate_contract(db, spec)
    errors, warnings = errors + e2, warnings + w2
    for e in spec.get("required_entities") or []:
        if not db.scalar(select(OntologyEntity).where(OntologyEntity.key == e)):
            errors.append(f"required entity '{e}' is not in the ontology")
    return errors, warnings, details


def _v_query(db, a, spec):
    return queries.validate_spec(db, spec)


def _v_source(db, a, spec):
    errors, warnings = [], []
    if not spec.get("provider"):
        errors.append("'provider' is required")
    if spec.get("provider") in ("http", "mcp"):
        url = spec.get("base_url" if spec["provider"] == "http" else "url") or ""
        if not url.startswith(("https://", "http://")):
            errors.append(f"'{'base_url' if spec['provider'] == 'http' else 'url'}' must be an http(s) URL")
        elif url.startswith("http://") and not any(h in url for h in ("localhost", "127.0.0.1", ".internal", ".svc")):
            warnings.append("plain http outside the internal network: use https")
        auth = spec.get("auth") or {}
        if auth.get("type", "none") != "none" and not auth.get("env"):
            errors.append("auth needs 'env': the environment variable that holds the credential")
        if any(k in auth for k in ("token", "secret", "password", "key", "value")):
            errors.append("auth must name an environment variable, never contain the credential")
        if spec.get("read_only") is False:
            errors.append("metric data sources are read-only")
    for k in ("password", "secret", "api_key", "token"):
        if any(k in str(x).lower() for x in (spec.get("connection") or {}).keys()):
            errors.append("connection details must reference an environment variable, never contain secrets")
    if not spec.get("freshness_sla_hours"):
        warnings.append("no freshness SLA defined")
    return errors, warnings, {}


def _v_policy(db, a, spec):
    e, w = policies.validate_spec(spec)
    return e, w, {}


def _v_schema(db, a, spec):
    e, w = schemas.validate_spec(spec)
    return e, w, {}


ACTION_TYPES = ["remediate", "mitigate", "escalate", "investigate", "review", "accept_risk", "notify", "improve_process"]
ACTION_APPROVALS = ["none", "owner", "change_approval", "risk_owner", "ciso"]
SEVERITIES = ["info", "low", "medium", "high", "critical"]
PERSPECTIVES = ["descriptive", "diagnostic", "predictive", "prescriptive"]


def _expr_ok(expr: str) -> str | None:
    import ast

    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        return f"not a valid expression ({e.msg})"
    bad = {type(n).__name__ for n in ast.walk(tree) if isinstance(n, (ast.Attribute, ast.Subscript, ast.Lambda, ast.ListComp, ast.Starred))}
    return f"uses {', '.join(sorted(bad))}, which expressions do not allow" if bad else None


def _action_draft(a: StudioArtifact) -> dict[str, Any]:
    return {"key": a.key, "version": a.version, "name": a.name, "domain": a.domain, "description": a.description or "", **(a.spec or {})}


def _v_action(db, a, spec):
    errors, warnings = [], []
    if not (spec.get("template") or "").strip():
        errors.append("'template' is required: the action as proposed to the analyst, e.g. 'Patch {cve_id} on {application} within {due_in_days} days'")
    elif "{" not in spec["template"]:
        warnings.append("the template has no {placeholders}: every target gets the same text")
    if spec.get("action_type", "remediate") not in ACTION_TYPES:
        errors.append(f"action_type must be one of {ACTION_TYPES}")
    if spec.get("approval", "none") not in ACTION_APPROVALS:
        errors.append(f"approval must be one of {ACTION_APPROVALS}")
    w = spec.get("when") or {}
    if not isinstance(w, dict):
        return errors + ["'when' must be a mapping"], warnings, {}
    for cid in w.get("capabilities") or []:
        if not db.get(Capability, cid):
            errors.append(f"capability '{cid}' does not exist")
    bad = [t for t in w.get("analytics_types") or [] if t not in PERSPECTIVES]
    if bad:
        errors.append(f"unknown analytical perspective(s) {bad}; use {PERSPECTIVES}")
    if w.get("min_severity") and w["min_severity"] not in SEVERITIES:
        errors.append(f"min_severity must be one of {SEVERITIES}")
    for field, expr in (("when.condition", w.get("condition")), ("exclude", spec.get("exclude"))):
        if expr:
            problem = _expr_ok(str(expr))
            if problem:
                errors.append(f"{field} {problem}")
    if not w.get("capabilities") and not w.get("condition"):
        warnings.append("no capabilities and no condition: the action is proposed for every signal of its domain")
    if spec.get("applies_to"):
        from secforce_shared.models import OntologyEntity as E

        if not db.scalar(select(E.key).where(E.key == spec["applies_to"])):
            warnings.append(f"applies_to '{spec['applies_to']}' is not an ontology entity")
    for f, lo, hi in (("due_in_days", 0, 3650), ("max_targets", 1, 50), ("priority", 0, 100)):
        v = spec.get(f)
        if v is not None and not (isinstance(v, (int, float)) and lo <= v <= hi):
            errors.append(f"{f} must be a number between {lo} and {hi}")
    if not spec.get("owner_role"):
        warnings.append("no owner_role: proposals will not say who carries the action out")
    return errors, warnings, {}


def _v_eval(db, a, spec):
    errors, warnings = [], []
    if not spec.get("question"):
        errors.append("'question' is required")
    exp = spec.get("expected") or {}
    if not exp:
        errors.append("an evaluation case needs expected behaviour")
    if exp.get("category") and exp["category"] not in CATEGORIES + ["unsupported"]:
        errors.append(f"expected category must be one of {CATEGORIES + ['unsupported']}")
    for cid in (exp.get("capabilities_any") or []) + (exp.get("capabilities_none") or []) + (exp.get("capabilities_first") or []):
        if not db.get(Capability, cid):
            warnings.append(f"capability '{cid}' does not exist")
    return errors, warnings, {}


def _v_capability(db, a, spec):
    errors, warnings = [], []
    for f in ("name", "domain", "playbook_key"):
        if not spec.get(f):
            errors.append(f"'{f}' is required")
    if spec.get("domain") and not db.get(Domain, spec["domain"]):
        errors.append(f"unknown domain '{spec['domain']}'")
    if spec.get("playbook_key"):
        pb = db.get(Playbook, spec["playbook_key"])
        if pb is None:
            errors.append(f"playbook '{spec['playbook_key']}' not found")
        elif pb.status != "published":
            errors.append(f"playbook '{pb.key}' is {pb.status}; publish it first")
    if spec.get("category") and spec["category"] not in CATEGORIES:
        errors.append(f"category must be one of {CATEGORIES}")
    from secforce_shared.ontology.service import OntologyService

    onto = OntologyService(db)
    for e in spec.get("required_entities") or []:
        if onto.entity(e) is None:
            errors.append(f"required entity '{e}' is not in the ontology")
    for r in spec.get("required_relationships") or []:
        rel = onto.relationship(r)
        if rel is None:
            errors.append(f"required relationship '{r}' is not in the ontology")
        elif onto.active_implementation(rel) is None:
            errors.append(f"required relationship '{r}' has no active implementation")
    for m in spec.get("required_metrics") or []:
        if registry.published(db, "metric", m) is None:
            errors.append(f"required metric '{m}' has no published version")
    if spec.get("output_schema") and registry.published(db, "output_schema", spec["output_schema"]) is None:
        errors.append(f"output schema '{spec['output_schema']}' is not published")
    for f in spec.get("follow_ups") or []:
        if not db.get(Capability, f):
            warnings.append(f"follow-up capability '{f}' does not exist")
    q = (spec.get("parameters") or {}).get("query")
    if q:
        v = QueryExecutor(db).validate(q)
        if not v.ok:
            errors.append("metric query: " + "; ".join(v.errors))
    if not spec.get("example_questions"):
        warnings.append("no example questions: harder for the planner to match and to evaluate")
    if not spec.get("validation_criteria"):
        warnings.append("no validation criteria")
    return errors, warnings, {}


def _v_playbook(db, a, spec):
    from secforce_shared import agent_client

    m = agent_client.describe_cached()
    STEP_TYPES, FUNCTIONS = m["step_types"], {f["name"] for f in m["functions"]}

    errors, warnings = [], []
    steps = spec.get("steps") or []
    if not steps:
        errors.append("a playbook needs at least one step")
    ids = [s.get("id") for s in steps]
    if len(ids) != len(set(ids)):
        errors.append("step ids must be unique")
    for s in steps:
        if s.get("type") not in STEP_TYPES:
            errors.append(f"step '{s.get('id')}' has unsupported type '{s.get('type')}'")
        fn = s.get("function")
        if fn and fn not in FUNCTIONS:
            errors.append(f"step '{s.get('id')}' uses unknown function '{fn}'")
        earlier = [x.get("id") for x in steps[: steps.index(s)]]
        for d in s.get("depends_on") or []:
            if d not in ids:
                errors.append(f"step '{s.get('id')}' depends on unknown step '{d}'")
            elif d not in earlier:
                errors.append(f"step '{s.get('id')}' depends on '{d}', which runs after it")
        if s.get("type") == "sandbox":
            from secforce_shared.agent_client import validate_code

            v = [x for x in validate_code(s.get("code") or "") if "result" not in x or "assign" not in x]
            if v:
                errors.append(f"step '{s.get('id')}' code: {'; '.join(v)}")
        if s.get("type") == "query" and registry.published(db, "query_template", s.get("query_key") or "") is None:
            errors.append(f"step '{s.get('id')}' uses approved query '{s.get('query_key')}' which is not published")
        if s.get("type") == "metric" and registry.published(db, "metric", s.get("metric_key") or "") is None:
            errors.append(f"step '{s.get('id')}' uses metric '{s.get('metric_key')}' which is not published")
    if not any(s.get("type") in ("output", "validate") for s in steps):
        warnings.append("no validate or output step: results will not be validated")
    return errors, warnings, {}


# ----------------------------------------------------------------------------- testing
def test(db: Session, a: StudioArtifact, params: dict[str, Any]) -> dict[str, Any]:
    spec = a.spec or {}
    ex = QueryExecutor(db, max_queries=40)
    if a.kind == "metric" and params.get("output"):  # the metric service contract: value | breakdown | trend | raw
        from secforce_shared.studio.metric_service import retrieve

        req = {k: params.get(k) for k in ("output", "filters", "dimension", "period", "window_days", "as_of", "subject_ids",
                                          "page", "page_size", "sort", "descending")}
        out = retrieve(db, ex, {"metric": a.key, "version": a.version, **req}, spec_override=spec)
        n = out["row_count"]
        summary = (f"value {out.get('value')}" if out["output"] == "value" else f"{n} row(s)") + (
            f", page {out['pagination']['page']} of {out['pagination']['pages'] or '?'} ({out['pagination']['total']} records)"
            if out.get("pagination") else "") + f" from {out['source']['type']}; " + (
            "validation passed" if out["validation"]["ok"] else "; ".join(out["validation"]["issues"]))
        return {"ok": out["validation"]["ok"] and (n > 0 or out["output"] == "raw"), "summary": summary, "output": out}
    if a.kind == "metric":
        out = metrics.compute_metric(db, ex, a.key, dimension=params.get("dimension"), filters=params.get("filters"),
                                     window_days=params.get("window_days"), spec_override=spec, version=a.version)
        res = {"ok": out["validation"]["ok"] and out["row_count"] > 0, "summary": f"{out['row_count']} group(s); "
               + ("validation passed" if out["validation"]["ok"] else "; ".join(out["validation"]["issues"])), "output": out}
        pub = registry.published(db, "metric", a.key)
        if pub is not None and pub.id != a.id:  # version-to-version comparison on the same sample data
            prev = metrics.compute_metric(db, ex, a.key, dimension=params.get("dimension"), filters=params.get("filters"),
                                          window_days=params.get("window_days"), version=pub.version)
            before = {r["dimension"]: r["value"] for r in prev["rows"]}
            res["comparison"] = {"published_version": pub.version, "rows": [
                {"dimension": r["dimension"], "published": before.get(r["dimension"]), "draft": r["value"],
                 "delta": (None if before.get(r["dimension"]) is None or r["value"] is None else round(r["value"] - before[r["dimension"]], 4))}
                for r in out["rows"]]}
        return res
    if a.kind == "query_template":
        out = queries.run_query(db, ex, a.key, params.get("params") or {}, spec_override=spec, version=a.version)
        return {"ok": True, "summary": f"{out['row_count']} row(s) in {out['duration_ms']} ms", "output": out}
    if a.kind == "glossary_term":
        from secforce_shared.agent_client import resolve_terms
        from secforce_shared.metadata import to_wire

        samples = spec.get("examples") or [params.get("text") or a.name]
        hits = [{"text": t, "matched": [h["key"] for h in resolve_terms(t, extra=[to_wire(a)])]} for t in samples]
        ok = all(a.key in h["matched"] for h in hits)
        return {"ok": ok, "summary": f"recognised in {sum(a.key in h['matched'] for h in hits)} of {len(hits)} example(s)", "output": {"examples": hits}}
    if a.kind == "data_source":
        from secforce_shared.data_access.executor import physical_columns
        from secforce_shared.data_access.asof import get_as_of

        cols = physical_columns(spec.get("provider", "postgres"))
        missing = [t for t in spec.get("tables") or [] if t.lower() not in cols]
        as_of = get_as_of(ex)
        return {"ok": not missing, "summary": f"{len(spec.get('tables') or [])} table(s) checked, {len(missing)} missing; data as of {as_of}",
                "output": {"missing_tables": missing, "as_of": str(as_of), "tables_available": len(cols)}}
    if a.kind == "policy":
        pub = registry.published(db, "policy", a.key)
        target = spec.get("target")
        kwargs = {"domains": [target] if spec.get("scope") == "domain" else None,
                  "capability_ids": [target] if spec.get("scope") == "capability" else None,
                  "role": target if spec.get("scope") == "role" else params.get("role")}
        before = policies.effective_policy(db, **kwargs)
        after = policies._merge({k: v for k, v in before.items() if k != "sources"} if pub is None else policies.effective_policy(db, **kwargs), spec.get("rules") or {})
        return {"ok": True, "summary": "effective policy preview", "output": {"before": before, "after": after,
                                                                            "changes": registry.diff({k: v for k, v in before.items() if k != "sources"},
                                                                                                     {k: v for k, v in after.items() if k != "sources"})}}
    if a.kind == "output_schema":
        issues = schemas.validate_payload(spec, params.get("payload") or spec.get("example") or {})
        return {"ok": not issues, "summary": "example conforms" if not issues else "; ".join(issues), "output": {"issues": issues}}
    if a.kind == "capability_revision":
        from secforce_shared.agent_client import run_capability

        cap = {**spec, "id": a.key, "default_severity": (spec.get("parameters") or {}).get("default_severity", "medium")}
        r = run_capability(capability=cap, use_llm=True, max_queries=40,
                           overrides={"lookback_days": params.get("lookback_days")} if params.get("lookback_days") else None)
        return {"ok": r["status"] == "ok", "summary": (r["signals"][0]["title"] if r["signals"] else (r.get("error") or r.get("message") or "no signal")),
                "output": {"status": r["status"], "signals": len(r["signals"]), "steps": [{k: s[k] for k in ("name", "type", "status", "duration_ms")} for s in r["steps"]]}}
    if a.kind == "playbook_revision":
        from secforce_shared.agent_client import run_capability
        from secforce_shared.catalog import capability_to_dict

        cid = params.get("capability_id") or next((c.id for c in db.scalars(select(Capability).where(Capability.playbook_key == a.key))), None)
        if not cid:
            return {"ok": False, "summary": "choose a capability to test this playbook with", "output": {}}
        r = run_capability(capability=capability_to_dict(db.get(Capability, cid)), max_queries=40, playbook_override={"key": a.key, **spec, "version": a.version})
        return {"ok": r["status"] == "ok", "summary": f"ran {cid}: " + (r["signals"][0]["title"] if r["signals"] else (r.get("error") or r.get("message") or "no signal")),
                "output": {"capability": cid, "status": r["status"], "steps": [{k: s[k] for k in ("name", "type", "status", "duration_ms")} for s in r["steps"]]}}
    if a.kind == "security_context":
        from secforce_shared.agent_client import evaluate_context
        from secforce_shared.metadata import to_wire

        out = evaluate_context(to_wire(a), question=params.get("question"), limit=int(params.get("limit") or 10))
        return {"ok": out.get("ok", False), "summary": out.get("summary", ""), "output": out}
    if a.kind == "action":
        from secforce_shared.agent_client import run_capability

        w = spec.get("when") or {}
        cids = [params["capability_id"]] if params.get("capability_id") else list(w.get("capabilities") or [])
        if not cids:
            q = select(Capability).where(Capability.status == "active")
            if a.domain and a.domain != "shared":
                q = q.where(Capability.domain == a.domain)
            cids = [c.id for c in db.scalars(q.order_by(Capability.priority.desc()))][:4]
        runs = []
        for cid in cids[:6]:
            r = run_capability(capability_id=cid, max_queries=40, actions=[_action_draft(a)])
            for sg in r.get("signals") or []:
                hit = next((x for x in sg.get("proposed_actions") or [] if x["key"] == a.key), None)
                runs.append({"capability": cid, "signal": sg["title"], "severity": sg.get("severity"), "proposed": bool(hit),
                             "why": hit["why"] if hit else None, "proposals": hit["proposals"] if hit else [], "targets": hit["targets"] if hit else 0})
            if not r.get("signals"):
                runs.append({"capability": cid, "signal": r.get("message") or r.get("error") or "no signal", "proposed": False, "proposals": [], "targets": 0})
        n = sum(1 for x in runs if x["proposed"])
        return {"ok": n > 0, "summary": f"proposed on {n} of {len(runs)} signal(s) from {', '.join(cids[:6])}"
                + ("" if n else "; check the condition's column names against the capabilities' evidence"), "output": {"runs": runs}}
    if a.kind == "eval_case":
        from admin_api.evaluation.service import run_case

        res = run_case(db, a)
        return {"ok": res["passed"], "summary": f"{sum(c['passed'] for c in res['checks'])}/{len(res['checks'])} checks passed", "output": res}
    return {"ok": False, "summary": "no test available for this kind", "output": {}}


# ----------------------------------------------------------------------------- publishing side effects
def before_publish(db: Session, a: StudioArtifact) -> None:
    if a.kind == "capability_revision":
        errors, _, _ = _v_capability(db, a, a.spec or {})
        if errors:
            raise registry.RegistryError("Cannot publish: " + "; ".join(errors), 409)


def after_publish(db: Session, a: StudioArtifact, *, actor: str) -> None:
    if a.kind == "capability_revision":
        cap = db.get(Capability, a.key) or Capability(id=a.key, version=0)
        for f in CAPABILITY_FIELDS:
            if f in (a.spec or {}):
                setattr(cap, f, a.spec[f])
        cap.version = (cap.version or 0) + 1
        cap.approval_status = "published"
        db.add(cap)
        db.flush()
        from admin_api.seed.load_domains import capability_snapshot

        db.add(CapabilityVersion(capability_id=cap.id, version=cap.version, snapshot={**capability_snapshot(cap), **capability_spec(cap)},
                                 change_note=f"Published studio revision v{a.version} ({a.change_note or 'no note'}), approved by {a.approved_by}"))
        a.spec = {**(a.spec or {}), "_applied_version": cap.version}
    elif a.kind == "playbook_revision":
        pb = db.get(Playbook, a.key) or Playbook(key=a.key, version=0)
        for f in PLAYBOOK_FIELDS:
            if f in (a.spec or {}):
                setattr(pb, f, a.spec[f])
        pb.version = (pb.version or 0) + 1
        pb.status = "published"
        db.add(pb)
        db.flush()
        db.add(PlaybookVersion(playbook_key=pb.key, version=pb.version, snapshot=playbook_spec(pb), created_by=actor,
                               change_note=f"Published studio revision v{a.version} ({a.change_note or 'no note'})"))
        a.spec = {**(a.spec or {}), "_applied_version": pb.version}
    elif a.kind == "data_source":
        from secforce_shared.data_access.executor import invalidate_allowlist

        invalidate_allowlist()


SLUG = re.compile(r"^[a-z][a-z0-9_.\-]{1,140}$")
