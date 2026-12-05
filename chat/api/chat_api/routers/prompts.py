"""Prompt Library APIs.

User-facing (/api/prompts): featured, library/search, favorites, domains, categories and execute. Any role may browse,
bookmark and execute published prompts it can see. Favorites are always scoped to the caller's identity.

Admin (/api/admin/prompts): catalogue management. Authors (admin, sme) create and edit; an sme edits only drafts it owns
and submits them for publication; publishing, unpublishing, archiving and reactivating need admin or approver; featured
configuration, settings and organisation-wide analytics need admin. Every change is written to the Studio audit trail.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from secforce_shared.core.db import get_db
from secforce_shared.models import Conversation, Prompt, PromptFavorite, PromptUsage
from secforce_shared.prompts import service as svc
from secforce_shared import settings_service
from secforce_shared.studio.identity import Actor, current_actor

router = APIRouter(prefix="/api/prompts", tags=["prompts"])


def _fail(e: svc.PromptError):
    raise HTTPException(e.status, {"message": str(e), "errors": e.errors} if e.errors else str(e))


def _settings(db: Session) -> dict[str, Any]:
    return settings_service.get_section(db, "prompts")


# ============================================================================= user-facing
def _visible(db: Session, prompt_id: str, who: Actor) -> Prompt:
    p = db.scalar(svc.visible_to(select(Prompt).where(Prompt.id == prompt_id), who))
    if p is None:
        raise HTTPException(404, "Prompt not found or not published")
    return p


@router.get("/featured")
def featured(db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    cfg = _settings(db)
    limit = max(1, min(int(cfg.get("featured_limit") or 6), 24))
    rows = list(db.scalars(svc.visible_to(select(Prompt).where(Prompt.is_featured.is_(True)), who)
                           .order_by(Prompt.featured_order, Prompt.title).limit(limit)))
    favs = svc.favorite_ids(db, who.user, [p.id for p in rows])
    labels = svc.domain_labels(db)
    return {"items": [svc.to_dict(p, favorite=p.id in favs, labels=labels) for p in rows], "limit": limit,
            "default_tab": cfg.get("default_tab") or "featured"}


@router.get("/library")
def library(q: str | None = None, domain: str | None = None, category: str | None = None, execution_type: str | None = None,
            sort: Literal["recent", "alpha", "popular"] = "recent", page: int = Query(1, ge=1), page_size: int = Query(12, ge=1, le=100),
            db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    stmt = svc.apply_filters(svc.apply_search(svc.visible_to(select(Prompt), who), q), domain=domain, category=category,
                             execution_type=execution_type)
    return svc.page(db, stmt, sort=sort, page_no=page, page_size=page_size, who=who)


@router.get("/search")
def search(q: str = "", domain: str | None = None, category: str | None = None, execution_type: str | None = None,
           sort: Literal["recent", "alpha", "popular"] = "recent", page: int = Query(1, ge=1), page_size: int = Query(12, ge=1, le=100),
           db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    return library(q, domain, category, execution_type, sort, page, page_size, db, who)


@router.get("/favorites")
def favorites(q: str | None = None, domain: str | None = None, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    stmt = (svc.visible_to(select(Prompt), who).join(PromptFavorite, and_(PromptFavorite.prompt_id == Prompt.id, PromptFavorite.user_id == who.user))
            .order_by(PromptFavorite.created_at.desc()))
    stmt = svc.apply_filters(svc.apply_search(stmt, q), domain=domain)
    labels = svc.domain_labels(db)
    return {"items": [svc.to_dict(p, favorite=True, labels=labels) for p in db.scalars(stmt)]}


@router.post("/{prompt_id}/favorite", status_code=201)
def add_favorite(prompt_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    _visible(db, prompt_id, who)
    exists = db.scalar(select(PromptFavorite).where(PromptFavorite.user_id == who.user, PromptFavorite.prompt_id == prompt_id))
    if not exists:
        db.add(PromptFavorite(user_id=who.user, prompt_id=prompt_id))
        try:
            db.commit()
        except IntegrityError:  # a concurrent request bookmarked it first: same end state
            db.rollback()
    return {"prompt_id": prompt_id, "is_favorite": True}


@router.delete("/{prompt_id}/favorite")
def remove_favorite(prompt_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    fav = db.scalar(select(PromptFavorite).where(PromptFavorite.user_id == who.user, PromptFavorite.prompt_id == prompt_id))
    if fav:
        db.delete(fav)
        db.commit()
    return {"prompt_id": prompt_id, "is_favorite": False}


@router.get("/domains")
def domains(db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Domains that have at least one visible prompt, labelled from the domain registry."""
    labels = svc.domain_labels(db)
    rows = db.execute(svc.visible_to(select(Prompt.domain, func.count()), who).group_by(Prompt.domain)).all()
    order = list(labels)
    return sorted([{"key": k, "label": labels.get(k, k.replace("_", " ").title()), "count": n} for k, n in rows],
                  key=lambda d: order.index(d["key"]) if d["key"] in order else 99)


@router.get("/categories")
def categories(domain: str | None = None, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    stmt = svc.apply_filters(svc.visible_to(select(Prompt.category, func.count()), who), domain=domain).group_by(Prompt.category)
    return sorted([{"key": c, "label": c, "count": n} for c, n in db.execute(stmt).all()], key=lambda d: d["label"].lower())


@router.get("/execution-types")
def execution_types():
    return [{"key": k, "label": v} for k, v in svc.EXECUTION_TYPES.items()]


@router.get("/{prompt_id}")
def get_prompt(prompt_id: str, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    p = _visible(db, prompt_id, who)
    return svc.to_dict(p, favorite=bool(svc.favorite_ids(db, who.user, [p.id])), labels=svc.domain_labels(db))


class ResolveIn(BaseModel):
    variables: dict[str, Any] = {}


@router.post("/{prompt_id}/resolve")
def resolve_prompt(prompt_id: str, body: ResolveIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Preview the text a prompt will send with the given inputs (validates them; runs nothing)."""
    p = _visible(db, prompt_id, who)
    try:
        text, used = svc.resolve(p, body.variables)
    except svc.PromptError as e:
        _fail(e)
    return {"text": text, "variables": used, "version": p.version}


class ExecuteIn(BaseModel):
    conversation_id: str | None = None
    variables: dict[str, Any] = {}
    domain: str | None = None  # the chat's domain selector; "all" lets the agent detect it


@router.post("/{prompt_id}/execute")
def execute(prompt_id: str, body: ExecuteIn, db: Session = Depends(get_db), who: Actor = Depends(current_actor)):
    """Start (or continue) a conversation with this prompt.

    Resolves the prompt's variables and hands the text to the normal chat turn, so the agent interprets, classifies,
    resolves the ontology, selects capabilities, metrics and playbooks, applies policy and plans exactly as for a typed
    question. Records a usage row (prompt version, user, conversation, investigation, outcome) for analytics.
    """
    from chat_api.routers.agent import chat_turn

    p = _visible(db, prompt_id, who)
    try:
        text, used = svc.resolve(p, body.variables)
    except svc.PromptError as e:
        _fail(e)
    if body.conversation_id:
        conv = db.get(Conversation, body.conversation_id)
        if not conv:
            raise HTTPException(404, "Conversation not found")
    else:
        conv = Conversation(title="New conversation", domain_hint=None if p.domain == svc.CROSS_DOMAIN else p.domain)
        db.add(conv)
        db.flush()
    usage = PromptUsage(prompt_id=p.id, prompt_version=p.version, user_id=who.user, conversation_id=conv.id, domain=p.domain, outcome="running")
    db.add(usage)
    db.commit()
    ref = {"id": p.id, "key": p.key, "title": p.title, "version": p.version, "usage_id": usage.id}
    usage_id = usage.id

    def finish(s: Session, result: dict[str, Any] | None) -> None:
        u = s.get(PromptUsage, usage_id)
        if u is not None:
            u.investigation_id = (result or {}).get("investigation_id")
            u.outcome = (result or {}).get("status") or "error"

    return chat_turn(db, conv.id, text, body.domain, who, user_meta={"prompt": ref}, lookback_days=svc.lookback_days(p.default_time_window),
                     prelude=[("prompt", {**ref, "conversation_id": conv.id, "text": text, "variables": list(used)})], on_finish=finish)
