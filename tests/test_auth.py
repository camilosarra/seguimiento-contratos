from seguimiento import emailer
from tests.conftest import ADMIN, SUPERVISOR, csrf, ingresar, ultimo_codigo


def test_sin_sesion_redirige_a_ingresar(client):
    r = client.get("/supervisor")
    assert r.url.path == "/ingresar"
    r = client.get("/admin")
    assert r.url.path == "/ingresar"


def test_supervisor_ingresa_con_codigo(client):
    r = ingresar(client, SUPERVISOR)
    assert r.url.path == "/supervisor"
    assert "408-2018" in r.text
    assert "409-2018" not in r.text  # no ve contratos ajenos


def test_admin_ingresa_al_panel(client):
    r = ingresar(client, ADMIN)
    assert r.url.path == "/admin"
    assert "Dashboard de seguimiento" in r.text


def test_correo_no_registrado_no_recibe_codigo_y_no_se_revela(client):
    h = client.get("/ingresar").text
    r = client.post("/ingresar", data={"correo": "intruso@x.com", "csrf_token": csrf(h)})
    assert r.url.path == "/verificar"
    assert "Si el correo está registrado" in r.text
    assert emailer.BANDEJA == []


def test_codigo_incorrecto_y_bloqueo_por_intentos(client):
    h = client.get("/ingresar").text
    client.post("/ingresar", data={"correo": SUPERVISOR, "csrf_token": csrf(h)})
    real = ultimo_codigo()
    falso = f"{(int(real) + 1) % 1_000_000:06d}"
    token = csrf(client.get("/verificar").text)
    for _ in range(5):
        r = client.post("/verificar", data={"codigo": falso, "csrf_token": token})
        assert r.status_code == 400
    assert "Superó" in r.text
    # Después del bloqueo ni el código correcto sirve.
    r = client.post("/verificar", data={"codigo": real, "csrf_token": token})
    assert r.status_code == 400


def test_codigo_es_de_un_solo_uso(client):
    ingresar(client, SUPERVISOR)
    codigo = ultimo_codigo()
    client.post("/salir", data={"csrf_token": csrf(client.get("/supervisor").text)})
    h = client.get("/ingresar").text
    client.post("/ingresar", data={"correo": SUPERVISOR, "csrf_token": csrf(h)})
    r = client.post("/verificar", data={"codigo": codigo, "csrf_token": csrf(client.get("/verificar").text)})
    assert r.status_code == 400
    assert "/supervisor" not in str(r.url)


def test_post_sin_csrf_es_rechazado(client):
    r = client.post("/ingresar", data={"correo": SUPERVISOR})
    assert r.status_code == 403


def test_supervisor_no_entra_al_panel_admin(client):
    ingresar(client, SUPERVISOR)
    assert client.get("/admin").status_code == 403
    assert client.get("/admin/exportar/historial").status_code == 403


def test_cabeceras_de_seguridad(client):
    r = client.get("/ingresar")
    assert r.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" in r.headers
