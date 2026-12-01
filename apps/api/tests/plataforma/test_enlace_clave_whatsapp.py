"""Enlace por WhatsApp para elegir la contraseña de Gestión (alta y restablecer).

El enlace es el de «¿Olvidaste tu contraseña?» (/restablecer, un solo uso, sólo el resumen en
la base) pero vence a las 24 horas, y el mensaje lo deja Gestión en la cola del bot.
"""

import hashlib
import re
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from suite_juviar.plataforma.identidad.api import ingreso as api_ingreso
from suite_juviar.plataforma.identidad.api.dependencias import (
    PERMISOS_POR_PERFIL,
    configurar_enlace_clave,
    configurar_ingreso,
    configurar_recuperacion,
)
from suite_juviar.plataforma.identidad.application.enlace_clave import ServicioEnlaceClave
from suite_juviar.plataforma.identidad.application.ingreso import ServicioIngreso, clave_coincide
from suite_juviar.plataforma.identidad.application.recuperacion import ServicioRecuperacion
from suite_juviar.plataforma.identidad.domain.recuperacion import ACCESO_GESTION
from suite_juviar.plataforma.identidad.infrastructure.recuperacion_sqlite import RecuperacionSQLite
from suite_juviar.plataforma.identidad.infrastructure.usuarios_sqlite import UsuariosSQLite

ADMIN = {"X-Perfil-Simulado": "SUPERADMIN", "X-Actor-Simulado": "rrhh@enav.com"}
CLAVE = "clave-larga-1"
NUEVA = "otra-clave-larga-2"


class Reloj:
    def __init__(self):
        self.ahora = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

    def __call__(self):
        return self.ahora


class Cola:
    """La cola del bot en la DMZ (fila.encolar_enlace_clave)."""

    def __init__(self):
        self.mensajes: list[tuple[str, str, str, list[str]]] = []
        self.falla: Exception | None = None

    def __call__(self, celular, plantilla, texto, parametros):
        if self.falla:
            raise self.falla
        self.mensajes.append((celular, plantilla, texto, parametros))
        return len(self.mensajes)

    def token(self, indice=-1):
        return self.mensajes[indice][3][-1]


@pytest.fixture
def entorno(monkeypatch, tmp_path):
    monkeypatch.delenv("SJ_IDENTIDAD_REAL", raising=False)
    monkeypatch.setattr(api_ingreso, "_limite_restablecer", api_ingreso._LimitePorOrigen(20, 900))
    ruta = tmp_path / "u.sqlite3"
    usuarios = UsuariosSQLite(ruta)
    enlaces = RecuperacionSQLite(ruta)
    ingreso = ServicioIngreso(usuarios, frozenset(PERMISOS_POR_PERFIL))
    reloj, cola = Reloj(), Cola()
    estados = {}
    configurar_ingreso(ingreso)
    configurar_recuperacion(ServicioRecuperacion(usuarios, enlaces, lambda *a: True, "https://juviar-enav.com.ar",
                                                 reloj=reloj, ejecutar=lambda tarea: tarea()))
    configurar_enlace_clave(ServicioEnlaceClave(usuarios, enlaces, cola, "https://juviar-enav.com.ar/",
                                                estado=lambda ids: {i: estados[i] for i in ids if i in estados},
                                                reloj=reloj))
    app = FastAPI()
    app.include_router(api_ingreso.router, prefix="/api/v1")
    app.include_router(api_ingreso.usuarios, prefix="/api/v1")
    yield ingreso, cola, reloj, estados, TestClient(app), ruta
    configurar_ingreso(None)
    configurar_recuperacion(None)
    configurar_enlace_clave(None)


def alta(cliente, **extra):
    datos = {"email": "ana@enav.com", "nombre": "Ana Pérez", "perfil": "MEDICO", "empresas": ["ENAV"], **extra}
    return cliente.post("/api/v1/usuarios", headers=ADMIN, json=datos)


def restablecer(cliente, token, clave=NUEVA):
    return cliente.post("/api/v1/ingreso/restablecer", json={"token": token, "clave": clave})


def clave_guardada(ingreso, email="ana@enav.com"):
    return ingreso.repositorio.obtener_por_email(email)[1]


def test_alta_con_enlace_por_whatsapp_no_muestra_ninguna_clave(entorno):
    ingreso, cola, reloj, _, cliente, ruta = entorno
    respuesta = alta(cliente, celular="264 15 456-7890", enviar_whatsapp=True)
    assert respuesta.status_code == 200, respuesta.text
    datos = respuesta.json()
    assert datos["whatsapp"] == {"ok": True, "destino": "…7890"}
    assert datos["celular"] == "5492644567890" and "clave" not in str(datos).lower().replace("debe_cambiar_clave", "")
    (celular, plantilla, texto, parametros), = cola.mensajes
    token = parametros[-1]
    assert celular == "5492644567890" and plantilla == "enlace_clave_gestion"
    assert parametros[:2] == [ACCESO_GESTION, "ana@enav.com"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
    assert f"https://juviar-enav.com.ar/restablecer/#{token}" in texto and "24 horas" in texto
    # Del código sólo queda el resumen y vence a las 24 horas.
    cn = sqlite3.connect(ruta)
    resumen, vence = cn.execute("SELECT token_sha256, vence FROM recuperacion_enlace").fetchone()
    assert resumen == hashlib.sha256(token.encode()).hexdigest()
    assert datetime.fromisoformat(vence) == reloj.ahora + timedelta(hours=24)
    volcado = "\n".join(cn.iterdump())
    assert token not in volcado
    # En la bitácora: a quién y a qué celular (últimos 4), nunca el código.
    eventos = ingreso.repositorio.eventos()
    assert any(e["accion"] == "ENLACE_CLAVE_WHATSAPP"
               and e["detalle"] == "ana@enav.com: enlace de clave enviado por WhatsApp a …7890" for e in eventos)
    assert token not in str(eventos)


def test_el_enlace_deja_elegir_la_clave_una_sola_vez_y_vence_a_las_24_horas(entorno):
    ingreso, cola, reloj, _, cliente, _ = entorno
    alta(cliente, celular="2644567890", enviar_whatsapp=True)
    token = cola.token()
    reloj.ahora += timedelta(hours=23)
    assert restablecer(cliente, token).status_code == 200
    usuario = ingreso.repositorio.obtener_por_email("ana@enav.com")[0]
    assert not usuario.debe_cambiar_clave and clave_coincide(NUEVA, clave_guardada(ingreso))
    segunda = restablecer(cliente, token, "una-tercera-clave")
    assert segunda.status_code == 410 and "a quien te dio el acceso" in segunda.json()["detail"]

    alta(cliente, email="beto@enav.com", celular="2644567891", enviar_whatsapp=True)
    reloj.ahora += timedelta(hours=24, seconds=1)
    assert restablecer(cliente, cola.token()).status_code == 410


def test_restablecer_por_whatsapp_anula_la_clave_y_los_enlaces_anteriores(entorno):
    ingreso, cola, _, _, cliente, _ = entorno
    creado = alta(cliente, clave_inicial=CLAVE, celular="2644567890").json()
    assert "whatsapp" not in creado
    assert cliente.post(f"/api/v1/usuarios/{creado['id']}/clave", headers=ADMIN,
                        json={"enviar_whatsapp": True}).json() == {"ok": True, "whatsapp": {"ok": True, "destino": "…7890"}}
    primero = cola.token()
    assert not clave_coincide(CLAVE, clave_guardada(ingreso))  # la de antes ya no sirve
    assert ingreso.repositorio.obtener(creado["id"]).debe_cambiar_clave
    cliente.post(f"/api/v1/usuarios/{creado['id']}/clave", headers=ADMIN, json={"enviar_whatsapp": True})
    assert restablecer(cliente, primero).status_code == 410  # pedir otro anula el anterior
    assert restablecer(cliente, cola.token()).status_code == 200


def test_si_no_se_puede_dejar_el_whatsapp_no_cambia_nada(entorno):
    ingreso, cola, _, _, cliente, ruta = entorno
    creado = alta(cliente, clave_inicial=CLAVE, celular="2644567890").json()
    cola.falla = HTTPException(409, "ya se mandaron 5 enlaces a ese celular en la última hora; esperá un rato")
    respuesta = cliente.post(f"/api/v1/usuarios/{creado['id']}/clave", headers=ADMIN, json={"enviar_whatsapp": True})
    assert respuesta.status_code == 409 and "5 enlaces" in respuesta.json()["detail"]
    assert clave_coincide(CLAVE, clave_guardada(ingreso))
    assert sqlite3.connect(ruta).execute("SELECT count(*) FROM recuperacion_enlace").fetchone()[0] == 0
    assert "ENLACE_CLAVE_ERROR" in [e["accion"] for e in ingreso.repositorio.eventos()]


def test_el_alta_queda_aunque_falle_el_whatsapp_y_lo_avisa(entorno):
    _, cola, _, _, cliente, _ = entorno
    cola.falla = HTTPException(503, "No se pudo guardar en la fila.")
    datos = alta(cliente, celular="2644567890", enviar_whatsapp=True).json()
    assert datos["email"] == "ana@enav.com"
    assert datos["whatsapp"]["ok"] is False and "No se pudo guardar en la fila." in datos["whatsapp"]["mensaje"]


def test_validaciones_del_celular_y_de_la_clave(entorno):
    _, cola, _, _, cliente, _ = entorno
    assert alta(cliente, enviar_whatsapp=True).status_code == 400  # sin celular
    assert "Celular inválido" in alta(cliente, celular="123", clave_inicial=CLAVE).json()["detail"]
    assert alta(cliente).status_code == 400  # ni clave ni WhatsApp
    creado = alta(cliente, clave_inicial=CLAVE).json()
    sin_celular = cliente.post(f"/api/v1/usuarios/{creado['id']}/clave", headers=ADMIN, json={"enviar_whatsapp": True})
    assert sin_celular.status_code == 409 and "celular" in sin_celular.json()["detail"]
    assert cola.mensajes == []


def test_el_celular_se_carga_cambia_y_borra_desde_modificar(entorno):
    ingreso, _, _, _, cliente, _ = entorno
    creado = alta(cliente, clave_inicial=CLAVE).json()
    cambios = {"nombre": "Ana Pérez", "perfil": "MEDICO", "empresas": ["ENAV"], "activo": True}
    url = f"/api/v1/usuarios/{creado['id']}"
    assert cliente.put(url, headers=ADMIN, json={**cambios, "celular": "+54 9 264 456-7890"}).json()["celular"] == "5492644567890"
    assert cliente.put(url, headers=ADMIN, json=cambios).json()["celular"] == "5492644567890"  # no vino: no cambia
    assert cliente.put(url, headers=ADMIN, json={**cambios, "celular": ""}).json()["celular"] is None
    detalles = [e["detalle"] for e in ingreso.repositorio.eventos() if e["accion"] == "MODIFICACION_USUARIO"]
    assert any("celular ninguno→…7890" in d for d in detalles) and "4567890" not in str(detalles)


def test_la_lista_muestra_como_salio_el_ultimo_whatsapp(entorno):
    _, _, _, estados, cliente, _ = entorno
    alta(cliente, celular="2644567890", enviar_whatsapp=True)
    estados[1] = {"estado": "enviado", "momento": "2026-12-01T12:00:05+00:00", "detalle": None}
    lista = cliente.get("/api/v1/usuarios", headers=ADMIN).json()
    assert lista[0]["envio_clave"]["estado"] == "enviado"


def test_canjear_enlaces_tiene_un_limite_por_equipo(entorno):
    _, _, _, _, cliente, _ = entorno
    respuestas = [restablecer(cliente, "x" * 43).status_code for _ in range(21)]
    assert respuestas[:20] == [410] * 20 and respuestas[20] == 429
