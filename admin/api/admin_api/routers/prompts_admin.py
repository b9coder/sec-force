"""Prompt Library APIs.

User-facing (/api/prompts): featured, library/search, favorites, domains, categories and execute. Any role may browse,
bookmark and execute published prompts it can see. Favorites are always scoped to the caller's identity.

Admin (/api/admin/prompts): catalogue management. Authors (admin, sme) create and edit; an sme edits only drafts it owns
and submits them for publication; publishing, unpublishing, archiving and reactivating need admin or approver; featured
configuration, settings and organisation-wide analytics need admin. Every change is written to the Studio audit trail.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from secforce_shared.core.db import get_db
from secforce_shared.models import Prompt, PromptFavorite, PromptUsage, PromptVersion, StudioAudit, utcnow
from secforce_shared.prompts import service as svc
from secforce_shared import settings_service
from secforce_shared.studio.identity import Actor, current_actor, require_approver, require_author

admin_router = APIRouter(prefix="/api/admin/prompts", tags=["prompts-admin"])


def _fail(e: svc.PromptError):
    raise HTTPException(e.status, {"message": str(e), "errors": e.errors} if e.errors else str(e))


def _settings(db: Session) -> dict[str, Any]:
    return settings_service.get_section(db, "prompts")



# ============================================================================= admin
def _require_admin(who: Actor) -> None:
    if who.role != "admin":
        raise HTTPException(403, f"Role '{who.role}' cannot manage featured prompts or prompt settings (needs admin)")


def _admin_prompt(db: Session, prompt_id: str) -> Prompt:
    p = db.get(Prompt, prompt_id)
    if p is None:
        raise HTTPException(404, "Prompt not found")
    return p


class VariableIn(BaseModel):
    name: str = Field(min_length=1, max_length=41)
    label: str = Field(default="", max_length=120)
    type: Literal["text", "number", "select"] = "text"
    required: bool = False
    default: str | None = Field(default=None, max_length=200)
    options: list[str] = []
    description: str = Field(default="", max_length=300)


class PromptIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    text: str = Field(min_length=5, max_length=4000)
    description: str = Field(default="", max_length=1000)
    domain: str = svc.CROSS_DOMAIN
    category: str = Field(default="General", min_length=1, max_length=80)
    tags: list[str] = []
    icon: str | None = Field(default=None, max_length=40, pattern=r"^[a-z][a-z0-9-]*$")
    visibility: Literal["organization", "roles"] = "organization"
    audience_roles: list[str] = []
    execution_type: Literal["retrieval", "descriptive", "diagnostic", "discovery"] = "descriptive"
    default_time_window: str | None = Field(default=None, max_length=20)
    default_filters: dict[str, Any] = {}
    expected_outcome: str = Field(default="", max_length=2000)
    variables: list[VariableIn] = []
    capability_ids: list[str] = []
    owner: str | None = Field(default=None, max_length=200)
    key: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{2,100}$")
    is_featured: bool | None = None
    featured_order: int | None = Field(default=None, ge=0, le=1000)
    change_note: str = Field(default="", max_length=500)

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for t in v:
            t = " ".join(str(t).split()).lower()[:40]
            if t and t not in out:
                out.append(t)
        return out[:15]

    @field_validator("default_time_window")
    @classmethod
    def _window(cls, v: str | None) -> str | None:
        return (v or "").strip().lower() or None


def _slug(title: str) -> str:
    import re

    s = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:60] or "prompt"
    return s if s[0].isalpha() else f"p_{s}"


def _apply(db: Session, p: Prompt, body: PromptIn) -> list[str]:
    data = body.model_dump(exclude={"key", "owner", "is_featured", "featured_order", "change_note"})
    data["variables"] = [v.model_dump() for v in body.variables]
    if data["visibility"] == "organization":
        data["audience_roles"] = []
    try:
        svc.validate(db, data)
    except svc.PromptError as e:
        _fail(e)
    changed = [f for f in svc.CONTENT_FIELDS if getattr(p, f, None) != data[f]]
    for f in svc.CONTENT_FIELDS:
        setattr(p, f, data[f])
    return changed


def _can_edit(p: Prompt, who: Actor) -> None:
    require_author(who)
    if who.role == "sme":
        if who.user not in (p.owner, p.created_by):
            raise HTTPException(403, "An sme can only edit prompts it owns")
        if p.status != "draft":
            raise HTTPException(409, "Only draft prompts can be edited by an sme; ask an admin to unpublish it first")


def _admin_detail(db: Session, p: Prompt) -> dict[str, Any]:
    labels = svc.domain_labels(db)
    favs = db.scalar(select(func.count()).select_from(PromptFavorite).where(PromptFavorite.prompt_id == p.id)) or 0
    d = svc.to_dict(p, labels=labels, usage_count=svc.usage_counts(db, [p.id]).get(p.id, 0), favorite_count=favs)
    d["versions"] = [{"version": v.version, "snapshot": v.snapshot, "change_note": v.change_note, "created_by": v.created_by,
                      "created_at": v.created_at.isoformat()}
                     for v in db.scalars(select(PromptVersion).where(PromptVersion.prompt_id == p.id).order_by(PromptVersion.version.desc()))]
    d["history"] = [{"at": a.at.isoformat(), "actor": a.actor, "role": a.role, "action": a.action, "version": a.version, "details": a.details}
                    for a in db.scalars(select(StudioAudit).where(StudioAudit.kind == svc.AUDIT_KIND, StudioAudit.key == p.key)
                                        .order_by(StudioAudit.at.desc()).limit(100))]
    d["recent_executions"] = [{"id": u.id, "version": u.prompt_version, "user_id": u.user_id, "conversation_id": u.conversation_id,
                               "investigation_id": u.investigation_id, "outcome": u.outcome, "executed_at": u.executed_at.isoformat()}
                              for u in db.scalars(select(PromptUsage).where(PromptUsage.prompt_id == p.id).order_by(PromptUsage.executed_at.desc()).limit(25))]
    return d


@admin_router.get("")
def admin_list(q: str | None = None, domain: str | None = None, category: str | None = None, status: str | None = None,
               featured: Literal["yes", "no"] | None = None, owner: str | None = None, execution_type: str | None = None,
               sort: str = "updated", page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
               db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author_or_approver(who)
    stmt = svc.apply_filters(svc.apply_search(select(Prompt), q), domain=domain, category=category, execution_type=execution_type)
    if status:
        stmt = stmt.where(Prompt.status.in_([s for s in status.split(",") if s]))
    if featured:
        stmt = stmt.where(Prompt.is_featured.is_(featured == "yes"))
    if owner:
        stmt = stmt.where(Prompt.owner == owner)
    out = svc.page(db, stmt, sort=sort, page_no=page, page_size=page_size, who=who, admin=True)
    labels = svc.domain_labels(db)
    out["facets"] = {
        "domains": [{"key": k, "label": v} for k, v in labels.items()],
        "categories": sorted({c for c in db.scalars(select(Prompt.category).distinct())}, key=str.lower),
        "owners": sorted({o for o in db.scalars(select(Prompt.owner).distinct()) if o}, key=str.lower),
        "execution_types": [{"key": k, "label": v} for k, v in svc.EXECUTION_TYPES.items()],
    }
    out["identity"] = {"user": who.user, "role": who.role, "can_author": who.can_author(), "can_publish": who.can_approve(),
                       "can_feature": who.role == "admin"}
    return out


def require_author_or_approver(who: Actor) -> None:
    if not (who.can_author() or who.can_approve()):
        raise HTTPException(403, f"Role '{who.role}' cannot manage prompts (needs admin, sme or approver)")


@admin_router.post("", status_code=201)
def admin_create(body: PromptIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author(who)
    key = body.key or _slug(body.title)
    base, i = key, 2
    while db.scalar(select(Prompt.id).where(Prompt.key == key)):
        if body.key:
            raise HTTPException(409, f"A prompt with key '{key}' already exists")
        key, i = f"{base}_{i}", i + 1
    p = Prompt(key=key, status="draft", approval_status="none", version=1, created_by=who.user, updated_by=who.user,
               owner=(body.owner if who.role == "admin" and body.owner else who.user))
    _apply(db, p, body)
    if body.is_featured is not None or body.featured_order is not None:
        _require_admin(who)
        p.is_featured = bool(body.is_featured)
        p.featured_order = body.featured_order or 0
    db.add(p)
    db.flush()
    svc.record_version(db, p, who.user, body.change_note or "Created")
    svc.audit(db, "create", p, who)
    db.commit()
    return _admin_detail(db, p)


@admin_router.get("/analytics")
def analytics(date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to"), domain: str | None = None,
              db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Usage analytics. Admins and approvers see every prompt; an sme sees only prompts it owns."""
    require_author_or_approver(who)
    end = datetime.combine(date_to or utcnow().date(), time.max, tzinfo=timezone.utc)
    start = datetime.combine(date_from or (end.date() - timedelta(days=29)), time.min, tzinfo=timezone.utc)
    prompts_stmt = select(Prompt)
    if who.role == "sme":
        prompts_stmt = prompts_stmt.where(Prompt.owner == who.user)
    if domain:
        prompts_stmt = prompts_stmt.where(Prompt.domain == domain)
    prompts = {p.id: p for p in db.scalars(prompts_stmt)}
    ids = list(prompts)
    uses = list(db.execute(select(PromptUsage.prompt_id, PromptUsage.prompt_version, PromptUsage.user_id, PromptUsage.domain,
                                  PromptUsage.outcome, PromptUsage.executed_at)
                           .where(PromptUsage.prompt_id.in_(ids), PromptUsage.executed_at >= start, PromptUsage.executed_at <= end)))
    fav_counts = dict(db.execute(select(PromptFavorite.prompt_id, func.count()).where(PromptFavorite.prompt_id.in_(ids))
                                 .group_by(PromptFavorite.prompt_id)).all())
    labels = svc.domain_labels(db)
    ok = {"completed"}
    finished = {"completed", "completed_with_errors", "failed", "error", "rejected"}

    per: dict[str, dict[str, Any]] = {}
    for pid, _v, user, _d, outcome, _at in uses:
        r = per.setdefault(pid, {"uses": 0, "users": set(), "succeeded": 0, "finished": 0})
        r["uses"] += 1
        r["users"].add(user)
        r["succeeded"] += outcome in ok
        r["finished"] += outcome in finished
    rows = []
    for pid, p in prompts.items():
        r = per.get(pid, {"uses": 0, "users": set(), "succeeded": 0, "finished": 0})
        rows.append({"id": pid, "title": p.title, "domain": p.domain, "domain_label": labels.get(p.domain, p.domain), "status": p.status,
                     "is_featured": p.is_featured, "uses": r["uses"], "unique_users": len(r["users"]), "favorites": fav_counts.get(pid, 0),
                     "success_rate": round(r["succeeded"] / r["finished"], 3) if r["finished"] else None,
                     "failures": r["finished"] - r["succeeded"]})
    rows.sort(key=lambda x: (-x["uses"], x["title"].lower()))
    by_domain: dict[str, int] = {}
    days: dict[str, int] = {}
    for _pid, _v, _u, d, _o, at in uses:
        by_domain[d] = by_domain.get(d, 0) + 1
        days[at.date().isoformat()] = days.get(at.date().isoformat(), 0) + 1
    timeline, day = [], start.date()
    while day <= end.date():
        timeline.append({"period": day.isoformat(), "executions": days.get(day.isoformat(), 0)})
        day += timedelta(days=1)
    total_finished = sum(r["finished"] for r in per.values())
    return {
        "range": {"from": start.date().isoformat(), "to": end.date().isoformat()},
        "scope": "owned" if who.role == "sme" else "all",
        "totals": {"executions": len(uses), "unique_users": len({u[2] for u in uses}), "prompts_used": len(per),
                   "published": sum(1 for p in prompts.values() if p.status == "published"), "favorites": sum(fav_counts.values()),
                   "success_rate": round(sum(r["succeeded"] for r in per.values()) / total_finished, 3) if total_finished else None},
        "top_prompts": [r for r in rows if r["uses"]][:10],
        "low_usage": [r for r in rows if r["status"] == "published" and r["uses"] <= 1][:25],
        "by_domain": sorted([{"domain": k, "label": labels.get(k, k), "executions": n} for k, n in by_domain.items()], key=lambda x: -x["executions"]),
        "over_time": timeline,
        "prompts": rows,
    }


class SettingsIn(BaseModel):
    featured_limit: int | None = Field(default=None, ge=1, le=24)
    default_tab: Literal["featured", "favorites", "library"] | None = None


@admin_router.get("/settings")
def get_prompt_settings(db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author_or_approver(who)
    return _settings(db)


@admin_router.put("/settings")
def put_prompt_settings(body: SettingsIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    _require_admin(who)
    out = settings_service.update_section(db, "prompts", body.model_dump(exclude_none=True))
    from secforce_shared.studio import registry

    registry.audit(db, "update_settings", svc.AUDIT_KIND, "_settings", actor=who.user, role=who.role, **body.model_dump(exclude_none=True))
    db.commit()
    return out


class FeaturedOrderIn(BaseModel):
    ids: list[str] = Field(min_length=0, max_length=200)


@admin_router.put("/featured/order")
def reorder_featured(body: FeaturedOrderIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Set the featured list in one go: the given ids become featured in this order; others are unfeatured."""
    _require_admin(who)
    wanted = {pid: i + 1 for i, pid in enumerate(dict.fromkeys(body.ids))}
    found = {p.id: p for p in db.scalars(select(Prompt).where(Prompt.id.in_(list(wanted))))}
    missing = [i for i in wanted if i not in found]
    if missing:
        raise HTTPException(404, f"Unknown prompts: {', '.join(missing)}")
    archived = [p.title for p in found.values() if p.status == "archived"]
    if archived:
        raise HTTPException(409, f"Archived prompts cannot be featured: {', '.join(archived)}")
    for p in db.scalars(select(Prompt).where(Prompt.is_featured.is_(True))):
        if p.id not in wanted:
            p.is_featured = False
            svc.audit(db, "unfeature", p, who)
    for pid, order in wanted.items():
        p = found[pid]
        if not p.is_featured or p.featured_order != order:
            p.is_featured, p.featured_order = True, order
            svc.audit(db, "feature", p, who, order=order)
    db.commit()
    return [svc.to_dict(p) for p in db.scalars(select(Prompt).where(Prompt.is_featured.is_(True)).order_by(Prompt.featured_order))]


@admin_router.get("/{prompt_id}")
def admin_get(prompt_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_author_or_approver(who)
    return _admin_detail(db, _admin_prompt(db, prompt_id))


@admin_router.put("/{prompt_id}")
def admin_update(prompt_id: str, body: PromptIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    p = _admin_prompt(db, prompt_id)
    _can_edit(p, who)
    changed = _apply(db, p, body)
    if body.owner is not None and who.role == "admin" and body.owner != p.owner:
        p.owner = body.owner
        changed.append("owner")
    if body.is_featured is not None or body.featured_order is not None:
        if (body.is_featured is not None and body.is_featured != p.is_featured) or (body.featured_order is not None and body.featured_order != p.featured_order):
            _require_admin(who)
            if body.is_featured and p.status == "archived":
                raise HTTPException(409, "Archived prompts cannot be featured")
            p.is_featured = p.is_featured if body.is_featured is None else body.is_featured
            p.featured_order = p.featured_order if body.featured_order is None else body.featured_order
            changed.append("featured")
    content = [f for f in changed if f in svc.SNAPSHOT_FIELDS]
    if content:
        p.version += 1
        svc.record_version(db, p, who.user, body.change_note or f"Updated {', '.join(content)}")
    if changed:
        p.updated_by = who.user
        if p.status == "draft" and p.approval_status in ("approved", "rejected"):
            p.approval_status = "none"
        svc.audit(db, "update", p, who, fields=changed, note=body.change_note)
    db.commit()
    return _admin_detail(db, p)


@admin_router.delete("/{prompt_id}", status_code=204)
def admin_delete(prompt_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Delete a draft that was never used. Anything published or executed is archived instead, to keep history."""
    p = _admin_prompt(db, prompt_id)
    _can_edit(p, who)
    if p.status != "draft" or p.published_at or db.scalar(select(func.count()).select_from(PromptUsage).where(PromptUsage.prompt_id == p.id)):
        raise HTTPException(409, "Only never-published, never-used drafts can be deleted; archive it instead")
    svc.audit(db, "delete", p, who)
    db.delete(p)
    db.commit()


@admin_router.post("/{prompt_id}/submit")
def admin_submit(prompt_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    p = _admin_prompt(db, prompt_id)
    _can_edit(p, who)
    if p.status != "draft":
        raise HTTPException(409, "Only drafts can be submitted for publication")
    p.approval_status = "pending"
    p.updated_by = who.user
    svc.audit(db, "submit", p, who)
    db.commit()
    return _admin_detail(db, p)


class NoteIn(BaseModel):
    note: str = Field(default="", max_length=500)


@admin_router.post("/{prompt_id}/reject")
def admin_reject(prompt_id: str, body: NoteIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    require_approver(who)
    p = _admin_prompt(db, prompt_id)
    if p.approval_status != "pending":
        raise HTTPException(409, "The prompt is not awaiting review")
    p.approval_status = "rejected"
    svc.audit(db, "reject", p, who, note=body.note)
    db.commit()
    return _admin_detail(db, p)


def _transition(db: Session, prompt_id: str, who: Actor, allowed_from: tuple[str, ...], to: str) -> dict[str, Any]:
    require_approver(who)
    p = _admin_prompt(db, prompt_id)
    if p.status not in allowed_from:
        raise HTTPException(409, f"Cannot move a {p.status} prompt to {to}")
    svc.set_status(db, p, to, who)
    db.commit()
    return _admin_detail(db, p)


@admin_router.post("/{prompt_id}/publish")
def admin_publish(prompt_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _transition(db, prompt_id, who, ("draft",), "published")


@admin_router.post("/{prompt_id}/unpublish")
def admin_unpublish(prompt_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _transition(db, prompt_id, who, ("published",), "draft")


@admin_router.post("/{prompt_id}/archive")
def admin_archive(prompt_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return _transition(db, prompt_id, who, ("draft", "published"), "archived")


@admin_router.post("/{prompt_id}/reactivate")
def admin_reactivate(prompt_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Bring an archived prompt back as a draft, ready to review and publish again."""
    require_approver(who)
    p = _admin_prompt(db, prompt_id)
    if p.status != "archived":
        raise HTTPException(409, "Only archived prompts can be reactivated")
    p.status, p.is_active, p.approval_status, p.updated_by = "draft", True, "none", who.user
    svc.audit(db, "reactivate", p, who)
    db.commit()
    return _admin_detail(db, p)


class FeatureIn(BaseModel):
    is_featured: bool | None = None
    featured_order: int | None = Field(default=None, ge=0, le=1000)
    is_active: bool | None = None


@admin_router.post("/{prompt_id}/feature")
def admin_feature(prompt_id: str, body: FeatureIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Mark or unmark as featured, set its display order, or activate/deactivate it (hide without changing its status)."""
    _require_admin(who)
    p = _admin_prompt(db, prompt_id)
    if body.is_featured and p.status == "archived":
        raise HTTPException(409, "Archived prompts cannot be featured")
    if body.is_featured is not None:
        if body.is_featured and not p.is_featured and body.featured_order is None:
            p.featured_order = (db.scalar(select(func.max(Prompt.featured_order)).where(Prompt.is_featured.is_(True))) or 0) + 1
        p.is_featured = body.is_featured
    if body.featured_order is not None:
        p.featured_order = body.featured_order
    if body.is_active is not None:
        p.is_active = body.is_active
    p.updated_by = who.user
    svc.audit(db, "feature" if p.is_featured else "unfeature", p, who, **body.model_dump(exclude_none=True))
    db.commit()
    return _admin_detail(db, p)
