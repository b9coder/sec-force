"""Versioned, governed registry for SME-managed knowledge (Agent Intelligence Studio).

Lifecycle of one version:  draft -> (validate) -> in_review -> approved -> published -> superseded | inactive | retired
                                                \\-> rejected -> (edit) -> draft

* Agents only read `published` versions (`published(...)`), so editing a draft never changes agent behaviour.
* Publishing requires a passing validation and an approval; the previous published version becomes `superseded`
  and keeps its row, so investigations that pinned it can still show exactly what they used.
* Every action is written to `studio_audit`.
* Kinds `capability_revision` and `playbook_revision` govern changes to the live catalog / playbook tables: publishing
  applies the revision and records the version history there.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from secforce_shared.metadata import source_of
from secforce_shared.models import StudioArtifact, StudioAudit

KINDS = {
    "glossary_term": "Business glossary term",
    "metric": "Metric definition",
    "query_template": "Approved query",
    "data_source": "Data source",
    "policy": "Agent policy",
    "output_schema": "Output schema",
    "eval_case": "Evaluation case",
    "capability_revision": "Capability revision",
    "playbook_revision": "Playbook revision",
    "security_context": "Security context definition",
    "action": "Action",
}
EDITABLE = {"draft", "rejected"}
LIVE = "published"


class RegistryError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def now() -> datetime:
    return datetime.now(timezone.utc)


def to_dict(a: StudioArtifact, published_version: int | None = None) -> dict[str, Any]:
    return {"id": a.id, "kind": a.kind, "key": a.key, "version": a.version, "name": a.name, "domain": a.domain, "description": a.description,
            "spec": a.spec or {}, "status": a.status, "owner": a.owner, "created_by": a.created_by, "change_note": a.change_note,
            "validation": a.validation or {}, "last_test": a.last_test or {}, "approved_by": a.approved_by,
            "approved_at": a.approved_at.isoformat() if a.approved_at else None,
            "published_at": a.published_at.isoformat() if a.published_at else None,
            "created_at": a.created_at.isoformat() if a.created_at else None, "updated_at": a.updated_at.isoformat() if a.updated_at else None,
            "effective_from": a.effective_from.isoformat() if a.effective_from else None,
            "effective_to": a.effective_to.isoformat() if a.effective_to else None,
            "retired_at": a.retired_at.isoformat() if a.retired_at else None, "retired_by": a.retired_by,
            "published_version": published_version}


def audit(db: Session, action: str, kind: str, key: str, version: int | None = None, *, actor: str = "system", role: str = "system",
          investigation_id: str | None = None, **details: Any) -> None:
    db.add(StudioAudit(action=action, kind=kind, key=key, version=version, actor=actor, role=role, investigation_id=investigation_id,
                       details=details))


# ----------------------------------------------------------------------------- reads
def versions(db: Session, kind: str, key: str) -> list[StudioArtifact]:
    src = source_of(db)
    if src is not None:
        return [a for a in src.artifacts(kind, status=None) if a.key == key]
    return list(db.scalars(select(StudioArtifact).where(StudioArtifact.kind == kind, StudioArtifact.key == key)
                           .order_by(StudioArtifact.version.desc())))


def published(db: Session, kind: str, key: str) -> StudioArtifact | None:
    src = source_of(db)
    if src is not None:
        return next((a for a in src.artifacts(kind) if a.key == key), None)
    return db.scalar(select(StudioArtifact).where(StudioArtifact.kind == kind, StudioArtifact.key == key, StudioArtifact.status == LIVE))


def published_all(db: Session, kind: str, domain: str | None = None) -> list[StudioArtifact]:
    src = source_of(db)
    if src is not None:
        return [a for a in src.artifacts(kind) if not domain or a.domain in (domain, None, "shared")]
    q = select(StudioArtifact).where(StudioArtifact.kind == kind, StudioArtifact.status == LIVE)
    if domain:
        q = q.where((StudioArtifact.domain == domain) | (StudioArtifact.domain.is_(None)) | (StudioArtifact.domain == "shared"))
    return list(db.scalars(q.order_by(StudioArtifact.key)))


def get_version(db: Session, kind: str, key: str, version: int) -> StudioArtifact | None:
    src = source_of(db)
    if src is not None:
        return src.artifact_version(kind, key, version)
    return db.scalar(select(StudioArtifact).where(StudioArtifact.kind == kind, StudioArtifact.key == key, StudioArtifact.version == version))


def listing(db: Session, kind: str, domain: str | None = None, status: str | None = None, q: str | None = None) -> list[dict[str, Any]]:
    """Latest version of every key, with the published version number alongside."""
    rows = list(db.scalars(select(StudioArtifact).where(StudioArtifact.kind == kind).order_by(StudioArtifact.key, StudioArtifact.version.desc())))
    latest: dict[str, StudioArtifact] = {}
    pub: dict[str, int] = {}
    for r in rows:
        latest.setdefault(r.key, r)
        if r.status == LIVE:
            pub[r.key] = r.version
    out = []
    for key, a in latest.items():
        if domain and a.domain not in (domain, None, "shared"):
            continue
        if status and a.status != status:
            continue
        words = [*((a.spec or {}).get('synonyms') or []), *((a.spec or {}).get('keywords') or [])]
        if q and q.lower() not in f"{a.key} {a.name} {a.description} {' '.join(map(str, words))}".lower():
            continue
        out.append(to_dict(a, pub.get(key)))
    return out


def counts(db: Session) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for kind, status, n in db.execute(select(StudioArtifact.kind, StudioArtifact.status, func.count()).group_by(StudioArtifact.kind, StudioArtifact.status)):
        out.setdefault(kind, {})[status] = n
    return out


# ----------------------------------------------------------------------------- writes
def _check_kind(kind: str) -> None:
    if kind not in KINDS:
        raise RegistryError(f"Unknown registry kind '{kind}'", 404)


def create(db: Session, kind: str, key: str, *, name: str, spec: dict[str, Any], domain: str | None = None, description: str = "",
           owner: str = "", actor: str = "system", role: str = "system", change_note: str = "", effective_from: Any = None,
           effective_to: Any = None) -> StudioArtifact:
    """Create version 1 of a new key, or a new draft version of an existing key."""
    _check_kind(kind)
    existing = versions(db, kind, key)
    if existing and any(v.status in EDITABLE | {"in_review", "approved"} for v in existing):
        open_v = next(v for v in existing if v.status in EDITABLE | {"in_review", "approved"})
        raise RegistryError(f"{KINDS[kind]} '{key}' already has an unpublished version (v{open_v.version}); edit that one instead", 409)
    a = StudioArtifact(kind=kind, key=key, version=(existing[0].version + 1) if existing else 1, name=name, domain=domain,
                       description=description, spec=spec, status="draft", owner=owner or (existing[0].owner if existing else actor),
                       created_by=actor, change_note=change_note, validation={}, last_test={},
                       effective_from=_date(effective_from), effective_to=_date(effective_to))
    _check_window(a)
    db.add(a)
    db.flush()
    audit(db, "create", kind, key, a.version, actor=actor, role=role, change_note=change_note)
    return a


def new_draft_from(db: Session, kind: str, key: str, *, actor: str, role: str, change_note: str = "") -> StudioArtifact:
    vs = versions(db, kind, key)
    if not vs:
        raise RegistryError(f"{KINDS.get(kind, kind)} '{key}' not found", 404)
    base = published(db, kind, key) or vs[0]
    return create(db, kind, key, name=base.name, spec=dict(base.spec or {}), domain=base.domain, description=base.description,
                  owner=base.owner, actor=actor, role=role, change_note=change_note or f"Draft from v{base.version}",
                  effective_from=base.effective_from, effective_to=base.effective_to)


def update(db: Session, a: StudioArtifact, *, actor: str, role: str, name: str | None = None, spec: dict[str, Any] | None = None,
           domain: str | None = None, description: str | None = None, owner: str | None = None, change_note: str | None = None,
           effective_from: Any = ..., effective_to: Any = ...) -> StudioArtifact:
    """Edit a draft. Effective dates use `...` for "unchanged" so that None can clear them."""
    if a.status not in EDITABLE:
        raise RegistryError(f"v{a.version} is {a.status}; only draft or rejected versions can be edited (create a new draft)", 409)
    for f, v in (("name", name), ("spec", spec), ("domain", domain), ("description", description), ("owner", owner), ("change_note", change_note)):
        if v is not None:
            setattr(a, f, v)
    if effective_from is not ...:
        a.effective_from = _date(effective_from)
    if effective_to is not ...:
        a.effective_to = _date(effective_to)
    _check_window(a)
    a.status = "draft"
    a.validation = {}  # any edit invalidates the previous validation
    audit(db, "update", a.kind, a.key, a.version, actor=actor, role=role)
    return a


def record_validation(db: Session, a: StudioArtifact, errors: list[str], warnings: list[str], details: dict[str, Any] | None = None,
                      *, actor: str = "system", role: str = "system") -> dict[str, Any]:
    a.validation = {"ok": not errors, "errors": errors, "warnings": warnings, "details": details or {}, "at": now().isoformat()}
    audit(db, "validate", a.kind, a.key, a.version, actor=actor, role=role, ok=not errors, errors=errors[:10])
    return a.validation


def record_test(db: Session, a: StudioArtifact, result: dict[str, Any], *, actor: str = "system", role: str = "system") -> dict[str, Any]:
    a.last_test = {**result, "at": now().isoformat()}
    audit(db, "test", a.kind, a.key, a.version, actor=actor, role=role, ok=result.get("ok"), summary=str(result.get("summary", ""))[:300])
    return a.last_test


def submit(db: Session, a: StudioArtifact, *, actor: str, role: str) -> StudioArtifact:
    if a.status not in EDITABLE:
        raise RegistryError(f"v{a.version} is {a.status}; only drafts can be submitted for review", 409)
    if not (a.validation or {}).get("ok"):
        raise RegistryError("Validate this version successfully before submitting it for review", 409)
    a.status = "in_review"
    audit(db, "submit", a.kind, a.key, a.version, actor=actor, role=role)
    return a


def approve(db: Session, a: StudioArtifact, *, actor: str, role: str, note: str = "", require_separate: bool = False) -> StudioArtifact:
    if a.status != "in_review":
        raise RegistryError(f"v{a.version} is {a.status}; only versions in review can be approved", 409)
    if require_separate and actor == a.created_by:
        raise RegistryError("Four-eyes rule: the author of a change cannot approve it", 403)
    a.status, a.approved_by, a.approved_at = "approved", actor, now()
    audit(db, "approve", a.kind, a.key, a.version, actor=actor, role=role, note=note)
    return a


def reject(db: Session, a: StudioArtifact, *, actor: str, role: str, note: str = "") -> StudioArtifact:
    if a.status not in ("in_review", "approved"):
        raise RegistryError(f"v{a.version} is {a.status}; only versions in review or approved can be rejected", 409)
    a.status = "rejected"
    audit(db, "reject", a.kind, a.key, a.version, actor=actor, role=role, note=note)
    return a


def publish(db: Session, a: StudioArtifact, *, actor: str, role: str) -> StudioArtifact:
    if a.status != "approved":
        raise RegistryError(f"v{a.version} is {a.status}; only approved versions can be published", 409)
    if not (a.validation or {}).get("ok"):
        raise RegistryError("Only validated versions can be published", 409)
    from admin_api.studio import kinds  # local: kinds imports registry

    kinds.before_publish(db, a)
    prev = published(db, a.kind, a.key)
    if prev is not None and prev.id != a.id:
        prev.status = "superseded"
    a.status, a.published_at = LIVE, now()
    db.flush()
    kinds.after_publish(db, a, actor=actor)
    audit(db, "publish", a.kind, a.key, a.version, actor=actor, role=role, superseded=prev.version if prev else None)
    return a


def deactivate(db: Session, kind: str, key: str, *, actor: str, role: str) -> StudioArtifact:
    a = published(db, kind, key)
    if a is None:
        raise RegistryError(f"No published version of '{key}' to deactivate", 404)
    a.status = "inactive"
    audit(db, "deactivate", kind, key, a.version, actor=actor, role=role)
    return a


def retire(db: Session, kind: str, key: str, *, actor: str, role: str, note: str = "") -> StudioArtifact:
    """Withdraw the live version: agents stop using it and it keeps its row and history (it can be restored)."""
    a = published(db, kind, key)
    if a is None:
        raise RegistryError(f"No published version of '{key}' to retire", 404)
    a.status, a.retired_at, a.retired_by = "retired", now(), actor
    audit(db, "retire", kind, key, a.version, actor=actor, role=role, note=note)
    return a


def reactivate(db: Session, a: StudioArtifact, *, actor: str, role: str) -> StudioArtifact:
    if a.status not in ("inactive", "superseded", "retired"):
        raise RegistryError(f"v{a.version} is {a.status}; only inactive, retired or superseded versions can be restored", 409)
    a.retired_at, a.retired_by = None, None
    if not (a.validation or {}).get("ok", True):
        raise RegistryError("This version never passed validation", 409)
    a.status = "approved"
    return publish(db, a, actor=actor, role=role)


def seed(db: Session, kind: str, key: str, *, name: str, spec: dict[str, Any], domain: str | None = None, description: str = "",
         owner: str = "SecForce content team", force: bool = False, status: str = LIVE, effective_from: Any = None,
         effective_to: Any = None, change_note: str = "") -> StudioArtifact | None:
    """Install a pack-defined item as v1. Never overwrites SME work unless forced.

    `status="published"` (default) installs vetted platform content. `status="in_review"` installs sample content that
    waits for SME approval: agents do not use it until an approver approves and publishes it. Once an SME acts on a
    pack item (approves, publishes, retires or edits it), a reload leaves it alone.
    """
    vs = versions(db, kind, key)
    if vs and not force:
        v1 = vs[-1]
        sme_touched = len(vs) > 1 or v1.created_by != "domain-pack" or (v1.approved_by not in (None, "domain-pack")) or v1.status != status
        if sme_touched:
            return None
    a = vs[-1] if vs else StudioArtifact(kind=kind, key=key, version=1, created_by="domain-pack")
    a.name, a.spec, a.domain, a.description, a.owner = name, spec, domain, description, owner
    a.effective_from, a.effective_to = _date(effective_from), _date(effective_to)
    a.retired_at, a.retired_by = None, None
    if status == LIVE:
        a.status, a.published_at = LIVE, a.published_at or now()
        a.approved_by, a.approved_at = a.approved_by or "domain-pack", a.approved_at or now()
    else:
        a.status, a.published_at, a.approved_by, a.approved_at = status, None, None, None
    a.change_note = change_note or a.change_note or "Installed from domain pack"
    a.validation = {"ok": True, "errors": [], "warnings": [], "details": {"source": "domain pack"}, "at": now().isoformat()}
    db.add(a)
    db.flush()
    return a


def _date(v: Any):
    from secforce_shared.security_context import parse_date

    return parse_date(v)


def _check_window(a: StudioArtifact) -> None:
    if a.effective_from and a.effective_to and a.effective_to < a.effective_from:
        raise RegistryError("The effective end date is before the effective start date", 400)


def diff(a: dict[str, Any], b: dict[str, Any], prefix: str = "") -> list[dict[str, Any]]:
    """Field-level diff of two specs (for version-to-version comparison)."""
    out = []
    for k in sorted(set(a) | set(b)):
        p = f"{prefix}{k}"
        va, vb = a.get(k), b.get(k)
        if isinstance(va, dict) and isinstance(vb, dict):
            out += diff(va, vb, p + ".")
        elif va != vb:
            out.append({"field": p, "from": va, "to": vb})
    return out
