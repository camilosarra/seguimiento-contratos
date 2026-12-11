import os
import re
import sys
from pathlib import Path

from datetime import date

import pytest

os.environ.update(
    ENV_FILE="/nonexistent",
    ADMIN_EMAILS="admin@entidad.gov.co",
    EMAIL_BACKEND="console",
    SECRET_KEY="clave-de-pruebas-" + "x" * 32,
)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from seguimiento import database, emailer, services  # noqa: E402
from seguimiento.main import crear_app  # noqa: E402
from seguimiento.models import Contrato  # noqa: E402
from seguimiento.security import limitador_login  # noqa: E402

SUPERVISOR = "ana.perez@entidad.gov.co"
OTRO = "luis.gomez@entidad.gov.co"
ADMIN = "admin@entidad.gov.co"


# Fecha simulada (hora Colombia). Por defecto, dentro de la ventana de reporte:
# el 5 de diciembre de 2026 se reporta noviembre de 2026.
FECHA = {"hoy": date(2026, 12, 5)}


@pytest.fixture(autouse=True)
def fecha_fija(monkeypatch):
    FECHA["hoy"] = date(2026, 12, 5)
    monkeypatch.setattr(services, "hoy", lambda: FECHA["hoy"])
    return FECHA


@pytest.fixture
def app(tmp_path):
    emailer.BANDEJA.clear()
    limitador_login.reiniciar()
    app = crear_app(f"sqlite:///{tmp_path / 'test.db'}")
    db = database.SessionLocal()
    db.add_all([
        Contrato(numero_contrato="408-2018", contratista="Fundación Uno", linea="APOYO TRANSVERSAL",
                 objeto="Obra de infraestructura", subcuenta="PDET",
                 supervisor="Ana Pérez", correo=SUPERVISOR, cedula="111", telefono="3001112233",
                 direccion="Calle 1", departamento="Cundinamarca", ciudad="Bogotá", ejecucion_mes_anterior=0.5),
        Contrato(numero_contrato="409-2018", contratista="Asociación Dos", linea="APOYO TRANSVERSAL",
                 supervisor="Luis Gómez", correo=OTRO, ejecucion_mes_anterior=0.2),
        Contrato(numero_contrato="500-2024", contratista="Sin supervisor", linea="ESTRUCTURACION"),
    ])
    db.commit()
    db.close()
    return app


@pytest.fixture
def client(app):
    return TestClient(app)


def csrf(html: str) -> str:
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def ultimo_codigo() -> str:
    return re.search(r"\b(\d{6})\b", emailer.BANDEJA[-1].texto).group(1)


def ingresar(client, correo: str):
    h = client.get("/ingresar").text
    client.post("/ingresar", data={"correo": correo, "csrf_token": csrf(h)})
    h = client.get("/verificar").text
    return client.post("/verificar", data={"codigo": ultimo_codigo(), "csrf_token": csrf(h)})


def contrato_id(numero: str) -> int:
    db = database.SessionLocal()
    try:
        return db.query(Contrato).filter_by(numero_contrato=numero).one().id
    finally:
        db.close()
