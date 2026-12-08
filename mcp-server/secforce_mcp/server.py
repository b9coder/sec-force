"""The data service: MCP (official Python SDK, Streamable HTTP at /mcp, stateless, JSON responses), the internal REST API
for the platform's services (/v1/..., see rest.py), and /health.

Clients send `Authorization: Bearer <MCP_API_TOKEN>` (when a token is configured) and may send `X-SecForce-Role`; the
role's effective policy, applied by the agent, decides which datasets, fields and rows the tools can read.

Run: `secforce-mcp` (or `uvicorn secforce_mcp.server:app --port 8004`).
"""
from __future__ import annotations

import hmac
import logging
from typing import Any

import anyio
import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from secforce_mcp import data, rest, tools
from secforce_mcp.config import get_settings

log = logging.getLogger("secforce.mcp")
VERSION = "1.0.0"


def _role(ctx: Any) -> str | None:
    req = getattr(ctx, "request", None)
    headers = getattr(req, "headers", None)
    role = headers.get("x-secforce-role") if headers is not None else None
    return (role or get_settings().default_role or None)


async def list_tools(ctx: Any, params: types.PaginatedRequestParams | None) -> types.ListToolsResult:
    defs = await anyio.to_thread.run_sync(tools.tools, _role(ctx))
    return types.ListToolsResult(tools=[
        types.Tool(name=t["name"], title=t["title"], description=t["description"], input_schema=t["inputSchema"],
                   annotations=types.ToolAnnotations(title=t["annotations"]["title"], read_only_hint=True, destructive_hint=False,
                                                     idempotent_hint=True, open_world_hint=False))
        for t in defs])


def _error(text: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=True)


async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
    role = _role(ctx)
    try:
        result = await anyio.to_thread.run_sync(tools.call, params.name, dict(params.arguments or {}), role)
    except tools.ToolError as e:
        return _error(str(e))
    except Exception as e:  # the database, a statement timeout, the query budget
        log.warning("tool %s failed: %s", params.name, e)
        return _error(f"the query could not run: {str(getattr(e, 'orig', None) or e).splitlines()[0][:300]}")
    return types.CallToolResult(content=[types.TextContent(type="text", text=tools.text_of(result))], structured_content=result)


server = Server("secforce-data", version=VERSION, title="SecForce governed data", instructions=tools.INSTRUCTIONS,
                on_list_tools=list_tools, on_call_tool=call_tool)


async def health(request: Request) -> JSONResponse:
    try:
        n = await anyio.to_thread.run_sync(data.ping)
        return JSONResponse({"status": "ok", "database": "ok", "datasets": n})
    except Exception as e:
        return JSONResponse({"status": "degraded", "database": f"{type(e).__name__}: {str(e)[:200]}"}, status_code=503)


class BearerToken:
    """Requires `Authorization: Bearer <MCP_API_TOKEN>` on the MCP endpoint when a token is configured (the internal REST
    API checks X-Internal-Token itself)."""

    def __init__(self, app: Any, token: str) -> None:
        self.app, self.token = app, token

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and self.token and str(scope.get("path", "")).startswith("/mcp"):
            auth = dict(scope.get("headers") or []).get(b"authorization", b"").decode("latin-1")
            given = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            if not hmac.compare_digest(given.encode(), self.token.encode()):
                res = JSONResponse({"error": "missing or invalid bearer token"}, status_code=401,
                                   headers={"WWW-Authenticate": 'Bearer realm="secforce-mcp"'})
                await res(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app() -> Any:
    s = get_settings()
    hosts = list(s.allowed_hosts)
    security = (TransportSecuritySettings(enable_dns_rebinding_protection=False) if "*" in hosts else
                TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts,
                                          allowed_origins=[f"http://{h}" for h in hosts] + [f"https://{h}" for h in hosts]))
    app = server.streamable_http_app(streamable_http_path="/mcp", json_response=True, stateless_http=True, transport_security=security,
                                     host=s.host, custom_starlette_routes=[Route("/health", health, methods=["GET"]), *rest.routes])
    if not s.api_token:
        log.warning("MCP_API_TOKEN is not set: the MCP endpoint accepts requests without a token (local development only)")
    return BearerToken(app, s.api_token)


app = create_app()


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO)
    s = get_settings()
    uvicorn.run("secforce_mcp.server:app", host=s.host, port=s.port, proxy_headers=True)
