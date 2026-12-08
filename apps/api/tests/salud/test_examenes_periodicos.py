"""Exámenes periódicos de la ART: tabla de riesgos, vencimientos y avisos (datos ficticios)."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from suite_juviar.modulos.legajo.domain.modelos import PersonaLegajo
from suite_juviar.modulos.legajo.infrastructure.simulados import FuenteLegajosSimulada
from suite_juviar.modulos.salud.api.app import crear_app
from suite_juviar.modulos.salud.application.examenes import GestionarExamenes
from suite_juviar.modulos.salud.application.servicios import GestionarSalud
from suite_juviar.modulos.salud.domain.examenes import REGLAS_EJEMPLO, sumar_meses
from suite_juviar.modulos.salud.infrastructure.simulados import (
    AdjuntosSaludCifradosMemoria,
    CatalogoDiagnosticoSimulado,
    FuenteLaboralSimulada,
    SaludMemoria,
)

HOY = date(2026, 12, 4)
MEDICO = {"X-Perfil-Simulado": "MEDICO", "X-Actor-Simulado": "medico-1"}
RRHH = {"X-Perfil-Simulado": "RRHH", "X-Actor-Simulado": "rrhh-1"}
ADMIN = {"X-Perfil-Simulado": "SUPERADMIN", "X-Actor-Simulado": "admin-1"}
DEPOSITO = {"X-Perfil-Simulado": "DEPOSITO", "X-Actor-Simulado": "deposito-1"}

REGLAS = [
    {"criterio": "SECTOR", "valor": "Bodega", "examen": "Audiometría", "frecuencia_meses": 12},
    {"criterio": "PUESTO", "valor": "Operaria", "examen": "audiometria", "frecuencia_meses": 6},
    {"criterio": "CATEGORIA", "valor": "Oficial", "examen": "Espirometría", "frecuencia_meses": 24},
]


def personas():
    return FuenteLegajosSimulada([
        PersonaLegajo("1", "Prueba, Ana", "ENAV", "Bodega", "Operaria", "30111222", categoria="Peón",
                      fecha_ingreso="2026-01-10"),
        PersonaLegajo("2", "Ejemplo, Juan", "JUVIAR", "Bodega", "Bodeguero", "30222333", categoria="Oficial"),
        PersonaLegajo("3", "Ficticio, Luis", "JUVIAR", "Finca", "Podador", "30333444", categoria="Peón",
                      fecha_ingreso="2025-01-01"),
    ])


def servicio(salud: GestionarSalud | None = None) -> GestionarExamenes:
    auditar = salud.auditar if salud else None
    return GestionarExamenes({}, {}, personas(), auditar, hoy=lambda: HOY)


def test_sin_cargar_nada_hay_solo_ejemplos_que_no_se_aplican():
    s = servicio()
    parametros = s.vista_parametros()
    assert parametros["dias_aviso"] == 30
    assert all(r["ejemplo"] for r in parametros["reglas"]) and len(parametros["reglas"]) == len(REGLAS_EJEMPLO)
    resultado = s.vencimientos("medico-1")
    assert resultado["filas"] == [] and resultado["sin_reglas"]


def test_calcula_que_examen_corresponde_y_cuando_vence():
    s = servicio()
    s.cambiar_parametros(30, REGLAS, "admin-1")
    ana = s.de_persona("1", "medico-1")["examenes"]
    # Bodega (12 meses) y Operaria (6 meses) piden el mismo examen: manda la frecuencia más corta.
    assert [(e["examen"], e["frecuencia_meses"]) for e in ana] == [("Audiometría", 6)]
    assert ana[0]["cuenta_desde"] == "INGRESO" and ana[0]["vence_el"] == "2026-07-10"
    assert ana[0]["estado"] == "VENCIDO" and len(ana[0]["motivos"]) == 2

    juan = {e["examen"]: e for e in s.de_persona("2", "medico-1")["examenes"]}
    assert set(juan) == {"Audiometría", "Espirometría"}
    assert juan["Audiometría"]["estado"] == "SIN_REGISTRO" and juan["Audiometría"]["vence_el"] is None

    # Al registrar el examen se cuenta desde esa fecha.
    s.registrar("1", "AUDIOMETRÍA", date(2026, 6, 20), "", "medico-1")
    ana = s.de_persona("1", "medico-1")["examenes"][0]
    assert ana["ultimo"] == "2026-06-20" and ana["vence_el"] == "2026-12-20"
    assert ana["estado"] == "POR_VENCER" and ana["dias"] == 16

    # Los días de aviso salen de Parámetros.
    s.cambiar_parametros(10, REGLAS, "admin-1")
    assert s.de_persona("1", "medico-1")["examenes"][0]["estado"] == "AL_DIA"


def test_filtra_por_empresa_sector_y_estado():
    s = servicio()
    s.cambiar_parametros(30, REGLAS, "admin-1")
    todo = s.vencimientos("medico-1")
    assert {f["legajo"] for f in todo["filas"]} == {"1", "2"}
    assert todo["resumen"]["VENCIDO"] == 1 and todo["resumen"]["SIN_REGISTRO"] == 2
    assert todo["filas"][0]["estado"] == "VENCIDO"
    assert {f["legajo"] for f in s.vencimientos("m", empresa="JUVIAR")["filas"]} == {"2"}
    assert s.vencimientos("m", sector="finca")["filas"] == []
    assert {f["legajo"] for f in s.vencimientos("m", estado="VENCIDO")["filas"]} == {"1"}
    assert todo["sectores"] == ["Bodega", "Finca"]


def test_validaciones_de_la_tabla_y_del_registro():
    s = servicio()
    with pytest.raises(ValueError, match="repetida"):
        s.cambiar_parametros(30, [REGLAS[0], {**REGLAS[0], "valor": "BODEGA"}], "admin-1")
    with pytest.raises(ValueError, match="puesto, sector o categoría"):
        s.cambiar_parametros(30, [{**REGLAS[0], "criterio": "EDAD"}], "admin-1")
    with pytest.raises(ValueError, match="días de aviso"):
        s.cambiar_parametros(0, REGLAS, "admin-1")
    with pytest.raises(ValueError, match="posterior a hoy"):
        s.registrar("1", "Audiometría", date(2026, 12, 5), "", "medico-1")
    with pytest.raises(LookupError):
        s.registrar("99", "Audiometría", date(2026, 12, 1), "", "medico-1")


def test_sumar_meses_al_fin_de_mes():
    assert sumar_meses(date(2026, 8, 31), 6) == date(2027, 2, 28)
    assert sumar_meses(date(2026, 1, 15), 12) == date(2027, 1, 15)


def test_api_permisos_y_auditoria():
    salud = GestionarSalud(CatalogoDiagnosticoSimulado(), SaludMemoria(),
                           AdjuntosSaludCifradosMemoria(b"0" * 32), FuenteLaboralSimulada(), personas())
    examenes = servicio(salud)
    cliente = TestClient(crear_app(salud, examenes=examenes))
    cuerpo = {"dias_aviso": 30, "reglas": REGLAS}
    assert cliente.put("/examenes/parametros", json=cuerpo, headers=MEDICO).status_code == 403
    assert cliente.put("/examenes/parametros", json=cuerpo, headers=ADMIN).status_code == 200
    assert cliente.get("/examenes", headers=DEPOSITO).status_code == 403
    respuesta = cliente.get("/examenes", params={"empresa": "ENAV"}, headers=RRHH)
    assert respuesta.status_code == 200 and respuesta.json()["filas"][0]["legajo"] == "1"
    alta = cliente.post("/examenes/realizados", headers=MEDICO,
                        json={"legajo": "1", "examen": "Audiometría", "fecha": "2026-11-30"})
    assert alta.status_code == 201
    ficha = cliente.get("/examenes/personas/1", headers=RRHH).json()
    assert ficha["examenes"][0]["estado"] == "AL_DIA" and ficha["realizados"][0]["cargado_por"] == "medico-1"
    assert cliente.get("/examenes/personas/99", headers=RRHH).status_code == 404
    acciones = {c.accion for c in salud.repositorio.listar_auditoria()}
    assert {"CAMBIO_TABLA_EXAMENES_PERIODICOS", "CONSULTA_EXAMENES_PERIODICOS",
            "REGISTRO_EXAMEN_PERIODICO"} <= acciones


def test_higiene_y_seguridad_solo_lee_examen_y_fechas():
    salud = GestionarSalud(CatalogoDiagnosticoSimulado(), SaludMemoria(),
                           AdjuntosSaludCifradosMemoria(b"0" * 32), FuenteLaboralSimulada(), personas())
    examenes = servicio(salud)
    examenes.cambiar_parametros(30, REGLAS, "admin-1")
    cliente = TestClient(crear_app(salud, examenes=examenes))
    hys = {"X-Perfil-Simulado": "HYS", "X-Actor-Simulado": "hys-1"}
    cliente.post("/examenes/realizados", headers=MEDICO,
                 json={"legajo": "1", "examen": "Audiometría", "fecha": "2026-11-30", "observacion": "texto"})
    vencimientos = cliente.get("/examenes", params={"empresa": "ENAV", "sector": "Bodega"}, headers=hys)
    assert vencimientos.status_code == 200
    fila = vencimientos.json()["filas"][0]
    assert {"examen", "ultimo", "vence_el", "estado"} <= set(fila)
    assert cliente.get("/examenes/personas/1", headers=hys).json()["realizados"] == [
        {"id": fila_id, "examen": "Audiometría", "fecha": "2026-11-30"}
        for fila_id in [examenes.realizados_de("1")[0]["id"]]]
    assert cliente.post("/examenes/realizados", headers=hys,
                        json={"legajo": "1", "examen": "Audiometría", "fecha": "2026-11-30"}).status_code == 403
    assert cliente.get("/catalogo", headers=hys).status_code == 403
