"""FastAPI application entry point."""

from __future__ import annotations

import logging

from fastapi import Depends, FastAPI, Response, status
from pydantic import BaseModel
from sqlalchemy import text

from api.deps import require_api_key
from api.routes import export, invoices, review, stats
from db.session import get_engine
from web.app import install as install_website
from worker.queue import get_redis

log = logging.getLogger(__name__)

app = FastAPI(
    title="FaturaLens",
    version="0.1.0",
    description="Portuguese invoice processing: LLM extraction cross-validated against the "
    "ATCUD fiscal QR code.",
)

_auth = [Depends(require_api_key)]
app.include_router(invoices.router, dependencies=_auth)
app.include_router(review.router, dependencies=_auth)
app.include_router(stats.router, dependencies=_auth)
app.include_router(export.router, dependencies=_auth)
install_website(app)  # the review website: /painel, /faturas, /revisao, /carregar


class Health(BaseModel):
    status: str
    database: bool
    redis: bool


@app.get("/health", response_model=Health, tags=["ops"])
def health(response: Response) -> Health:
    database = redis_ok = False
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        database = True
    except Exception:
        log.exception("database health check failed")
    try:
        redis_ok = bool(get_redis().ping())
    except Exception:
        log.exception("redis health check failed")
    healthy = database and redis_ok
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return Health(status="ok" if healthy else "degraded", database=database, redis=redis_ok)
