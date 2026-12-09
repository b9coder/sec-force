"""The data operations behind the MCP tools and the internal REST API. Each opens its own database session.

Metadata (ontology, policies, metric definitions, settings) and data (the secdata schema, through the read-only analytics
connection of the governed QueryExecutor) are both read from the database. The query engine (secforce_mcp.engine) lives
in this project. The agent has no analytics connection: every query it runs comes here (execute_sql).
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from secforce_shared import settings_service
from secforce_shared.core.db import SessionLocal
from secforce_shared.data_access.asof import get_as_of
from secforce_shared.data_access.executor import QueryExecutor
from secforce_mcp.engine import catalog
from secforce_mcp.engine import query as dq
from secforce_mcp.engine import sql as last_resort
from secforce_shared.ontology.service import OntologyService
from secforce_shared.serialize import safe
from secforce_shared.studio import policies


class Refused(ValueError):
    """The request does not fit the data or the policy; the message says why (HTTP 400, or a tool error).

    kind: "permission" (the policy forbids it), "lookup" (something named does not exist) or None."""

    def __init__(self, message: str, kind: str | None = None) -> None:
        super().__init__(message)
        self.kind = kind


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
    from secforce_mcp.engine import explore

    with _session() as db:
        onto, pol = OntologyService(db), _policy(db, role)
        try:
            if executor:
                return safe(fn(onto, _executor(db), pol, *args, **kw))
            return safe(fn(onto, pol, *args, **kw))
        except explore.ExploreError as e:
            raise Refused(str(e)) from None


def list_relationships(role: str | None, dataset: str | None = None, relationship: str | None = None) -> dict[str, Any]:
    from secforce_mcp.engine import explore

    return _explore(explore.relationships, role, dataset, relationship)


def find_path(role: str | None, source: str, target: str, max_hops: int | None = None) -> dict[str, Any]:
    from secforce_mcp.engine import explore

    return _explore(explore.paths, role, source, target, int(max_hops or 3))


def resolve_terms(role: str | None, text: str) -> dict[str, Any]:
    from secforce_mcp.engine import explore

    with _session() as db:
        try:
            return safe(explore.resolve_terms(db, OntologyService(db), _policy(db, role), text))
        except explore.ExploreError as e:
            raise Refused(str(e)) from None


def find_records(role: str | None, text: str, datasets: list[str] | None = None, limit: int | None = None) -> dict[str, Any]:
    from secforce_mcp.engine import explore

    return _explore(explore.find_records, role, text, datasets or None, int(limit or 20), executor=True)


def related_records(role: str | None, request: dict[str, Any]) -> dict[str, Any]:
    from secforce_mcp.engine import explore

    with _session() as db:
        ex = _executor(db)
        try:
            return safe(explore.related_records(OntologyService(db), ex, _policy(db, role), request, as_of=get_as_of(ex)))
        except explore.ExploreError as e:
            raise Refused(str(e)) from None


# ----------------------------------------------------------------------------- record selection (the agent's data requests and drill-downs)
def _as_of(ex: QueryExecutor, v: Any):
    from datetime import date

    if v:
        try:
            return date.fromisoformat(str(v)[:10])
        except ValueError:
            raise Refused(f"as_of is not a date: {v!r}") from None
    return get_as_of(ex)


def _narrowed(db: Any, role: str | None, narrow: dict[str, Any] | None) -> dict[str, Any]:
    """The role's policy, narrowed by the caller's (its domain and capability policies): a caller can restrict, never widen."""
    rules = {k: v for k, v in (narrow or {}).items() if k in policies.BASELINE}
    return policies._merge(_policy(db, role), rules)


def select_records(role: str | None, body: dict[str, Any]) -> dict[str, Any]:
    """Run a record selection spec (target, anchor, segments, filters, where, conditions, exclude_ids): the records, the SQL that
    selected them, the relationship hops followed, and every query run (for the caller's evidence trail)."""
    from secforce_mcp.engine import selection

    spec = body.get("spec")
    if not isinstance(spec, dict) or not spec.get("target"):
        raise Refused("`spec` with a `target` is required")
    with _session() as db:
        ex, onto = _executor(db), OntologyService(db)
        pol = _narrowed(db, role, body.get("policy"))
        as_of = _as_of(ex, body.get("as_of"))
        try:
            sel = selection.select(onto, ex, spec, policy=pol, as_of=as_of)
        except PermissionError as e:
            raise Refused(str(e), "permission") from None
        except (LookupError, KeyError) as e:
            raise Refused(str(e).strip("'\""), "lookup") from None
        t, sql, params = sel["entity"], sel["sql"], sel["params"]
        cap = int(pol.get("max_rows") or 5000)
        if sel["ids"] is not None and not params["ids"]:
            rows, columns, total, truncated = [], [], 0, False
        else:
            res = ex.run(sql, params, purpose=f"Retrieve the requested {t.name} records", max_rows=cap)
            rows, columns, total, truncated = res.rows, res.columns, res.row_count, res.truncated
            if truncated:
                cnt = ex.run(f"SELECT COUNT(*) AS n FROM (\n{sql}\n) AS q", params, purpose=f"Count the requested {t.name} records", max_rows=1)
                total = int(cnt.rows[0]["n"])
        denied = {a.split(".", 1)[1] for a in pol.get("denied_attributes") or [] if "." in a}  # any column of that name, joined ones too
        if denied:
            rows = [{k: ("•••" if k in denied else v) for k, v in r.items()} for r in rows]
        return safe({"entity": t.key, "sql": sql, "params": params, "ids": sel["ids"], "hops": sel["hops"], "segments": sel["segments"],
                     "related": sel["related"], "conditions": sel["conditions"], "added_columns": sel["added_columns"], "rows": rows,
                     "columns": columns, "row_count": total, "returned": len(rows), "truncated": truncated, "row_cap": cap,
                     "as_of": as_of.isoformat() if as_of else None, "queries": ex.log})


def find_anchors(text: str, candidates: dict[str, int]) -> dict[str, Any]:
    """Named records in a question: display names (whole phrase) or ids of the candidate datasets, longest match first."""
    from secforce_mcp.engine import selection

    if not isinstance(candidates, dict):
        raise Refused("`candidates` must map dataset keys to their distance")
    with _session() as db:
        ex = _executor(db)
        found = selection.find_anchors(OntologyService(db), ex, str(text or ""), {str(k): int(v) for k, v in candidates.items()})
        return safe({"anchors": found, "queries": ex.log})


def hop_ids(path: list[dict[str, Any]], ids: list[str]) -> dict[str, Any]:
    """The ids reached from `ids` by following a relationship path ([{relationship, forward}])."""
    from secforce_mcp.engine import selection

    if not isinstance(path, list) or not isinstance(ids, list):
        raise Refused("`path` and `ids` must be lists")
    with _session() as db:
        ex = _executor(db)
        try:
            out, hops = selection._hop_ids(OntologyService(db), ex, path, [str(i) for i in ids])
        except (LookupError, KeyError) as e:
            raise Refused(str(e).strip("'\""), "lookup") from None
        return safe({"ids": out, "hops": hops, "queries": ex.log})


# ----------------------------------------------------------------------------- the agent's governed executor, remote
MAX_EXECUTE_ROWS = 50000
MAX_EXECUTE_TIMEOUT_MS = 120000


def execute_sql(body: dict[str, Any]) -> dict[str, Any]:
    """Validate and run one read-only query for the agent: platform-authored SQL (capability templates, metric definitions,
    relationship implementations, record selections) or SQL the agent generated as its last resort. The same allowlist
    and read-only connection as every other query of this service; the agent no longer has one of its own."""
    from secforce_shared import data_service_client as wire
    from secforce_shared.data_access.sql_validator import SQLValidationError

    sql = str(body.get("sql") or "").strip()
    if not sql:
        raise Refused("`sql` is required")
    try:
        params = wire.decode_params(body.get("params") or {})
    except (TypeError, ValueError) as e:
        raise Refused(f"bad parameters: {e}") from None
    max_rows = max(1, min(int(body.get("max_rows") or 1000), MAX_EXECUTE_ROWS))
    timeout = max(100, min(int(body.get("timeout_ms") or 15000), MAX_EXECUTE_TIMEOUT_MS))
    with _session() as db:
        ex = QueryExecutor(db, max_rows=max_rows, timeout_ms=timeout)
        try:
            res = ex.run(sql, params, purpose=str(body.get("purpose") or "agent query")[:200], provider=str(body.get("provider") or "postgres"),
                         max_rows=max_rows)
        except SQLValidationError as e:
            raise Refused(str(e), "rejected") from None
        except KeyError as e:
            raise Refused(f"unknown data provider {e}", "rejected") from None
        except Exception as e:  # a database error: its first line, as the agent's own executor reported it
            raise Refused(str(e).splitlines()[0][:300] if str(e) else type(e).__name__, "error") from None
        return safe({"sql": res.sql, "columns": res.columns, "rows": res.rows, "row_count": res.row_count, "truncated": res.truncated,
                     "duration_ms": res.duration_ms, "provider": res.provider, "params": res.params})


def list_tables(schema: str | None, provider: str | None = None) -> dict[str, Any]:
    from secforce_shared.core.config import get_settings
    from secforce_shared.data_access.executor import physical_columns

    s = get_settings()
    if schema and schema != s.sample_data_schema:
        raise Refused(f"only the security data schema ({s.sample_data_schema}) is served")
    return {"tables": physical_columns(provider or "postgres")}
