"""The agent's view of metadata: everything managed in the Admin UI, read from the admin API.

`AdminApiMetadata` implements `secforce_shared.metadata.MetadataSource` over HTTP (`/internal/metadata/v1/...` on the
admin API) with a short time-based cache, so one investigation does not refetch the ontology for every node.
`AgentSession` is the agent's database session: it carries the source, and reading a metadata table through it
directly raises (see `secforce_shared.metadata.install_guard`). The agent's own tables (investigations, plans,
insights, sandbox executions, gaps, observations, audit events) are read and written as usual.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

import httpx
from sqlalchemy.orm import Session, sessionmaker

from secforce_shared.core.config import get_settings
from secforce_shared.metadata import MetaObj, install_guard

PREFIX = "/internal/metadata/v1"


class MetadataUnavailable(RuntimeError):
    pass


class AdminApiMetadata:
    def __init__(self, base_url: str | None = None, *, token: str | None = None, ttl: float | None = None,
                 client: httpx.Client | None = None) -> None:
        s = get_settings()
        self.ttl = s.metadata_cache_seconds if ttl is None else ttl
        headers = {"X-Internal-Token": token if token is not None else s.internal_api_token}
        self.client = client or httpx.Client(base_url=base_url or s.admin_api_url, timeout=20.0, headers=headers)
        if client is not None:
            self.client.headers.update(headers)
        self._cache: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ transport
    def _get(self, path: str, convert: Callable[[Any], Any]) -> Any:
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(path)
            if hit and now - hit[0] <= self.ttl:
                return hit[1]
        try:
            r = self.client.get(PREFIX + path)
        except httpx.HTTPError as e:
            raise MetadataUnavailable(f"admin metadata API unreachable: {type(e).__name__}: {e}") from e
        if r.status_code == 404:
            value = convert(None)
        elif r.status_code >= 400:
            raise MetadataUnavailable(f"admin metadata API {path} returned {r.status_code}: {r.text[:200]}")
        else:
            value = convert(r.json())
        with self._lock:
            self._cache[path] = (now, value)
        return value

    def invalidate(self) -> None:
        with self._lock:
            self._cache.clear()

    @staticmethod
    def _objs(data: Any) -> list[MetaObj]:
        return [MetaObj(x) for x in data or []]

    # ------------------------------------------------------------------ MetadataSource
    def domains(self) -> list[MetaObj]:
        return self._get("/domains", self._objs)

    def data_tables(self) -> list[MetaObj]:
        return self._get("/data-tables", self._objs)

    def ontology_entities(self) -> list[MetaObj]:
        return self._get("/ontology/entities", self._objs)

    def ontology_relationships(self) -> list[MetaObj]:
        return self._get("/ontology/relationships", self._objs)

    def capabilities(self) -> list[MetaObj]:
        return self._get("/capabilities", self._objs)

    def playbooks(self) -> list[MetaObj]:
        return self._get("/playbooks", self._objs)

    def artifacts(self, kind: str, *, status: str | None = "published") -> list[MetaObj]:
        return self._get(f"/registry/{kind}?status={status or 'all'}", self._objs)

    def artifact_version(self, kind: str, key: str, version: int) -> MetaObj | None:
        return self._get(f"/registry/{kind}/{key}/versions/{int(version)}", lambda d: MetaObj(d) if d else None)

    def settings(self) -> dict[str, dict[str, Any]]:
        return self._get("/settings", lambda d: d or {})

    # ------------------------------------------------------------------ conveniences used by agent code
    def enabled_domains(self) -> list[MetaObj]:
        return [d for d in self.domains() if d.enabled]

    def domain(self, key: str) -> MetaObj | None:
        return next((d for d in self.domains() if d.key == key), None)

    def capability(self, cap_id: str | None) -> MetaObj | None:
        return next((c for c in self.capabilities() if c.id == cap_id), None) if cap_id else None

    def active_capabilities(self) -> list[MetaObj]:
        return [c for c in self.capabilities() if c.status == "active"]

    def playbook(self, key: str | None) -> MetaObj | None:
        return next((p for p in self.playbooks() if p.key == key), None) if key else None


class AgentSession(Session):
    """Database session of the agent service. `metadata_source` routes metadata reads to the admin API."""

    metadata_source: Any = None


install_guard(AgentSession)

_source: AdminApiMetadata | None = None


def get_source() -> AdminApiMetadata:
    global _source
    if _source is None:
        _source = AdminApiMetadata()
    return _source


def set_source(source: Any) -> None:
    """Replace the metadata source (tests point it at an in-process admin API)."""
    global _source
    _source = source
    AgentSession.metadata_source = source


def meta(db: Any) -> AdminApiMetadata:
    """The metadata source of an agent session."""
    src = getattr(db, "metadata_source", None)
    if src is None:
        raise RuntimeError("Agent code needs an AgentSession (metadata comes from the admin API, not the database)")
    return src


def session_factory() -> sessionmaker:
    from secforce_shared.core.db import engine

    if AgentSession.metadata_source is None:
        AgentSession.metadata_source = get_source()
    return sessionmaker(bind=engine, class_=AgentSession, autoflush=False, expire_on_commit=False)


_factory: sessionmaker | None = None


def AgentSessionLocal() -> AgentSession:  # noqa: N802 - mirrors SessionLocal
    global _factory
    if _factory is None:
        _factory = session_factory()
    return _factory()
