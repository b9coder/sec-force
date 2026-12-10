"""Load Agent Intelligence Studio content from domain packs (`studio.yaml`) as published v1 registry items.

Items an SME has edited (any version > 1) are never overwritten. Capability annotations (category, metrics,
follow-ups, output schema...) only fill capabilities that were not changed in the UI.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared.models import Capability, OntologyEntity, OntologyRelationship
from secforce_shared.studio import registry

DOMAIN_OWNERS = {"vulnerability": "Vulnerability Management SME team", "soc": "SOC engineering", "third_party": "Third-party risk office",
                 "iam": "Identity governance team"}
SOURCE_SYSTEMS = {"vulnerability": ["Vulnerability scanners", "CMDB"], "soc": ["SIEM", "EDR"], "third_party": ["TPRM platform"],
                  "iam": ["Identity provider"]}
CONFIDENTIAL = {"user", "privileged_identity", "application_owner"}
PLAYBOOK_CATEGORY = {"ranked_entity_analysis": "comparative", "trend_deterioration_analysis": "descriptive",
                     "distribution_shift_analysis": "descriptive"}


def _read(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open() as f:
        return yaml.safe_load(f) or {}


def _strip(d: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {k: v for k, v in d.items() if k not in keys}


def load_studio(db: Session, packs: list[Path], force: bool = False) -> dict[str, int]:
    counts = {k: 0 for k in ("glossary_terms", "metrics", "queries", "policies", "output_schemas", "data_sources", "eval_cases")}
    annotations: dict[str, dict[str, Any]] = {}
    for pack in packs:
        doc = _read(pack / "studio.yaml")
        for extra in sorted(pack.glob("studio.*.yaml")):  # e.g. studio.perspectives.yaml: more capability annotations
            xdoc = _read(extra)
            for cid, ann in (xdoc.get("capability_annotations") or {}).items():
                annotations[cid] = {**annotations.get(cid, {}), **ann}
            for item in xdoc.get("eval_cases") or []:  # e.g. studio.selection.yaml: capability-selection cases
                registry.seed(db, "eval_case", item["key"], name=item.get("name", item["key"]), spec=_strip(item, "key", "name", "description", "owner", "domain"),
                              domain=item.get("domain", None if pack.name.startswith("_") else pack.name), description=item.get("description", ""),
                              owner=item.get("owner") or "SecForce platform team", force=force)
                counts["eval_cases"] += 1
        domain = None if pack.name.startswith("_") else pack.name
        for kind, section, counter in (("output_schema", "output_schemas", "output_schemas"), ("policy", "policies", "policies"),
                                       ("data_source", "data_sources", "data_sources"), ("glossary_term", "glossary", "glossary_terms"),
                                       ("metric", "metrics", "metrics"), ("query_template", "queries", "queries"), ("eval_case", "eval_cases", "eval_cases")):
            for item in doc.get(section) or []:
                spec = _strip(item, "key", "name", "description", "owner", "domain")
                registry.seed(db, kind, item["key"], name=item.get("name", item["key"]), spec=spec, domain=item.get("domain", domain),
                              description=item.get("description", item.get("definition", "")),
                              owner=item.get("owner") or DOMAIN_OWNERS.get(domain or "", "SecForce platform team"), force=force)
                counts[counter] += 1
        for cid, ann in (doc.get("capability_annotations") or {}).items():
            annotations[cid] = {**ann, **annotations.get(cid, {})}
        counts["security_context"] = counts.get("security_context", 0) + load_security_context(db, pack, domain, force)
    _annotate_capabilities(db, annotations, force)
    _annotate_ontology(db)
    return counts


def load_security_context(db: Session, pack: Path, domain: str | None, force: bool = False) -> int:
    """Install a pack's `security_context.yaml`.

    Sample content (`sample: true`, the default for packs) is installed **in review, pending SME approval**: agents do
    not use it until an approver approves and publishes it. An item an SME has acted on is never overwritten.
    """
    doc = _read(pack / "security_context.yaml")
    n = 0
    for item in doc.get("definitions") or []:
        spec = _strip(item, "key", "name", "description", "owner", "domain", "status", "effective_from", "effective_to")
        spec.setdefault("sample", bool(doc.get("sample", True)))
        if spec["sample"]:
            spec.setdefault("source", doc.get("source") or "SecForce sample content (illustrative, not enterprise policy)")
        a = registry.seed(db, "security_context", item["key"], name=item["name"], spec=spec, domain=item.get("domain", domain),
                      description=item.get("description", ""), owner=item.get("owner") or doc.get("owner") or DOMAIN_OWNERS.get(domain or "", "SecForce content team"),
                      force=force, status=item.get("status") or ("in_review" if spec["sample"] else "published"),
                      effective_from=item.get("effective_from"), effective_to=item.get("effective_to"),
                      change_note="Sample definition from the domain pack: pending SME approval" if spec["sample"] else "Installed from domain pack")
        if a is not None:  # (re)installed: record a real validation so reviewers see its warnings (e.g. attributes the data lacks)
            from admin_api.studio import kinds

            errors, warnings, details = kinds.validate(db, a)
            if errors:
                raise ValueError(f"security context '{a.key}' in {pack.name}/security_context.yaml is invalid: {'; '.join(errors)}")
            a.validation = {"ok": True, "errors": [], "warnings": warnings, "details": {**details, "source": "domain pack"},
                            "at": registry.now().isoformat()}
        n += 1
    return n


def _annotate_capabilities(db: Session, annotations: dict[str, dict[str, Any]], force: bool) -> None:
    for cap in db.scalars(select(Capability)):
        if cap.version > 1 and not force:
            continue  # edited in the UI / Studio: keep the SME's values
        ann = annotations.get(cap.id) or {}
        for f, v in ann.items():
            setattr(cap, f, v)
        if not ann.get("category") and cap.category in (None, "", "descriptive"):
            cap.category = PLAYBOOK_CATEGORY.get(cap.playbook_key or "", cap.category or "descriptive")
        if not ann.get("analytics_type") and cap.analytics_type in (None, "", "descriptive"):
            cap.analytics_type = "diagnostic" if cap.category == "diagnostic" else (cap.analytics_type or "descriptive")
        if not cap.analytics_perspectives:
            cap.analytics_perspectives = [cap.analytics_type]
        elif cap.analytics_perspectives[0] != cap.analytics_type:  # primary first
            cap.analytics_perspectives = [cap.analytics_type, *[x for x in cap.analytics_perspectives if x != cap.analytics_type]]
        if not cap.owner:
            cap.owner = DOMAIN_OWNERS.get(cap.domain, "SecForce content team")
        if not cap.output_schema:
            cap.output_schema = "security_signal"
        if not cap.evidence_requirements:
            cap.evidence_requirements = ["executed SQL with parameters", "evidence rows behind every flagged entity", "calculations applied"]
        if not cap.validation_criteria:
            cap.validation_criteria = [cap.detection_criteria] if cap.detection_criteria else []
        if not cap.python_requirements:
            cap.python_requirements = {"needed": False, "purpose": "registered analytic functions only"}


def _annotate_ontology(db: Session) -> None:
    """Fill semantic-governance fields the packs do not set (never overwrites SME values)."""
    for e in db.scalars(select(OntologyEntity)):
        if not e.owner:
            e.owner = DOMAIN_OWNERS.get(e.domain, "")
        if not e.source_systems:
            e.source_systems = SOURCE_SYSTEMS.get(e.domain, [])
        if e.key in CONFIDENTIAL and e.sensitivity == "internal":
            e.sensitivity = "confidential"
        if not e.data_quality:
            important = [a.name for a in e.attributes if a.is_important]
            e.data_quality = {"required_attributes": important, "min_completeness": 0.95, "freshness_hours": 24}
    for r in db.scalars(select(OntologyRelationship)):
        if not r.business_meaning:
            r.business_meaning = r.description
        if not r.validation_rules:
            rules = {"one-to-many": f"every {r.target_entity} links to at most one {r.source_entity}",
                     "many-to-one": f"every {r.source_entity} links to at most one {r.target_entity}",
                     "one-to-one": f"each {r.source_entity} links to at most one {r.target_entity} and vice versa",
                     "many-to-many": f"links are unique ({r.source_entity}, {r.target_entity}) pairs"}
            r.validation_rules = [rules.get(r.cardinality, "links are unique"), "both ends reference existing records"]
