"""Plantillas y utilidades compartidas por las rutas."""
from __future__ import annotations

from pathlib import Path

from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from .config import settings
from .security import token_csrf, usuario_actual
from .services import formato_pct

BASE = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE / "templates"))
templates.env.filters["pct"] = formato_pct
templates.env.filters["fecha"] = lambda d: d.strftime("%d/%m/%Y %H:%M") if d else "—"
templates.env.filters["vacio"] = lambda v: v if v not in (None, "") else "—"


def flash(request: Request, mensaje: str, tipo: str = "ok") -> None:
    request.session.setdefault("flash", [])
    request.session["flash"] = request.session["flash"] + [{"mensaje": mensaje, "tipo": tipo}]


def render(request: Request, plantilla: str, contexto: dict | None = None, status_code: int = 200):
    ctx = {
        "usuario": usuario_actual(request),
        "csrf_token": token_csrf(request),
        "mensajes": request.session.pop("flash", []),
        "entidad": settings.entidad,
    }
    ctx.update(contexto or {})
    return templates.TemplateResponse(request, plantilla, ctx, status_code=status_code)


def redirigir(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)
