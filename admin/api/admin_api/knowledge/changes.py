"""Change sets: one governed, dependency-aware unit for a multi-component knowledge change.

Lifecycle:  proposed -> drafted -> (valid | invalid) -> submitted -> approved -> published | partially_published | failed
            plus rejected (back to editable) and discarded.

* Drafted registry records are real Studio registry versions (status draft), authored by the human user. Agents never
  read drafts, so drafting is safe and reversible.
* Ontology changes (entity, attribute, relationship) have no draft state in the ontology tables, so they are staged
  here and applied only when an approver publishes the change set: never directly.
* Approved production knowledge is never overwritten: an update is always a new version that goes through review.
* Publishing runs in dependency order. Each item publishes in its own savepoint: a failure is recorded on that item, the
  items that depend on it are skipped, and the rest still publish (reported as `partially_published`).
* Every transition is written to the Studio audit trail (kind `km_change_set`) with the human actor and the agent.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from admin_api.knowledge.components import KIND_LABELS, PUBLISH_ORDER, STAGED_KINDS, component_of, draft_kind, live_kind
from admin_api.knowledge.index import KnowledgeIndex
from admin_api.knowledge.validation import Proposal, Validator, summarize
from secforce_shared import settings_service
from secforce_shared.models import KmChangeItem, KmChangeSet
from secforce_shared.studio import registry
from secforce_shared.studio.identity import Actor

AGENT = "security-knowledge-manager"
EDITABLE_SET = {"proposed", "drafted", "valid", "invalid", "rejected"}
DONE_ITEM = {"published", "reused", "verified", "skipped"}


class ChangeError(ValueError):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def now() -> datetime:
    return datetime.now(timezone.utc)


# ----------------------------------------------------------------------------- serialisation
def item_to_dict(i: KmChangeItem, idx: KnowledgeIndex | None = None) -> dict[str, Any]:
    existing = None
    if idx is not None and i.action in ("update", "reuse", "verify", "retire"):
        r = idx.find(live_kind(i.target_kind), i.target_key) if i.target_kind not in STAGED_KINDS else idx.get(i.target_kind, i.target_key)
        existing = r.summary(with_spec=True) if r else None
    return {"id": i.id, "seq": i.seq, "component": i.component, "target_kind": i.target_kind, "kind_label": KIND_LABELS.get(i.target_kind, i.target_kind),
            "target_key": i.target_key, "action": i.action, "status": i.status, "title": i.title, "reason": i.reason, "depends_on": i.depends_on or [],
            "proposed": i.proposed or {}, "provenance": i.provenance or {}, "base_version": i.base_version, "artifact_version": i.artifact_version,
            "validation": i.validation or {}, "error": i.error, "existing": existing,
            "registry_kind": draft_kind(i.target_kind) if i.target_kind not in STAGED_KINDS else None}


def to_dict(cs: KmChangeSet, idx: KnowledgeIndex | None = None) -> dict[str, Any]:
    return {"id": cs.id, "session_id": cs.session_id, "title": cs.title, "objective": cs.objective, "domain": cs.domain, "status": cs.status,
            "created_by": cs.created_by, "submitted_by": cs.submitted_by, "approved_by": cs.approved_by, "published_by": cs.published_by,
            "validation": cs.validation or {}, "history": cs.history or [], "items": [item_to_dict(i, idx) for i in cs.items],
            "graph": dependency_graph(cs), "created_at": cs.created_at.isoformat() if cs.created_at else None,
            "updated_at": cs.updated_at.isoformat() if cs.updated_at else None}


def dependency_graph(cs: KmChangeSet) -> dict[str, Any]:
    nodes = [{"id": i.target_key, "item_id": i.id, "kind": i.target_kind, "component": i.component, "action": i.action, "status": i.status,
              "label": (i.proposed or {}).get("name") or i.title or i.target_key} for i in cs.items]
    keys = {i.target_key for i in cs.items}
    edges = [{"from": d, "to": i.target_key} for i in cs.items for d in (i.depends_on or []) if d in keys]
    return {"nodes": nodes, "edges": edges, "order": [i.target_key for i in publish_order(cs.items)]}


def _transition(db: Session, cs: KmChangeSet, to: str, who: Actor, action: str, note: str = "", **details: Any) -> None:
    cs.history = [*(cs.history or []), {"at": now().isoformat(), "actor": who.user, "role": who.role, "action": action, "from": cs.status, "to": to,
                                        "note": note, **details}]
    cs.status = to
    registry.audit(db, f"km_{action}", "km_change_set", cs.id, actor=who.user, role=who.role, agent=AGENT, status=to, note=note, **details)


def proposal_of(i: KmChangeItem) -> Proposal:
    p = i.proposed or {}
    return Proposal(kind=i.target_kind, key=i.target_key, action=i.action, name=p.get("name") or i.title, domain=p.get("domain"),
                    description=p.get("description") or "", spec=p.get("spec") or {}, base_version=i.base_version, artifact_version=i.artifact_version)


# ----------------------------------------------------------------------------- create
def create(db: Session, *, title: str, objective: str, domain: str | None, items: list[dict[str, Any]], who: Actor,
           session_id: str | None = None) -> KmChangeSet:
    cs = KmChangeSet(title=title[:300], objective=objective, domain=domain, created_by=who.user, session_id=session_id, status="proposed",
                     history=[], validation={})
    db.add(cs)
    for n, it in enumerate(items):
        cs.items.append(KmChangeItem(seq=n, component=it.get("component") or component_of(it["target_kind"]), target_kind=it["target_kind"],
                                     target_key=it["target_key"], action=it.get("action", "create"), title=it.get("title") or "",
                                     reason=it.get("reason") or "", depends_on=it.get("depends_on") or [], proposed=it.get("proposed") or {},
                                     provenance=it.get("provenance") or {}, base_version=it.get("base_version"),
                                     status="reused" if it.get("action") == "reuse" else "planned"))
    db.flush()
    _transition(db, cs, "proposed", who, "propose", items=len(items))
    return cs


def get(db: Session, cs_id: str) -> KmChangeSet:
    cs = db.get(KmChangeSet, cs_id)
    if cs is None:
        raise ChangeError(f"Change set '{cs_id}' not found", 404)
    return cs


# ----------------------------------------------------------------------------- validate
def validate(db: Session, cs: KmChangeSet, who: Actor, llm: Any = None, record: bool = True) -> dict[str, Any]:
    idx = KnowledgeIndex(db)
    props = [proposal_of(i) for i in cs.items]
    v = Validator(db, idx, siblings=props, actor=who, llm=llm)
    all_findings: list[dict[str, Any]] = []
    cycle = _cycle(cs.items)
    for i, p in zip(cs.items, props):
        f = v.validate(p)
        if cycle and i.target_key in cycle:
            f.insert(0, {"dimension": "dependency", "severity": "error", "code": "cycle", "message": f"circular dependency: {' -> '.join(cycle)}",
                         "related": [], "guidance": "Break the cycle so items can publish in order.", "options": [], "source": "deterministic", "item": i.target_key})
        s = summarize(f)
        i.validation = {"ok": s["ok"], "findings": f, "summary": {k: s[k] for k in ("errors", "warnings")}, "at": now().isoformat()}
        if i.status not in DONE_ITEM | {"submitted", "approved", "failed"}:
            i.status = "valid" if s["ok"] else "invalid"
            if i.action in ("reuse", "verify"):
                i.status = "reused" if i.action == "reuse" and s["ok"] else ("verified" if s["ok"] else "invalid")
        if record and i.artifact_version and i.target_kind not in STAGED_KINDS:
            a = registry.get_version(db, draft_kind(i.target_kind), i.target_key, i.artifact_version)
            if a is not None and a.status in registry.EDITABLE:
                registry.record_validation(db, a, [x["message"] for x in f if x["severity"] == "error"],
                                           [x["message"] for x in f if x["severity"] == "warning"],
                                           {"knowledge_manager": {"change_set": cs.id, "findings": f[:40]}}, actor=who.user, role=who.role)
        all_findings += f
    summary = summarize(all_findings)
    cs.validation = {**{k: summary[k] for k in ("ok", "errors", "warnings", "by_dimension")}, "at": now().isoformat()}
    if cs.status in EDITABLE_SET and cs.status != "proposed":
        cs.status = "valid" if summary["ok"] else "invalid"
    registry.audit(db, "km_validate", "km_change_set", cs.id, actor=who.user, role=who.role, agent=AGENT, ok=summary["ok"],
                   errors=summary["errors"], warnings=summary["warnings"])
    return {"ok": summary["ok"], "summary": cs.validation, "findings": all_findings}


def _cycle(items: list[KmChangeItem]) -> list[str] | None:
    deps = {i.target_key: [d for d in (i.depends_on or [])] for i in items}
    state: dict[str, int] = {}

    def visit(k: str, path: list[str]) -> list[str] | None:
        if state.get(k) == 1:
            return path[path.index(k):] + [k]
        if state.get(k) == 2 or k not in deps:
            return None
        state[k] = 1
        for d in deps[k]:
            c = visit(d, path + [k])
            if c:
                return c
        state[k] = 2
        return None

    for k in deps:
        c = visit(k, [])
        if c:
            return c
    return None


# ----------------------------------------------------------------------------- drafting and editing
def draft(db: Session, cs: KmChangeSet, who: Actor, llm: Any = None) -> dict[str, Any]:
    """Write registry drafts for every create/update item (staged ontology items stay in the change set), then validate."""
    if not who.can_author():
        raise ChangeError(f"Role '{who.role}' cannot create drafts (needs admin or sme)", 403)
    if cs.status not in EDITABLE_SET:
        raise ChangeError(f"Change set is {cs.status}; it can no longer be drafted", 409)
    for i in cs.items:
        if i.action not in ("create", "update") or i.target_kind in STAGED_KINDS:
            if i.action in ("create", "update") and i.status == "planned":
                i.status = "drafted"
            continue
        if i.artifact_version:
            continue
        p = i.proposed or {}
        kind = draft_kind(i.target_kind)
        note = f"Knowledge Manager change set {cs.id}: {i.reason or cs.title}"[:900]
        try:
            # rework an editable version instead of competing with it: this change set's own draft, the same author's earlier
            # Knowledge Manager draft, or a version an approver rejected (the registry keeps rejected versions editable)
            open_v = next((v for v in registry.versions(db, kind, i.target_key) if v.status in registry.EDITABLE and (
                v.status == "rejected" or (v.created_by == who.user and (
                    (v.validation or {}).get("details", {}).get("knowledge_manager", {}).get("change_set") == cs.id
                    or (v.change_note or "").startswith("Knowledge Manager"))))), None)
            if open_v is not None:
                a = registry.update(db, open_v, actor=who.user, role=who.role, name=p.get("name"), spec=p.get("spec") or {}, domain=p.get("domain"),
                                    description=p.get("description") or "", change_note=note)
            else:
                a = registry.create(db, kind, i.target_key, name=p.get("name") or i.target_key, spec=p.get("spec") or {}, domain=p.get("domain"),
                                    description=p.get("description") or "", actor=who.user, role=who.role, change_note=note,
                                    owner=p.get("owner") or "")
            i.artifact_version = a.version
            i.status, i.error = "drafted", None
            registry.audit(db, "km_draft", kind, i.target_key, a.version, actor=who.user, role=who.role, agent=AGENT, change_set=cs.id)
        except registry.RegistryError as e:
            i.status, i.error = "invalid", str(e)
    db.flush()
    _transition(db, cs, "drafted", who, "draft")
    return validate(db, cs, who, llm=llm)


def update_item(db: Session, cs: KmChangeSet, item_id: int, patch: dict[str, Any], who: Actor, llm: Any = None) -> dict[str, Any]:
    if not who.can_author():
        raise ChangeError(f"Role '{who.role}' cannot edit drafts", 403)
    if cs.status not in EDITABLE_SET:
        raise ChangeError(f"Change set is {cs.status}; reject it or start a new one to make changes", 409)
    i = next((x for x in cs.items if x.id == item_id), None)
    if i is None:
        raise ChangeError("Item not found", 404)
    p = dict(i.proposed or {})
    prov = dict(i.provenance or {})
    for f in ("name", "description", "domain", "spec"):
        if f in patch and patch[f] is not None:
            p[f] = patch[f]
            prov[f] = "user"
    if "action" in patch and patch["action"] in ("create", "update", "reuse", "retire"):
        i.action = patch["action"]
    if "depends_on" in patch and isinstance(patch["depends_on"], list):
        i.depends_on = patch["depends_on"]
    i.proposed, i.provenance = p, prov
    if i.artifact_version and i.target_kind not in STAGED_KINDS:
        a = registry.get_version(db, draft_kind(i.target_kind), i.target_key, i.artifact_version)
        if a is not None:
            registry.update(db, a, actor=who.user, role=who.role, name=p.get("name"), spec=p.get("spec") or {}, domain=p.get("domain"),
                            description=p.get("description") or "")
    if i.status in ("valid", "invalid", "planned"):
        i.status = "drafted" if i.artifact_version or i.target_kind in STAGED_KINDS else "planned"
    registry.audit(db, "km_edit_item", "km_change_set", cs.id, actor=who.user, role=who.role, agent=AGENT, item=i.target_key, fields=sorted(patch))
    db.flush()
    return validate(db, cs, who, llm=llm)


def remove_item(db: Session, cs: KmChangeSet, item_id: int, who: Actor) -> None:
    if cs.status not in EDITABLE_SET:
        raise ChangeError(f"Change set is {cs.status}", 409)
    i = next((x for x in cs.items if x.id == item_id), None)
    if i is None:
        raise ChangeError("Item not found", 404)
    _withdraw_draft(db, i, who, note=f"removed from change set {cs.id}")
    cs.items.remove(i)
    registry.audit(db, "km_remove_item", "km_change_set", cs.id, actor=who.user, role=who.role, agent=AGENT, item=i.target_key)


def _withdraw_draft(db: Session, i: KmChangeItem, who: Actor, note: str) -> None:
    if i.artifact_version and i.target_kind not in STAGED_KINDS:
        a = registry.get_version(db, draft_kind(i.target_kind), i.target_key, i.artifact_version)
        if a is not None and a.status in ("draft", "in_review", "approved", "rejected"):
            a.status = "rejected"
            registry.audit(db, "withdraw", a.kind, a.key, a.version, actor=who.user, role=who.role, agent=AGENT, note=note)


# ----------------------------------------------------------------------------- approval workflow
def submit(db: Session, cs: KmChangeSet, who: Actor, llm: Any = None) -> KmChangeSet:
    if not who.can_author():
        raise ChangeError(f"Role '{who.role}' cannot submit changes for approval", 403)
    if cs.status == "proposed":
        draft(db, cs, who, llm=llm)
    if cs.status not in ("valid", "drafted", "invalid"):
        raise ChangeError(f"Change set is {cs.status}; only a validated draft can be submitted", 409)
    res = validate(db, cs, who, llm=llm)
    if not res["ok"]:
        raise ChangeError(f"Resolve {res['summary']['errors']} blocking validation finding(s) before submitting", 409)
    for i in cs.items:
        if i.status in DONE_ITEM:
            continue
        if i.target_kind not in STAGED_KINDS and i.action in ("create", "update"):
            a = registry.get_version(db, draft_kind(i.target_kind), i.target_key, i.artifact_version or 0)
            if a is None:
                raise ChangeError(f"'{i.target_key}' has no draft to submit", 409)
            registry.submit(db, a, actor=who.user, role=who.role)
        i.status = "submitted"
    cs.submitted_by = who.user
    _transition(db, cs, "submitted", who, "submit")
    return cs


def approve(db: Session, cs: KmChangeSet, who: Actor, note: str = "") -> KmChangeSet:
    if not who.can_approve():
        raise ChangeError(f"Role '{who.role}' cannot approve (needs admin or approver)", 403)
    if cs.status != "submitted":
        raise ChangeError(f"Change set is {cs.status}; only a submitted change set can be approved", 409)
    sep = bool(settings_service.get_section(db, "governance").get("require_separate_approver"))
    if sep and who.user in (cs.created_by, cs.submitted_by):
        raise ChangeError("Four-eyes rule: the author of a change set cannot approve it", 403)
    for i in cs.items:
        if i.status != "submitted":
            continue
        if i.target_kind not in STAGED_KINDS and i.action in ("create", "update"):
            a = registry.get_version(db, draft_kind(i.target_kind), i.target_key, i.artifact_version or 0)
            try:
                registry.approve(db, a, actor=who.user, role=who.role, note=note or f"Approved with change set {cs.id}", require_separate=sep)
            except registry.RegistryError as e:
                raise ChangeError(str(e), e.status) from e
        i.status = "approved"
    cs.approved_by = who.user
    _transition(db, cs, "approved", who, "approve", note=note)
    return cs


def reject(db: Session, cs: KmChangeSet, who: Actor, note: str = "") -> KmChangeSet:
    if not who.can_approve():
        raise ChangeError(f"Role '{who.role}' cannot reject (needs admin or approver)", 403)
    if cs.status not in ("submitted", "approved"):
        raise ChangeError(f"Change set is {cs.status}; only submitted or approved change sets can be rejected", 409)
    for i in cs.items:
        if i.status in ("submitted", "approved"):
            if i.target_kind not in STAGED_KINDS and i.action in ("create", "update"):
                a = registry.get_version(db, draft_kind(i.target_kind), i.target_key, i.artifact_version or 0)
                if a is not None and a.status in ("in_review", "approved"):
                    registry.reject(db, a, actor=who.user, role=who.role, note=note)
            i.status = "drafted"
    _transition(db, cs, "rejected", who, "reject", note=note)
    return cs


def publish_order(items: list[KmChangeItem]) -> list[KmChangeItem]:
    """Topological order over depends_on, ties broken by the component publish order."""
    by_key = {i.target_key: i for i in items}
    ordered, seen = [], set()

    def visit(i: KmChangeItem, stack: set[str]) -> None:
        if i.target_key in seen or i.target_key in stack:
            return
        stack.add(i.target_key)
        for d in sorted(i.depends_on or [], key=lambda k: PUBLISH_ORDER.get(draft_kind(by_key[k].target_kind), 50) if k in by_key else 99):
            if d in by_key:
                visit(by_key[d], stack)
        seen.add(i.target_key)
        ordered.append(i)

    for i in sorted(items, key=lambda x: (PUBLISH_ORDER.get(draft_kind(x.target_kind), 50), x.seq)):
        visit(i, set())
    return ordered


def publish(db: Session, cs: KmChangeSet, who: Actor) -> dict[str, Any]:
    """Publish an approved change set in dependency order, isolating failures per item."""
    if not who.can_approve():
        raise ChangeError(f"Role '{who.role}' cannot publish (needs admin or approver)", 403)
    if cs.status != "approved":
        raise ChangeError(f"Change set is {cs.status}; only an approved change set can be published", 409)
    failed: set[str] = set()
    report = []
    for i in publish_order(list(cs.items)):
        if i.status in ("reused", "verified", "published"):
            report.append({"key": i.target_key, "status": i.status})
            continue
        blocked = [d for d in i.depends_on or [] if d in failed]
        if blocked:
            i.status, i.error = "skipped", f"not published because {', '.join(blocked)} failed"
            failed.add(i.target_key)
            report.append({"key": i.target_key, "status": "skipped", "error": i.error})
            continue
        sp = db.begin_nested()
        try:
            _publish_item(db, cs, i, who)
            sp.commit()
            i.status, i.error = "published", None
            report.append({"key": i.target_key, "status": "published"})
        except Exception as e:  # recorded, dependents skipped, the rest continue
            sp.rollback()
            msg = e.detail if isinstance(e, HTTPException) else str(e)
            i.status, i.error = "failed", (msg if isinstance(msg, str) else str(msg))[:600]
            failed.add(i.target_key)
            report.append({"key": i.target_key, "status": "failed", "error": i.error})
    ok = not failed
    cs.published_by = who.user
    _transition(db, cs, "published" if ok else ("partially_published" if any(r["status"] == "published" for r in report) else "failed"), who,
                "publish", published=sum(r["status"] == "published" for r in report), failed=len(failed))
    try:
        from secforce_shared.data_access.executor import invalidate_allowlist

        invalidate_allowlist()
    except Exception:  # pragma: no cover
        pass
    return {"ok": ok, "status": cs.status, "items": report}


def _publish_item(db: Session, cs: KmChangeSet, i: KmChangeItem, who: Actor) -> None:
    if i.action == "retire":
        kind = draft_kind(i.target_kind)
        if hasattr(registry, "retire"):
            registry.retire(db, kind, i.target_key, actor=who.user, role=who.role, note=f"Retired with change set {cs.id}")
        else:  # pragma: no cover - installations without retirement
            registry.deactivate(db, kind, i.target_key, actor=who.user, role=who.role)
        return
    if i.target_kind in STAGED_KINDS:
        apply_ontology(db, i, who)
        registry.audit(db, "publish", i.target_kind, i.target_key, actor=who.user, role=who.role, agent=AGENT, change_set=cs.id)
        return
    a = registry.get_version(db, draft_kind(i.target_kind), i.target_key, i.artifact_version or 0)
    if a is None:
        raise ChangeError(f"draft of '{i.target_key}' not found")
    registry.publish(db, a, actor=who.user, role=who.role)


def apply_ontology(db: Session, i: KmChangeItem, who: Actor) -> None:
    """Apply a staged ontology change through the same code paths the Ontology module uses."""
    from admin_api.routers.ontology import _apply_entity, _apply_rel
    from secforce_shared.models import OntologyAttribute, OntologyEntity, OntologyRelationship
    from secforce_shared.ontology.service import relationship_key
    from secforce_shared.schemas import EntityIn, RelationshipIn

    p = i.proposed or {}
    sp = p.get("spec") or {}
    if i.target_kind == "ontology_entity":
        ent = db.scalar(select(OntologyEntity).where(OntologyEntity.key == i.target_key))
        if ent is None:
            ent = OntologyEntity(key=i.target_key, is_custom=True, attributes=[])
            db.add(ent)
        _apply_entity(db, ent, EntityIn(key=i.target_key, name=p.get("name") or i.target_key, domain=p.get("domain") or sp.get("domain"),
                                        description=p.get("description") or "", business_definition=sp.get("business_definition", ""),
                                        synonyms=sp.get("synonyms") or [], source_table=sp["source_table"], primary_key=sp["primary_key"],
                                        display_attribute=sp.get("display_attribute")))
    elif i.target_kind == "ontology_attribute":
        ent = db.scalar(select(OntologyEntity).where(OntologyEntity.key == sp.get("entity")))
        if ent is None:
            raise ChangeError(f"entity '{sp.get('entity')}' not found")
        name = sp.get("name") or i.target_key.split(".")[-1]
        col = sp.get("column") or name
        a = next((x for x in ent.attributes if x.name == name or x.column_name == col), None)
        if a is None:
            from secforce_shared.data_access.executor import physical_columns

            if col not in {c["name"] for c in physical_columns().get(ent.source_table.lower(), [])}:
                raise ChangeError(f"column '{col}' does not exist in {ent.source_table}")
            a = OntologyAttribute(name=name, column_name=col, position=len(ent.attributes))
            ent.attributes.append(a)
        a.data_type = sp.get("data_type") or a.data_type or "string"
        a.description = p.get("description") or sp.get("description") or a.description
        a.synonyms = sorted(set((a.synonyms or []) + (sp.get("synonyms") or [])))
        a.is_important = bool(sp.get("important", a.is_important))
    elif i.target_kind == "ontology_relationship":
        body = RelationshipIn(name=sp["name"], source_entity=sp["source_entity"], target_entity=sp["target_entity"],
                              description=p.get("description") or "", cardinality=sp.get("cardinality") or "one-to-many",
                              domain=p.get("domain") or sp.get("domain"), implementation=sp.get("implementation"),
                              business_meaning=sp.get("business_meaning"))
        key = relationship_key(body.source_entity, body.name, body.target_entity)
        r = db.scalar(select(OntologyRelationship).where(OntologyRelationship.key == key)) or OntologyRelationship(key=key, is_custom=True, implementations=[])
        _apply_rel(db, r, body)
        db.add(r)
    db.flush()


def discard(db: Session, cs: KmChangeSet, who: Actor) -> KmChangeSet:
    if cs.status in ("published", "partially_published"):
        raise ChangeError("A published change set cannot be discarded; retire or roll back its records instead", 409)
    if not (who.can_author() or who.user == cs.created_by):
        raise ChangeError("Only an author can discard a change set", 403)
    for i in cs.items:
        if i.status not in DONE_ITEM:
            _withdraw_draft(db, i, who, note=f"change set {cs.id} discarded")
    _transition(db, cs, "discarded", who, "discard")
    return cs


def restore_version(db: Session, kind: str, key: str, version: int, who: Actor) -> dict[str, Any]:
    """Roll back: re-publish an earlier (superseded, inactive or retired) version through the registry's own workflow."""
    if not who.can_approve():
        raise ChangeError(f"Role '{who.role}' cannot restore versions (needs admin or approver)", 403)
    a = registry.get_version(db, draft_kind(kind), key, version)
    if a is None:
        raise ChangeError(f"{KIND_LABELS.get(kind, kind)} '{key}' v{version} not found", 404)
    try:
        registry.reactivate(db, a, actor=who.user, role=who.role)
    except registry.RegistryError as e:
        raise ChangeError(str(e), e.status) from e
    registry.audit(db, "km_restore", draft_kind(kind), key, version, actor=who.user, role=who.role, agent=AGENT)
    return registry.to_dict(a)


def list_sets(db: Session, *, session_id: str | None = None, status: str | None = None, limit: int = 50) -> list[KmChangeSet]:
    q = select(KmChangeSet).order_by(KmChangeSet.updated_at.desc())
    if session_id:
        q = q.where(KmChangeSet.session_id == session_id)
    if status:
        q = q.where(KmChangeSet.status == status)
    return list(db.scalars(q.limit(limit)))
