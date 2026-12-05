"""Caller identity for governance actions.

SecForce has no authentication layer yet (see docs). Until one exists, the caller's user and role come from the
X-SecForce-User / X-SecForce-Role headers, falling back to Settings > governance defaults. Every governance action is
attributed to this identity in the audit trail, and role checks below gate who may author, approve and publish.
A real deployment must put an authenticating proxy in front that sets (and strips client-supplied) headers.
"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from secforce_shared.core.db import get_db

ROLES = ("admin", "sme", "approver", "analyst", "contractor")
AUTHOR_ROLES = {"admin", "sme"}
APPROVER_ROLES = {"admin", "approver"}


@dataclass
class Actor:
    user: str
    role: str

    def can_author(self) -> bool:
        return self.role in AUTHOR_ROLES

    def can_approve(self) -> bool:
        return self.role in APPROVER_ROLES


def current_actor(x_secforce_user: str | None = Header(default=None), x_secforce_role: str | None = Header(default=None),
                  db: Session = Depends(get_db)) -> Actor:
    from secforce_shared import settings_service

    gov = settings_service.get_section(db, "governance")
    role = (x_secforce_role or gov.get("default_role") or "analyst").strip().lower()
    if role not in ROLES:
        raise HTTPException(400, f"Unknown role '{role}'. Known roles: {', '.join(ROLES)}")
    return Actor(user=(x_secforce_user or gov.get("default_user") or "anonymous").strip()[:120], role=role)


def require_author(who: Actor) -> None:
    if not who.can_author():
        raise HTTPException(403, f"Role '{who.role}' cannot create or edit governed definitions (needs admin or sme)")


def require_approver(who: Actor) -> None:
    if not who.can_approve():
        raise HTTPException(403, f"Role '{who.role}' cannot approve or publish (needs admin or approver)")
