"""Glossary matching: the published glossary terms a text mentions, by name or synonym (plural-insensitive).

Used by the agent's planner (agents/planning) and by the data service's resolve_terms tool.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from secforce_shared.models import StudioArtifact
from secforce_shared.studio import registry


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", (t or "").lower())).strip()


def _variants(phrase: str) -> set[str]:
    p = _norm(phrase)
    out = {p}
    if p.endswith("ies"):
        out.add(p[:-3] + "y")
    elif p.endswith("s"):
        out.add(p[:-1])
    else:
        out.add(p + "s")
    return {x for x in out if x}


def _contains(text: str, phrase: str) -> bool:
    t = f" {_norm(text)} "
    return any(f" {v} " in t for v in _variants(phrase))


def resolve_terms(db: Session, text: str, extra: list[StudioArtifact] | None = None) -> list[dict[str, Any]]:
    """Published glossary terms mentioned in the text (by name or synonym), most specific first."""
    terms = {a.key: a for a in registry.published_all(db, "glossary_term")}
    for a in extra or []:
        terms[a.key] = a
    hits = []
    for a in terms.values():
        spec = a.spec or {}
        names = [a.name, *(spec.get("synonyms") or [])]
        matched = [n for n in names if n and _contains(text, re.sub(r"\(.*?\)", "", n))]
        if matched:
            hits.append({"key": a.key, "name": a.name, "version": a.version, "definition": spec.get("definition", ""), "matched": max(matched, key=len),
                         "related_metrics": spec.get("related_metrics") or [], "related_entities": spec.get("related_entities") or [],
                         "domain": a.domain, "context": spec.get("context", "")})
    return sorted(hits, key=lambda h: -len(h["matched"]))
