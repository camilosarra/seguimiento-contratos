"""Portal del supervisor: ver sus contratos y reportar la ejecución mensual.

Un supervisor solo ve los contratos asociados a su correo. El administrador puede
abrir este portal en modo prueba, eligiendo el supervisor que quiere simular.
"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Contrato, ReporteMensual
from ..security import (
    RequiereLogin, auditar, es_admin, es_supervisor, normalizar_correo, usuario_actual, validar_csrf,
)
from ..services import (
    CAMPOS_CONTRATO_COMPLETAR, CAMPOS_SUPERVISOR, DIA_FIN_REPORTE, campos_faltantes, DIA_INICIO_REPORTE, ESTADOS_CONTRATO, MESES, contratos_de_supervisor,
    ejecucion_previa_detalle, fecha_limite, limpiar_texto, periodo_actual, proxima_ventana, puede_reportar,
    reporte_de,
)
from ..web import flash, redirigir, render

router = APIRouter(prefix="/supervisor")

MAX_OBSERVACIONES = 2000
MIN_JUSTIFICACION = 20


@dataclass
class Portal:
    correo_sesion: str
    correo: str | None  # supervisor cuyos contratos se muestran
    prueba: bool  # administrador simulando a un supervisor


def portal(request: Request, db: Session = Depends(get_db)) -> Portal:
    usuario = usuario_actual(request)
    if not usuario:
        raise RequiereLogin()
    if usuario["rol"] == "admin" and es_admin(usuario["correo"]):
        return Portal(usuario["correo"], request.session.get("como"), True)
    if usuario["rol"] == "supervisor" or es_supervisor(db, usuario["correo"]):
        return Portal(usuario["correo"], usuario["correo"], False)
    raise HTTPException(status_code=403, detail="Esta sección es para supervisores.")


def _supervisores(db: Session) -> list[dict]:
    filas = db.execute(
        select(Contrato.correo, func.max(Contrato.supervisor), func.count())
        .where(Contrato.correo.is_not(None), Contrato.activo.is_not(False))
        .group_by(Contrato.correo).order_by(func.max(Contrato.supervisor))
    )
    return [{"correo": c, "nombre": n, "contratos": k} for c, n, k in filas]


def _contrato_propio(db: Session, contrato_id: int, p: Portal) -> Contrato:
    contrato = db.get(Contrato, contrato_id)
    # 404 y no 403: no se revela la existencia de contratos ajenos.
    if not contrato or not p.correo or contrato.correo != p.correo or contrato.activo is False:
        raise HTTPException(status_code=404, detail="Contrato no encontrado.")
    return contrato


def _ventana() -> dict:
    abierto, motivo = puede_reportar()
    sig = proxima_ventana()
    return {
        "abierto": abierto, "motivo": motivo, "fecha_limite": fecha_limite(),
        "ventana_texto": f"del {DIA_INICIO_REPORTE} al {DIA_FIN_REPORTE} de cada mes",
        "proxima_texto": f"{DIA_INICIO_REPORTE} al {DIA_FIN_REPORTE} de {MESES[sig.month - 1]} de {sig.year}",
    }


@router.get("")
def inicio(request: Request, como: str | None = None, p: Portal = Depends(portal), db: Session = Depends(get_db)):
    if p.prueba and como is not None:
        correo = normalizar_correo(como)
        if correo and not es_supervisor(db, correo):
            flash(request, "Ese correo no tiene contratos activos asignados.", "error")
            correo = None
        request.session["como"] = correo or None
        return redirigir("/supervisor")
    periodo = periodo_actual()
    filas = []
    for c in (contratos_de_supervisor(db, p.correo) if p.correo else []):
        previo, origen = ejecucion_previa_detalle(db, c, periodo)
        filas.append({"contrato": c, "reporte": reporte_de(db, c.id, periodo), "previo": previo, "origen": origen})
    pendientes = sum(1 for f in filas if not f["reporte"])
    return render(request, "supervisor/inicio.html", {
        "periodo": periodo, "filas": filas, "pendientes": pendientes, "portal": p,
        "supervisores": _supervisores(db) if p.prueba else [], **_ventana(),
    })


def _contexto_formulario(db: Session, contrato: Contrato, p: Portal, errores: dict, valores: dict) -> dict:
    periodo = periodo_actual()
    previo, origen = ejecucion_previa_detalle(db, contrato, periodo)
    return {
        "c": contrato, "periodo": periodo, "reporte": reporte_de(db, contrato.id, periodo),
        "previo": previo, "origen_previo": origen, "historial": contrato.reportes[:12],
        "estados": ESTADOS_CONTRATO, "errores": errores, "valores": valores, "portal": p,
        "min_justificacion": MIN_JUSTIFICACION, "faltantes": campos_faltantes(contrato),
        "etiquetas_contrato": CAMPOS_CONTRATO_COMPLETAR, "supervisores": _supervisores(db) if p.prueba else [],
        **_ventana(),
    }


@router.get("/contrato/{contrato_id}")
def formulario(contrato_id: int, request: Request, p: Portal = Depends(portal), db: Session = Depends(get_db)):
    contrato = _contrato_propio(db, contrato_id, p)
    return render(request, "supervisor/reporte.html", _contexto_formulario(db, contrato, p, {}, {}))


@router.post("/contrato/{contrato_id}", dependencies=[Depends(validar_csrf)])
def guardar(
    contrato_id: int,
    request: Request,
    estado_contrato: str = Form(""),
    supervisor: str = Form(""),
    cedula: str = Form(""),
    telefono: str = Form(""),
    porcentaje: str = Form(""),
    observaciones: str = Form(""),
    certifica: str = Form(""),
    contratista: str = Form(""),
    objeto: str = Form(""),
    subcuenta: str = Form(""),
    linea: str = Form(""),
    p: Portal = Depends(portal),
    db: Session = Depends(get_db),
):
    contrato = _contrato_propio(db, contrato_id, p)
    periodo = periodo_actual()
    abierto, motivo = puede_reportar()
    # Fuera de la ventana solo el administrador (en modo prueba) puede guardar.
    if not abierto and not p.prueba:
        flash(request, motivo, "error")
        return redirigir(f"/supervisor/contrato/{contrato_id}")

    valores = {
        "estado_contrato": estado_contrato, "supervisor": supervisor, "cedula": cedula, "telefono": telefono,
        "porcentaje": porcentaje, "observaciones": observaciones, "certifica": certifica,
    }
    errores: dict[str, str] = {}
    # Los datos del contrato que llegaron vacíos son obligatorios para poder reportar.
    faltantes = campos_faltantes(contrato)
    completar = {"contratista": contratista, "objeto": objeto, "subcuenta": subcuenta, "linea": linea}
    for campo in faltantes:
        valores[campo] = completar[campo]
        if not limpiar_texto(completar[campo]):
            errores[campo] = f"Complete el campo {CAMPOS_CONTRATO_COMPLETAR[campo].lower()} para poder reportar."
    if estado_contrato not in ESTADOS_CONTRATO:
        errores["estado_contrato"] = "Seleccione el estado del contrato."
    etiquetas = {"supervisor": "nombre", "cedula": "cédula", "telefono": "número de contacto"}
    for campo in CAMPOS_SUPERVISOR:
        if not limpiar_texto(valores[campo]):
            errores[campo] = f"Ingrese su {etiquetas[campo]}."
    cedula_limpia = cedula.replace(".", "").replace(",", "").replace(" ", "")
    if "cedula" not in errores and not cedula_limpia.isdigit():
        errores["cedula"] = "La cédula debe contener solo números."
    tel = "".join(ch for ch in telefono if ch.isdigit())
    if "telefono" not in errores and not 7 <= len(tel) <= 15:
        errores["telefono"] = "Ingrese un número de contacto válido (7 a 15 dígitos)."

    # El formulario siempre recibe el porcentaje en escala 0–100.
    fraccion = None
    try:
        valor_num = float(porcentaje.strip().replace("%", "").replace(",", "."))
    except ValueError:
        valor_num = None
    if valor_num is None or valor_num != valor_num:  # vacío, texto o NaN
        errores["porcentaje"] = "Ingrese el porcentaje de ejecución técnica (0 a 100)."
    elif not 0 <= valor_num <= 100:
        errores["porcentaje"] = "El porcentaje debe estar entre 0 y 100."
    else:
        fraccion = valor_num / 100

    observaciones = observaciones.strip()
    if len(observaciones) > MAX_OBSERVACIONES:
        errores["observaciones"] = f"Las observaciones no pueden superar {MAX_OBSERVACIONES} caracteres."
    previo, origen = ejecucion_previa_detalle(db, contrato, periodo)
    if "porcentaje" not in errores and previo is not None and fraccion + 1e-9 < previo \
            and len(observaciones) < MIN_JUSTIFICACION:
        errores["observaciones"] = (
            f"El porcentaje es menor que el anterior ({previo * 100:.1f} %, {origen}). "
            f"Si aplica, explique el motivo en observaciones (mínimo {MIN_JUSTIFICACION} caracteres)."
        ).replace(".0 %", " %")
    if not certifica:
        errores["certifica"] = "Debe certificar que la información es veraz."

    if errores:
        return render(request, "supervisor/reporte.html",
                      _contexto_formulario(db, contrato, p, errores, valores), 400)

    contrato.supervisor = supervisor.strip()
    contrato.cedula = cedula_limpia
    contrato.telefono = telefono.strip()
    contrato.estado_contrato = estado_contrato
    completados = []
    for campo in faltantes:
        setattr(contrato, campo, " ".join(completar[campo].split())[:4000])
        completados.append(campo)

    reporte = reporte_de(db, contrato.id, periodo)
    nuevo = reporte is None
    if nuevo:
        reporte = ReporteMensual(contrato_id=contrato.id, anio=periodo.anio, mes=periodo.mes)
        db.add(reporte)
    reporte.porcentaje_ejecucion = round(fraccion, 6)
    reporte.estado_contrato = estado_contrato
    reporte.observaciones = observaciones or None
    reporte.reportado_por = p.correo_sesion + (" (administrador, modo prueba)" if p.prueba else "")
    db.commit()
    accion = ("reporte_creado" if nuevo else "reporte_actualizado") + ("_prueba_admin" if p.prueba else "")
    auditar(db, request, p.correo_sesion, accion,
            f"contrato={contrato.numero_contrato} id={contrato.id} periodo={periodo.clave} "
            f"ejecucion={fraccion:.4f} estado={estado_contrato}"
            + (f" completó={','.join(completados)}" if completados else "") + (f" como={p.correo}" if p.prueba else ""))
    flash(request, f"Reporte del contrato {contrato.numero_contrato} para {periodo.etiqueta} guardado correctamente.")
    return redirigir("/supervisor")
