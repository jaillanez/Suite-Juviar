"""Día de lluvia y respuestas de los productores en Gestión (infra/051): reparto y permisos."""

from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from suite_juviar.plataforma.terceros.api import lluvia, sesion_organica, tablero_fila
from suite_juviar.plataforma.terceros.api.lluvia import armar_plan
from suite_juviar.plataforma.terceros.domain.lluvia import TurnoLluvia, dias_siguientes, reubicar

SABADO = date(2027, 2, 6)  # el lunes siguiente es el 8: el domingo 7 se saltea
LUNES, MARTES, MIERCOLES = date(2027, 2, 8), date(2027, 2, 9), date(2027, 2, 10)
BODEGA = {"X-Perfil-Simulado": "BODEGA"}
BASCULA = {"X-Perfil-Simulado": "BASCULA"}
MEDICO = {"X-Perfil-Simulado": "MEDICO"}


def t(id_, kg, organica=False):
    return TurnoLluvia(id_, f"2000000000{id_}", f"PRODUCTOR {id_}", kg, organica)


def destinos(movimientos):
    return {m.turno.id: m.fecha for m in movimientos}


def test_dias_siguientes_sin_domingos():
    assert dias_siguientes(SABADO, 3) == [LUNES, MARTES, MIERCOLES]
    with pytest.raises(ValueError):
        dias_siguientes(SABADO, 0)


def test_repartir_respeta_el_cupo_y_pone_primero_la_organica():
    turnos = [t(1, 20_000), t(2, 10_000), t(3, 15_000, organica=True)]
    libre = {LUNES: 25_000, MARTES: 20_000, MIERCOLES: 0}
    movimientos = reubicar(turnos, libre, SABADO, "repartir", 3)
    assert [m.turno.id for m in movimientos] == [3, 1, 2]  # orgánica primero; después el orden de llegada
    assert destinos(movimientos) == {3: LUNES, 1: MARTES, 2: LUNES}  # el 2 entra en lo que queda del lunes
    usado = {}
    for m in movimientos:
        usado[m.fecha] = usado.get(m.fecha, 0) + m.turno.kg
    assert all(usado[d] <= libre[d] for d in usado)


def test_lo_que_no_entra_queda_sin_lugar():
    movimientos = reubicar([t(1, 30_000), t(2, 5_000)], {LUNES: 10_000, MARTES: None}, SABADO, "repartir", 2)
    assert destinos(movimientos) == {1: None, 2: LUNES}  # un día sin capacidad definida no se usa


def test_siguiente_dia_lleva_todo_junto_al_primero_que_alcanza():
    turnos = [t(1, 10_000), t(2, 10_000)]
    movimientos = reubicar(turnos, {LUNES: 15_000, MARTES: 25_000, MIERCOLES: 50_000}, SABADO, "siguiente_dia", 3)
    assert destinos(movimientos) == {1: MARTES, 2: MARTES}


def test_siguiente_dia_sin_un_dia_para_todos_llena_en_orden_sin_volver_atras():
    turnos = [t(1, 10_000), t(2, 12_000), t(3, 4_000)]
    movimientos = reubicar(turnos, {LUNES: 11_000, MARTES: 12_000, MIERCOLES: 3_000}, SABADO, "siguiente_dia", 3)
    # El 3 cabría en el lunes, pero «correr todo» no vuelve atrás: queda sin lugar.
    assert destinos(movimientos) == {1: LUNES, 2: MARTES, 3: None}
    assert destinos(reubicar(turnos, {LUNES: 11_000, MARTES: 12_000, MIERCOLES: 3_000}, SABADO, "repartir", 3)) == {
        1: LUNES, 2: MARTES, 3: None}


def test_estrategia_desconocida():
    with pytest.raises(ValueError):
        reubicar([t(1, 1_000)], {}, SABADO, "otra", 3)


def test_plan_para_la_vista_previa():
    turnos = [
        {"id": 1, "clientecuit": "20000000001", "productor": "UNO", "camiones": 2, "camiones_usados": 0,
         "kg_por_camion": 10_000, "organica": False},
        {"id": 2, "clientecuit": "20000000002", "productor": "DOS", "camiones": 3, "camiones_usados": 1,
         "kg_por_camion": 10_000, "organica": False},
    ]
    plan = armar_plan(turnos, {LUNES: 50_000, MARTES: 50_000}, {LUNES: 40_000}, SABADO, "repartir", 2)
    assert [(x["turno_id"], x["fecha_nueva"], x["dia_nuevo"]) for x in plan["turnos"]] == [(1, MARTES, "martes 09/02")]
    assert plan["quedan"] == [{"turno_id": 2, "productor": "DOS", "camiones": 3, "camiones_usados": 1}]
    assert plan["dias"][0] == {"fecha": LUNES, "dia": "lunes 08/02", "capacidad_kg": 50_000, "reservado_kg": 40_000,
                               "movidos_kg": 0, "libre_despues_kg": 10_000}
    assert plan["dias"][1]["libre_despues_kg"] == 30_000 and plan["sin_lugar"] == 0


def _cliente():
    app = FastAPI()
    app.include_router(lluvia.router)
    app.include_router(sesion_organica.router)
    return TestClient(app)


def test_permisos_y_conexion(monkeypatch):
    monkeypatch.setattr(tablero_fila, "_dsn", "")
    c = _cliente()
    cuerpo = {"sede": "chimbas", "fecha": "2027-02-06"}
    assert c.post("/turnos-bodega/lluvia/vista-previa", json=cuerpo, headers=MEDICO).status_code == 403
    assert c.post("/turnos-bodega/lluvia", json=cuerpo, headers=BASCULA).status_code == 403
    assert c.get("/turnos-bodega/confirmaciones", params={"sede": "chimbas"}, headers=BASCULA).status_code == 403
    assert c.get("/turnos-bodega/lluvia/historial", params={"sede": "chimbas"}, headers=BODEGA).status_code == 503
    assert c.put("/turnos-bodega/lluvia/parametros/chimbas", headers=BODEGA,
                 json={"estrategia": "otra", "dias_maximos": 5}).status_code == 422
    assert c.put("/turnos-bodega/lluvia/parametros/chimbas", headers=BODEGA,
                 json={"estrategia": "repartir", "dias_maximos": 31}).status_code == 422
    assert c.put("/turnos-bodega/lluvia/parametros/otra", headers=BODEGA,
                 json={"estrategia": "repartir", "dias_maximos": 5}).status_code == 404
    # Cerrar la cosecha orgánica: Bodega o Báscula; reabrirla, sólo Bodega.
    assert c.post("/fila-organica/chimbas/cosecha/cerrar", headers=MEDICO).status_code == 403
    assert c.post("/fila-organica/chimbas/cosecha/cerrar", headers=BASCULA).status_code == 503
    assert c.post("/fila-organica/chimbas/cosecha/reabrir", headers=BASCULA).status_code == 403
    assert c.post("/fila-organica/chimbas/cosecha/reabrir", headers=BODEGA).status_code == 503


def test_el_dia_de_lluvia_no_puede_ser_pasado(monkeypatch):
    monkeypatch.setattr(tablero_fila, "_dsn", "postgresql://no-se-usa")
    r = _cliente().post("/turnos-bodega/lluvia/vista-previa", json={"sede": "chimbas", "fecha": "2020-01-01"},
                        headers=BODEGA)
    assert r.status_code == 422 and "de hoy en adelante" in r.json()["detail"]
