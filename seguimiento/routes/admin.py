"""Panel de administración: dashboard, contratos, periodos, reportes e importación."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..emailer import ErrorEnvio, correo_recordatorio, enviar
from ..models import Auditoria, Contrato, ReporteMensual
from ..security import auditar, correo_valido, normalizar_correo, requiere_admin, validar_csrf
from ..services import (
    FilaEstado, Periodo, excel_historial, excel_pendientes, excel_periodo, fecha_limite, guardar_config,
    importar_excel, limpiar_texto, normalizar_contrato, parse_porcentaje, periodo_actual, recepcion_abierta, reporte_de,
    resumen, tendencia,
)
from ..web import flash, redirigir, render

router = APIRouter(prefix="/admin", dependencies=[Depends(requiere_admin)])

POR_PAGINA = 50
MAX_ARCHIVO = 10 * 1024 * 1024
CAMPOS_EDITABLES = ["numero_contrato", "linea", "contratista", "identificacion_contratista", "subcuenta",
                    "estado_contrato", "objeto",
                    "supervisor", "cedula", "correo", "telefono", "direccion", "departamento", "ciudad"]


def _periodo_param(db: Session, periodo: str | None) -> Periodo:
    if periodo:
        try:
            return Periodo.desde_clave(periodo)
        except ValueError:
            raise HTTPException(status_code=400, detail="Periodo inválido. Use el formato AAAA-MM.")
    return periodo_actual(db)


def _lineas(db: Session) -> list[str]:
    return [l for l in db.scalars(select(Contrato.linea).distinct().order_by(Contrato.linea)) if l]


def _estados_contrato(db: Session) -> list[str]:
    return [e for e in db.scalars(select(Contrato.estado_contrato).distinct().order_by(Contrato.estado_contrato)) if e]


# ---------- Dashboard ----------

@router.get("")
def dashboard(request: Request, periodo: str | None = None, db: Session = Depends(get_db)):
    p = _periodo_param(db, periodo)
    res = resumen(db, p)
    return render(request, "admin/dashboard.html", {
        "res": res, "tendencia": tendencia(db, p), "periodo_activo": periodo_actual(db),
        "abierta": recepcion_abierta(db), "fecha_limite": fecha_limite(db), "seccion": "dashboard",
    })


# ---------- Contratos ----------

@router.get("/contratos")
def contratos(request: Request, q: str = "", linea: str = "", estado: str = "", estado_contrato: str = "",
              pagina: int = 1, db: Session = Depends(get_db)):
    p = periodo_actual(db)
    filas = resumen(db, p).filas
    if estado == "inactivo":
        inactivos = db.scalars(select(Contrato).where(Contrato.activo.is_(False)).order_by(Contrato.numero_contrato))
        filas = [FilaEstado(c, None, None) for c in inactivos]
    elif estado:
        filas = [f for f in filas if f.estado == estado]
    if linea:
        filas = [f for f in filas if (f.contrato.linea or "") == linea]
    if estado_contrato:
        filas = [f for f in filas if (f.contrato.estado_contrato or "") == estado_contrato]
    if q:
        t = q.strip().lower()
        filas = [f for f in filas if any(t in (getattr(f.contrato, c) or "").lower()
                                         for c in ("numero_contrato", "contratista", "supervisor", "correo", "objeto"))]
    total = len(filas)
    paginas = max(1, -(-total // POR_PAGINA))
    pagina = min(max(1, pagina), paginas)
    return render(request, "admin/contratos.html", {
        "filas": filas[(pagina - 1) * POR_PAGINA: pagina * POR_PAGINA], "total": total, "pagina": pagina,
        "paginas": paginas, "q": q, "linea": linea, "estado": estado,
        "estado_contrato": estado_contrato, "lineas": _lineas(db), "estados_contrato": _estados_contrato(db), "periodo": p,
        "seccion": "contratos",
    })


def _datos_contrato(form: dict) -> tuple[dict, dict]:
    datos = {c: limpiar_texto(form.get(c)) for c in CAMPOS_EDITABLES}
    errores = {}
    if not datos["numero_contrato"]:
        errores["numero_contrato"] = "El número de contrato es obligatorio."
    else:
        datos["numero_contrato"] = normalizar_contrato(datos["numero_contrato"])
    if datos["correo"]:
        datos["correo"] = normalizar_correo(datos["correo"])
        if not correo_valido(datos["correo"]):
            errores["correo"] = "Correo no válido."
    ejec = form.get("ejecucion_mes_anterior", "")
    if ejec not in (None, ""):
        valor = parse_porcentaje(str(ejec))
        if valor is None or not 0 <= valor <= 1:
            errores["ejecucion_mes_anterior"] = "Ingrese un porcentaje entre 0 y 100."
        else:
            datos["ejecucion_mes_anterior"] = valor
    return datos, errores


@router.get("/contratos/nuevo")
def nuevo_form(request: Request, db: Session = Depends(get_db)):
    return render(request, "admin/contrato_form.html", {"c": None, "valores": {}, "errores": {},
                                                        "lineas": _lineas(db), "estados_contrato": _estados_contrato(db), "seccion": "contratos"})


@router.post("/contratos/nuevo", dependencies=[Depends(validar_csrf)])
async def nuevo(request: Request, usuario: dict = Depends(requiere_admin), db: Session = Depends(get_db)):
    form = dict(await request.form())
    datos, errores = _datos_contrato(form)
    if errores:
        return render(request, "admin/contrato_form.html", {"c": None, "valores": form, "errores": errores,
                                                            "lineas": _lineas(db), "estados_contrato": _estados_contrato(db), "seccion": "contratos"}, 400)
    contrato = Contrato(activo=True, **datos)
    db.add(contrato)
    db.commit()
    auditar(db, request, usuario["correo"], "contrato_creado", f"id={contrato.id} numero={contrato.numero_contrato}")
    flash(request, f"Contrato {contrato.numero_contrato} creado.")
    return redirigir(f"/admin/contratos/{contrato.id}")


@router.get("/contratos/{contrato_id}")
def detalle(contrato_id: int, request: Request, db: Session = Depends(get_db)):
    contrato = db.get(Contrato, contrato_id)
    if not contrato:
        raise HTTPException(status_code=404, detail="Contrato no encontrado.")
    p = periodo_actual(db)
    return render(request, "admin/contrato.html", {
        "c": contrato, "historial": contrato.reportes, "periodo": p, "reporte": reporte_de(db, contrato.id, p),
        "valores": {}, "errores": {}, "lineas": _lineas(db), "estados_contrato": _estados_contrato(db), "seccion": "contratos",
    })


@router.post("/contratos/{contrato_id}", dependencies=[Depends(validar_csrf)])
async def editar(contrato_id: int, request: Request, usuario: dict = Depends(requiere_admin), db: Session = Depends(get_db)):
    contrato = db.get(Contrato, contrato_id)
    if not contrato:
        raise HTTPException(status_code=404, detail="Contrato no encontrado.")
    form = dict(await request.form())
    datos, errores = _datos_contrato(form)
    if errores:
        p = periodo_actual(db)
        return render(request, "admin/contrato.html", {
            "c": contrato, "historial": contrato.reportes, "periodo": p, "reporte": reporte_de(db, contrato.id, p),
            "valores": form, "errores": errores, "lineas": _lineas(db), "estados_contrato": _estados_contrato(db), "seccion": "contratos",
        }, 400)
    cambios = []
    for campo, valor in datos.items():
        if getattr(contrato, campo) != valor:
            cambios.append(f"{campo}: {getattr(contrato, campo)!r} → {valor!r}")
            setattr(contrato, campo, valor)
    db.commit()
    if cambios:
        auditar(db, request, usuario["correo"], "contrato_editado", f"id={contrato.id}; " + "; ".join(cambios))
    flash(request, "Contrato actualizado." if cambios else "No hubo cambios.")
    return redirigir(f"/admin/contratos/{contrato.id}")


@router.post("/contratos/{contrato_id}/estado", dependencies=[Depends(validar_csrf)])
def cambiar_estado(contrato_id: int, request: Request, usuario: dict = Depends(requiere_admin), db: Session = Depends(get_db)):
    contrato = db.get(Contrato, contrato_id)
    if not contrato:
        raise HTTPException(status_code=404, detail="Contrato no encontrado.")
    contrato.activo = contrato.activo is False
    db.commit()
    accion = "contrato_activado" if contrato.activo else "contrato_desactivado"
    auditar(db, request, usuario["correo"], accion, f"id={contrato.id} numero={contrato.numero_contrato}")
    flash(request, "Contrato activado." if contrato.activo else "Contrato desactivado: ya no aparece a los supervisores ni en los indicadores.")
    return redirigir(f"/admin/contratos/{contrato.id}")


@router.post("/contratos/{contrato_id}/reporte", dependencies=[Depends(validar_csrf)])
def registrar_reporte(contrato_id: int, request: Request, porcentaje: str = Form(...), observaciones: str = Form(""),
                      usuario: dict = Depends(requiere_admin), db: Session = Depends(get_db)):
    """Permite al administrador registrar o corregir el reporte del periodo activo."""
    contrato = db.get(Contrato, contrato_id)
    if not contrato:
        raise HTTPException(status_code=404, detail="Contrato no encontrado.")
    try:
        valor = float(porcentaje.replace("%", "").replace(",", "."))
    except ValueError:
        valor = -1
    if not 0 <= valor <= 100:
        flash(request, "El porcentaje debe estar entre 0 y 100.", "error")
        return redirigir(f"/admin/contratos/{contrato.id}")
    p = periodo_actual(db)
    reporte = reporte_de(db, contrato.id, p)
    anterior = reporte.porcentaje_ejecucion if reporte else None
    if not reporte:
        reporte = ReporteMensual(contrato_id=contrato.id, anio=p.anio, mes=p.mes)
        db.add(reporte)
    reporte.porcentaje_ejecucion = valor / 100
    reporte.observaciones = observaciones.strip() or None
    reporte.reportado_por = usuario["correo"] + " (administrador)"
    db.commit()
    auditar(db, request, usuario["correo"], "reporte_corregido_admin",
            f"contrato id={contrato.id} periodo={p.clave} antes={anterior} ahora={valor / 100:.4f}")
    flash(request, f"Reporte de {p.etiqueta} registrado.")
    return redirigir(f"/admin/contratos/{contrato.id}")


# ---------- Periodo y recordatorios ----------

@router.get("/periodo")
def periodo_form(request: Request, db: Session = Depends(get_db)):
    return render(request, "admin/periodo.html", {
        "periodo": periodo_actual(db), "abierta": recepcion_abierta(db), "fecha_limite": fecha_limite(db),
        "seccion": "periodo",
    })


@router.post("/periodo", dependencies=[Depends(validar_csrf)])
def periodo_guardar(request: Request, periodo: str = Form(...), abierta: str = Form(""), limite: str = Form(""),
                    usuario: dict = Depends(requiere_admin), db: Session = Depends(get_db)):
    try:
        p = Periodo.desde_clave(periodo)
    except (ValueError, AttributeError):
        flash(request, "Periodo inválido.", "error")
        return redirigir("/admin/periodo")
    if limite:
        try:
            date.fromisoformat(limite)
        except ValueError:
            flash(request, "Fecha límite inválida.", "error")
            return redirigir("/admin/periodo")
    guardar_config(db, "periodo", p.clave)
    guardar_config(db, "recepcion_abierta", "1" if abierta else "0")
    guardar_config(db, "fecha_limite", limite)
    auditar(db, request, usuario["correo"], "periodo_configurado", f"periodo={p.clave} abierta={bool(abierta)} limite={limite or '-'}")
    flash(request, f"Periodo activo: {p.etiqueta}. Recepción {'abierta' if abierta else 'cerrada'}.")
    return redirigir("/admin/periodo")


@router.post("/recordatorios", dependencies=[Depends(validar_csrf)])
def recordatorios(request: Request, usuario: dict = Depends(requiere_admin), db: Session = Depends(get_db)):
    p = periodo_actual(db)
    res = resumen(db, p)
    limite = fecha_limite(db)
    enviados, fallidos = 0, []
    for s in res.supervisores_pendientes:
        try:
            enviar(correo_recordatorio(s["correo"], s["nombre"], p.etiqueta, s["contratos"],
                                       limite.strftime("%d/%m/%Y") if limite else None))
            enviados += 1
        except ErrorEnvio:
            fallidos.append(s["correo"])
    auditar(db, request, usuario["correo"], "recordatorios_enviados", f"periodo={p.clave} enviados={enviados} fallidos={len(fallidos)}")
    if fallidos:
        flash(request, f"Se enviaron {enviados} recordatorios. Fallaron {len(fallidos)}: {', '.join(fallidos[:5])}", "error")
    else:
        flash(request, f"Se enviaron {enviados} recordatorios a supervisores con reportes pendientes.")
    return redirigir("/admin")


# ---------- Exportaciones ----------

def _xlsx(contenido: bytes, nombre: str) -> Response:
    return Response(
        contenido,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


@router.get("/exportar/periodo")
def exportar_periodo(request: Request, periodo: str | None = None, usuario: dict = Depends(requiere_admin), db: Session = Depends(get_db)):
    p = _periodo_param(db, periodo)
    auditar(db, request, usuario["correo"], "exportacion", f"periodo={p.clave}")
    return _xlsx(excel_periodo(db, p), f"reporte_contratos_{p.clave}.xlsx")


@router.get("/exportar/pendientes")
def exportar_pendientes(request: Request, periodo: str | None = None, usuario: dict = Depends(requiere_admin), db: Session = Depends(get_db)):
    p = _periodo_param(db, periodo)
    auditar(db, request, usuario["correo"], "exportacion", f"pendientes periodo={p.clave}")
    return _xlsx(excel_pendientes(db, p), f"pendientes_{p.clave}.xlsx")


@router.get("/exportar/historial")
def exportar_historial(request: Request, usuario: dict = Depends(requiere_admin), db: Session = Depends(get_db)):
    auditar(db, request, usuario["correo"], "exportacion", "historial completo")
    return _xlsx(excel_historial(db), f"historial_reportes_{date.today().isoformat()}.xlsx")


@router.get("/reportes")
def reportes(request: Request, db: Session = Depends(get_db)):
    periodos = db.execute(
        select(ReporteMensual.anio, ReporteMensual.mes, func.count(ReporteMensual.id))
        .group_by(ReporteMensual.anio, ReporteMensual.mes)
        .order_by(ReporteMensual.anio.desc(), ReporteMensual.mes.desc())
    ).all()
    return render(request, "admin/reportes.html", {
        "periodos": [{"p": Periodo(a, m), "n": n} for a, m, n in periodos],
        "periodo": periodo_actual(db), "seccion": "reportes",
    })


# ---------- Importación ----------

@router.get("/importar")
def importar_form(request: Request):
    return render(request, "admin/importar.html", {"seccion": "importar"})


@router.post("/importar", dependencies=[Depends(validar_csrf)])
async def importar(request: Request, archivo: UploadFile = File(...), sobrescribir: str = Form(""),
                   usuario: dict = Depends(requiere_admin), db: Session = Depends(get_db)):
    if not (archivo.filename or "").lower().endswith(".xlsx"):
        return render(request, "admin/importar.html", {"seccion": "importar", "error": "Suba un archivo .xlsx."}, 400)
    contenido = await archivo.read(MAX_ARCHIVO + 1)
    if len(contenido) > MAX_ARCHIVO:
        return render(request, "admin/importar.html", {"seccion": "importar", "error": "El archivo supera 10 MB."}, 400)
    resultado = importar_excel(db, contenido, sobrescribir=bool(sobrescribir))
    auditar(db, request, usuario["correo"], "importacion",
            f"archivo={archivo.filename} creados={resultado.creados} actualizados={resultado.actualizados} errores={len(resultado.errores)}")
    return render(request, "admin/importar.html", {"seccion": "importar", "resultado": resultado})


# ---------- Auditoría ----------

@router.get("/auditoria")
def auditoria(request: Request, q: str = "", pagina: int = 1, db: Session = Depends(get_db)):
    consulta = select(Auditoria)
    if q:
        patron = f"%{q.strip()}%"
        consulta = consulta.where(or_(Auditoria.usuario.ilike(patron), Auditoria.accion.ilike(patron), Auditoria.detalle.ilike(patron)))
    total = db.scalar(select(func.count()).select_from(consulta.subquery()))
    paginas = max(1, -(-total // POR_PAGINA))
    pagina = min(max(1, pagina), paginas)
    eventos = db.scalars(consulta.order_by(Auditoria.id.desc()).offset((pagina - 1) * POR_PAGINA).limit(POR_PAGINA))
    return render(request, "admin/auditoria.html", {
        "eventos": list(eventos), "q": q, "pagina": pagina, "paginas": paginas, "total": total, "seccion": "auditoria",
    })
