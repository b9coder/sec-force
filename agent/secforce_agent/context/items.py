"""Security context definitions as the agent sees them (published, effective versions from the metadata API)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from secforce_shared import security_context as sc


@dataclass
class ContextItem:
    key: str
    version: int
    name: str
    domain: str | None
    description: str
    spec: dict[str, Any]
    status: str = "published"
    owner: str = ""
    effective_from: date | None = None
    effective_to: date | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_artifact(cls, a: Any) -> "ContextItem":
        g = (lambda k, d=None: a.get(k, d)) if isinstance(a, dict) else (lambda k, d=None: getattr(a, k, d))
        return cls(key=g("key"), version=int(g("version") or 1), name=g("name") or g("key"), domain=g("domain"),
                   description=g("description") or "", spec=dict(g("spec") or {}), status=g("status") or "published", owner=g("owner") or "",
                   effective_from=sc.parse_date(g("effective_from")), effective_to=sc.parse_date(g("effective_to")))

    # ------------------------------------------------------------------ spec accessors
    @property
    def category(self) -> str:
        return self.spec.get("category") or ""

    @property
    def category_label(self) -> str:
        return sc.CATEGORIES.get(self.category, self.category)

    @property
    def entity(self) -> str | None:
        return (self.spec.get("applies_to") or {}).get("entity")

    @property
    def label(self) -> str | None:
        return (self.spec.get("classification") or {}).get("label")

    @property
    def term(self) -> str:
        return (self.spec.get("classification") or {}).get("term") or self.name

    @property
    def effect(self) -> dict[str, Any]:
        return self.spec.get("effect") or {}

    @property
    def action(self) -> str | None:
        return self.effect.get("action")

    @property
    def conditions(self) -> dict[str, Any] | None:
        return self.spec.get("conditions") or None

    @property
    def ref(self) -> str:
        return f"{self.name} v{self.version}"

    def brief(self) -> dict[str, Any]:
        """What an answer cites: enough to identify the exact version used."""
        return {"key": self.key, "name": self.name, "version": self.version, "category": self.category, "category_label": self.category_label,
                "domain": self.domain, "entity": self.entity, "classification": self.label, "definition": self.spec.get("definition", ""),
                "conditions_text": sc.describe_rule(self.conditions) if self.conditions else None, "effect": self.action,
                "sample": bool(self.spec.get("sample")), "source": self.spec.get("source"), "owner": self.owner,
                "effective_from": self.effective_from.isoformat() if self.effective_from else None,
                "effective_to": self.effective_to.isoformat() if self.effective_to else None}


def published_items(db, on: date | None = None) -> list[ContextItem]:
    """Published security context whose effective window contains `on` (today). Drafts, items in review, approved
    but unpublished, superseded and retired versions are never returned (the metadata API serves published only)."""
    from secforce_agent.metadata import meta

    out = []
    for a in meta(db).artifacts(sc.KIND):
        if getattr(a, "status", "published") != "published" or not sc.is_effective(a, on):
            continue
        out.append(ContextItem.from_artifact(a))
    return out
