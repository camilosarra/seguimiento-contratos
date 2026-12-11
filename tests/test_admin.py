import io

from openpyxl import Workbook, load_workbook

from seguimiento import database, emailer
from seguimiento.models import Auditoria, Contrato
from tests.conftest import ADMIN, SUPERVISOR, contrato_id, csrf, ingresar
from tests.test_supervisor import _enviar


def test_dashboard_indicadores(client):
    ingresar(client, SUPERVISOR)
    _enviar(client, contrato_id("408-2018"))
    client.cookies.clear()
    r = ingresar(client, ADMIN)
    assert r.status_code == 200
    # 3 activos, 1 reportado, 1 pendiente, 1 sin supervisor
    for texto in (">3<", ">1<", "Sin supervisor asignado"):
        assert texto in r.text


def test_exportar_excel_periodo(client):
    ingresar(client, SUPERVISOR)
    _enviar(client, contrato_id("408-2018"))
    client.cookies.clear()
    ingresar(client, ADMIN)
    r = client.get("/admin/exportar/periodo")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    wb = load_workbook(io.BytesIO(r.content))
    ws = wb.worksheets[0]
    filas = list(ws.iter_rows(values_only=True))
    assert len(filas) == 4  # encabezado + 3 contratos
    assert filas[0][0] == "No. CONTRATO" and filas[0][6] == "EJECUCION TÉCNICA REAL AL 30 NOVIEMBRE 2026"
    reportado = next(f for f in filas if f[0] == "408-2018")
    assert reportado[14] == "Reportado" and abs(reportado[6] - 0.655) < 1e-9 and reportado[2] == "En ejecución"
    assert {"Resumen", "Por subdirección", "Por estado"} <= set(wb.sheetnames)
    for ruta in ("/admin/exportar/historial", "/admin/exportar/pendientes"):
        assert client.get(ruta).status_code == 200


def test_importar_excel(client):
    ingresar(client, ADMIN)
    wb = Workbook()
    ws = wb.active
    ws.append(["LINEA DE ACCIÓN", "ID", "CONTRATISTA", "IDENTIFICACIÓN CONTRATISTA", "CONTRATO Y AÑO", "SUBCUENTA",
               "EJECUCIÓN TÉCNICA MES ANTERIOR", "NOMBRE SUPERVISOR", "IDENTIFICACIÓN SUPERVISOR",
               "CORREO ELECTRÓNICO SUPERVISOR", "TELÉFONO SUPERVISOR", "DIRECCIÓN RESIDENCIA SUPERVISOR",
               "DEPARTAMENTO SUPERVISOR", "CIUDAD SUPERVISOR", "ESTADO DEL CONTRATO", "OBJETO DEL CONTRATO"])
    ws.append(["APOYO", None, "Nuevo SAS", "900", "0777-2025", "PDET", 0.42, "Eva", "222", "EVA@X.GOV.CO",
               "3000000000", "Cra 1", "Antioquia", "Medellín", "EN EJECUCIÓN", "Construcción de placa huella"])
    ws.append(["APOYO", None, "Sin supervisor", None, "500-2024", "PDET", 0.1, "Pedro", "333", "pedro@x.gov.co",
               None, None, None, None, "INCUMPLIMIENTO", None])
    buf = io.BytesIO()
    wb.save(buf)
    h = client.get("/admin/importar").text
    r = client.post("/admin/importar", data={"csrf_token": csrf(h)},
                    files={"archivo": ("base.xlsx", buf.getvalue(), "application/octet-stream")})
    assert r.status_code == 200 and "Creados" in r.text
    db = database.SessionLocal()
    nuevo = db.query(Contrato).filter_by(numero_contrato="777-2025").one()
    assert nuevo.correo == "eva@x.gov.co" and abs(nuevo.ejecucion_mes_anterior - 0.42) < 1e-9
    assert nuevo.estado_contrato == "En ejecución" and nuevo.objeto == "Construcción de placa huella"
    asignado = db.query(Contrato).filter_by(numero_contrato="500-2024").one()
    assert asignado.correo == "pedro@x.gov.co" and asignado.estado_contrato == "En incumplimiento"
    db.close()
    lista = client.get("/admin/contratos", params={"estado_contrato": "En ejecución"}).text
    assert "777-2025" in lista and "500-2024" not in lista
    assert "777-2025" in client.get("/admin/contratos", params={"q": "placa huella"}).text


def test_editar_contrato_y_auditoria(client):
    ingresar(client, ADMIN)
    cid = contrato_id("500-2024")
    h = client.get(f"/admin/contratos/{cid}").text
    r = client.post(f"/admin/contratos/{cid}", data={"csrf_token": csrf(h), "numero_contrato": "500-2024",
                                                     "contratista": "Sin supervisor", "correo": "Nuevo@Entidad.gov.co",
                                                     "estado_contrato": "Terminado", "objeto": "Interventoría"})
    assert r.status_code == 200
    db = database.SessionLocal()
    editado = db.get(Contrato, cid)
    assert editado.correo == "nuevo@entidad.gov.co"
    assert editado.estado_contrato == "Terminado" and editado.objeto == "Interventoría"
    assert db.query(Auditoria).filter_by(accion="contrato_editado").count() == 1
    db.close()


def test_recordatorios(client):
    ingresar(client, ADMIN)
    antes = len(emailer.BANDEJA)
    h = client.get("/admin").text
    r = client.post("/admin/recordatorios", data={"csrf_token": csrf(h)})
    assert r.status_code == 200
    nuevos = emailer.BANDEJA[antes:]
    assert {c.para for c in nuevos} == {SUPERVISOR, "luis.gomez@entidad.gov.co"}


def test_periodo_automatico(client):
    ingresar(client, ADMIN)
    h = client.get("/admin/periodo").text
    assert "Noviembre 2026" in h and "Abierta" in h and "09/12/2026" in h


def test_estado_fuera_de_lista_rechazado_en_admin(client):
    ingresar(client, ADMIN)
    cid = contrato_id("500-2024")
    h = client.get(f"/admin/contratos/{cid}").text
    r = client.post(f"/admin/contratos/{cid}", data={"csrf_token": csrf(h), "numero_contrato": "500-2024",
                                                     "estado_contrato": "Inventado"})
    assert r.status_code == 400


def test_mapeo_columnas_base_noviembre():
    from seguimiento.services import _mapear_columnas, normalizar_contrato
    encabezados = ["No. CONTRATO", "CONTRATISTA", "ESTADO DEL CONTRATO ", "OBJETO", "SUBCUENTA",
                   "SUBDIRECCIÓN\n (SI APLICA)", "EJECUCION TÉCNICA REAL AL 30 NOVIEMBRE 2026",
                   "EJECUCION TÉCNICA REAL REPORTADA MES ANTERIOR", "NOMBRE COMPLETO DEL SUPERVISOR",
                   "CÉDULA DE CIUDADANÍA", "CORREO ELECTRÓNICO", "NÚMERO CONTACTO SUPERVISOR"]
    mapa = _mapear_columnas(encabezados)
    assert mapa == {"numero_contrato": 0, "contratista": 1, "estado_contrato": 2, "objeto": 3, "subcuenta": 4,
                    "linea": 5, "ejecucion_mes_anterior": 6, "supervisor": 8, "cedula": 9, "correo": 10,
                    "telefono": 11}
    assert normalizar_contrato("0408 - 2018") == "408-2018"
    assert normalizar_contrato("ACUERDO  SEPARADO-2026") == "ACUERDO SEPARADO-2026"
