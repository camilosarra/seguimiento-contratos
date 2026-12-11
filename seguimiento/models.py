"""Modelos de datos."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def ahora() -> datetime:
    return datetime.now()


class Contrato(Base):
    __tablename__ = "contratos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # El número no es único: hay contratos con el mismo número y distinto contratista.
    numero_contrato: Mapped[str] = mapped_column(String, index=True)

    # Subdirección (columna "SUBDIRECCIÓN (SI APLICA)" del Excel). Conserva el nombre
    # "linea" en la base de datos para no migrar los datos existentes.
    linea: Mapped[str | None] = mapped_column(String)
    contratista: Mapped[str | None] = mapped_column(String)
    identificacion_contratista: Mapped[str | None] = mapped_column(String)
    subcuenta: Mapped[str | None] = mapped_column(String)
    estado_contrato: Mapped[str | None] = mapped_column(String, index=True)
    objeto: Mapped[str | None] = mapped_column(Text)

    supervisor: Mapped[str | None] = mapped_column(String)
    cedula: Mapped[str | None] = mapped_column(String)
    correo: Mapped[str | None] = mapped_column(String, index=True)
    telefono: Mapped[str | None] = mapped_column(String)
    direccion: Mapped[str | None] = mapped_column(String)
    departamento: Mapped[str | None] = mapped_column(String)
    ciudad: Mapped[str | None] = mapped_column(String)

    # Fracción 0–1 tomada de la carga inicial.
    ejecucion_mes_anterior: Mapped[float | None] = mapped_column(Float)

    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado_en: Mapped[datetime | None] = mapped_column(DateTime, default=ahora)
    actualizado_en: Mapped[datetime | None] = mapped_column(DateTime, default=ahora, onupdate=ahora)

    reportes: Mapped[list["ReporteMensual"]] = relationship(
        back_populates="contrato", order_by="desc(ReporteMensual.anio), desc(ReporteMensual.mes)"
    )


class ReporteMensual(Base):
    __tablename__ = "reportes_mensuales"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    contrato_id: Mapped[int] = mapped_column(ForeignKey("contratos.id"), index=True)

    # Fracción 0–1.
    porcentaje_ejecucion: Mapped[float] = mapped_column(Float)
    # Estado del contrato que declaró el supervisor en este reporte.
    estado_contrato: Mapped[str | None] = mapped_column(String)
    observaciones: Mapped[str | None] = mapped_column(Text)

    mes: Mapped[int] = mapped_column(Integer)
    anio: Mapped[int] = mapped_column(Integer)

    reportado_por: Mapped[str | None] = mapped_column(String)
    creado_en: Mapped[datetime | None] = mapped_column(DateTime, default=ahora)
    actualizado_en: Mapped[datetime | None] = mapped_column(DateTime, default=ahora, onupdate=ahora)

    contrato: Mapped[Contrato] = relationship(back_populates="reportes")


class CodigoAcceso(Base):
    """Código de un solo uso enviado al correo. Solo se guarda su hash."""

    __tablename__ = "codigos_acceso"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    correo: Mapped[str] = mapped_column(String, index=True)
    codigo_hash: Mapped[str] = mapped_column(String)
    expira_en: Mapped[datetime] = mapped_column(DateTime)
    intentos: Mapped[int] = mapped_column(Integer, default=0)
    usado: Mapped[bool] = mapped_column(Boolean, default=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime, default=ahora)


class Configuracion(Base):
    __tablename__ = "configuracion"

    clave: Mapped[str] = mapped_column(String, primary_key=True)
    valor: Mapped[str] = mapped_column(String)


class Auditoria(Base):
    __tablename__ = "auditoria"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=ahora, index=True)
    usuario: Mapped[str | None] = mapped_column(String, index=True)
    accion: Mapped[str] = mapped_column(String, index=True)
    detalle: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(String)
