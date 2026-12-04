"""Config-driven domain onboarding.

Loads every domain pack under app/domains/<domain>/ (ontology.yaml, capabilities*.yaml,
playbooks*.yaml, studio.yaml) plus app/domains/_shared/ into the metadata database. Idempotent: existing
records are updated unless they were customised in the UI (is_custom) and `--force` is not given.

Usage: python -m app.seed.load_domains [--force]
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import SessionLocal
from app.data_access.executor import invalidate_allowlist, physical_columns
from app.models import (
    AppSetting, Capability, CapabilityVersion, DataTable, Domain, OntologyAttribute, OntologyEntity,
    OntologyRelationship, Playbook, PlaybookVersion, RelationshipImplementation,
)
from app.ontology.service import relationship_key

DOMAINS_DIR = Path(__file__).resolve().parents[1] / "domains"

PG_TYPE_MAP = {
    "text": "string", "character varying": "string", "integer": "integer", "bigint": "integer", "numeric": "decimal",
    "boolean": "boolean", "date": "date", "timestamp with time zone": "datetime", "timestamp without time zone": "datetime",
    "double precision": "decimal",
}


def _yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open() as f:
        return yaml.safe_load(f) or {}


def _yamls(pack: Path, stem: str) -> list[dict[str, Any]]:
    """`<stem>.yaml` plus any `<stem>.<extra>.yaml` (e.g. capabilities.intelligence.yaml added through the Studio)."""
    return [_yaml(p) for p in sorted(pack.glob(f"{stem}*.yaml"), key=lambda p: (p.name != f"{stem}.yaml", p.name))]


def domain_packs() -> list[Path]:
    return sorted(p for p in DOMAINS_DIR.iterdir() if p.is_dir() and not p.name.startswith((".", "__")))


def load_all(db: Session, force: bool = False) -> dict[str, int]:
    counts = {"domains": 0, "tables": 0, "entities": 0, "relationships": 0, "playbooks": 0, "capabilities": 0}
    cols = physical_columns()
    packs = domain_packs()
    # pass 1: domains, tables, entities
    for pack in packs:
        onto = _yaml(pack / "ontology.yaml")
        if onto.get("domain"):
            d = onto["domain"]
            dom = db.get(Domain, d["key"]) or Domain(key=d["key"])
            dom.name, dom.description = d["name"], d.get("description", "")
            dom.color, dom.icon = d.get("color", "#2563eb"), d.get("icon", "shield")
            dom.keywords, dom.sort_order, dom.enabled = d.get("keywords", []), d.get("sort_order", 0), d.get("enabled", True)
            db.add(dom)
            counts["domains"] += 1
            db.flush()
        for t in onto.get("tables", []):
            row = db.scalar(select(DataTable).where(DataTable.table_name == t["name"])) or DataTable(table_name=t["name"])
            row.kind, row.description = t.get("kind", "entity"), t.get("description", "")
            row.domain, row.provider = onto["domain"]["key"], t.get("provider", "postgres")
            db.add(row)
            counts["tables"] += 1
        for e in onto.get("entities", []):
            _upsert_entity(db, e, onto["domain"]["key"], cols, force)
            counts["entities"] += 1
    db.flush()
    # pass 2: relationships (entities across packs now exist)
    for pack in packs:
        onto = _yaml(pack / "ontology.yaml")
        for r in onto.get("relationships", []):
            _upsert_relationship(db, r, onto["domain"]["key"], force)
            counts["relationships"] += 1
    db.flush()
    # pass 3: playbooks then capabilities
    for pack in packs:
        for pb in [x for doc in _yamls(pack, "playbooks") for x in doc.get("playbooks", [])]:
            row = db.get(Playbook, pb["key"])
            if row is None or force or row.version <= 1:
                row = row or Playbook(key=pb["key"])
                row.name, row.domain = pb["name"], pb.get("domain", pack.name)
                row.description, row.instructions = pb.get("description", ""), pb.get("instructions", "")
                row.steps, row.parameters = pb.get("steps", []), pb.get("parameters", {})
                row.is_template = pb.get("is_template", False)
                row.owner = pb.get("owner", row.owner or "SecForce content team")
                row.status = "published"
                row.version = row.version or 1
                db.add(row)
                db.flush()
                if not db.scalar(select(PlaybookVersion).where(PlaybookVersion.playbook_key == row.key, PlaybookVersion.version == row.version)):
                    db.add(PlaybookVersion(playbook_key=row.key, version=row.version, created_by="domain-pack", change_note="Seeded from domain pack",
                                           snapshot={k: getattr(row, k) for k in ("name", "domain", "description", "instructions", "steps", "parameters", "is_template", "owner")}))
            counts["playbooks"] += 1
    db.flush()
    for pack in packs:
        for c in [x for doc in _yamls(pack, "capabilities") for x in doc.get("capabilities", [])]:
            _upsert_capability(db, c, pack.name, force)
            counts["capabilities"] += 1
    _default_settings(db)
    db.flush()
    from app.studio.seed import load_studio  # glossary, metrics, queries, policies, schemas, eval cases, annotations

    counts.update(load_studio(db, packs, force))
    from app.prompts.service import seed as seed_prompts  # prompt library (created once, never overwritten by default)

    counts["prompts"] = seed_prompts(db, Path(__file__).resolve().parents[1] / "domains" / "_shared" / "prompts.yaml", force)
    db.commit()
    invalidate_allowlist()
    return counts


def _upsert_entity(db: Session, e: dict[str, Any], domain: str, cols: dict, force: bool) -> None:
    ent = db.scalar(select(OntologyEntity).where(OntologyEntity.key == e["key"]))
    if ent is not None and ent.is_custom and not force:
        return
    ent = ent or OntologyEntity(key=e["key"])
    ent.name, ent.domain = e["name"], domain
    ent.secondary_domains = e.get("secondary_domains", [])
    ent.description, ent.business_definition = e.get("description", ""), e.get("business_definition", "")
    ent.synonyms = e.get("synonyms", [])
    ent.source_table, ent.primary_key = e["table"], e["primary_key"]
    ent.display_attribute = e.get("display")
    ent.provider = e.get("provider", "postgres")
    for f in ("sensitivity", "source_systems", "data_quality", "owner"):
        if f in e:
            setattr(ent, f, e[f])
    db.add(ent)
    db.flush()
    overrides = e.get("attributes", {}) or {}
    existing = {a.name: a for a in ent.attributes}
    for pos, c in enumerate(cols.get(e["table"].lower(), [])):
        ov = overrides.get(c["name"], {}) or {}
        a = existing.get(c["name"]) or OntologyAttribute(entity_id=ent.id, name=c["name"], column_name=c["name"])
        a.data_type = PG_TYPE_MAP.get(c["data_type"], c["data_type"])
        a.description = ov.get("description", a.description or c["name"].replace("_", " ").capitalize())
        a.synonyms = ov.get("synonyms", a.synonyms or [])
        a.is_important = bool(ov.get("important", c["name"] == e["primary_key"] or a.is_important))
        a.is_primary_key = c["name"] == e["primary_key"]
        a.position = pos
        if a not in ent.attributes:
            ent.attributes.append(a)


def _upsert_relationship(db: Session, r: dict[str, Any], domain: str, force: bool) -> None:
    key = relationship_key(r["source"], r["name"], r["target"])
    rel = db.scalar(select(OntologyRelationship).where(OntologyRelationship.key == key))
    if rel is not None and rel.is_custom and not force:
        return
    rel = rel or OntologyRelationship(key=key)
    rel.name, rel.source_entity, rel.target_entity = r["name"], r["source"], r["target"]
    rel.description, rel.cardinality, rel.domain = r.get("description", ""), r.get("cardinality", "one-to-many"), domain
    rel.active = r.get("active", True)
    for f in ("business_meaning", "directionality", "retrieval_strategy", "validation_rules"):
        if f in r:
            setattr(rel, f, r[f])
    db.add(rel)
    db.flush()
    impl_cfg = r.get("implementation")
    if impl_cfg:
        impl = next((i for i in rel.implementations if i.version == 1), None) or RelationshipImplementation(relationship_id=rel.id, version=1)
        impl.provider = impl_cfg.get("provider", "postgres")
        impl.query_template = impl_cfg["sql"].strip()
        impl.source_key, impl.target_key = impl_cfg["source_key"], impl_cfg["target_key"]
        impl.join_keys = impl_cfg.get("join_keys", [])
        impl.active = True
        if impl not in rel.implementations:
            rel.implementations.append(impl)


CAP_FIELDS = ["name", "description", "business_objective", "required_entities", "required_relationships", "required_attributes",
              "methodology", "time_windows", "dimensions", "detection_criteria", "parameters", "expected_output",
              "recommended_actions", "keywords", "example_questions", "priority"]
CAP_EXTRA = ["category", "required_metrics", "python_requirements", "evidence_requirements", "validation_criteria", "follow_ups",
             "output_schema", "owner"]


def capability_snapshot(cap: Capability) -> dict[str, Any]:
    return {f: getattr(cap, f) for f in CAP_FIELDS + ["domain", "playbook_key", "status"]}


def _upsert_capability(db: Session, c: dict[str, Any], domain: str, force: bool) -> None:
    cap = db.get(Capability, c["id"])
    if cap is not None and cap.version > 1 and not force:
        return  # edited in the UI; keep user changes
    cap = cap or Capability(id=c["id"])
    for f in CAP_FIELDS:
        if f in c:
            setattr(cap, f, c[f])
    params = dict(c.get("parameters", {}))
    if "default_severity" in c:
        params.setdefault("default_severity", c["default_severity"])
    cap.parameters = params
    cap.domain = c.get("domain", domain)
    cap.playbook_key = c.get("playbook")
    cap.status = c.get("status", cap.status or "active")
    for f in CAP_EXTRA:
        if f in c:
            setattr(cap, f, c[f])
    cap.approval_status = "published"
    cap.version = cap.version or 1
    db.add(cap)
    db.flush()
    if not db.scalar(select(CapabilityVersion).where(CapabilityVersion.capability_id == cap.id, CapabilityVersion.version == cap.version)):
        db.add(CapabilityVersion(capability_id=cap.id, version=cap.version, snapshot=capability_snapshot(cap), change_note="Seeded from domain pack"))


DEFAULT_SETTINGS: dict[str, dict[str, Any]] = {
    "llm": {"provider": "auto", "model": "", "temperature": 0.1, "enable_hypotheses": True, "enable_sql_generation": True},
    "limits": {"max_capabilities_per_run": 4, "discovery_max_capabilities": 12, "discovery_top_n": 10, "max_queries_per_run": 80,
               "max_rows_per_query": 5000, "statement_timeout_ms": 15000, "min_confidence": 0.3},
    "agent": {"require_plan_approval": False, "cross_domain_discovery": True, "max_relationship_hops": 3},
    "email": {"mode": "dev", "smtp_host": "localhost", "smtp_port": 1025, "smtp_use_tls": False, "smtp_username": "",
              "from_address": "SecForce Intelligence <intel@secforce.local>", "app_base_url": "http://localhost:5173"},
    "scheduler": {"enabled": True, "default_timezone": "UTC", "misfire_grace_seconds": 3600},
    "preferences": {"display_name": "Security Analyst", "default_domain": "all", "theme": "light"},
    # Agent Intelligence Studio governance. default_role applies when the caller sends no X-SecForce-Role header
    # (development without an identity provider); require_separate_approver enforces the four-eyes rule.
    "governance": {"default_role": "admin", "default_user": "local-admin", "require_separate_approver": False,
                   "enforce_publish_workflow": True},
    # Prompt Library: how many featured prompts the landing page shows, and which tab a new conversation opens on.
    "prompts": {"featured_limit": 6, "default_tab": "featured"},
}


def _default_settings(db: Session) -> None:
    for k, v in DEFAULT_SETTINGS.items():
        row = db.get(AppSetting, k)
        if row is None:
            db.add(AppSetting(key=k, value=v))
        else:
            row.value = {**v, **(row.value or {})}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="Overwrite records customised in the UI")
    args = ap.parse_args()
    with SessionLocal() as db:
        counts = load_all(db, force=args.force)
    print("Loaded domain packs:", ", ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
