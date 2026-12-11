"""Portal del supervisor: ver sus contratos y reportar la ejecución mensual."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Contrato, ReporteMensual
from ..security import auditar, requiere_supervisor, validar_csrf
from ..services import (
    CAMPOS_SUPERVISOR, contratos_de_supervisor, ejecucion_previa, fecha_limite, limpiar_texto,
    periodo_actual, puede_reportar, reporte_de,
)
from ..web import flash, redirigir, render

router = APIRouter(prefix="/supervisor")

MAX_OBSERVACIONES = 2000


def _contrato_propio(db: Session, contrato_id: int, correo: str) -> Contrato:
    contrato = db.get(Contrato, contrato_id)
    # 404 y no 403: no se revela la existencia de contratos ajenos.
    if not contrato or contrato.correo != correo or contrato.activo is False:
        raise HTTPException(status_code=404, detail="Contrato no encontrado.")
    return contrato


@router.get("")
def inicio(request: Request, usuario: dict = Depends(requiere_supervisor), db: Session = Depends(get_db)):
    periodo = periodo_actual(db)
    filas = []
    for c in contratos_de_supervisor(db, usuario["correo"]):
        filas.append({
            "contrato": c,
            "reporte": reporte_de(db, c.id, periodo),
            "previo": ejecucion_previa(db, c, periodo),
        })
    abierto, motivo = puede_reportar(db)
    pendientes = sum(1 for f in filas if not f["reporte"])
    return render(request, "supervisor/inicio.html", {
        "periodo": periodo, "filas": filas, "abierto": abierto, "motivo": motivo,
        "pendientes": pendientes, "fecha_limite": fecha_limite(db),
    })


@router.get("/contrato/{contrato_id}")
def formulario(contrato_id: int, request: Request, usuario: dict = Depends(requiere_supervisor), db: Session = Depends(get_db)):
    contrato = _contrato_propio(db, contrato_id, usuario["correo"])
    periodo = periodo_actual(db)
    abierto, motivo = puede_reportar(db)
    return render(request, "supervisor/reporte.html", {
        "c": contrato, "periodo": periodo, "reporte": reporte_de(db, contrato.id, periodo),
        "previo": ejecucion_previa(db, contrato, periodo), "abierto": abierto, "motivo": motivo,
        "historial": contrato.reportes[:12], "errores": {}, "valores": {},
    })


@router.post("/contrato/{contrato_id}", dependencies=[Depends(validar_csrf)])
def guardar(
    contrato_id: int,
    request: Request,
    supervisor: str = Form(""),
    cedula: str = Form(""),
    telefono: str = Form(""),
    direccion: str = Form(""),
    departamento: str = Form(""),
    ciudad: str = Form(""),
    porcentaje: str = Form(""),
    observaciones: str = Form(""),
    certifica: str = Form(""),
    usuario: dict = Depends(requiere_supervisor),
    db: Session = Depends(get_db),
):
    contrato = _contrato_propio(db, contrato_id, usuario["correo"])
    periodo = periodo_actual(db)
    abierto, motivo = puede_reportar(db)
    if not abierto:
        flash(request, motivo, "error")
        return redirigir(f"/supervisor/contrato/{contrato_id}")

    valores = {
        "supervisor": supervisor, "cedula": cedula, "telefono": telefono, "direccion": direccion,
        "departamento": departamento, "ciudad": ciudad, "porcentaje": porcentaje, "observaciones": observaciones,
        "certifica": certifica,
    }
    errores: dict[str, str] = {}
    etiquetas = {"supervisor": "nombre", "cedula": "identificación", "telefono": "teléfono",
                 "direccion": "dirección", "departamento": "departamento", "ciudad": "ciudad"}
    for campo in CAMPOS_SUPERVISOR:
        if not limpiar_texto(valores[campo]):
            errores[campo] = f"Ingrese su {etiquetas[campo]}."
    cedula_limpia = cedula.replace(".", "").replace(" ", "")
    if "cedula" not in errores and not cedula_limpia.isdigit():
        errores["cedula"] = "La identificación debe contener solo números."
    tel = "".join(ch for ch in telefono if ch.isdigit())
    if "telefono" not in errores and not 7 <= len(tel) <= 15:
        errores["telefono"] = "Ingrese un teléfono válido (7 a 15 dígitos)."

    # El formulario siempre recibe el porcentaje en escala 0–100.
    fraccion = None
    try:
        valor_num = float(porcentaje.strip().replace("%", "").replace(",", "."))
    except ValueError:
        valor_num = None
    if valor_num is None or valor_num != valor_num:  # vacío, texto o NaN
        errores["porcentaje"] = "Ingrese el porcentaje de ejecución (0 a 100)."
    elif not 0 <= valor_num <= 100:
        errores["porcentaje"] = "El porcentaje debe estar entre 0 y 100."
    else:
        fraccion = valor_num / 100

    observaciones = observaciones.strip()
    if len(observaciones) > MAX_OBSERVACIONES:
        errores["observaciones"] = f"Las observaciones no pueden superar {MAX_OBSERVACIONES} caracteres."
    previo = ejecucion_previa(db, contrato, periodo)
    if "porcentaje" not in errores and previo is not None and fraccion + 1e-9 < previo and len(observaciones) < 10:
        errores["observaciones"] = "La ejecución es menor que la del periodo anterior: explique el motivo en observaciones."
    if not certifica:
        errores["certifica"] = "Debe certificar que la información es veraz."

    if errores:
        return render(request, "supervisor/reporte.html", {
            "c": contrato, "periodo": periodo, "reporte": reporte_de(db, contrato.id, periodo),
            "previo": previo, "abierto": abierto, "motivo": motivo, "historial": contrato.reportes[:12],
            "errores": errores, "valores": valores,
        }, 400)

    contrato.supervisor = supervisor.strip()
    contrato.cedula = cedula_limpia
    contrato.telefono = telefono.strip()
    contrato.direccion = direccion.strip()
    contrato.departamento = departamento.strip()
    contrato.ciudad = ciudad.strip()

    reporte = reporte_de(db, contrato.id, periodo)
    nuevo = reporte is None
    if nuevo:
        reporte = ReporteMensual(contrato_id=contrato.id, anio=periodo.anio, mes=periodo.mes)
        db.add(reporte)
    reporte.porcentaje_ejecucion = round(fraccion, 6)
    reporte.observaciones = observaciones or None
    reporte.reportado_por = usuario["correo"]
    db.commit()
    auditar(db, request, usuario["correo"], "reporte_creado" if nuevo else "reporte_actualizado",
            f"contrato={contrato.numero_contrato} id={contrato.id} periodo={periodo.clave} ejecucion={fraccion:.4f}")
    flash(request, f"Reporte del contrato {contrato.numero_contrato} para {periodo.etiqueta} guardado correctamente.")
    return redirigir("/supervisor")
