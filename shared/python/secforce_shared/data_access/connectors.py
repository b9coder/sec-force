"""Governed calls to external data sources: REST APIs and MCP servers.

A metric whose values live outside the warehouse names a published `data_source` (provider `http` or `mcp`). Only that
source's own host is ever called, paths are relative to its base URL, secrets come from environment variables named in
the source (never stored), every call has a timeout and a response-size cap, and every call is written to the query log
next to the SQL statements, so lineage and the execution trail show it.

Data source spec:
  provider        http | mcp
  base_url        (http) e.g. https://intel.example.com/api      url (mcp) the server's Streamable HTTP endpoint
  auth            {type: none | bearer | header, env: ENV_VAR_NAME, header: X-API-Key}
  timeout_seconds default 10
  allowed_methods (http) default [GET]; POST only when listed (for search APIs that take a body)
  read_only       must be true: metrics only read
"""
from __future__ import annotations

import json
import os
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

MAX_RESPONSE_BYTES = 2_000_000


class ConnectorError(RuntimeError):
    pass


def _headers(source: dict[str, Any]) -> dict[str, str]:
    auth = source.get("auth") or {}
    kind = auth.get("type", "none")
    if kind == "none":
        return {}
    env = auth.get("env")
    secret = os.environ.get(env or "")
    if not secret:
        raise ConnectorError(f"data source '{source.get('key', '?')}' needs the environment variable {env or '(not named)'} for its credentials")
    if kind == "bearer":
        return {"Authorization": f"Bearer {secret}"}
    if kind == "header":
        return {auth.get("header") or "X-API-Key": secret}
    raise ConnectorError(f"unsupported auth type '{kind}'")


def _check_source(source: dict[str, Any], provider: str) -> str:
    if source.get("provider") != provider:
        raise ConnectorError(f"data source '{source.get('key', '?')}' is a {source.get('provider')} source, not {provider}")
    if source.get("read_only") is False:
        raise ConnectorError("metrics only read: the data source must be read-only")
    url = source.get("base_url" if provider == "http" else "url") or ""
    p = urlparse(url)
    if p.scheme not in ("https", "http") or not p.netloc:
        raise ConnectorError(f"data source '{source.get('key', '?')}' has no valid {'base_url' if provider == 'http' else 'url'}")
    return url


def _read(r: httpx.Response) -> bytes:
    body = r.content
    if len(body) > MAX_RESPONSE_BYTES:
        raise ConnectorError(f"response larger than {MAX_RESPONSE_BYTES} bytes")
    return body


def http_call(source: dict[str, Any], *, method: str = "GET", path: str = "", query: dict[str, Any] | None = None,
              body: Any = None) -> tuple[Any, dict[str, Any]]:
    """Call a REST endpoint of an http data source. Returns (parsed JSON, call record for lineage)."""
    base = _check_source(source, "http")
    method = (method or "GET").upper()
    allowed = [m.upper() for m in source.get("allowed_methods") or ["GET"]]
    if method not in allowed:
        raise ConnectorError(f"method {method} is not allowed for data source '{source.get('key', '?')}' (allowed: {', '.join(allowed)})")
    if "://" in (path or "") or (path or "").startswith("//"):
        raise ConnectorError("the path must be relative to the data source's base URL")
    url = urljoin(base.rstrip("/") + "/", (path or "").lstrip("/"))
    if urlparse(url).netloc != urlparse(base).netloc:
        raise ConnectorError("the call must stay on the data source's host")
    params = {k: (",".join(map(str, v)) if isinstance(v, (list, tuple)) else v) for k, v in (query or {}).items() if v not in (None, "", [])}
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=float(source.get("timeout_seconds") or 10), follow_redirects=False) as c:
            r = c.request(method, url, params=params, json=body if method != "GET" else None,
                          headers={"Accept": "application/json", **_headers(source)})
    except httpx.HTTPError as e:
        raise ConnectorError(f"{type(e).__name__}: {str(e)[:200]}") from e
    raw = _read(r)
    record = {"kind": "api", "source": source.get("key"), "request": f"{method} {url}", "params": params,
              "status_code": r.status_code, "duration_ms": int((time.perf_counter() - t0) * 1000)}
    if r.status_code >= 400:
        raise ConnectorError(f"{method} {url} returned HTTP {r.status_code}")
    try:
        return json.loads(raw or b"null"), record
    except ValueError as e:
        raise ConnectorError("the API did not return JSON") from e


def _rpc_result(r: httpx.Response, want_id: int) -> Any:
    raw = _read(r)
    if r.status_code >= 400:
        raise ConnectorError(f"MCP server returned HTTP {r.status_code}")
    ctype = r.headers.get("content-type", "")
    msgs: list[dict[str, Any]] = []
    if "text/event-stream" in ctype:
        for line in raw.decode("utf-8", "replace").splitlines():
            if line.startswith("data:"):
                try:
                    msgs.append(json.loads(line[5:].strip()))
                except ValueError:
                    continue
    else:
        data = json.loads(raw or b"null")
        msgs = data if isinstance(data, list) else [data]
    for m in msgs:
        if isinstance(m, dict) and m.get("id") == want_id:
            if m.get("error"):
                raise ConnectorError(f"MCP error: {m['error'].get('message', m['error'])}")
            return m.get("result")
    raise ConnectorError("the MCP server sent no result for the request")


def mcp_call(source: dict[str, Any], *, tool: str, arguments: dict[str, Any] | None = None) -> tuple[Any, dict[str, Any]]:
    """Call one tool of an MCP server over Streamable HTTP (initialize, then tools/call). Returns (tool result data, call record)."""
    url = _check_source(source, "mcp")
    if not tool:
        raise ConnectorError("no MCP tool named")
    allowed = source.get("allowed_tools")
    if allowed and tool not in allowed:
        raise ConnectorError(f"tool '{tool}' is not allowed for data source '{source.get('key', '?')}'")
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", **_headers(source)}
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=float(source.get("timeout_seconds") or 10), follow_redirects=False) as c:
            init = c.post(url, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "secforce-metric-service", "version": "1.0"}}})
            info = _rpc_result(init, 1) or {}
            sid = init.headers.get("mcp-session-id")
            if sid:
                headers["Mcp-Session-Id"] = sid
            if info.get("protocolVersion"):
                headers["MCP-Protocol-Version"] = info["protocolVersion"]
            c.post(url, headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
            res = _rpc_result(c.post(url, headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                                                 "params": {"name": tool, "arguments": arguments or {}}}), 2) or {}
    except httpx.HTTPError as e:
        raise ConnectorError(f"{type(e).__name__}: {str(e)[:200]}") from e
    record = {"kind": "mcp", "source": source.get("key"), "request": f"MCP {url} tools/call {tool}", "params": arguments or {},
              "duration_ms": int((time.perf_counter() - t0) * 1000)}
    if res.get("isError"):
        text = " ".join(c.get("text", "") for c in res.get("content") or [] if isinstance(c, dict))
        raise ConnectorError(f"MCP tool '{tool}' failed: {text[:300]}")
    if res.get("structuredContent") is not None:
        return res["structuredContent"], record
    for c in res.get("content") or []:  # tools that return JSON as text
        if isinstance(c, dict) and c.get("type") == "text":
            try:
                return json.loads(c["text"]), record
            except ValueError:
                return c["text"], record
    return None, record
