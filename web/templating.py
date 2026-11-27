"""Jinja2 setup and the ``Page`` dependency every signed-in page renders through."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from db.models import User
from db.session import get_session
from web import presenters, queries
from web.auth import csrf_token, current_user, pop_flashes

HERE = Path(__file__).parent
STATIC_DIR = HERE / "static"

templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters.update(presenters.FILTERS)
templates.env.globals.update(
    status_info=presenters.status_info,
    check_text=presenters.check_text,
    doc_types=presenters.DOC_TYPES,
    regions=presenters.REGIONS,
    rate_types=presenters.RATE_TYPES,
)
templates.env.trim_blocks = True
templates.env.lstrip_blocks = True


def _asset_versions() -> dict[str, str]:
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:10]
        for p in STATIC_DIR.iterdir()
        if p.is_file()
    }


_VERSIONS = _asset_versions()


def asset(name: str) -> str:
    """URL of a static file, with a content hash so browsers never use a stale copy."""
    return f"/static/{name}?v={_VERSIONS.get(name, '0')}"


templates.env.globals["asset"] = asset

# Strict by default: no third-party scripts, styles or frames. Inline style attributes are
# allowed (the page marks are positioned with them); inline scripts are not.
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}


def render_public(
    request: Request, template: str, status_code: int = 200, **context: Any
) -> HTMLResponse:
    """Pages shown before signing in (sign-in, first account, errors)."""
    response = templates.TemplateResponse(
        request,
        template,
        {"csrf": csrf_token(request), "flashes": pop_flashes(request), **context},
        status_code=status_code,
        headers=SECURITY_HEADERS,
    )
    return response


@dataclass
class Page:
    request: Request
    db: Session
    user: User

    def render(self, template: str, status_code: int = 200, **context: Any) -> HTMLResponse:
        return templates.TemplateResponse(
            self.request,
            template,
            {
                "user": self.user,
                "csrf": csrf_token(self.request),
                "flashes": pop_flashes(self.request),
                "queue_count": queries.queue_count(self.db),
                "worker_online": queries.worker_online(),
                **context,
            },
            status_code=status_code,
            headers=SECURITY_HEADERS,
        )


def get_page(request: Request, db: Annotated[Session, Depends(get_session)]) -> Page:
    return Page(request, db, current_user(request, db))


PageDep = Annotated[Page, Depends(get_page)]
