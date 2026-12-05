"""Prompt Library service: validation, variable substitution, visibility, listing, lifecycle and seeding.

A prompt is a reusable starting instruction. Executing one resolves its variables and sends the text through the normal
chat workflow (chat_api.routers.agent.run_chat_turn); nothing here plans or runs analysis.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import Select, String, cast, func, or_, select
from sqlalchemy.orm import Session

from secforce_shared.models import Capability, Domain, Prompt, PromptFavorite, PromptUsage, PromptVersion, utcnow
from secforce_shared.studio import registry
from secforce_shared.studio.identity import ROLES, Actor

STATUSES = ("draft", "published", "archived")
EXECUTION_TYPES = {"retrieval": "Data Retrieval", "descriptive": "Descriptive Analysis", "diagnostic": "Diagnostic Analysis",
                   "discovery": "Autonomous Discovery"}
CROSS_DOMAIN = "cross_domain"
CROSS_DOMAIN_LABEL = "Cross-Domain Intelligence"
VARIABLE_TYPES = ("text", "number", "select")
AUDIT_KIND = "prompt"
# Fields whose change creates a new prompt version (what the user sees or what is sent to the agent).
CONTENT_FIELDS = ("title", "text", "description", "domain", "category", "tags", "icon", "execution_type", "default_time_window",
                  "default_filters", "expected_outcome", "variables", "capability_ids", "visibility", "audience_roles")
SNAPSHOT_FIELDS = CONTENT_FIELDS + ("owner",)

_PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]{0,40})\s*\}\}")
_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")
_WINDOW = re.compile(r"^(\d{1,4})\s*(d|w|m|y)$")
MAX_VALUE_LEN = 200


class PromptError(Exception):
    def __init__(self, message: str, status: int = 422, errors: list[str] | None = None):
        super().__init__(message)
        self.status = status
        self.errors = errors or []


# ----------------------------------------------------------------------------- variables
def placeholders(text: str) -> list[str]:
    seen: list[str] = []
    for m in _PLACEHOLDER.finditer(text or ""):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    return seen


def _clean_value(v: Any) -> str:
    """Variable values are plain text: no template syntax, no control characters, one line, bounded length."""
    s = str(v if v is not None else "")
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", s)
    s = s.replace("{{", "").replace("}}", "")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:MAX_VALUE_LEN]


def resolve(p: Prompt | dict[str, Any], values: dict[str, Any] | None) -> tuple[str, dict[str, str]]:
    """Validate the supplied values against the prompt's variables and substitute them. Returns (text, used values)."""
    text = p["text"] if isinstance(p, dict) else p.text
    variables = (p["variables"] if isinstance(p, dict) else p.variables) or []
    values = values or {}
    errors: list[str] = []
    used: dict[str, str] = {}
    for var in variables:
        name = var["name"]
        raw = values.get(name)
        val = _clean_value(raw) if raw not in (None, "") else _clean_value(var.get("default") or "")
        if not val:
            if var.get("required"):
                errors.append(f"'{var.get('label') or name}' is required")
            continue
        if var.get("type") == "number":
            try:
                float(val)
            except ValueError:
                errors.append(f"'{var.get('label') or name}' must be a number")
                continue
        if var.get("type") == "select" and var.get("options") and val not in [str(o) for o in var["options"]]:
            errors.append(f"'{var.get('label') or name}' must be one of: {', '.join(map(str, var['options']))}")
            continue
        used[name] = val
    if errors:
        raise PromptError("Some prompt inputs are missing or invalid", 422, errors)
    out = _PLACEHOLDER.sub(lambda m: used.get(m.group(1), ""), text)
    return re.sub(r"\s{2,}", " ", out).strip(), used


def lookback_days(window: str | None) -> int | None:
    m = _WINDOW.match((window or "").strip().lower())
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2)
    return n * {"d": 1, "w": 7, "m": 30, "y": 365}[unit]


# ----------------------------------------------------------------------------- validation
def domain_labels(db: Session) -> dict[str, str]:
    labels = {d.key: d.name for d in db.scalars(select(Domain).order_by(Domain.sort_order))}
    labels[CROSS_DOMAIN] = CROSS_DOMAIN_LABEL
    return labels


def validate(db: Session, data: dict[str, Any]) -> None:
    errors: list[str] = []
    if not (data.get("title") or "").strip():
        errors.append("Title is required")
    if not (data.get("text") or "").strip():
        errors.append("Prompt text is required")
    if data.get("domain") not in domain_labels(db):
        errors.append(f"Unknown domain '{data.get('domain')}'")
    if data.get("execution_type") not in EXECUTION_TYPES:
        errors.append(f"Execution type must be one of: {', '.join(EXECUTION_TYPES)}")
    if data.get("default_time_window") and lookback_days(data["default_time_window"]) is None:
        errors.append("Default time window must look like 30d, 12w, 6m or 1y")
    if data.get("visibility") not in ("organization", "roles"):
        errors.append("Visibility must be 'organization' or 'roles'")
    if data.get("visibility") == "roles":
        roles = data.get("audience_roles") or []
        if not roles:
            errors.append("Choose at least one audience role for restricted visibility")
        bad = [r for r in roles if r not in ROLES]
        if bad:
            errors.append(f"Unknown roles: {', '.join(bad)}")
    names: list[str] = []
    for v in data.get("variables") or []:
        n = v.get("name", "")
        if not _NAME.match(n):
            errors.append(f"Variable name '{n}' must be lower_snake_case")
        if n in names:
            errors.append(f"Variable '{n}' is defined twice")
        names.append(n)
        if v.get("type", "text") not in VARIABLE_TYPES:
            errors.append(f"Variable '{n}' type must be one of: {', '.join(VARIABLE_TYPES)}")
        if v.get("type") == "select" and not v.get("options"):
            errors.append(f"Variable '{n}' is a select and needs options")
    used = placeholders(data.get("text") or "")
    for u in used:
        if u not in names:
            errors.append(f"The text uses {{{{{u}}}}} but no variable '{u}' is defined")
    for n in names:
        if n not in used:
            errors.append(f"Variable '{n}' is defined but not used in the text")
    caps = data.get("capability_ids") or []
    if caps:
        known = set(db.scalars(select(Capability.id).where(Capability.id.in_(caps))))
        missing = [c for c in caps if c not in known]
        if missing:
            errors.append(f"Unknown capabilities: {', '.join(missing)}")
    if errors:
        raise PromptError("The prompt is not valid", 422, errors)


# ----------------------------------------------------------------------------- serialisation
def to_dict(p: Prompt, *, favorite: bool | None = None, labels: dict[str, str] | None = None, usage_count: int | None = None,
            favorite_count: int | None = None) -> dict[str, Any]:
    d = {"id": p.id, "key": p.key, "title": p.title, "text": p.text, "description": p.description, "domain": p.domain,
         "domain_label": (labels or {}).get(p.domain, p.domain.replace("_", " ").title()), "category": p.category, "tags": p.tags or [],
         "icon": p.icon, "status": p.status, "visibility": p.visibility, "audience_roles": p.audience_roles or [],
         "is_featured": p.is_featured, "featured_order": p.featured_order, "is_active": p.is_active,
         "published_at": p.published_at.isoformat() if p.published_at else None, "execution_type": p.execution_type,
         "execution_type_label": EXECUTION_TYPES.get(p.execution_type, p.execution_type), "default_time_window": p.default_time_window,
         "default_filters": p.default_filters or {}, "expected_outcome": p.expected_outcome, "variables": p.variables or [],
         "capability_ids": p.capability_ids or [], "version": p.version, "owner": p.owner, "approval_status": p.approval_status,
         "created_by": p.created_by, "updated_by": p.updated_by, "created_at": p.created_at.isoformat() if p.created_at else None,
         "updated_at": p.updated_at.isoformat() if p.updated_at else None}
    if favorite is not None:
        d["is_favorite"] = favorite
    if usage_count is not None:
        d["usage_count"] = usage_count
    if favorite_count is not None:
        d["favorite_count"] = favorite_count
    return d


def snapshot(p: Prompt) -> dict[str, Any]:
    return {f: getattr(p, f) for f in SNAPSHOT_FIELDS}


def favorite_ids(db: Session, user: str, prompt_ids: list[str] | None = None) -> set[str]:
    stmt = select(PromptFavorite.prompt_id).where(PromptFavorite.user_id == user)
    if prompt_ids is not None:
        stmt = stmt.where(PromptFavorite.prompt_id.in_(prompt_ids))
    return set(db.scalars(stmt))


# ----------------------------------------------------------------------------- user-facing queries
def visible_to(stmt: Select, who: Actor) -> Select:
    """Published + active, and either organisation-wide or restricted to a role the caller has (admins see all)."""
    stmt = stmt.where(Prompt.status == "published", Prompt.is_active.is_(True))
    if who.role != "admin":
        stmt = stmt.where(or_(Prompt.visibility == "organization", cast(Prompt.audience_roles, String).ilike(f'%"{who.role}"%')))
    return stmt


def apply_search(stmt: Select, q: str | None) -> Select:
    q = (q or "").strip()
    if not q:
        return stmt
    conds = []
    for term in q.split()[:6]:
        like = f"%{term}%"
        conds.append(or_(Prompt.title.ilike(like), Prompt.description.ilike(like), Prompt.text.ilike(like),
                         cast(Prompt.tags, String).ilike(like), Prompt.category.ilike(like)))
    return stmt.where(*conds)


def _csv(v: str | None) -> list[str]:
    return [x.strip() for x in (v or "").split(",") if x.strip()]


def apply_filters(stmt: Select, *, domain: str | None = None, category: str | None = None, execution_type: str | None = None) -> Select:
    if _csv(domain):
        stmt = stmt.where(Prompt.domain.in_(_csv(domain)))
    if _csv(category):
        stmt = stmt.where(Prompt.category.in_(_csv(category)))
    if _csv(execution_type):
        stmt = stmt.where(Prompt.execution_type.in_(_csv(execution_type)))
    return stmt


def usage_counts(db: Session, prompt_ids: list[str] | None = None) -> dict[str, int]:
    stmt = select(PromptUsage.prompt_id, func.count()).group_by(PromptUsage.prompt_id)
    if prompt_ids is not None:
        stmt = stmt.where(PromptUsage.prompt_id.in_(prompt_ids))
    return {k: n for k, n in db.execute(stmt)}


def page(db: Session, stmt: Select, *, sort: str, page_no: int, page_size: int, who: Actor, admin: bool = False) -> dict[str, Any]:
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    if sort == "popular":
        uses = select(PromptUsage.prompt_id, func.count().label("n")).group_by(PromptUsage.prompt_id).subquery()
        stmt = stmt.outerjoin(uses, uses.c.prompt_id == Prompt.id).order_by(func.coalesce(uses.c.n, 0).desc(), Prompt.title)
    elif sort in ("alpha", "title"):
        stmt = stmt.order_by(func.lower(Prompt.title))
    elif sort == "-title":
        stmt = stmt.order_by(func.lower(Prompt.title).desc())
    elif sort == "featured_order":
        stmt = stmt.order_by(Prompt.is_featured.desc(), Prompt.featured_order, Prompt.title)
    elif sort == "updated":
        stmt = stmt.order_by(Prompt.updated_at.desc())
    elif sort == "-updated":
        stmt = stmt.order_by(Prompt.updated_at)
    elif sort in ("status", "domain", "category"):
        stmt = stmt.order_by(getattr(Prompt, sort), func.lower(Prompt.title))
    else:  # recent
        stmt = stmt.order_by(func.coalesce(Prompt.published_at, Prompt.created_at).desc(), Prompt.title)
    page_size = max(1, min(page_size, 100))
    page_no = max(1, page_no)
    rows = list(db.scalars(stmt.offset((page_no - 1) * page_size).limit(page_size)))
    ids = [p.id for p in rows]
    favs = favorite_ids(db, who.user, ids)
    labels = domain_labels(db)
    uses = usage_counts(db, ids)
    fav_counts = dict(db.execute(select(PromptFavorite.prompt_id, func.count()).where(PromptFavorite.prompt_id.in_(ids))
                                 .group_by(PromptFavorite.prompt_id)).all()) if admin else {}
    items = [to_dict(p, favorite=p.id in favs, labels=labels, usage_count=uses.get(p.id, 0),
                     favorite_count=fav_counts.get(p.id, 0) if admin else None) for p in rows]
    return {"items": items, "total": total, "page": page_no, "page_size": page_size, "pages": max(1, -(-total // page_size))}


# ----------------------------------------------------------------------------- lifecycle
def record_version(db: Session, p: Prompt, actor: str, note: str) -> None:
    db.add(PromptVersion(prompt_id=p.id, version=p.version, snapshot=snapshot(p), change_note=note, created_by=actor))


def audit(db: Session, action: str, p: Prompt, who: Actor | None, **details: Any) -> None:
    registry.audit(db, action, AUDIT_KIND, p.key, p.version, actor=who.user if who else "system", role=who.role if who else "system",
                   title=p.title, **details)


def set_status(db: Session, p: Prompt, status: str, who: Actor) -> Prompt:
    if status not in STATUSES:
        raise PromptError(f"Unknown status '{status}'", 400)
    before = p.status
    p.status = status
    p.updated_by = who.user
    if status == "published":
        p.published_at = utcnow()
        p.approval_status = "approved"
        p.is_active = True
    if status == "archived":
        p.is_featured = False
    audit(db, {"published": "publish", "archived": "archive", "draft": "unpublish"}[status], p, who, from_status=before)
    return p


# ----------------------------------------------------------------------------- seed
def seed(db: Session, path: Path, force: bool = False) -> int:
    if not path.exists():
        return 0
    doc = yaml.safe_load(path.read_text()) or {}
    n = 0
    for item in doc.get("prompts") or []:
        p = db.scalar(select(Prompt).where(Prompt.key == item["key"]))
        if p is not None and not (force and p.version <= 1):
            n += 1
            continue
        fresh = p is None
        p = p or Prompt(key=item["key"], created_by="domain-pack", updated_by="domain-pack", status="published", published_at=utcnow(),
                        approval_status="approved", owner=item.get("owner", "SecForce content team"), version=1)
        p.title, p.text = item["title"], item["text"]
        p.description, p.domain = item.get("description", ""), item.get("domain", CROSS_DOMAIN)
        p.category, p.tags, p.icon = item.get("category", "General"), item.get("tags", []), item.get("icon")
        p.execution_type = item.get("execution_type", "descriptive")
        p.default_time_window, p.default_filters = item.get("default_time_window"), item.get("default_filters", {})
        p.expected_outcome, p.variables = item.get("expected_outcome", ""), item.get("variables", [])
        p.capability_ids, p.visibility, p.audience_roles = item.get("capability_ids", []), "organization", []
        p.is_featured = bool(item.get("featured"))
        p.featured_order = int(item.get("featured") or 0)
        db.add(p)
        db.flush()
        if fresh:
            record_version(db, p, "domain-pack", "Seeded from the prompt library pack")
        n += 1
    return n
