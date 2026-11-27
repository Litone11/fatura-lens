"""Attach the website to the FastAPI app: sessions, static files, pages, error pages."""

from __future__ import annotations

import logging
import secrets
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from core.settings import get_settings
from web.auth import FormExpired, LoginRequired
from web.templating import STATIC_DIR, render_public
from web.views import router

log = logging.getLogger(__name__)

# paths served by the website (everything else is the JSON API)
WEB_PREFIXES = (
    "/painel",
    "/faturas",
    "/revisao",
    "/carregar",
    "/entrar",
    "/configurar",
    "/sair",
    "/exportar",
)


def _is_page(request: Request) -> bool:
    path = request.url.path
    return path == "/" or any(path == p or path.startswith(p + "/") for p in WEB_PREFIXES)


def install(app: FastAPI) -> None:
    settings = get_settings()
    if settings.secret_key is not None:
        secret = settings.secret_key.get_secret_value()
    else:
        secret = secrets.token_urlsafe(32)
        log.warning("SECRET_KEY is not set: sign-in sessions end whenever the server restarts")
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret,
        session_cookie="faturalens_session",
        max_age=settings.session_max_age_hours * 3600,
        same_site="lax",
        https_only=settings.session_https_only,
    )
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(router)

    @app.exception_handler(LoginRequired)
    async def login_required(request: Request, exc: LoginRequired) -> Response:
        if request.url.path.endswith(".json"):
            return Response(status_code=401)
        return RedirectResponse(f"/entrar?next={quote(exc.next_url)}", status_code=303)

    @app.exception_handler(FormExpired)
    async def form_expired(request: Request, exc: FormExpired) -> Response:
        return render_public(
            request,
            "error.html",
            400,
            title="O formulário expirou",
            message="Por segurança, os formulários deixam de valer passado algum tempo. "
            "Volte à página anterior, atualize-a e tente de novo.",
        )

    @app.exception_handler(StarletteHTTPException)
    async def not_found(request: Request, exc: StarletteHTTPException) -> Response:
        if exc.status_code == 404 and _is_page(request):
            return render_public(
                request,
                "error.html",
                404,
                title="Página não encontrada",
                message="O endereço não existe ou a fatura foi removida.",
            )
        return await http_exception_handler(request, exc)

    @app.exception_handler(RequestValidationError)
    async def bad_page_address(request: Request, exc: RequestValidationError) -> Response:
        if _is_page(request):
            return render_public(
                request,
                "error.html",
                404,
                title="Página não encontrada",
                message="O endereço não existe ou a fatura foi removida.",
            )
        return await request_validation_exception_handler(request, exc)
