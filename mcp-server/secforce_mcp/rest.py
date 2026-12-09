"""Internal REST API of the data service, for the platform's own services (the agent's ad hoc step). Same operations as
the MCP tools; requires `X-Internal-Token` (INTERNAL_API_TOKEN) like the agent's own internal API.

  GET  /v1/datasets[?detail=true]       GET /v1/datasets/{key}[?values=false]     POST /v1/datasets/{key}/query
  GET  /v1/metrics                      GET /v1/metrics/{key}                     POST /v1/metrics/retrieve
  POST /v1/sql/run   {sql, reason, caller}                                        (last resort)
  GET  /v1/ontology/relationships[?dataset=&relationship=]                       GET /v1/ontology/path?source=&target=[&max_hops=]
  POST /v1/ontology/resolve {text}      POST /v1/ontology/records {text, datasets?, limit?}
  POST /v1/ontology/related {dataset, ids, target, ...dataset query fields}
  POST /v1/records/select {spec, policy?, as_of?}   POST /v1/records/anchors {text, candidates}   POST /v1/records/hops {path, ids}
       (the agent's data requests and drill-downs: a record selection, named records in a question, relationship hops)
  POST /v1/sql/execute {sql, params, max_rows, timeout_ms}   GET /v1/sql/tables?schema=
       (the agent's governed executor: every other query the agent runs, validated and run here)
Every route takes `?role=` for the role whose policy applies.
"""
from __future__ import annotations

import hmac
from typing import Any, Callable

import anyio
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from secforce_mcp import data
from secforce_shared.core.config import get_settings as shared_settings


def _flag(v: str | None, default: bool) -> bool:
    return default if v is None else v.lower() in ("1", "true", "yes")


def _endpoint(fn: Callable[[Request, Any], Any]) -> Callable[[Request], Any]:
    async def handle(request: Request) -> JSONResponse:
        token = shared_settings().internal_api_token
        if token and not hmac.compare_digest((request.headers.get("x-internal-token") or "").encode(), token.encode()):
            return JSONResponse({"detail": "missing or invalid X-Internal-Token"}, status_code=401)
        body = None
        if request.method == "POST":
            try:
                body = await request.json()
            except ValueError:
                return JSONResponse({"detail": "the body must be JSON"}, status_code=400)
            if not isinstance(body, dict):
                return JSONResponse({"detail": "the body must be a JSON object"}, status_code=400)
        try:
            return JSONResponse(await anyio.to_thread.run_sync(fn, request, body))
        except data.NotFound as e:
            return JSONResponse({"detail": str(e)}, status_code=404)
        except data.Refused as e:
            return JSONResponse({"detail": str(e), "kind": e.kind}, status_code=400)
    return handle


def _int(v: str | None) -> int | None:
    try:
        return int(v) if v else None
    except ValueError:
        raise data.Refused(f"not a whole number: {v!r}") from None


def _role(r: Request) -> str | None:
    return r.query_params.get("role") or None


routes = [
    Route("/v1/datasets", _endpoint(lambda r, b: {"datasets": data.datasets(_role(r), _flag(r.query_params.get("detail"), False))})),
    Route("/v1/datasets/{key}", _endpoint(lambda r, b: data.describe_dataset(r.path_params["key"], _role(r),
                                                                             _flag(r.query_params.get("values"), True)))),
    Route("/v1/datasets/{key}/query", _endpoint(lambda r, b: data.query_dataset(r.path_params["key"], b, _role(r))), methods=["POST"]),
    Route("/v1/metrics", _endpoint(lambda r, b: {"metrics": data.metrics(r.query_params.get("domain"))})),
    Route("/v1/metrics/retrieve", _endpoint(lambda r, b: data.retrieve_metric(b)), methods=["POST"]),
    Route("/v1/metrics/{key}", _endpoint(lambda r, b: data.describe_metric(r.path_params["key"]))),
    Route("/v1/ontology/relationships", _endpoint(lambda r, b: data.list_relationships(
        _role(r), r.query_params.get("dataset") or None, r.query_params.get("relationship") or None))),
    Route("/v1/ontology/path", _endpoint(lambda r, b: data.find_path(
        _role(r), r.query_params.get("source", ""), r.query_params.get("target", ""), _int(r.query_params.get("max_hops"))))),
    Route("/v1/ontology/resolve", _endpoint(lambda r, b: data.resolve_terms(_role(r), str(b.get("text") or ""))), methods=["POST"]),
    Route("/v1/ontology/records", _endpoint(lambda r, b: data.find_records(_role(r), str(b.get("text") or ""), b.get("datasets"),
                                                                          b.get("limit"))), methods=["POST"]),
    Route("/v1/ontology/related", _endpoint(lambda r, b: data.related_records(_role(r), b)), methods=["POST"]),
    Route("/v1/records/select", _endpoint(lambda r, b: data.select_records(_role(r), b)), methods=["POST"]),
    Route("/v1/records/anchors", _endpoint(lambda r, b: data.find_anchors(str(b.get("text") or ""), b.get("candidates") or {})), methods=["POST"]),
    Route("/v1/records/hops", _endpoint(lambda r, b: data.hop_ids(b.get("path"), b.get("ids"))), methods=["POST"]),
    Route("/v1/sql/execute", _endpoint(lambda r, b: data.execute_sql(b)), methods=["POST"]),
    Route("/v1/sql/tables", _endpoint(lambda r, b: data.list_tables(r.query_params.get("schema"), r.query_params.get("provider")))),
    Route("/v1/sql/run", _endpoint(lambda r, b: data.run_sql(str(b.get("sql") or ""), str(b.get("reason") or ""), _role(r),
                                                             str(b.get("caller") or "api"))), methods=["POST"]),
]
