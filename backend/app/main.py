from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import agent, catalog, dashboard, evaluation, explorer, exports, jobs, ontology, plans, prompts, settings, studio
from app.core.config import get_settings
from app.core.logging import configure_logging

configure_logging()
log = logging.getLogger("secforce")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    if s.scheduler_enabled:
        from app.scheduler.service import start_scheduler

        try:
            start_scheduler()
        except Exception:  # the API stays up even if the scheduler cannot start
            log.exception("Scheduler failed to start")
    yield
    from app.scheduler.service import shutdown_scheduler

    shutdown_scheduler()


app = FastAPI(title="SecForce API", version="1.0.0", description="Agentic Security Intelligence Platform", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origin_list, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

for r in (ontology.router, catalog.router, agent.router, jobs.router, dashboard.router, explorer.router, settings.router, studio.router,
          plans.router, evaluation.router, prompts.router, prompts.admin_router, exports.router):
    app.include_router(r)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": f"Internal error: {type(exc).__name__}"})


@app.get("/api/health")
def health():
    from sqlalchemy import text

    from app.core.db import engine

    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
            meta = c.execute(text("SELECT as_of FROM secdata.dataset_meta")).scalar()
        return {"status": "ok", "database": "ok", "dataset_as_of": str(meta) if meta else None}
    except Exception as e:
        return JSONResponse(status_code=503, content={"status": "degraded", "database": str(e).splitlines()[0][:200]})
