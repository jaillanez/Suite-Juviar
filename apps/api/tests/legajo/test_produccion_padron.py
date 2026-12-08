"""Legajo en producción con el padrón de Nexus: sin personal simulado y con aviso de lo que falta."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from suite_juviar.modulos.legajo.api.app import crear_router as crear_legajo
from suite_juviar.modulos.legajo.application.servicios import GestionarLegajo
from suite_juviar.modulos.legajo.infrastructure.simulados import (
    AdjuntosCifradosMemoria,
    FuenteLegajosDesdePuerto,
)
from suite_juviar.modulos.rrhh_epp.infrastructure.legajos_padron import LegajosConPadron
from suite_juviar.modulos.rrhh_epp.infrastructure.legajos_yaml import LegajosYAML
from suite_juviar.modulos.rrhh_epp.mvp import RAIZ
from suite_juviar.plataforma.padron.api.app import crear_router as crear_padron
from suite_juviar.plataforma.padron.application.servicio import GestionarPadron
from suite_juviar.plataforma.padron.infrastructure.sqlite import PadronMemoria

PERSONA = {"legajo": "90001", "apellido": "Prueba", "nombre": "Persona", "dni": "1", "empresa": "ENAV",
           "sector": "Bodega", "puesto": "Operario", "activo": True, "centro_costos": "CC-1"}


def padron_con_enav() -> GestionarPadron:
    repo = PadronMemoria()
    repo.padron["ENAV"] = {"90001": dict(PERSONA)}
    return GestionarPadron(repo)


def armar(entorno: str, padron: GestionarPadron):
    simulados = LegajosYAML(RAIZ / "data" / "nexus_simulado.yaml")
    fuente_rrhh = LegajosConPadron(padron, simulados, sin_simulados=entorno == "produccion")
    fuente = FuenteLegajosDesdePuerto(fuente_rrhh, extras=padron.por_legajo)
    legajo = GestionarLegajo(fuente, AdjuntosCifradosMemoria(b"0" * 32), {})
    app = FastAPI()
    app.include_router(crear_legajo(legajo, entorno), prefix="/legajo")
    app.include_router(crear_padron(padron, entorno), prefix="/padron")
    return TestClient(app, headers={"X-Perfil-Simulado": "RRHH"}), simulados


def test_produccion_arranca_sin_simulados_y_avisa_la_empresa_sin_excel():
    cliente, simulados = armar("produccion", padron_con_enav())
    personas = cliente.get("/legajo/personas").json()
    assert [p["legajo"] for p in personas] == ["90001"]
    juviar = next(p for p in simulados.listar_activos() if p.empresa == "JUVIAR")
    assert cliente.get(f"/legajo/personas/{juviar.legajo}").status_code == 404
    assert cliente.get("/legajo/personas/90001").json()["fuente_simulada"] is False
    assert cliente.get("/padron/avisos").json()["mensajes"] == ["Falta subir el Excel de Nexus de JUVIAR."]


def test_produccion_sin_ningun_excel_arranca_vacio_y_la_subida_funciona():
    padron = GestionarPadron(PadronMemoria())
    cliente, _ = armar("produccion", padron)
    assert cliente.get("/legajo/personas").json() == []
    assert cliente.get("/padron/avisos").json()["faltan"] == ["ENAV", "JUVIAR"]
    assert cliente.get("/padron/estado").status_code == 200
    padron.repo.padron["JUVIAR"] = {"90002": {**PERSONA, "legajo": "90002", "empresa": "JUVIAR"}}
    padron.repo.parametros["version"] = "nueva"
    assert [p["legajo"] for p in cliente.get("/legajo/personas").json()] == ["90002"]
    assert cliente.get("/padron/avisos").json()["faltan"] == ["ENAV"]


def test_desarrollo_y_prueba_siguen_con_el_simulado_y_sin_aviso():
    for entorno in ("desarrollo", "prueba"):
        cliente, simulados = armar(entorno, padron_con_enav())
        legajos = {p["legajo"] for p in cliente.get("/legajo/personas").json()}
        juviar = {p.legajo for p in simulados.listar_activos() if p.empresa == "JUVIAR"}
        assert "90001" in legajos and juviar and juviar <= legajos
        assert cliente.get("/padron/avisos").json() == {"faltan": [], "mensajes": []}
