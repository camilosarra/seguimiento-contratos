"""Configuración leída desde variables de entorno.

Ningún secreto vive en el código: la base de datos, la clave de sesión y el
correo se configuran en el entorno (Render, .env local o variables del sistema).
"""
from __future__ import annotations

import os
import secrets
import logging
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("seguimiento")


def _cargar_dotenv(ruta: Path) -> None:
    """Carga un .env simple (CLAVE=valor) sin dependencias externas."""
    if not ruta.exists():
        return
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, valor = linea.split("=", 1)
        os.environ.setdefault(clave.strip(), valor.strip().strip('"').strip("'"))


def _bool(valor: str | None, defecto: bool = False) -> bool:
    if valor is None or valor == "":
        return defecto
    return valor.strip().lower() in {"1", "true", "si", "sí", "yes", "on"}


@dataclass
class Settings:
    database_url: str
    secret_key: str
    admin_emails: set[str]
    app_base_url: str
    entidad: str
    cookie_secure: bool
    email_backend: str
    email_from: str
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    smtp_starttls: bool
    resend_api_key: str
    otp_minutos: int
    sesion_horas: int
    otp_max_intentos: int = 5
    otp_espera_reenvio_seg: int = 60
    otp_max_por_hora: int = 5
    secret_generada: bool = field(default=False)

    @classmethod
    def desde_entorno(cls) -> "Settings":
        _cargar_dotenv(Path(os.getenv("ENV_FILE", ".env")))
        url = os.getenv("DATABASE_URL", "sqlite:///./seguimiento.db")
        # Render entrega URLs "postgres://"; SQLAlchemy exige "postgresql://".
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]
        # SQLAlchemy 2.1 cambió el driver por defecto de PostgreSQL: se fija psycopg2.
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg2://" + url[len("postgresql://"):]
        secret = os.getenv("SECRET_KEY", "")
        generada = False
        if not secret:
            secret = secrets.token_urlsafe(48)
            generada = True
        admins = {
            e.strip().lower()
            for e in os.getenv("ADMIN_EMAILS", "").split(",")
            if e.strip()
        }
        return cls(
            database_url=url,
            secret_key=secret,
            admin_emails=admins,
            app_base_url=os.getenv("APP_BASE_URL", "http://localhost:8000").rstrip("/"),
            entidad=os.getenv("APP_ENTIDAD", "Agencia de Renovación del Territorio"),
            cookie_secure=_bool(os.getenv("COOKIE_SECURE"), False),
            email_backend=os.getenv("EMAIL_BACKEND", "console").strip().lower(),
            email_from=os.getenv("EMAIL_FROM", "Seguimiento de Contratos <no-responder@localhost>"),
            smtp_host=os.getenv("SMTP_HOST", ""),
            smtp_port=int(os.getenv("SMTP_PORT", "587")),
            smtp_user=os.getenv("SMTP_USER", ""),
            smtp_password=os.getenv("SMTP_PASSWORD", ""),
            smtp_starttls=_bool(os.getenv("SMTP_STARTTLS"), True),
            resend_api_key=os.getenv("RESEND_API_KEY", ""),
            otp_minutos=int(os.getenv("OTP_MINUTOS", "10")),
            sesion_horas=int(os.getenv("SESION_HORAS", "8")),
            secret_generada=generada,
        )

    def advertencias(self) -> list[str]:
        avisos = []
        if self.secret_generada:
            avisos.append("SECRET_KEY no está configurada: las sesiones se cerrarán en cada reinicio.")
        if not self.admin_emails:
            avisos.append("ADMIN_EMAILS está vacío: nadie puede entrar al panel de administración.")
        if self.email_backend == "console":
            avisos.append("EMAIL_BACKEND=console: los códigos se imprimen en el log y no se envían por correo.")
        if self.database_url.startswith("sqlite"):
            avisos.append("Usando SQLite local. En producción configure DATABASE_URL de PostgreSQL.")
        return avisos


settings = Settings.desde_entorno()
