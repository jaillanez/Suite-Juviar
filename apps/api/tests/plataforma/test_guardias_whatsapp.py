"""Tablets de guardia: celular y enlace por WhatsApp para elegir la clave (infra/048).

Se arma una aplicación sólo con el router de guardias: la de tests/terceros necesita la base.
"""

import hashlib
import json

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from suite_juviar.plataforma.terceros.api import guardias

BODEGA = {"X-Perfil-Simulado": "BODEGA", "X-Actor-Simulado": "bodega@enav.com"}


@pytest.fixture
def base(monkeypatch):
    llamadas: list[tuple[str, dict]] = []
    fallas: dict[str, HTTPException] = {}

    def escribir(sql, parametros):
        llamadas.append((sql, parametros))
        for funcion, error in fallas.items():
            if funcion in sql:
                raise error
        return {"aviso": 7, "ultimos": "7890"} if "enlace_clave_guardia" in sql else {}

    monkeypatch.delenv("SJ_IDENTIDAD_REAL", raising=False)
    monkeypatch.setattr(guardias, "_escribir", escribir)
    monkeypatch.setattr(guardias, "_leer", lambda sql, p: [{"sede": "chimbas"}])
    app = FastAPI()
    app.include_router(guardias.router, prefix="/api/v1")
    return llamadas, fallas, TestClient(app)


def funciones(llamadas):
    return [sql.split("(")[0].replace("SELECT * FROM ", "SELECT ").strip() for sql, _ in llamadas]


def test_alta_con_enlace_por_whatsapp(base):
    llamadas, _, cliente = base
    respuesta = cliente.post("/api/v1/guardias", headers=BODEGA, json={
        "usuario": "Porton.Chimbas", "nombre": "Portón Chimbas", "sede": "chimbas",
        "celular": "264 15 456-7890", "enviar_whatsapp": True})
    assert respuesta.status_code == 201
    assert respuesta.json() == {"usuario": "porton.chimbas", "whatsapp": {"ok": True, "destino": "…7890"}}
    assert funciones(llamadas) == ["SELECT fila.crear_guardia", "SELECT fila.celular_guardia",
                                   "SELECT fila.enlace_clave_guardia"]
    assert llamadas[1][1]["celular"] == "5492644567890"
    enlace = llamadas[2][1]
    acceso, usuario, token = json.loads(enlace["parametros"])
    assert (acceso, usuario) == ("la consola de guardia de Chimbas", "porton.chimbas")
    assert enlace["token_hash"] == hashlib.sha256(token.encode()).hexdigest() and len(token) >= 43
    assert f"https://bot.juviar-enav.com.ar/guardia/clave#{token}" in enlace["texto"]
    assert enlace["hash"].startswith("pbkdf2_sha256$600000$") and enlace["actor"] == "bodega@enav.com"


def test_alta_sin_whatsapp_sigue_mostrando_la_clave_provisoria(base):
    llamadas, _, cliente = base
    datos = cliente.post("/api/v1/guardias", headers=BODEGA, json={
        "usuario": "porton.lavalle", "nombre": "Portón Lavalle", "sede": "lavalle"}).json()
    assert datos["clave_temporal"] and "whatsapp" not in datos
    assert funciones(llamadas) == ["SELECT fila.crear_guardia"]


def test_whatsapp_sin_celular_o_celular_invalido(base):
    llamadas, _, cliente = base
    sin = cliente.post("/api/v1/guardias", headers=BODEGA, json={
        "usuario": "porton.x", "nombre": "Portón X", "sede": "chimbas", "enviar_whatsapp": True})
    assert sin.status_code == 400 and "celular" in sin.json()["detail"]
    malo = cliente.post("/api/v1/guardias", headers=BODEGA, json={
        "usuario": "porton.x", "nombre": "Portón X", "sede": "chimbas", "celular": "12"})
    assert malo.status_code == 400 and "Celular inválido" in malo.json()["detail"]
    assert llamadas == []


def test_si_falla_el_whatsapp_la_tablet_queda_creada_y_se_avisa(base):
    _, fallas, cliente = base
    fallas["enlace_clave_guardia"] = HTTPException(503, "No se pudo guardar en la fila.")
    datos = cliente.post("/api/v1/guardias", headers=BODEGA, json={
        "usuario": "porton.chimbas", "nombre": "Portón Chimbas", "sede": "chimbas",
        "celular": "2644567890", "enviar_whatsapp": True}).json()
    assert datos["whatsapp"]["ok"] is False and "Clave nueva" in datos["whatsapp"]["mensaje"]
    assert "clave_temporal" not in datos


def test_clave_nueva_por_whatsapp_o_provisoria(base):
    llamadas, fallas, cliente = base
    por_whatsapp = cliente.post("/api/v1/guardias/porton.chimbas/clave", headers=BODEGA, json={"enviar_whatsapp": True})
    assert por_whatsapp.json() == {"usuario": "porton.chimbas", "whatsapp": {"ok": True, "destino": "…7890"}}
    assert cliente.post("/api/v1/guardias/porton.chimbas/clave", headers=BODEGA).json()["clave_temporal"]
    assert funciones(llamadas) == ["SELECT fila.enlace_clave_guardia", "SELECT fila.nueva_clave_guardia"]
    fallas["enlace_clave_guardia"] = HTTPException(409, "la tablet no tiene celular cargado")
    error = cliente.post("/api/v1/guardias/porton.chimbas/clave", headers=BODEGA, json={"enviar_whatsapp": True})
    assert error.status_code == 409 and error.json()["detail"] == "la tablet no tiene celular cargado"


def test_modificar_el_celular_solo_si_viene(base):
    llamadas, _, cliente = base
    url = "/api/v1/guardias/porton.chimbas"
    assert cliente.put(url, headers=BODEGA, json={"nombre": "Portón Chimbas", "sede": "chimbas"}).status_code == 204
    assert cliente.put(url, headers=BODEGA, json={"nombre": "Portón Chimbas", "sede": "chimbas",
                                                   "celular": ""}).status_code == 204
    assert funciones(llamadas) == ["SELECT fila.modificar_guardia", "SELECT fila.modificar_guardia",
                                   "SELECT fila.celular_guardia"]
    assert llamadas[2][1]["celular"] is None
