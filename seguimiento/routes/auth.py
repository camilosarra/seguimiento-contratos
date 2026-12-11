"""Ingreso con código de un solo uso enviado al correo."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..emailer import ErrorEnvio, correo_codigo, enviar
from ..security import (
    LimiteCodigos, auditar, correo_valido, emitir_codigo, es_admin, es_supervisor, iniciar_sesion,
    ip_cliente, limitador_login, normalizar_correo, usuario_actual, validar_csrf, verificar_codigo,
)
from ..web import flash, redirigir, render

router = APIRouter()

MENSAJE_GENERICO = (
    "Si el correo está registrado, recibirá un código de 6 dígitos en los próximos minutos. "
    "Revise también la carpeta de correo no deseado."
)


@router.get("/")
def inicio(request: Request):
    usuario = usuario_actual(request)
    if not usuario:
        return redirigir("/ingresar")
    return redirigir("/admin" if usuario["rol"] == "admin" else "/supervisor")


@router.get("/ingresar")
def ingresar_form(request: Request):
    if usuario_actual(request):
        return redirigir("/")
    return render(request, "login.html")


@router.post("/ingresar", dependencies=[Depends(validar_csrf)])
def ingresar(request: Request, correo: str = Form(...), db: Session = Depends(get_db)):
    correo = normalizar_correo(correo)
    if not correo_valido(correo):
        return render(request, "login.html", {"error": "Escriba un correo electrónico válido.", "correo": correo}, 400)
    if not limitador_login.permitir(ip_cliente(request)):
        return render(request, "login.html", {"error": "Demasiados intentos desde esta conexión. Espere unos minutos."}, 429)

    autorizado = es_admin(correo) or es_supervisor(db, correo)
    if autorizado:
        try:
            codigo = emitir_codigo(db, correo)
        except LimiteCodigos as exc:
            if exc.reciente:
                request.session["correo_pendiente"] = correo
                flash(request, str(exc), "info")
                return redirigir("/verificar")
            return render(request, "login.html", {"error": str(exc), "correo": correo}, 429)
        try:
            enviar(correo_codigo(correo, codigo, settings.otp_minutos))
        except ErrorEnvio:
            auditar(db, request, correo, "error_envio_codigo")
            return render(request, "login.html", {
                "error": "No fue posible enviar el correo en este momento. Intente de nuevo o contacte al administrador.",
                "correo": correo,
            }, 503)
        auditar(db, request, correo, "codigo_enviado")
    else:
        auditar(db, request, correo, "ingreso_correo_no_registrado")

    # La respuesta es la misma exista o no el correo, para no revelar quién está registrado.
    request.session["correo_pendiente"] = correo
    flash(request, MENSAJE_GENERICO, "info")
    return redirigir("/verificar")


@router.get("/verificar")
def verificar_form(request: Request):
    correo = request.session.get("correo_pendiente")
    if not correo:
        return redirigir("/ingresar")
    return render(request, "verificar.html", {"correo": correo})


@router.post("/verificar", dependencies=[Depends(validar_csrf)])
def verificar(request: Request, codigo: str = Form(...), db: Session = Depends(get_db)):
    correo = request.session.get("correo_pendiente")
    if not correo:
        return redirigir("/ingresar")
    if not limitador_login.permitir(ip_cliente(request)):
        return render(request, "verificar.html", {"correo": correo, "error": "Demasiados intentos. Espere unos minutos."}, 429)
    ok, error = verificar_codigo(db, correo, codigo)
    if not ok:
        auditar(db, request, correo, "codigo_incorrecto")
        return render(request, "verificar.html", {"correo": correo, "error": error}, 400)

    rol = "admin" if es_admin(correo) else "supervisor"
    iniciar_sesion(request, correo, rol)
    auditar(db, request, correo, "ingreso", f"rol={rol}")
    return redirigir("/admin" if rol == "admin" else "/supervisor")


@router.post("/reenviar", dependencies=[Depends(validar_csrf)])
def reenviar(request: Request, db: Session = Depends(get_db)):
    correo = request.session.get("correo_pendiente")
    if not correo:
        return redirigir("/ingresar")
    return ingresar(request, correo, db)


@router.post("/salir", dependencies=[Depends(validar_csrf)])
def salir(request: Request, db: Session = Depends(get_db)):
    usuario = usuario_actual(request)
    if usuario:
        auditar(db, request, usuario["correo"], "salida")
    request.session.clear()
    flash(request, "Sesión cerrada correctamente.", "info")
    return redirigir("/ingresar")
