"""SecForce Chat API: conversations, investigations and insights, analysis plans, the prompt library, intelligence
dashboard, record exports, scheduled jobs and email. Questions are answered by the agent service."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from chat_api.routers import agent, dashboard, exports, jobs, plans, prompts
from secforce_shared.agent_client import AgentError
from secforce_shared.core.config import get_settings
from secforce_shared.core.logging import configure_logging
from secforce_shared.health import health_payload

configure_logging()
log = logging.getLogger("secforce.chat")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    if s.scheduler_enabled:
        from chat_api.scheduler.service import start_scheduler

        try:
            start_scheduler()
        except Exception:  # the API stays up even if the scheduler cannot start
            log.exception("Scheduler failed to start")
    yield
    from chat_api.scheduler.service import shutdown_scheduler

    shutdown_scheduler()


app = FastAPI(title="SecForce Chat API", version="1.0.0", description="Analyst chat, investigations, plans, prompts and jobs",
              lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origin_list, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

for r in (agent.router, plans.router, prompts.router, dashboard.router, exports.router, jobs.router):
    app.include_router(r)


@app.exception_handler(AgentError)
async def agent_error(request: Request, exc: AgentError):
    status = exc.status if 400 <= exc.status < 600 else 502
    return JSONResponse(status_code=status, content={"detail": exc.detail})


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": f"Internal error: {type(exc).__name__}"})


@app.get("/api/health")
def health():
    return health_payload("chat-api")


def _internal(x_internal_token: str | None = Header(default=None)) -> None:
    token = get_settings().internal_api_token
    if token and x_internal_token != token:
        raise HTTPException(401, "missing or invalid X-Internal-Token")


@app.get("/internal/scheduler", dependencies=[Depends(_internal)])
def scheduler_status():
    """Scheduler state for the admin Settings page."""
    from chat_api.scheduler.service import get_scheduler

    sch = get_scheduler()
    return {"running": sch is not None and sch.running, "triggers": len(sch.get_jobs()) if sch else 0}
