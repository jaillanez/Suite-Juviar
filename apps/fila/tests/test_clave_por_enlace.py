"""Página /guardia/clave: la persona elige la clave de la tablet con el enlace de WhatsApp (infra/048)."""

import pytest
from fastapi.testclient import TestClient

from fila_app import main
from fila_app.guardias import hash_token, verificar
from fila_app.web import SERVICE_WORKER, clave_por_enlace

CODIGO = "Xk3v9QwErTy7uIoPaSdFgHjKlZxCvBnM1234567890a"


class Repo:
    def __init__(self, resultado=None):
        self.resultado, self.canjes = resultado, []

    def canjear_enlace_clave(self, token, nueva):
        self.canjes.append((token, nueva))
        return self.resultado


@pytest.fixture
def cliente(monkeypatch):
    repo = Repo({"usuario": "porton.chimbas", "sede": "chimbas"})
    main.app.dependency_overrides[main.repo_guardia] = lambda: repo
    monkeypatch.setattr(main, "limite_enlace_clave", main.LimitePorOrigen(10, 900))
    yield repo, TestClient(main.app)
    main.app.dependency_overrides.clear()


def _script():
    return clave_por_enlace().split("<script>", 1)[1].split("</script>", 1)[0]


def test_la_pagina_pide_la_clave_dos_veces_con_ojo_y_no_revela_el_codigo():
    html, script = clave_por_enlace(), _script()
    assert "Clave nueva" in html and "Repetí la clave nueva" in html
    assert html.count('class="ojo"') == 2 and 'autocomplete="new-password"' in html
    assert '<meta name="referrer" content="no-referrer">' in html
    assert "location.hash" in script and "get('t')" in script and "history.replaceState" in script
    assert "no coinciden" in script and "al menos 6" in script
    for caja in ("prompt(", "confirm(", "alert("):
        assert caja not in script


def test_la_ruta_de_la_clave_no_se_confunde_con_una_sede(cliente):
    _, http = cliente
    respuesta = http.get("/guardia/clave")
    assert respuesta.status_code == 200 and "Elegí tu clave" in respuesta.text
    assert respuesta.headers["referrer-policy"] == "no-referrer" and respuesta.headers["cache-control"] == "no-store"
    assert "Ingresar" in http.get("/guardia/chimbas").text


def test_el_service_worker_no_guarda_la_pagina_del_enlace():
    assert "startsWith('/guardia/clave'))return" in SERVICE_WORKER and "fila-v3" in SERVICE_WORKER


def test_canje_correcto_devuelve_usuario_y_bodega(cliente):
    repo, http = cliente
    respuesta = http.post("/api/guardia/clave-por-enlace", json={"token": CODIGO, "nueva": "mi-clave-1"})
    assert respuesta.status_code == 200
    assert respuesta.json() == {"usuario": "porton.chimbas", "sede": "chimbas"}
    assert repo.canjes == [(CODIGO, "mi-clave-1")]


def test_enlace_que_no_sirve_no_dice_por_que(cliente):
    repo, http = cliente
    repo.resultado = None
    respuesta = http.post("/api/guardia/clave-por-enlace", json={"token": CODIGO, "nueva": "mi-clave-1"})
    assert respuesta.status_code == 410
    assert respuesta.json()["detail"] == "El enlace ya se usó o venció. Pedile uno nuevo al encargado."


def test_clave_corta_o_codigo_con_otra_forma_se_rechazan(cliente):
    repo, http = cliente
    assert http.post("/api/guardia/clave-por-enlace", json={"token": CODIGO, "nueva": "123"}).status_code == 422
    assert http.post("/api/guardia/clave-por-enlace", json={"token": "corto", "nueva": "mi-clave-1"}).status_code == 422
    assert repo.canjes == []


def test_pocos_intentos_por_equipo(cliente):
    repo, http = cliente
    repo.resultado = None
    codigos = [http.post("/api/guardia/clave-por-enlace", json={"token": CODIGO, "nueva": "mi-clave-1"}).status_code
               for _ in range(11)]
    assert codigos[:10] == [410] * 10 and codigos[10] == 429


def test_el_repositorio_manda_solo_resumen_y_hash(monkeypatch):
    from fila_app.repositorio import RepositorioFila

    enviados = []

    class Conexion:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, parametros):
            enviados.append((sql, parametros))
            return self

        def fetchone(self):
            return {"cuenta": "porton.chimbas", "bodega": "chimbas"}

    repo = RepositorioFila("postgresql://prueba")
    monkeypatch.setattr(repo, "conexion", lambda: Conexion())
    assert repo.canjear_enlace_clave(CODIGO, "mi-clave-1") == {"usuario": "porton.chimbas", "sede": "chimbas"}
    (sql, (resumen, clave_hash)), = enviados
    assert "fila.canjear_enlace_clave_guardia" in sql
    assert resumen == hash_token(CODIGO) and CODIGO not in str(enviados)
    assert verificar("mi-clave-1", clave_hash)
