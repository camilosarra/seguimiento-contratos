"""Punto de entrada de la aplicación FastAPI."""
from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy import text

from . import database
from .config import settings
from .routes import admin, auth, supervisor
from .security import RequiereLogin
from .web import BASE, redirigir, render

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("seguimiento")


def crear_app(database_url: str | None = None) -> FastAPI:
    eng = database.configurar(database_url or settings.database_url)
    database.preparar_esquema(eng)
    for aviso in settings.advertencias():
        log.warning(aviso)

    app = FastAPI(title="Seguimiento de contratos", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="sesion_contratos",
        max_age=settings.sesion_horas * 3600,
        same_site="lax",
        https_only=settings.cookie_secure,
    )

    @app.middleware("http")
    async def cabeceras_seguridad(request: Request, call_next):
        respuesta = await call_next(request)
        respuesta.headers.setdefault("X-Content-Type-Options", "nosniff")
        respuesta.headers.setdefault("X-Frame-Options", "DENY")
        respuesta.headers.setdefault("Referrer-Policy", "same-origin")
        respuesta.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; form-action 'self'; frame-ancestors 'none'",
        )
        if settings.cookie_secure:
            respuesta.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.url.path != "/static" and not request.url.path.startswith("/static/"):
            respuesta.headers.setdefault("Cache-Control", "no-store")
        return respuesta

    @app.exception_handler(RequiereLogin)
    async def _login(request: Request, exc: RequiereLogin):
        return redirigir("/ingresar")

    @app.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException):
        if request.headers.get("accept", "").startswith("application/json"):
            return JSONResponse({"detalle": exc.detail}, status_code=exc.status_code)
        return render(request, "error.html", {"codigo": exc.status_code, "detalle": exc.detail}, exc.status_code)

    @app.get("/salud", include_in_schema=False)
    def salud():
        with database.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"estado": "ok"}

    app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")
    app.include_router(auth.router)
    app.include_router(supervisor.router)
    app.include_router(admin.router)
    return app
