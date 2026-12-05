"""Internal metadata API: everything managed in the Admin UI, read-only, for the agent service.

Wire format: every column of the row (dates as ISO strings), ontology entities with their `attributes`, relationships
with their `implementations` (see `secforce_shared.metadata.to_wire`). The agent caches responses for a few seconds.
Protected by the shared X-Internal-Token when INTERNAL_API_TOKEN is set.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from secforce_shared.core.config import get_settings
from secforce_shared.core.db import get_db
from secforce_shared.metadata import DbMetadata, to_wire
from secforce_shared.studio import registry


def require_internal(x_internal_token: str | None = Header(default=None)) -> None:
    token = get_settings().internal_api_token
    if token and x_internal_token != token:
        raise HTTPException(401, "missing or invalid X-Internal-Token")


router = APIRouter(prefix="/internal/metadata/v1", tags=["internal: metadata"], dependencies=[Depends(require_internal)])


def _rows(rows: list[Any]) -> list[dict[str, Any]]:
    return [to_wire(r) for r in rows]


@router.get("/domains")
def domains(db: Session = Depends(get_db)):
    return _rows(DbMetadata(db).domains())


@router.get("/data-tables")
def data_tables(db: Session = Depends(get_db)):
    return _rows(DbMetadata(db).data_tables())


@router.get("/ontology/entities")
def ontology_entities(db: Session = Depends(get_db)):
    return _rows(DbMetadata(db).ontology_entities())


@router.get("/ontology/relationships")
def ontology_relationships(db: Session = Depends(get_db)):
    return _rows(DbMetadata(db).ontology_relationships())


@router.get("/capabilities")
def capabilities(db: Session = Depends(get_db)):
    return _rows(DbMetadata(db).capabilities())


@router.get("/playbooks")
def playbooks(db: Session = Depends(get_db)):
    return _rows(DbMetadata(db).playbooks())


@router.get("/registry/{kind}")
def registry_items(kind: str, status: str = "published", db: Session = Depends(get_db)):
    """Registry items of one kind: published versions (default) or every version (`status=all`), newest version first."""
    if kind not in registry.KINDS:
        raise HTTPException(404, f"Unknown registry kind '{kind}'")
    return _rows(DbMetadata(db).artifacts(kind, status=None if status == "all" else status))


@router.get("/registry/{kind}/{key}/versions/{version}")
def registry_version(kind: str, key: str, version: int, db: Session = Depends(get_db)):
    a = DbMetadata(db).artifact_version(kind, key, version)
    if a is None:
        raise HTTPException(404, f"{kind} '{key}' v{version} not found")
    return to_wire(a)


@router.get("/settings")
def settings(db: Session = Depends(get_db)):
    """Non-secret settings sections (LLM provider choice, limits, agent behaviour ...). Secrets stay in each service's env."""
    return DbMetadata(db).settings()
