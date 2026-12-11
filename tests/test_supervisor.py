from seguimiento import database
from seguimiento.models import ReporteMensual
from datetime import date

from seguimiento.models import Contrato
from tests.conftest import ADMIN, FECHA, OTRO, SUPERVISOR, contrato_id, csrf, ingresar

DATOS = {
    "estado_contrato": "En ejecución", "supervisor": "Ana Pérez", "cedula": "1.234.567",
    "telefono": "300 111 2233", "observaciones": "Avance normal del periodo", "certifica": "1",
}


def _enviar(client, cid, **cambios):
    h = client.get(f"/supervisor/contrato/{cid}").text
    return client.post(f"/supervisor/contrato/{cid}", data={**DATOS, "porcentaje": "65,5", "csrf_token": csrf(h), **cambios})


def _reportes(cid):
    db = database.SessionLocal()
    try:
        return db.query(ReporteMensual).filter_by(contrato_id=cid).all()
    finally:
        db.close()


def test_guardar_reporte_y_corregirlo_sin_duplicar(client):
    ingresar(client, SUPERVISOR)
    cid = contrato_id("408-2018")
    r = _enviar(client, cid)
    assert r.url.path == "/supervisor" and "guardado correctamente" in r.text
    r = _enviar(client, cid, porcentaje="70")
    reportes = _reportes(cid)
    assert len(reportes) == 1
    assert abs(reportes[0].porcentaje_ejecucion - 0.70) < 1e-9
    assert reportes[0].reportado_por == SUPERVISOR
    assert (reportes[0].anio, reportes[0].mes) == (2026, 11)  # en diciembre se reporta noviembre
    assert reportes[0].estado_contrato == "En ejecución"


def test_validaciones(client):
    ingresar(client, SUPERVISOR)
    cid = contrato_id("408-2018")
    r = _enviar(client, cid, porcentaje="150")
    assert r.status_code == 400 and "entre 0 y 100" in r.text
    r = _enviar(client, cid, porcentaje="abc")
    assert r.status_code == 400
    r = _enviar(client, cid, certifica="")
    assert r.status_code == 400 and "certificar" in r.text
    r = _enviar(client, cid, telefono="12")
    assert r.status_code == 400
    r = _enviar(client, cid, estado_contrato="Otro")
    assert r.status_code == 400 and "estado del contrato" in r.text
    assert _reportes(cid) == []


def test_retroceso_exige_justificacion(client):
    ingresar(client, SUPERVISOR)
    cid = contrato_id("408-2018")  # línea base 50 %
    r = _enviar(client, cid, porcentaje="40", observaciones="")
    assert r.status_code == 400 and "menor que el anterior" in r.text
    r = _enviar(client, cid, porcentaje="40", observaciones="corto")
    assert r.status_code == 400
    r = _enviar(client, cid, porcentaje="40", observaciones="Suspensión por orden público en la zona")
    assert r.status_code == 200 and len(_reportes(cid)) == 1


def test_no_puede_ver_ni_reportar_contrato_ajeno(client):
    ingresar(client, SUPERVISOR)
    ajeno = contrato_id("409-2018")
    assert client.get(f"/supervisor/contrato/{ajeno}").status_code == 404
    h = client.get("/supervisor").text
    r = client.post(f"/supervisor/contrato/{ajeno}", data={**DATOS, "porcentaje": "50", "csrf_token": csrf(h)})
    assert r.status_code == 404
    assert _reportes(ajeno) == []


def test_formulario_muestra_porcentaje_del_mes_anterior(client):
    ingresar(client, SUPERVISOR)
    cid = contrato_id("408-2018")
    h = client.get(f"/supervisor/contrato/{cid}").text
    assert "50,0%" in h and "Ejecución del mes anterior" in h
    _enviar(client, cid, porcentaje="60")
    FECHA["hoy"] = date(2027, 1, 3)  # siguiente ventana: se reporta diciembre
    h = client.get(f"/supervisor/contrato/{cid}").text
    assert "60,0%" in h and "Noviembre 2026" in h and "Diciembre 2026" in h


def test_fuera_de_plazo_bloquea_y_avisa(client):
    FECHA["hoy"] = date(2026, 12, 10)
    ingresar(client, OTRO)
    cid = contrato_id("409-2018")
    h = client.get("/supervisor").text
    assert "No cumplió con el plazo establecido" in h and "administrador" in h and "Fuera de plazo" in h
    r = _enviar(client, cid)
    assert "No cumplió con el plazo establecido" in r.text
    assert _reportes(cid) == []


def test_ventana_del_1_al_9(client):
    from seguimiento import services
    for dia, abierta in ((1, True), (9, True), (10, False), (28, False)):
        FECHA["hoy"] = date(2027, 2, dia)
        assert services.recepcion_abierta() is abierta
        assert services.periodo_actual().clave == "2027-01"


def test_admin_entra_a_vista_de_supervisor_en_modo_prueba(client):
    FECHA["hoy"] = date(2026, 12, 15)  # fuera de plazo
    ingresar(client, ADMIN)
    h = client.get("/supervisor").text
    assert "Modo prueba" in h and SUPERVISOR in h and "408-2018" not in h
    h = client.get("/supervisor", params={"como": SUPERVISOR}, follow_redirects=True).text
    assert "408-2018" in h and "409-2018" not in h
    cid = contrato_id("408-2018")
    r = _enviar(client, cid)
    assert "guardado correctamente" in r.text
    rep = _reportes(cid)
    assert len(rep) == 1 and "modo prueba" in rep[0].reportado_por and ADMIN in rep[0].reportado_por
    assert client.get(f"/supervisor/contrato/{contrato_id('409-2018')}", follow_redirects=True).status_code == 404


def test_supervisor_no_puede_simular_a_otro(client):
    ingresar(client, SUPERVISOR)
    h = client.get("/supervisor", params={"como": OTRO}).text
    assert "408-2018" in h and "409-2018" not in h and "Modo prueba" not in h


def test_guardar_actualiza_estado_del_contrato(client):
    ingresar(client, SUPERVISOR)
    cid = contrato_id("408-2018")
    _enviar(client, cid, estado_contrato="Suspendido", porcentaje="55")
    db = database.SessionLocal()
    assert db.get(Contrato, cid).estado_contrato == "Suspendido"
    db.close()


def test_datos_faltantes_del_contrato_son_obligatorios(client):
    ingresar(client, OTRO)
    cid = contrato_id("409-2018")  # sin objeto, subcuenta ni subdirección... salvo la línea del fixture
    h = client.get(f"/supervisor/contrato/{cid}").text
    assert "Datos faltantes del contrato" in h and 'name="objeto"' in h and 'name="contratista"' not in h
    r = _enviar(client, cid)
    assert r.status_code == 400 and "Complete el campo objeto" in r.text
    assert _reportes(cid) == []
    r = _enviar(client, cid, objeto="Construcción de placa huella", subcuenta="PDET")
    assert "guardado correctamente" in r.text
    db = database.SessionLocal()
    c = db.get(Contrato, cid)
    assert c.objeto == "Construcción de placa huella" and c.subcuenta == "PDET"
    db.close()


def test_reporte_parcial_por_contrato(client):
    db = database.SessionLocal()
    db.add(Contrato(numero_contrato="600-2025", contratista="Tres", correo=SUPERVISOR, objeto="X",
                    subcuenta="PDET", linea="L", supervisor="Ana", cedula="1", telefono="3000000000"))
    db.commit()
    db.close()
    ingresar(client, SUPERVISOR)
    _enviar(client, contrato_id("408-2018"), objeto="Obra", subcuenta="PDET")
    h = client.get("/supervisor").text
    assert "1</b> contrato pendiente" in h
    FECHA["hoy"] = date(2026, 12, 10)
    h = client.get("/supervisor").text
    assert "Fuera de plazo" in h and "Reportado" in h


def test_dashboard_marca_no_reportados_tras_el_cierre(client):
    FECHA["hoy"] = date(2026, 12, 10)
    ingresar(client, ADMIN)
    h = client.get("/admin").text
    assert "No reportaron a tiempo" in h and "Enviar recordatorios" not in h
