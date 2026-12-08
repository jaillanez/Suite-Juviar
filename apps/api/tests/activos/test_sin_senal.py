"""Formularios de celular cargados sin señal: cada envío se registra una sola vez aunque el celular
lo reintente, y quedan la hora real de carga y la de llegada. Datos ficticios."""

import base64
import io
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from suite_juviar.modulos.activos.api.app import crear_router as crear_activos
from suite_juviar.modulos.activos.infrastructure.sqlite import (
    ActivosSQLite,
    OrdenesSQLite,
    PreventivoSQLite,
)
from suite_juviar.plataforma.sin_senal import api as sin_senal
from suite_juviar.plataforma.sin_senal.almacen import AlmacenSinSenal

from .test_preventivo import MANTENIMIENTO, USUARIOS, Correo

ADMIN = {"X-Perfil-Simulado": "SUPERADMIN", "X-Actor-Simulado": "admin"}
OTRO = {"X-Perfil-Simulado": "MANTENIMIENTO", "X-Actor-Simulado": "otro-operario"}


@pytest.fixture(autouse=True)
def almacen(tmp_path):
    propio = AlmacenSinSenal(tmp_path / "sin_senal.sqlite3")
    sin_senal.configurar(propio)
    yield propio
    sin_senal.configurar(None)


def _envio(momento: datetime | None = None, envio_id: str | None = None) -> dict[str, str]:
    cabeceras = {"X-Envio-Id": envio_id or str(uuid4())}
    if momento:
        cabeceras["X-Envio-Momento"] = momento.isoformat()
    return cabeceras


def _activos():
    ruta = str(Path(tempfile.mkdtemp()) / "modulos.sqlite3")
    app = FastAPI()
    app.include_router(crear_activos("prueba", ruta, enviar_correo=Correo(), listar_usuarios=lambda: USUARIOS),
                       prefix="/activos")
    c = TestClient(app)
    tipo = c.post("/activos/tipos", json={"nombre": "Bombas", "prefijo": "BOM"}, headers=MANTENIMIENTO).json()
    sector = c.post("/activos/sectores", json={"nombre": "Molienda", "bodega": "chimbas"},
                    headers=MANTENIMIENTO).json()
    alta = c.post("/activos/equipos", headers=MANTENIMIENTO, json={
        "tipo_id": tipo["id"], "sector_id": sector["id"], "descripcion": "Bomba de la finca",
        "usa_horometro": True, "horas_actuales": 100})
    assert alta.status_code == 201, alta.text
    return c, ruta, alta.json()["codigo"]


def _foto() -> str:
    salida = io.BytesIO()
    Image.new("RGB", (40, 30), (120, 60, 30)).save(salida, "JPEG")
    return base64.b64encode(salida.getvalue()).decode()


# --- Órdenes de trabajo ---------------------------------------------------------------------
def test_la_ot_pedida_sin_senal_se_registra_una_vez_con_la_hora_real():
    c, ruta, codigo = _activos()
    cargada = datetime.now(UTC) - timedelta(hours=5)
    cabeceras = {**MANTENIMIENTO, **_envio(cargada)}
    cuerpo = {"codigo": codigo, "pedido": "Pierde aceite por el sello", "origen": "celular"}
    primera = c.post("/activos/ordenes-trabajo", json=cuerpo, headers=cabeceras)
    repetida = c.post("/activos/ordenes-trabajo", json=cuerpo, headers=cabeceras)
    assert primera.status_code == repetida.status_code == 201, primera.text
    assert primera.json() == repetida.json()
    ordenes = list(OrdenesSQLite(ruta).ordenes.values())
    assert len(ordenes) == 1
    assert ordenes[0].pedida_en == cargada
    assert ordenes[0].recibida_en is not None and ordenes[0].recibida_en > cargada


def test_sin_identificador_de_envio_todo_sigue_como_antes():
    c, ruta, codigo = _activos()
    cuerpo = {"codigo": codigo, "pedido": "Revisar correa"}
    for _ in range(2):
        assert c.post("/activos/ordenes-trabajo", json=cuerpo, headers=MANTENIMIENTO).status_code == 201
    assert len(list(OrdenesSQLite(ruta).ordenes.values())) == 2


def test_el_mismo_identificador_de_otra_persona_o_para_otra_cosa_se_rechaza():
    c, _, codigo = _activos()
    envio = _envio()
    cuerpo = {"codigo": codigo, "pedido": "Revisar correa", "origen": "celular"}
    assert c.post("/activos/ordenes-trabajo", json=cuerpo, headers={**MANTENIMIENTO, **envio}).status_code == 201
    assert c.post("/activos/ordenes-trabajo", json=cuerpo, headers={**OTRO, **envio}).status_code == 409
    lectura = c.post(f"/activos/equipos/{codigo}/horometro", json={"horas": 150, "origen": "celular"},
                     headers={**MANTENIMIENTO, **envio})
    assert lectura.status_code == 409


def test_si_el_servidor_rechaza_el_dato_se_puede_corregir_y_reenviar_con_el_mismo_identificador():
    c, ruta, codigo = _activos()
    envio = _envio()
    mal = c.post("/activos/ordenes-trabajo", json={"codigo": "BOM-9999", "pedido": "x", "origen": "celular"},
                 headers={**MANTENIMIENTO, **envio})
    assert mal.status_code == 404
    bien = c.post("/activos/ordenes-trabajo", json={"codigo": codigo, "pedido": "x", "origen": "celular"},
                  headers={**MANTENIMIENTO, **envio})
    assert bien.status_code == 201, bien.text
    assert len(list(OrdenesSQLite(ruta).ordenes.values())) == 1


def test_un_envio_en_curso_pide_reintentar_y_uno_colgado_se_retoma(almacen):
    c, _, codigo = _activos()
    envio_id = str(uuid4())
    ruta = "POST /activos/ordenes-trabajo"
    assert almacen.reservar(envio_id, ruta, "operario", None) is None
    cuerpo = {"codigo": codigo, "pedido": "x", "origen": "celular"}
    ocupado = c.post("/activos/ordenes-trabajo", json=cuerpo, headers={**MANTENIMIENTO, **_envio(envio_id=envio_id)})
    assert ocupado.status_code == 503  # el celular lo toma como «sin señal» y vuelve a probar
    almacen._reloj = lambda: datetime.now(UTC) + timedelta(minutes=10)
    assert c.post("/activos/ordenes-trabajo", json=cuerpo,
                  headers={**MANTENIMIENTO, **_envio(envio_id=envio_id)}).status_code == 201


# --- Hora de carga ----------------------------------------------------------------------------
def test_lo_cargado_hace_mas_dias_que_los_de_parametros_se_rechaza(almacen):
    c, _, codigo = _activos()
    viejo = datetime.now(UTC) - timedelta(days=8)
    cuerpo = {"codigo": codigo, "pedido": "x", "origen": "celular"}
    r = c.post("/activos/ordenes-trabajo", json=cuerpo, headers={**MANTENIMIENTO, **_envio(viejo)})
    assert r.status_code == 422 and "7 días" in r.json()["detail"]
    almacen.guardar_parametros({"dias_pendientes": 10}, "admin")
    assert c.post("/activos/ordenes-trabajo", json=cuerpo,
                  headers={**MANTENIMIENTO, **_envio(viejo)}).status_code == 201


def test_una_hora_del_celular_adelantada_se_toma_como_la_de_llegada():
    antes = datetime.now(UTC)
    assert sin_senal.momento_de((antes + timedelta(days=2)).isoformat(), dias=7) >= antes
    assert sin_senal.momento_de("2026-12-08T10:00:00", ahora=datetime(2026, 12, 9, tzinfo=UTC), dias=7) == \
        datetime(2026, 12, 8, 10, tzinfo=UTC)
    with pytest.raises(Exception, match="422"):
        sin_senal.momento_de("ayer a la tarde", dias=7)


# --- Checklist y contador ---------------------------------------------------------------------
def test_el_checklist_con_fotos_reintentado_queda_una_sola_vez_con_la_hora_de_carga():
    c, ruta, codigo = _activos()
    cargado = datetime.now(UTC) - timedelta(hours=3)
    cabeceras = {**MANTENIMIENTO, **_envio(cargado)}
    cuerpo = {"codigo": codigo, "otro": "Cambio de manguera", "hecho_por": "Operario de prueba",
              "origen": "celular", "fotos": [{"contenido_base64": _foto(), "paso": ""}]}
    primera = c.post("/activos/preventivo/hechos", json=cuerpo, headers=cabeceras)
    repetida = c.post("/activos/preventivo/hechos", json=cuerpo, headers=cabeceras)
    assert primera.status_code == repetida.status_code == 201, primera.text
    assert primera.json()["id"] == repetida.json()["id"]
    hechos = list(PreventivoSQLite(ruta).hechos.values())
    assert len(hechos) == 1 and len(hechos[0].fotos) == 1
    assert hechos[0].cargado_en == cargado and hechos[0].recibido_en > cargado


def test_una_lectura_atrasada_queda_en_el_historial_pero_no_pisa_una_mas_nueva():
    c, ruta, codigo = _activos()
    nueva = c.post(f"/activos/equipos/{codigo}/horometro", json={"horas": 300, "origen": "ficha"},
                   headers=MANTENIMIENTO)
    assert nueva.status_code == 200
    atrasada = datetime.now(UTC) - timedelta(days=2)
    cabeceras = {**MANTENIMIENTO, **_envio(atrasada)}
    for _ in range(2):
        r = c.post(f"/activos/equipos/{codigo}/horometro", json={"horas": 250, "origen": "celular"},
                   headers=cabeceras)
        assert r.status_code == 200, r.text
    repo = ActivosSQLite(ruta)
    assert repo.activos[codigo].horas_actuales == 300
    celular = [x for x in repo.lecturas() if x.origen == "celular"]
    assert len(celular) == 1
    assert celular[0].fecha == atrasada and celular[0].recibida_en > atrasada


def test_los_equipos_para_el_celular_traen_ficha_y_plan():
    c, _, codigo = _activos()
    r = c.get("/activos/celular/sin-senal", headers=MANTENIMIENTO)
    assert r.status_code == 200
    (equipo,) = r.json()
    assert equipo["equipo"]["codigo"] == codigo and equipo["plan"]["codigo"] == codigo
    assert "lecturas_horometro" not in equipo["equipo"]


# --- Parámetros -------------------------------------------------------------------------------
def test_parametros_por_defecto_y_solo_administracion_los_cambia(almacen):
    app = FastAPI()
    app.include_router(sin_senal.router)
    c = TestClient(app)
    assert c.get("/sin-senal/parametros").json() == {"dias_pendientes": 7, "kb_maximo_foto": 450}
    nuevo = {"dias_pendientes": 3, "kb_maximo_foto": 800}
    assert c.put("/sin-senal/parametros", json=nuevo, headers=MANTENIMIENTO).status_code == 403
    r = c.put("/sin-senal/parametros", json=nuevo, headers=ADMIN)
    assert r.status_code == 200 and r.json()["actualizado_por"] == "admin"
    assert c.get("/sin-senal/parametros").json() == nuevo
    assert c.put("/sin-senal/parametros", json={**nuevo, "dias_pendientes": 0}, headers=ADMIN).status_code == 422
