"""SecForce Admin API: the Agent Intelligence Studio, ontology, catalog, playbooks, prompts administration, evaluation,
data explorer and settings. Owns all metadata and serves it to the agent service at /internal/metadata/v1."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from admin_api.routers import catalog, evaluation, explorer, external_sources, feedback, knowledge_manager, metadata, ontology, prompts_admin, security_context, settings, studio
from secforce_shared.agent_client import AgentError
from secforce_shared.core.config import get_settings
from secforce_shared.core.logging import configure_logging
from secforce_shared.health import health_payload

configure_logging()
log = logging.getLogger("secforce.admin")



@asynccontextmanager
async def lifespan(app: FastAPI):
    if get_settings().scheduler_enabled:  # scheduled syncs of external data sources (CISA KEV, FIRST EPSS)
        try:
            external_sources.scheduler.start()
        except Exception:  # the API stays up even if the scheduler cannot start
            log.exception("External data source scheduler failed to start")
    yield
    external_sources.scheduler.stop()


app = FastAPI(title="SecForce Admin API", version="1.0.0", description="Agent Intelligence Studio and platform administration",
              lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origin_list, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

for r in (ontology.router, catalog.router, security_context.router, studio.router, evaluation.router, explorer.router, settings.router,
          prompts_admin.admin_router, feedback.router, metadata.router, knowledge_manager.router, external_sources.router):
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
    return health_payload("admin-api")
