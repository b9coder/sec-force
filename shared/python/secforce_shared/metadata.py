"""Metadata access: where definitions managed in the Admin UI are read from.

Metadata is everything an SME manages in the Admin portal: domains, registered data tables, the ontology (entities,
attributes, relationships and their implementations), catalog capabilities and playbooks, Agent Intelligence Studio
registry items (glossary terms, metrics, approved queries, policies, output schemas, evaluation cases ...) and the
non-secret application settings.

* The admin API owns these tables and reads them from the database (`DbMetadata`). It serves them to other services
  at `/internal/metadata/v1/...` in the wire format defined here (`to_wire`).
* The agent service never reads these tables. Its database session carries a `metadata_source` (an HTTP client of the
  admin API) and every metadata read in shared code (`registry.published`, `settings_service.get_section`,
  `OntologyService`, the SQL allowlist ...) is routed to that source instead of the database. `MetadataGuard` makes a
  direct read of a metadata table from such a session fail loudly.

Wire objects (`MetaObj`) have the same attribute names as the ORM rows, so code written against the ORM keeps working.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Protocol

from sqlalchemy import inspect as sa_inspect

# Tables owned by the admin API. The agent service reads them only through the metadata API.
METADATA_TABLES = frozenset({
    "domains", "data_tables", "ontology_entities", "ontology_attributes", "ontology_relationships", "relationship_implementations",
    "capabilities", "capability_versions", "playbooks", "playbook_versions", "studio_artifacts", "app_settings",
    "prompts", "prompt_versions",
})

# One-to-many children serialised with their parent.
CHILDREN = {"ontology_entities": ("attributes",), "ontology_relationships": ("implementations",)}


class MetadataSource(Protocol):
    """What the agent needs to read. `DbMetadata` and the agent's `AdminApiMetadata` both implement it."""

    def domains(self) -> list[Any]: ...
    def data_tables(self) -> list[Any]: ...
    def ontology_entities(self) -> list[Any]: ...
    def ontology_relationships(self) -> list[Any]: ...
    def capabilities(self) -> list[Any]: ...
    def playbooks(self) -> list[Any]: ...
    def artifacts(self, kind: str, *, status: str | None = "published") -> list[Any]: ...
    def artifact_version(self, kind: str, key: str, version: int) -> Any | None: ...
    def settings(self) -> dict[str, dict[str, Any]]: ...


def source_of(db: Any) -> MetadataSource | None:
    """The metadata source a session routes reads to, or None to read the database."""
    return getattr(db, "metadata_source", None)


# ----------------------------------------------------------------------------- wire format
def _value(v: Any) -> Any:
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def to_wire(row: Any) -> dict[str, Any]:
    """Every column of an ORM row (dates as ISO strings) plus its known child collections."""
    mapper = sa_inspect(row).mapper
    out = {c.key: _value(getattr(row, c.key)) for c in mapper.column_attrs}
    for child in CHILDREN.get(mapper.local_table.name, ()):
        out[child] = [to_wire(x) for x in getattr(row, child)]
    return out


def _parse(k: str, v: Any) -> Any:
    if isinstance(v, str) and (k.endswith("_at") or k == "at") and len(v) >= 19:
        try:
            return datetime.fromisoformat(v)
        except ValueError:
            return v
    return v


class MetaObj:
    """Read-only attribute view of a wire dict. Child collections become lists of MetaObj; JSON columns stay dicts/lists."""

    __slots__ = ("_d",)

    def __init__(self, d: dict[str, Any], children: tuple[str, ...] = ("attributes", "implementations")) -> None:
        d = {k: _parse(k, v) for k, v in d.items()}
        for c in children:
            if c in d and isinstance(d[c], list):
                d[c] = [MetaObj(x, ()) if isinstance(x, dict) else x for x in d[c]]
        object.__setattr__(self, "_d", d)

    def __getattr__(self, name: str) -> Any:
        try:
            return self._d[name]
        except KeyError:
            raise AttributeError(name) from None

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError(f"metadata object is read-only (tried to set '{name}'); change it through the admin API")

    def __repr__(self) -> str:
        key = self._d.get("key") or self._d.get("id")
        return f"<MetaObj {key!r}>"

    def to_dict(self) -> dict[str, Any]:
        return dict(self._d)


# ----------------------------------------------------------------------------- database implementation (admin API)
class DbMetadata:
    """Reads metadata from the database. Used by the admin API to serve the metadata API."""

    def __init__(self, db: Any) -> None:
        self.db = db

    def _all(self, model: Any, *order: Any) -> list[Any]:
        from sqlalchemy import select

        return list(self.db.scalars(select(model).order_by(*order)))

    def domains(self) -> list[Any]:
        from secforce_shared.models import Domain

        return self._all(Domain, Domain.key)

    def data_tables(self) -> list[Any]:
        from secforce_shared.models import DataTable

        return self._all(DataTable, DataTable.table_name)

    def ontology_entities(self) -> list[Any]:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload

        from secforce_shared.models import OntologyEntity

        return list(self.db.scalars(select(OntologyEntity).options(selectinload(OntologyEntity.attributes))
                                    .order_by(OntologyEntity.domain, OntologyEntity.name)))

    def ontology_relationships(self) -> list[Any]:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload

        from secforce_shared.models import OntologyRelationship

        return list(self.db.scalars(select(OntologyRelationship).options(selectinload(OntologyRelationship.implementations))
                                    .order_by(OntologyRelationship.domain, OntologyRelationship.name)))

    def capabilities(self) -> list[Any]:
        from secforce_shared.models import Capability

        return self._all(Capability, Capability.id)

    def playbooks(self) -> list[Any]:
        from secforce_shared.models import Playbook

        return self._all(Playbook, Playbook.key)

    def artifacts(self, kind: str, *, status: str | None = "published") -> list[Any]:
        from sqlalchemy import select

        from secforce_shared.models import StudioArtifact

        q = select(StudioArtifact).where(StudioArtifact.kind == kind)
        if status:
            q = q.where(StudioArtifact.status == status)
        return list(self.db.scalars(q.order_by(StudioArtifact.key, StudioArtifact.version.desc())))

    def artifact_version(self, kind: str, key: str, version: int) -> Any | None:
        from sqlalchemy import select

        from secforce_shared.models import StudioArtifact

        return self.db.scalar(select(StudioArtifact).where(StudioArtifact.kind == kind, StudioArtifact.key == key,
                                                           StudioArtifact.version == version))

    def settings(self) -> dict[str, dict[str, Any]]:
        from secforce_shared import settings_service

        return settings_service.get_all(self.db)


# ----------------------------------------------------------------------------- guard (agent service)
class MetadataReadError(RuntimeError):
    pass


def install_guard(session_class: Any) -> None:
    """Make ORM SELECTs of metadata tables from sessions of `session_class` raise: metadata must come from the source."""
    from sqlalchemy import event

    @event.listens_for(session_class, "do_orm_execute")
    def _guard(state):  # pragma: no cover - exercised by the agent test-suite
        if not state.is_select:
            return
        tables = {t.name for m in state.all_mappers for t in m.tables}
        hit = tables & METADATA_TABLES
        if hit:
            raise MetadataReadError(f"The agent service read metadata table(s) {sorted(hit)} directly; "
                                    "use the session's metadata_source (admin metadata API) instead")
