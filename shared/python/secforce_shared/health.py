"""Health payload shared by the chat and admin APIs."""
from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse


def health_payload(service: str) -> Any:
    from sqlalchemy import text

    from secforce_shared.core.db import engine

    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
            meta = c.execute(text("SELECT as_of FROM secdata.dataset_meta")).scalar()
        return {"status": "ok", "service": service, "database": "ok", "dataset_as_of": str(meta) if meta else None}
    except Exception as e:
        return JSONResponse(status_code=503, content={"status": "degraded", "service": service, "database": str(e).splitlines()[0][:200]})
