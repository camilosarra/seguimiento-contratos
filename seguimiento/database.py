"""Conexión a la base de datos y migraciones ligeras."""
from __future__ import annotations

import logging
from collections.abc import Iterator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

log = logging.getLogger("seguimiento")


class Base(DeclarativeBase):
    pass


engine: Engine | None = None
SessionLocal: sessionmaker[Session] = sessionmaker(autocommit=False, autoflush=False)


def configurar(url: str) -> Engine:
    """Crea el engine. Se llama al iniciar la app (y en las pruebas)."""
    global engine
    kwargs: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(url, **kwargs)
    SessionLocal.configure(bind=engine)
    return engine


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Columnas que se agregaron después de la primera versión del sistema.
# Al iniciar se crean si no existen, para no perder los datos ya cargados.
_COLUMNAS_NUEVAS = {
    "contratos": {
        "activo": "BOOLEAN DEFAULT TRUE",
        "estado_contrato": "VARCHAR",
        "objeto": "TEXT",
        "creado_en": "TIMESTAMP",
        "actualizado_en": "TIMESTAMP",
    },
    "reportes_mensuales": {
        "reportado_por": "VARCHAR",
        "estado_contrato": "VARCHAR",
        "creado_en": "TIMESTAMP",
        "actualizado_en": "TIMESTAMP",
    },
}

_TEXTOS_CONTRATO = [
    "linea", "contratista", "identificacion_contratista", "subcuenta", "supervisor",
    "cedula", "correo", "telefono", "direccion", "departamento", "ciudad",
    "estado_contrato", "objeto",
]


def preparar_esquema(eng: Engine) -> None:
    """Crea tablas faltantes, agrega columnas nuevas y limpia valores 'nan'."""
    from . import models  # noqa: F401  (registra los modelos)

    insp = inspect(eng)
    existentes = set(insp.get_table_names())
    with eng.begin() as conn:
        for tabla, columnas in _COLUMNAS_NUEVAS.items():
            if tabla not in existentes:
                continue
            actuales = {c["name"] for c in insp.get_columns(tabla)}
            for nombre, tipo in columnas.items():
                if nombre not in actuales:
                    log.info("Migración: agregando %s.%s", tabla, nombre)
                    conn.execute(text(f"ALTER TABLE {tabla} ADD COLUMN {nombre} {tipo}"))
        if "contratos" in existentes:
            # La carga original guardaba celdas vacías del Excel como el texto 'nan'.
            for col in _TEXTOS_CONTRATO:
                conn.execute(text(
                    f"UPDATE contratos SET {col} = NULL "
                    f"WHERE lower(trim({col})) IN ('nan', 'none', '')"
                ))
            conn.execute(text("UPDATE contratos SET correo = lower(trim(correo)) WHERE correo IS NOT NULL"))
            conn.execute(text("UPDATE contratos SET activo = TRUE WHERE activo IS NULL"))

    Base.metadata.create_all(bind=eng)

    # Un reporte por contrato y periodo. Si hay duplicados históricos se conserva
    # la restricción lógica en la aplicación y se avisa en el log.
    try:
        with eng.begin() as conn:
            conn.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_reporte_contrato_periodo "
                "ON reportes_mensuales (contrato_id, anio, mes)"
            ))
    except Exception as exc:  # pragma: no cover - depende de datos históricos
        log.warning("No se creó el índice único de reportes (hay duplicados previos): %s", exc)
