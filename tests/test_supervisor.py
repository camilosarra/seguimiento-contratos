from seguimiento import database
from seguimiento.models import ReporteMensual
from tests.conftest import OTRO, SUPERVISOR, contrato_id, csrf, ingresar

DATOS = {
    "supervisor": "Ana Pérez", "cedula": "1.234.567", "telefono": "300 111 2233", "direccion": "Calle 1 # 2-3",
    "departamento": "Cundinamarca", "ciudad": "Bogotá", "observaciones": "Avance normal del periodo",
    "certifica": "1",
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
    assert _reportes(cid) == []


def test_retroceso_exige_justificacion(client):
    ingresar(client, SUPERVISOR)
    cid = contrato_id("408-2018")  # línea base 50 %
    r = _enviar(client, cid, porcentaje="40", observaciones="")
    assert r.status_code == 400 and "menor que la del periodo anterior" in r.text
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


def test_recepcion_cerrada_impide_guardar(client):
    from seguimiento.services import guardar_config
    db = database.SessionLocal()
    guardar_config(db, "recepcion_abierta", "0")
    db.close()
    ingresar(client, OTRO)
    cid = contrato_id("409-2018")
    r = _enviar(client, cid)
    assert "cerrada" in r.text
    assert _reportes(cid) == []
