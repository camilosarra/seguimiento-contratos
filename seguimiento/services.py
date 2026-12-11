"""Lógica de negocio: periodos, indicadores, importación y exportación a Excel."""
from __future__ import annotations

import io
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .models import Configuracion, Contrato, ReporteMensual

ZONA = ZoneInfo("America/Bogota")
# Ventana de reporte: del día 1 al 9 de cada mes se reporta la ejecución del mes anterior.
DIA_INICIO_REPORTE = 1
DIA_FIN_REPORTE = 9

# Lista cerrada de estados del contrato (la elige el supervisor en cada reporte).
ESTADOS_CONTRATO = [
    "En legalización", "En ejecución", "Suspendido", "Terminado", "Terminado anticipadamente",
    "En liquidación", "Liquidado", "Siniestrado", "En incumplimiento",
]

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]


# ---------- Texto ----------

def sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


def limpiar_texto(valor) -> str | None:
    if valor is None:
        return None
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    texto = str(valor).strip()
    if texto.lower() in {"", "nan", "none", "null", "n/a", "na", "-"}:
        return None
    return texto


def normalizar_contrato(numero) -> str:
    texto = limpiar_texto(numero) or ""
    if any(ch.isalpha() for ch in texto):
        # Identificadores como "ACUERDO SEPARADO-2026": se conservan legibles.
        return " ".join(texto.split())
    texto = texto.replace(" ", "")
    if "-" not in texto:
        return texto
    parte, _, anio = texto.partition("-")
    try:
        parte = str(int(parte))
    except ValueError:
        pass
    return f"{parte}-{anio}"


def parse_porcentaje(valor) -> float | None:
    """Convierte '85', '85,5', '85%' o 0.85 a fracción 0–1. None si no es válido."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, (int, float)):
        numero = float(valor)
        return numero / 100 if numero > 1 else numero
    texto = str(valor).strip().replace("%", "").replace(",", ".")
    try:
        numero = float(texto)
    except ValueError:
        return None
    return numero / 100


def formato_pct(fraccion: float | None) -> str:
    if fraccion is None:
        return "—"
    return f"{fraccion * 100:.1f}%".replace(".", ",")


# ---------- Periodo de reporte ----------

@dataclass
class Periodo:
    anio: int
    mes: int

    @property
    def etiqueta(self) -> str:
        return f"{MESES[self.mes - 1].capitalize()} {self.anio}"

    @property
    def clave(self) -> str:
        return f"{self.anio}-{self.mes:02d}"

    def anterior(self) -> "Periodo":
        return Periodo(self.anio - 1, 12) if self.mes == 1 else Periodo(self.anio, self.mes - 1)

    @classmethod
    def desde_clave(cls, clave: str) -> "Periodo":
        anio, mes = clave.split("-")
        p = cls(int(anio), int(mes))
        if not 1 <= p.mes <= 12 or not 2000 <= p.anio <= 2100:
            raise ValueError("Periodo fuera de rango")
        return p


def _config(db: Session, clave: str, defecto: str | None = None) -> str | None:
    fila = db.get(Configuracion, clave)
    return fila.valor if fila else defecto


def guardar_config(db: Session, clave: str, valor: str) -> None:
    fila = db.get(Configuracion, clave)
    if fila:
        fila.valor = valor
    else:
        db.add(Configuracion(clave=clave, valor=valor))
    db.commit()


def hoy() -> date:
    """Fecha actual en Colombia (el servidor corre en UTC)."""
    return datetime.now(ZONA).date()


def periodo_actual(db: Session | None = None) -> Periodo:
    """Mes que se reporta: el anterior al mes en curso."""
    h = hoy()
    return Periodo(h.year, h.month).anterior()


def fecha_limite(db: Session | None = None) -> date:
    h = hoy()
    return date(h.year, h.month, DIA_FIN_REPORTE)


def recepcion_abierta(db: Session | None = None) -> bool:
    return DIA_INICIO_REPORTE <= hoy().day <= DIA_FIN_REPORTE


def proxima_ventana() -> date:
    h = hoy()
    return date(h.year + 1, 1, DIA_INICIO_REPORTE) if h.month == 12 else date(h.year, h.month + 1, DIA_INICIO_REPORTE)


def puede_reportar(db: Session | None = None) -> tuple[bool, str]:
    if recepcion_abierta():
        return True, ""
    p = periodo_actual()
    return False, (
        f"No cumplió con el plazo establecido para el ingreso de la información. El reporte de {p.etiqueta} "
        f"debía registrarse entre el {DIA_INICIO_REPORTE} y el {DIA_FIN_REPORTE} de "
        f"{MESES[hoy().month - 1]}. Comuníquese con el administrador del sistema."
    )


def normalizar_estado(valor) -> str | None:
    """Lleva un estado escrito a mano ('EN EJECUCIÓN') al valor de la lista cerrada."""
    texto = limpiar_texto(valor)
    if not texto:
        return None
    clave = " ".join(sin_tildes(texto).lower().split())
    for estado in ESTADOS_CONTRATO:
        if sin_tildes(estado).lower() == clave:
            return estado
    if clave in {"incumplimiento", "en proceso de incumplimiento"}:
        return "En incumplimiento"
    if clave in {"terminado anticipado", "terminacion anticipada"}:
        return "Terminado anticipadamente"
    return texto


# ---------- Consultas ----------

def contratos_de_supervisor(db: Session, correo: str) -> list[Contrato]:
    return list(db.scalars(
        select(Contrato).where(Contrato.correo == correo, Contrato.activo.is_not(False))
        .order_by(Contrato.numero_contrato)
    ))


def reporte_de(db: Session, contrato_id: int, periodo: Periodo) -> ReporteMensual | None:
    return db.scalar(
        select(ReporteMensual).where(
            ReporteMensual.contrato_id == contrato_id,
            ReporteMensual.anio == periodo.anio,
            ReporteMensual.mes == periodo.mes,
        ).order_by(ReporteMensual.id.desc()).limit(1)
    )


def ejecucion_previa(db: Session, contrato: Contrato, periodo: Periodo) -> float | None:
    """Último porcentaje reportado antes del periodo; si no hay, el de la carga inicial."""
    return ejecucion_previa_detalle(db, contrato, periodo)[0]


def ejecucion_previa_detalle(db: Session, contrato: Contrato, periodo: Periodo) -> tuple[float | None, str]:
    """(porcentaje, de dónde sale) para mostrarlo como referencia al supervisor."""
    previo = db.scalar(
        select(ReporteMensual).where(
            ReporteMensual.contrato_id == contrato.id,
            (ReporteMensual.anio * 100 + ReporteMensual.mes) < periodo.anio * 100 + periodo.mes,
        ).order_by(ReporteMensual.anio.desc(), ReporteMensual.mes.desc(), ReporteMensual.id.desc()).limit(1)
    )
    if previo:
        return previo.porcentaje_ejecucion, f"reportado para {Periodo(previo.anio, previo.mes).etiqueta}"
    return contrato.ejecucion_mes_anterior, "última ejecución registrada en la base de contratos"


CAMPOS_SUPERVISOR = ["supervisor", "cedula", "telefono"]
# Datos del contrato que el supervisor debe completar si llegaron vacíos en la base.
CAMPOS_CONTRATO_COMPLETAR = {
    "contratista": "Contratista", "objeto": "Objeto", "subcuenta": "Subcuenta",
    "linea": "Subdirección (si aplica)",
}


def campos_faltantes(contrato: Contrato) -> list[str]:
    return [c for c in CAMPOS_CONTRATO_COMPLETAR if not limpiar_texto(getattr(contrato, c))]


def plazo_vencido(periodo: Periodo) -> bool:
    """True si ya no se puede reportar ese periodo (pasó el día 9 del mes siguiente)."""
    actual = periodo_actual()
    if (periodo.anio, periodo.mes) < (actual.anio, actual.mes):
        return True
    return (periodo.anio, periodo.mes) == (actual.anio, actual.mes) and not recepcion_abierta()


def datos_supervisor_completos(contrato: Contrato) -> bool:
    return all(limpiar_texto(getattr(contrato, c)) for c in CAMPOS_SUPERVISOR + ["correo"])


# ---------- Indicadores ----------

@dataclass
class FilaEstado:
    contrato: Contrato
    reporte: ReporteMensual | None
    previo: float | None

    @property
    def estado(self) -> str:
        if self.reporte:
            return "reportado"
        if not self.contrato.correo:
            return "sin_supervisor"
        return "pendiente"


@dataclass
class Resumen:
    periodo: Periodo
    filas: list[FilaEstado]
    total: int = 0
    reportados: int = 0
    pendientes: int = 0
    sin_supervisor: int = 0
    cumplimiento: float = 0.0
    ejecucion_promedio: float | None = None
    por_linea: list[dict] = field(default_factory=list)
    por_estado: list[dict] = field(default_factory=list)
    distribucion: list[dict] = field(default_factory=list)
    supervisores_pendientes: list[dict] = field(default_factory=list)
    alertas: list[FilaEstado] = field(default_factory=list)
    vencido: bool = False


def estado_periodo(db: Session, periodo: Periodo) -> list[FilaEstado]:
    contratos = list(db.scalars(
        select(Contrato).where(Contrato.activo.is_not(False)).order_by(Contrato.numero_contrato)
    ))
    reportes = db.scalars(
        select(ReporteMensual).where(ReporteMensual.anio == periodo.anio, ReporteMensual.mes == periodo.mes)
        .order_by(ReporteMensual.id)
    )
    por_contrato = {r.contrato_id: r for r in reportes}  # el último gana
    # Último reporte anterior al periodo para cada contrato (una sola consulta).
    previos: dict[int, float] = {}
    clave = periodo.anio * 100 + periodo.mes
    for r in db.scalars(
        select(ReporteMensual).where((ReporteMensual.anio * 100 + ReporteMensual.mes) < clave)
        .order_by(ReporteMensual.anio, ReporteMensual.mes, ReporteMensual.id)
    ):
        previos[r.contrato_id] = r.porcentaje_ejecucion
    return [
        FilaEstado(c, por_contrato.get(c.id), previos.get(c.id, c.ejecucion_mes_anterior))
        for c in contratos
    ]


def resumen(db: Session, periodo: Periodo) -> Resumen:
    filas = estado_periodo(db, periodo)
    res = Resumen(periodo=periodo, filas=filas, total=len(filas), vencido=plazo_vencido(periodo))
    res.reportados = sum(f.estado == "reportado" for f in filas)
    res.pendientes = sum(f.estado == "pendiente" for f in filas)
    res.sin_supervisor = sum(f.estado == "sin_supervisor" for f in filas)
    res.cumplimiento = res.reportados / res.total if res.total else 0.0
    valores = [f.reporte.porcentaje_ejecucion for f in filas if f.reporte]
    res.ejecucion_promedio = sum(valores) / len(valores) if valores else None

    lineas: dict[str, dict] = defaultdict(lambda: {"total": 0, "reportados": 0, "suma": 0.0})
    for f in filas:
        d = lineas[f.contrato.linea or "Sin subdirección"]
        d["total"] += 1
        if f.reporte:
            d["reportados"] += 1
            d["suma"] += f.reporte.porcentaje_ejecucion
    res.por_linea = sorted(
        (
            {
                "linea": k, "total": v["total"], "reportados": v["reportados"],
                "cumplimiento": v["reportados"] / v["total"] if v["total"] else 0,
                "promedio": v["suma"] / v["reportados"] if v["reportados"] else None,
            }
            for k, v in lineas.items()
        ),
        key=lambda x: -x["total"],
    )

    estados: dict[str, dict] = defaultdict(lambda: {"total": 0, "reportados": 0, "suma": 0.0})
    for f in filas:
        e = (f.reporte.estado_contrato if f.reporte and f.reporte.estado_contrato else f.contrato.estado_contrato)
        d = estados[e or "Sin estado"]
        d["total"] += 1
        if f.reporte:
            d["reportados"] += 1
            d["suma"] += f.reporte.porcentaje_ejecucion
    orden = {e: i for i, e in enumerate(ESTADOS_CONTRATO)}
    res.por_estado = sorted(
        ({"estado": k, "total": v["total"], "reportados": v["reportados"],
          "promedio": v["suma"] / v["reportados"] if v["reportados"] else None} for k, v in estados.items()),
        key=lambda x: orden.get(x["estado"], len(orden)),
    )

    rangos = [("0–25%", 0, 0.25), ("25–50%", 0.25, 0.5), ("50–75%", 0.5, 0.75), ("75–99%", 0.75, 0.9999), ("100%", 0.9999, 2)]
    res.distribucion = [
        {"rango": nombre, "cantidad": sum(1 for v in valores if (v >= lo if lo == 0 else v > lo) and v <= hi)}
        for nombre, lo, hi in rangos
    ]

    sup: dict[str, dict] = {}
    for f in filas:
        if f.estado == "pendiente":
            d = sup.setdefault(f.contrato.correo, {"correo": f.contrato.correo, "nombre": f.contrato.supervisor, "contratos": []})
            d["contratos"].append(f.contrato.numero_contrato)
    res.supervisores_pendientes = sorted(sup.values(), key=lambda x: -len(x["contratos"]))

    # Alertas: retroceso frente al periodo anterior o sin avance.
    res.alertas = [
        f for f in filas
        if f.reporte and f.previo is not None and f.reporte.porcentaje_ejecucion < f.previo - 1e-9
    ]
    return res


def tendencia(db: Session, periodo: Periodo, meses: int = 6) -> list[dict]:
    total = len(list(db.scalars(select(Contrato.id).where(Contrato.activo.is_not(False)))))
    salida = []
    p = periodo
    for _ in range(meses):
        ids = set(db.scalars(
            select(ReporteMensual.contrato_id).join(Contrato).where(
                ReporteMensual.anio == p.anio, ReporteMensual.mes == p.mes, Contrato.activo.is_not(False)
            )
        ))
        salida.append({"periodo": p, "reportados": len(ids), "cumplimiento": len(ids) / total if total else 0})
        p = p.anterior()
    return list(reversed(salida))


# ---------- Exportación a Excel ----------

_AZUL = PatternFill("solid", fgColor="0B3B60")
_ESTADOS = {"reportado": "Reportado", "pendiente": "Pendiente", "sin_supervisor": "Sin supervisor asignado"}


def _etiqueta_estado(estado: str, vencido: bool) -> str:
    return "No reportó a tiempo" if vencido and estado == "pendiente" else _ESTADOS[estado]


def _hoja(ws, titulo: str, encabezados: list[str], filas: list[list], anchos: list[int] | None = None) -> None:
    ws.title = titulo[:31]
    ws.append(encabezados)
    for celda in ws[1]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = _AZUL
        celda.alignment = Alignment(vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 32
    for fila in filas:
        ws.append(fila)
    ws.freeze_panes = "A2"
    if filas:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(encabezados))}{len(filas) + 1}"
    for i, ancho in enumerate(anchos or [18] * len(encabezados), start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho


def _a_bytes(wb: Workbook) -> bytes:
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _pct_celdas(ws, columnas: list[int]) -> None:
    for col in columnas:
        for celda in ws.iter_cols(min_col=col, max_col=col, min_row=2):
            for c in celda:
                c.number_format = "0.0%"


def _ultimo_dia(periodo: Periodo) -> int:
    siguiente = date(periodo.anio + 1, 1, 1) if periodo.mes == 12 else date(periodo.anio, periodo.mes + 1, 1)
    return (siguiente - date(periodo.anio, periodo.mes, 1)).days


def encabezados_base(periodo: Periodo) -> list[str]:
    """Mismas columnas de la base de contratos en Excel: el archivo se puede volver a importar."""
    return [
        "No. CONTRATO", "CONTRATISTA", "ESTADO DEL CONTRATO", "OBJETO", "SUBCUENTA", "SUBDIRECCIÓN (SI APLICA)",
        f"EJECUCION TÉCNICA REAL AL {_ultimo_dia(periodo)} {MESES[periodo.mes - 1].upper()} {periodo.anio}",
        "EJECUCION TÉCNICA REAL REPORTADA MES ANTERIOR", "NOMBRE COMPLETO DEL SUPERVISOR",
        "CÉDULA DE CIUDADANÍA", "CORREO ELECTRÓNICO", "NÚMERO CONTACTO SUPERVISOR",
    ]


def excel_periodo(db: Session, periodo: Periodo) -> bytes:
    res = resumen(db, periodo)
    wb = Workbook()
    ws = wb.active
    encabezados = encabezados_base(periodo) + [
        "VARIACIÓN", "OBSERVACIONES", "ESTADO DEL REPORTE", "FECHA DE REPORTE", "REPORTADO POR",
    ]
    filas = []
    for f in res.filas:
        c, r = f.contrato, f.reporte
        actual = r.porcentaje_ejecucion if r else None
        variacion = actual - f.previo if actual is not None and f.previo is not None else None
        filas.append([
            c.numero_contrato, c.contratista, (r.estado_contrato if r and r.estado_contrato else c.estado_contrato),
            c.objeto, c.subcuenta, c.linea, actual, f.previo, c.supervisor, c.cedula, c.correo, c.telefono,
            variacion, r.observaciones if r else None, _etiqueta_estado(f.estado, res.vencido),
            (r.actualizado_en or r.creado_en) if r else None, r.reportado_por if r else None,
        ])
    _hoja(ws, f"Reporte {periodo.clave}", encabezados, filas,
          [16, 40, 20, 60, 12, 34, 16, 16, 32, 16, 34, 16, 11, 50, 22, 18, 30])
    _pct_celdas(ws, [7, 8, 13])
    for celda in ws["P"][1:]:
        celda.number_format = "dd/mm/yyyy hh:mm"

    resumen_ws = wb.create_sheet("Resumen")
    _hoja(resumen_ws, "Resumen", ["Indicador", "Valor"], [
        ["Periodo", res.periodo.etiqueta],
        ["Contratos activos", res.total],
        ["Reportados", res.reportados],
        ["Pendientes", res.pendientes],
        ["Sin supervisor asignado", res.sin_supervisor],
        ["Cumplimiento de reporte", res.cumplimiento],
        ["Ejecución promedio reportada", res.ejecucion_promedio],
        ["Contratos con retroceso en ejecución", len(res.alertas)],
        ["Generado", datetime.now(ZONA).strftime("%d/%m/%Y %H:%M")],
    ], [36, 24])
    for fila in (7, 8):
        resumen_ws.cell(row=fila, column=2).number_format = "0.0%"

    sub_ws = wb.create_sheet("Por subdirección")
    _hoja(sub_ws, "Por subdirección", ["Subdirección", "Contratos", "Reportados", "Cumplimiento", "Ejecución promedio"],
          [[d["linea"], d["total"], d["reportados"], d["cumplimiento"], d["promedio"]] for d in res.por_linea],
          [50, 12, 12, 14, 18])
    _pct_celdas(sub_ws, [4, 5])

    est_ws = wb.create_sheet("Por estado")
    _hoja(est_ws, "Por estado", ["Estado del contrato", "Contratos", "Reportados", "Ejecución promedio"],
          [[d["estado"], d["total"], d["reportados"], d["promedio"]] for d in res.por_estado],
          [30, 12, 12, 18])
    _pct_celdas(est_ws, [4])
    return _a_bytes(wb)


def excel_historial(db: Session) -> bytes:
    wb = Workbook()
    ws = wb.active
    reportes = db.scalars(
        select(ReporteMensual).options(selectinload(ReporteMensual.contrato))
        .order_by(ReporteMensual.anio, ReporteMensual.mes, ReporteMensual.contrato_id)
    )
    filas = [
        [f"{r.anio}-{r.mes:02d}", r.contrato.numero_contrato, r.contrato.contratista,
         r.estado_contrato or r.contrato.estado_contrato, r.contrato.subcuenta, r.contrato.linea,
         r.porcentaje_ejecucion, r.observaciones, r.contrato.supervisor, r.contrato.correo,
         r.actualizado_en or r.creado_en, r.reportado_por]
        for r in reportes
    ]
    _hoja(ws, "Historial", ["Periodo", "No. contrato", "Contratista", "Estado del contrato", "Subcuenta",
                            "Subdirección", "Ejecución técnica", "Observaciones", "Supervisor", "Correo",
                            "Fecha de reporte", "Reportado por"],
          filas, [10, 16, 40, 20, 12, 34, 12, 50, 32, 34, 18, 30])
    _pct_celdas(ws, [7])
    for celda in ws["K"][1:]:
        celda.number_format = "dd/mm/yyyy hh:mm"
    return _a_bytes(wb)


def excel_pendientes(db: Session, periodo: Periodo) -> bytes:
    res = resumen(db, periodo)
    wb = Workbook()
    ws = wb.active
    filas = [
        [f.contrato.numero_contrato, f.contrato.contratista, f.contrato.estado_contrato, f.contrato.linea,
         f.contrato.supervisor, f.contrato.correo, f.contrato.telefono, _etiqueta_estado(f.estado, res.vencido)]
        for f in res.filas if f.estado != "reportado"
    ]
    _hoja(ws, f"Pendientes {periodo.clave}", ["No. contrato", "Contratista", "Estado del contrato", "Subdirección",
                                              "Supervisor", "Correo", "Teléfono", "Estado del reporte"],
          filas, [16, 40, 20, 34, 32, 34, 16, 22])
    return _a_bytes(wb)


# ---------- Importación desde Excel ----------

_COLUMNAS_IMPORT = {
    # Las bases recientes no traen línea de acción: se agrupa por subdirección.
    "linea": ["LINEA DE ACCION", "LINEA", "SUBDIRECCION"],
    "contratista": ["CONTRATISTA"],
    "numero_contrato": ["CONTRATO Y ANO", "NUMERO DE CONTRATO", "NUMERO CONTRATO", "NO. CONTRATO", "NO CONTRATO",
                        "CONTRATO"],
    "subcuenta": ["SUBCUENTA"],
    "estado_contrato": ["ESTADO DEL CONTRATO", "ESTADO CONTRATO", "ESTADO"],
    "objeto": ["OBJETO DEL CONTRATO", "OBJETO CONTRATO", "OBJETO"],
    # Si hay varias columnas de ejecución, la primera (la más reciente) es la línea base.
    "ejecucion_mes_anterior": ["EJECUCION TECNICA MES ANTERIOR", "EJECUCION MES ANTERIOR", "EJECUCION"],
    "supervisor": ["NOMBRE SUPERVISOR", "NOMBRE COMPLETO DEL SUPERVISOR", "SUPERVISOR"],
    "cedula": ["IDENTIFICACION SUPERVISOR", "CEDULA SUPERVISOR", "CEDULA DE CIUDADANIA", "CEDULA"],
    "correo": ["CORREO ELECTRONICO SUPERVISOR", "CORREO SUPERVISOR", "CORREO"],
    "telefono": ["TELEFONO SUPERVISOR", "NUMERO CONTACTO SUPERVISOR", "TELEFONO", "NUMERO CONTACTO", "CELULAR"],
}


@dataclass
class ResultadoImportacion:
    creados: int = 0
    actualizados: int = 0
    sin_cambios: int = 0
    errores: list[str] = field(default_factory=list)
    columnas_faltantes: list[str] = field(default_factory=list)


def _norm_encabezado(valor) -> str:
    return " ".join(sin_tildes(str(valor or "")).upper().replace("Ñ", "N").split())


def _mapear_columnas(encabezados: list) -> dict[str, int]:
    normalizados = [_norm_encabezado(e) for e in encabezados]
    mapa: dict[str, int] = {}
    usados: set[int] = set()
    # Primero coincidencias exactas, luego por prefijo, para no confundir
    # "CONTRATISTA" con "IDENTIFICACION CONTRATISTA".
    for exacto in (True, False):
        for campo, alias in _COLUMNAS_IMPORT.items():
            if campo in mapa:
                continue
            for a in alias:
                for i, n in enumerate(normalizados):
                    if i in usados:
                        continue
                    if (n == a) if exacto else n.startswith(a):
                        mapa[campo] = i
                        usados.add(i)
                        break
                if campo in mapa:
                    break
    return mapa


def importar_excel(db: Session, contenido: bytes, sobrescribir: bool = False) -> ResultadoImportacion:
    res = ResultadoImportacion()
    try:
        wb = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    except Exception:
        res.errores.append("El archivo no es un Excel (.xlsx) válido.")
        return res
    ws = wb.worksheets[0]
    filas = list(ws.iter_rows(values_only=True))
    # Busca la fila de encabezados entre las primeras 10.
    idx_enc = next(
        (i for i, f in enumerate(filas[:10]) if "numero_contrato" in _mapear_columnas(list(f))),
        None,
    )
    if idx_enc is None:
        res.errores.append("No se encontró la columna de número de contrato (por ejemplo, 'CONTRATO Y AÑO').")
        return res
    mapa = _mapear_columnas(list(filas[idx_enc]))
    res.columnas_faltantes = [c for c in _COLUMNAS_IMPORT if c not in mapa]

    existentes = {
        (normalizar_contrato(c.numero_contrato), _norm_encabezado(c.contratista)): c
        for c in db.scalars(select(Contrato))
    }
    for n_fila, fila in enumerate(filas[idx_enc + 1:], start=idx_enc + 2):
        def valor(campo):
            i = mapa.get(campo)
            return fila[i] if i is not None and i < len(fila) else None

        numero = normalizar_contrato(valor("numero_contrato"))
        if not numero:
            if any(limpiar_texto(v) for v in fila):
                res.errores.append(f"Fila {n_fila}: sin número de contrato, se omitió.")
            continue
        datos = {campo: limpiar_texto(valor(campo)) for campo in mapa if campo not in ("numero_contrato", "ejecucion_mes_anterior")}
        if datos.get("correo"):
            datos["correo"] = datos["correo"].lower()
            if "@" not in datos["correo"]:
                res.errores.append(f"Fila {n_fila}: correo '{datos['correo']}' no válido, se dejó vacío.")
                datos["correo"] = None
        if datos.get("estado_contrato"):
            datos["estado_contrato"] = normalizar_estado(datos["estado_contrato"])
        if "ejecucion_mes_anterior" in mapa:
            datos["ejecucion_mes_anterior"] = parse_porcentaje(valor("ejecucion_mes_anterior"))

        clave = (numero, _norm_encabezado(datos.get("contratista")))
        contrato = existentes.get(clave)
        if contrato is None:
            contrato = Contrato(numero_contrato=numero, activo=True, **{k: v for k, v in datos.items() if v is not None})
            db.add(contrato)
            existentes[clave] = contrato
            res.creados += 1
            continue
        cambio = False
        for campo, nuevo in datos.items():
            if nuevo is None:
                continue
            actual = getattr(contrato, campo)
            if actual in (None, "") or (sobrescribir and actual != nuevo):
                setattr(contrato, campo, nuevo)
                cambio = True
        if contrato.activo is False:
            contrato.activo = True
            cambio = True
        if cambio:
            res.actualizados += 1
        else:
            res.sin_cambios += 1
    db.commit()
    return res
