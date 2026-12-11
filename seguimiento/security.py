"""Autenticación por código al correo, sesiones, CSRF y límites de intentos."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import settings
from .database import get_db
from .models import Auditoria, CodigoAcceso, Contrato


# ---------- Utilidades ----------

def normalizar_correo(correo: str) -> str:
    return (correo or "").strip().lower()


def correo_valido(correo: str) -> bool:
    if not correo or len(correo) > 254 or "@" not in correo:
        return False
    usuario, _, dominio = correo.rpartition("@")
    return bool(usuario) and "." in dominio and " " not in correo


def _hash_codigo(correo: str, codigo: str) -> str:
    return hmac.new(settings.secret_key.encode(), f"{correo}:{codigo}".encode(), hashlib.sha256).hexdigest()


def ip_cliente(request: Request) -> str:
    reenviada = request.headers.get("x-forwarded-for")
    if reenviada:
        return reenviada.split(",")[0].strip()
    return request.client.host if request.client else "-"


def auditar(db: Session, request: Request | None, usuario: str | None, accion: str, detalle: str = "") -> None:
    db.add(Auditoria(usuario=usuario, accion=accion, detalle=detalle[:2000], ip=ip_cliente(request) if request else None))
    db.commit()


# ---------- Límite de intentos por IP (en memoria) ----------

class LimitadorIP:
    def __init__(self, maximo: int, ventana_seg: int):
        self.maximo = maximo
        self.ventana = ventana_seg
        self._eventos: dict[str, deque] = defaultdict(deque)

    def permitir(self, clave: str) -> bool:
        ahora = time.monotonic()
        cola = self._eventos[clave]
        while cola and ahora - cola[0] > self.ventana:
            cola.popleft()
        if len(cola) >= self.maximo:
            return False
        cola.append(ahora)
        return True

    def reiniciar(self) -> None:
        self._eventos.clear()


limitador_login = LimitadorIP(maximo=20, ventana_seg=15 * 60)


# ---------- Roles ----------

def es_admin(correo: str) -> bool:
    return normalizar_correo(correo) in settings.admin_emails


def es_supervisor(db: Session, correo: str) -> bool:
    n = db.scalar(
        select(func.count()).select_from(Contrato).where(
            Contrato.correo == normalizar_correo(correo), Contrato.activo.is_not(False)
        )
    )
    return bool(n)


# ---------- Códigos de acceso ----------

class LimiteCodigos(Exception):
    def __init__(self, mensaje: str, reciente: bool = False):
        super().__init__(mensaje)
        self.reciente = reciente  # True: ya hay un código vigente enviado hace segundos


def emitir_codigo(db: Session, correo: str) -> str:
    """Crea un código nuevo e invalida los anteriores. Aplica límites de reenvío."""
    ahora = datetime.now()
    ultimo = db.scalar(
        select(CodigoAcceso).where(CodigoAcceso.correo == correo).order_by(CodigoAcceso.creado_en.desc()).limit(1)
    )
    if ultimo and (ahora - ultimo.creado_en).total_seconds() < settings.otp_espera_reenvio_seg:
        raise LimiteCodigos("Ya le enviamos un código hace menos de un minuto. Revise su correo.", reciente=True)
    recientes = db.scalar(
        select(func.count()).select_from(CodigoAcceso).where(
            CodigoAcceso.correo == correo, CodigoAcceso.creado_en > ahora - timedelta(hours=1)
        )
    )
    if recientes >= settings.otp_max_por_hora:
        raise LimiteCodigos("Ha solicitado demasiados códigos. Intente de nuevo en una hora.")

    for previo in db.scalars(select(CodigoAcceso).where(CodigoAcceso.correo == correo, CodigoAcceso.usado.is_(False))):
        previo.usado = True
    codigo = f"{secrets.randbelow(1_000_000):06d}"
    db.add(CodigoAcceso(
        correo=correo,
        codigo_hash=_hash_codigo(correo, codigo),
        expira_en=ahora + timedelta(minutes=settings.otp_minutos),
    ))
    db.commit()
    return codigo


def verificar_codigo(db: Session, correo: str, codigo: str) -> tuple[bool, str]:
    codigo = "".join(ch for ch in (codigo or "") if ch.isdigit())
    registro = db.scalar(
        select(CodigoAcceso).where(CodigoAcceso.correo == correo, CodigoAcceso.usado.is_(False))
        .order_by(CodigoAcceso.creado_en.desc()).limit(1)
    )
    if not registro:
        return False, "El código no es válido o ya fue usado. Solicite uno nuevo."
    if registro.expira_en < datetime.now():
        registro.usado = True
        db.commit()
        return False, "El código venció. Solicite uno nuevo."
    if registro.intentos >= settings.otp_max_intentos:
        registro.usado = True
        db.commit()
        return False, "Superó el número de intentos. Solicite un código nuevo."
    registro.intentos += 1
    if not hmac.compare_digest(registro.codigo_hash, _hash_codigo(correo, codigo)):
        restantes = settings.otp_max_intentos - registro.intentos
        if restantes <= 0:
            registro.usado = True
        db.commit()
        if restantes <= 0:
            return False, "Superó el número de intentos. Solicite un código nuevo."
        return False, f"Código incorrecto. Le quedan {restantes} intentos."
    registro.usado = True
    db.commit()
    return True, ""


# ---------- Sesión ----------

def iniciar_sesion(request: Request, correo: str, rol: str) -> None:
    request.session.clear()
    request.session.update({
        "correo": correo,
        "rol": rol,
        "csrf": secrets.token_urlsafe(32),
        "inicio": int(time.time()),
    })


def usuario_actual(request: Request) -> dict | None:
    datos = request.session
    if not datos.get("correo"):
        return None
    if time.time() - datos.get("inicio", 0) > settings.sesion_horas * 3600:
        request.session.clear()
        return None
    return {"correo": datos["correo"], "rol": datos.get("rol", "supervisor")}


def token_csrf(request: Request) -> str:
    if "csrf" not in request.session:
        request.session["csrf"] = secrets.token_urlsafe(32)
    return request.session["csrf"]


async def validar_csrf(request: Request) -> None:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    form = await request.form()
    enviado = form.get("csrf_token") or request.headers.get("x-csrf-token", "")
    esperado = request.session.get("csrf", "")
    if not esperado or not hmac.compare_digest(str(enviado), esperado):
        raise HTTPException(status_code=403, detail="La sesión del formulario expiró. Recargue la página e intente de nuevo.")


class RequiereLogin(Exception):
    pass


def requiere_supervisor(request: Request, db: Session = Depends(get_db)) -> dict:
    usuario = usuario_actual(request)
    if not usuario:
        raise RequiereLogin()
    if usuario["rol"] != "supervisor":
        # Un administrador que también supervisa contratos puede usar esa vista.
        if not es_supervisor(db, usuario["correo"]):
            raise HTTPException(status_code=403, detail="Esta sección es para supervisores.")
    return usuario


def requiere_admin(request: Request) -> dict:
    usuario = usuario_actual(request)
    if not usuario:
        raise RequiereLogin()
    # Se valida contra la configuración en cada solicitud: quitar un correo de
    # ADMIN_EMAILS retira el acceso de inmediato.
    if usuario["rol"] != "admin" or not es_admin(usuario["correo"]):
        raise HTTPException(status_code=403, detail="No tiene permisos de administrador.")
    return usuario
