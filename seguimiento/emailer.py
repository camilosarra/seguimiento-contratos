"""Envío de correos: SMTP, Resend (API HTTP) o consola para desarrollo."""
from __future__ import annotations

import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import parseaddr

import httpx

from .config import settings

log = logging.getLogger("seguimiento")


@dataclass
class Correo:
    para: str
    asunto: str
    texto: str
    html: str | None = None


# Bandeja en memoria: la usan las pruebas y el modo consola.
BANDEJA: list[Correo] = []


class ErrorEnvio(RuntimeError):
    pass


def enviar(correo: Correo) -> None:
    backend = settings.email_backend
    if backend == "console":
        BANDEJA.append(correo)
        log.warning("[CORREO MODO CONSOLA] Para: %s | Asunto: %s\n%s", correo.para, correo.asunto, correo.texto)
        return
    if backend == "smtp":
        _enviar_smtp(correo)
        return
    if backend == "resend":
        _enviar_resend(correo)
        return
    raise ErrorEnvio(f"EMAIL_BACKEND desconocido: {backend}")


def _enviar_smtp(correo: Correo) -> None:
    msg = EmailMessage()
    msg["From"] = settings.email_from
    msg["To"] = correo.para
    msg["Subject"] = correo.asunto
    msg.set_content(correo.texto)
    if correo.html:
        msg.add_alternative(correo.html, subtype="html")
    try:
        if settings.smtp_port == 465:
            with smtplib.SMTP_SSL(settings.smtp_host, 465, context=ssl.create_default_context(), timeout=20) as s:
                _login_y_enviar(s, msg)
        else:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as s:
                if settings.smtp_starttls:
                    s.starttls(context=ssl.create_default_context())
                _login_y_enviar(s, msg)
    except (OSError, smtplib.SMTPException) as exc:
        log.exception("Fallo enviando correo SMTP a %s", correo.para)
        raise ErrorEnvio(str(exc)) from exc


def _login_y_enviar(s: smtplib.SMTP, msg: EmailMessage) -> None:
    if settings.smtp_user:
        s.login(settings.smtp_user, settings.smtp_password)
    s.send_message(msg)


def _enviar_resend(correo: Correo) -> None:
    payload = {
        "from": settings.email_from,
        "to": [parseaddr(correo.para)[1] or correo.para],
        "subject": correo.asunto,
        "text": correo.texto,
    }
    if correo.html:
        payload["html"] = correo.html
    try:
        r = httpx.post(
            "https://api.resend.com/emails",
            json=payload,
            headers={"Authorization": f"Bearer {settings.resend_api_key}"},
            timeout=20,
        )
        r.raise_for_status()
    except httpx.HTTPError as exc:
        log.exception("Fallo enviando correo por Resend a %s", correo.para)
        raise ErrorEnvio(str(exc)) from exc


def _plantilla_html(titulo: str, cuerpo_html: str) -> str:
    return f"""<!DOCTYPE html><html><body style="margin:0;background:#f4f6f9;font-family:Segoe UI,Arial,sans-serif;color:#1f2937">
<table width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:32px 12px">
<table width="520" cellpadding="0" cellspacing="0" style="background:#fff;border-radius:10px;border:1px solid #e5e7eb">
<tr><td style="background:#0b3b60;color:#fff;padding:18px 28px;border-radius:10px 10px 0 0;font-size:16px;font-weight:600">{settings.entidad}</td></tr>
<tr><td style="padding:28px"><h2 style="margin:0 0 16px;font-size:20px;color:#0b3b60">{titulo}</h2>{cuerpo_html}
<p style="margin-top:28px;font-size:12px;color:#6b7280">Este es un mensaje automático del sistema de seguimiento de contratos. No responda a este correo.</p>
</td></tr></table></td></tr></table></body></html>"""


def correo_codigo(para: str, codigo: str, minutos: int) -> Correo:
    texto = (
        f"Su código de acceso al sistema de seguimiento de contratos es: {codigo}\n\n"
        f"El código vence en {minutos} minutos y solo puede usarse una vez.\n"
        "Si usted no solicitó este código, ignore este mensaje."
    )
    html = _plantilla_html(
        "Código de acceso",
        f"""<p>Use este código para ingresar al sistema de seguimiento de contratos:</p>
<p style="font-size:32px;letter-spacing:8px;font-weight:700;color:#0b3b60;margin:20px 0">{codigo}</p>
<p>Vence en <b>{minutos} minutos</b> y solo puede usarse una vez.</p>
<p style="color:#6b7280">Si usted no solicitó este código, ignore este mensaje.</p>""",
    )
    return Correo(para, f"Código de acceso: {codigo}", texto, html)


def correo_recordatorio(para: str, nombre: str | None, periodo: str, contratos: list[str], fecha_limite: str | None) -> Correo:
    saludo = f"Hola {nombre}," if nombre else "Hola,"
    lista_txt = "\n".join(f"  - {c}" for c in contratos)
    limite = f" antes del {fecha_limite}" if fecha_limite else ""
    texto = (
        f"{saludo}\n\nTiene contratos pendientes por reportar para el periodo {periodo}{limite}:\n"
        f"{lista_txt}\n\nIngrese en {settings.app_base_url} con su correo institucional.\n"
    )
    lista_html = "".join(f"<li>{c}</li>" for c in contratos)
    html = _plantilla_html(
        f"Reporte pendiente: {periodo}",
        f"""<p>{saludo}</p><p>Tiene contratos pendientes por reportar para el periodo <b>{periodo}</b>{limite}:</p>
<ul>{lista_html}</ul>
<p><a href="{settings.app_base_url}" style="display:inline-block;background:#0b3b60;color:#fff;padding:10px 18px;border-radius:6px;text-decoration:none">Ingresar al sistema</a></p>""",
    )
    return Correo(para, f"Recordatorio: reporte de ejecución {periodo}", texto, html)
