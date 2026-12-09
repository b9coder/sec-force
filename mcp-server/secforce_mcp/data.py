"""The data operations behind the MCP tools and the internal REST API. Each opens its own database session.

Metadata (ontology, policies, metric definitions, settings) and data (the secdata schema, through the read-only analytics
connection of the governed QueryExecutor) are both read from the database. The query engine is shared code
(secforce_shared.datasets); this service is where it is offered.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from secforce_shared import settings_service
from secforce_shared.core.db import SessionLocal
from secforce_shared.data_access.asof import get_as_of
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.datasets import catalog
from secforce_shared.datasets import query as dq
from secforce_shared.datasets import sql as last_resort
from secforce_shared.ontology.service import OntologyService
from secforce_shared.serialize import safe
from secforce_shared.studio import policies


class Refused(ValueError):
    """The request does not fit the data or the policy; the message says why (HTTP 400, or a tool error)."""


class NotFound(LookupError):
    pass


@contextmanager
def _session() -> Iterator[Any]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _executor(db: Any, max_queries: int = 40) -> QueryExecutor:
    limits = settings_service.get_section(db, "limits")
    return QueryExecutor(db, max_rows=int(limits.get("max_rows_per_query", 5000)), timeout_ms=int(limits.get("statement_timeout_ms", 15000)),
                         max_queries=max_queries)


def _policy(db: Any, role: str | None) -> dict[str, Any]:
    return policies.effective_policy(db, role=role)


def datasets(role: str | None, detail: bool = False) -> list[dict[str, Any]]:
    with _session() as db:
        onto, pol = OntologyService(db), _policy(db, role)
        sets = catalog.list_datasets(onto, pol)
        return safe([catalog.describe(onto, pol, d["dataset"]) for d in sets] if detail else sets)


def describe_dataset(key: str, role: str | None, values: bool = True) -> dict[str, Any]:
    with _session() as db:
        try:
            return safe(catalog.describe(OntologyService(db), _policy(db, role), key, _executor(db, 5) if values else None))
        except LookupError as e:
            raise NotFound(str(e)) from None


def query_dataset(key: str, request: dict[str, Any], role: str | None) -> dict[str, Any]:
    with _session() as db:
        ex = _executor(db)
        try:
            return safe(dq.run(OntologyService(db), ex, {**request, "dataset": key}, policy=_policy(db, role), as_of=get_as_of(ex)))
        except dq.DatasetQueryError as e:
            raise Refused(str(e)) from None


def metrics(domain: str | None = None) -> list[dict[str, Any]]:
    from secforce_shared.studio import registry

    with _session() as db:
        return safe([{"metric": a.key, "name": a.name, "domain": a.domain, "unit": (a.spec or {}).get("unit"),
                      "definition": (a.spec or {}).get("definition") or a.description}
                     for a in registry.published_all(db, "metric", domain)])


def describe_metric(key: str) -> dict[str, Any]:
    from secforce_shared.studio import registry
    from secforce_shared.studio.metric_service import describe

    with _session() as db:
        art = registry.published(db, "metric", key)
        if art is None:
            raise NotFound(f"metric '{key}' has no published version")
        return safe({"key": art.key, "version": art.version, "name": art.name, "definition": (art.spec or {}).get("definition"),
                     "unit": (art.spec or {}).get("unit"), **describe(art.spec or {})})


def retrieve_metric(request: dict[str, Any]) -> dict[str, Any]:
    from secforce_shared.studio.metric_service import retrieve
    from secforce_shared.studio.metrics import MetricError

    with _session() as db:
        try:
            return safe(retrieve(db, _executor(db, 20), {k: v for k, v in request.items() if k != "spec"}))
        except MetricError as e:
            raise Refused(str(e)) from None


def run_sql(sql: str, reason: str, role: str | None, caller: str = "mcp") -> dict[str, Any]:
    with _session() as db:
        try:
            return safe(last_resort.run(OntologyService(db), _executor(db, 3), _policy(db, role), sql, reason, caller=caller[:40]))
        except last_resort.SQLRefused as e:
            raise Refused(str(e)) from None


def ping() -> int:
    with _session() as db:
        return len(OntologyService(db).entities())


# ----------------------------------------------------------------------------- ontology (read-only)
def _explore(fn, role: str | None, *args: Any, executor: bool = False, **kw: Any) -> dict[str, Any]:
    from secforce_shared.datasets import explore

    with _session() as db:
        onto, pol = OntologyService(db), _policy(db, role)
        try:
            if executor:
                return safe(fn(onto, _executor(db), pol, *args, **kw))
            return safe(fn(onto, pol, *args, **kw))
        except explore.ExploreError as e:
            raise Refused(str(e)) from None


def list_relationships(role: str | None, dataset: str | None = None, relationship: str | None = None) -> dict[str, Any]:
    from secforce_shared.datasets import explore

    return _explore(explore.relationships, role, dataset, relationship)


def find_path(role: str | None, source: str, target: str, max_hops: int | None = None) -> dict[str, Any]:
    from secforce_shared.datasets import explore

    return _explore(explore.paths, role, source, target, int(max_hops or 3))


def resolve_terms(role: str | None, text: str) -> dict[str, Any]:
    from secforce_shared.datasets import explore

    with _session() as db:
        try:
            return safe(explore.resolve_terms(db, OntologyService(db), _policy(db, role), text))
        except explore.ExploreError as e:
            raise Refused(str(e)) from None


def find_records(role: str | None, text: str, datasets: list[str] | None = None, limit: int | None = None) -> dict[str, Any]:
    from secforce_shared.datasets import explore

    return _explore(explore.find_records, role, text, datasets or None, int(limit or 20), executor=True)


def related_records(role: str | None, request: dict[str, Any]) -> dict[str, Any]:
    from secforce_shared.datasets import explore

    with _session() as db:
        ex = _executor(db)
        try:
            return safe(explore.related_records(OntologyService(db), ex, _policy(db, role), request, as_of=get_as_of(ex)))
        except explore.ExploreError as e:
            raise Refused(str(e)) from None
