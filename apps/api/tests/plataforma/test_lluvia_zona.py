"""Lluvia por zona y pedido del productor por el bot (infra/059), sin base: filtro de zonas, cupo,
días hábiles, límites de Parámetros y permisos de las rutas nuevas. Datos ficticios."""

from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient

from suite_juviar.plataforma.terceros.api import lluvia, tablero_fila
from suite_juviar.plataforma.terceros.api.lluvia import (
    armar_plan,
    dias_con_lugar,
    por_que_no_deshacer,
)
from suite_juviar.plataforma.terceros.domain.lluvia import (
    ZONAS_DEFECTO,
    LimitesPedido,
    TurnoLluvia,
    correr_pedido,
    filtrar_por_zona,
    primer_dia_con_lugar,
    quedan_pedidos,
    se_puede_correr,
    zonas_limpias,
)

SABADO = date(2027, 2, 6)  # el domingo 7 se saltea
LUNES, MARTES, MIERCOLES, JUEVES = date(2027, 2, 8), date(2027, 2, 9), date(2027, 2, 10), date(2027, 2, 11)
BODEGA = {"X-Perfil-Simulado": "BODEGA"}
BASCULA = {"X-Perfil-Simulado": "BASCULA"}


def turno(id_, cuit, kg=10_000, usados=0, organica=False):
    return {"id": id_, "clientecuit": cuit, "productor": f"PRODUCTOR {id_}", "camiones": kg // 10_000,
            "camiones_usados": usados, "kg_por_camion": 10_000, "organica": organica}


# --- Zonas --------------------------------------------------------------------------------------


def test_zonas_por_defecto_son_los_departamentos():
    assert len(ZONAS_DEFECTO) == 18 and {"Sarmiento", "Albardón", "Valle Fértil"} <= set(ZONAS_DEFECTO)


def test_zonas_limpias_sin_repetidas_ni_espacios():
    assert zonas_limpias(["  Sarmiento ", "sarmiento", "25  de Mayo", "", "Albardón"]) == [
        "Sarmiento", "25 de Mayo", "Albardón"]


def test_filtrar_por_zona():
    turnos = [turno(1, "20000000001"), turno(2, "20000000002"), turno(3, "20000000003")]
    zona_de = {"20000000001": "Sarmiento", "20000000002": "Pocito"}
    dentro, sin_zona = filtrar_por_zona(turnos, zona_de, ["SARMIENTO ", "Albardón"])
    assert [t["id"] for t in dentro] == [1]
    assert [t["id"] for t in sin_zona] == [3]
    # Sin zonas elegidas: el día entero.
    assert filtrar_por_zona(turnos, zona_de, []) == (turnos, [])


def test_plan_por_zona_mueve_solo_esa_zona_y_avisa_los_sin_zona():
    turnos = [turno(1, "20000000001", 20_000), turno(2, "20000000002", 20_000), turno(3, "20000000003"),
              turno(4, "20000000001", usados=1)]
    zona_de = {"20000000001": "Sarmiento", "20000000002": "Pocito"}
    plan = armar_plan(turnos, {LUNES: 30_000, MARTES: 30_000}, {}, SABADO, "repartir", 2, ["Sarmiento"], zona_de)
    assert [(x["turno_id"], x["fecha_nueva"]) for x in plan["turnos"]] == [(1, LUNES)]
    assert plan["zonas"] == ["Sarmiento"]
    assert plan["sin_zona"] == [{"cuit": "20000000003", "productor": "PRODUCTOR 3"}]
    assert [q["turno_id"] for q in plan["quedan"]] == [4]  # ya descargó: no se mueve
    # El cupo de cada día no cambia por filtrar: lo de Pocito sigue reservado donde está.
    assert plan["dias"][0]["libre_despues_kg"] == 10_000


# --- Pedido del productor -------------------------------------------------------------------------


def test_se_puede_correr_hoy_hasta_la_hora_limite():
    limites = LimitesPedido(hora_limite_hoy=10)
    assert se_puede_correr(LUNES, LUNES, 9, limites)
    assert not se_puede_correr(LUNES, LUNES, 10, limites)
    assert se_puede_correr(MARTES, LUNES, 23, limites)
    assert not se_puede_correr(SABADO, LUNES, 8, limites)  # pasado
    assert not se_puede_correr(LUNES, LUNES, 8, LimitesPedido(permite_hoy=False))
    assert not se_puede_correr(MARTES, LUNES, 8, LimitesPedido(habilitado=False))


def test_quedan_pedidos():
    assert quedan_pedidos(1, LimitesPedido(pedidos_por_temporada=3)) == 2
    assert quedan_pedidos(5, LimitesPedido(pedidos_por_temporada=3)) == 0


def test_primer_dia_con_lugar_saltea_domingo_y_dias_sin_capacidad():
    libre = {LUNES: None, MARTES: 5_000, MIERCOLES: 20_000}
    assert primer_dia_con_lugar(SABADO, 10_000, libre, 3) == MIERCOLES
    assert primer_dia_con_lugar(SABADO, 10_000, libre, 2) is None  # fuera del límite de días


def test_correr_pedido_respeta_el_cupo_y_pone_primero_la_organica():
    a = TurnoLluvia(1, "20000000001", "UNO", 20_000, False)
    b = TurnoLluvia(2, "20000000001", "UNO", 15_000, True)
    c = TurnoLluvia(3, "20000000001", "UNO", 10_000, False)
    fecha_de = {1: SABADO, 2: SABADO, 3: LUNES}
    libre = {LUNES: 25_000, MARTES: 20_000, MIERCOLES: 0, JUEVES: 50_000}
    movs = correr_pedido([a, b, c], fecha_de, libre, 3)
    assert [(m.turno.id, m.fecha) for m in movs] == [(2, LUNES), (1, MARTES), (3, JUEVES)]
    # Con un solo día de búsqueda el 1 no entra: queda para reasignar.
    movs = correr_pedido([a, b], {1: SABADO, 2: SABADO}, libre, 1)
    assert [(m.turno.id, m.fecha) for m in movs] == [(2, LUNES), (1, None)]


def test_dias_con_lugar_para_pasar_a_otro_dia():
    capacidad = {SABADO: 30_000, date(2027, 2, 7): 30_000, LUNES: 30_000, MARTES: None, MIERCOLES: 30_000}
    dias = dias_con_lugar(SABADO, 10_000, capacidad, {SABADO: 25_000})
    assert [d["fecha"] for d in dias] == [LUNES, MIERCOLES]


def test_por_que_no_deshacer():
    base = {"deshecha_en": None, "fecha": LUNES, "turnos": [{"camiones_usados": 0}]}
    assert por_que_no_deshacer(base, LUNES) is None
    assert por_que_no_deshacer({**base, "fecha": SABADO}, LUNES) == "El día del turno ya pasó."
    assert por_que_no_deshacer({**base, "turnos": [{"camiones_usados": 1}]}, LUNES) == "Ya llegaron camiones."


# --- Permisos -------------------------------------------------------------------------------------


def _cliente():
    app = FastAPI()
    app.include_router(lluvia.router)
    return TestClient(app)


def test_rutas_nuevas_son_solo_de_la_bodega(monkeypatch):
    monkeypatch.setattr(tablero_fila, "_dsn", "")
    c = _cliente()
    rutas = [
        ("get", "/turnos-bodega/lluvia/general", None),
        ("put", "/turnos-bodega/lluvia/general", {"zonas": ["Sarmiento"], "pedido_habilitado": True,
                                                   "dias_busqueda": 6, "permite_hoy": True, "hora_limite_hoy": 10,
                                                   "pedidos_por_temporada": 3}),
        ("get", "/turnos-bodega/lluvia/zonas/productores", None),
        ("put", "/turnos-bodega/lluvia/zonas/productores", {"cuits": ["20000000001"], "zona": None}),
        ("get", "/turnos-bodega/lluvia/pedidos?sede=chimbas", None),
        ("post", "/turnos-bodega/lluvia/pedidos/1/visto?sede=chimbas", None),
        ("post", "/turnos-bodega/lluvia/pedidos/1/deshacer?sede=chimbas", None),
        ("get", "/turnos-bodega/lluvia/pedidos/1/dias?sede=chimbas&turno_id=1", None),
        ("post", "/turnos-bodega/lluvia/pedidos/1/mover?sede=chimbas", {"turno_id": 1, "fecha": "2099-01-05"}),
    ]
    for metodo, ruta, cuerpo in rutas:
        r = getattr(c, metodo)(ruta, headers=BASCULA, **({"json": cuerpo} if cuerpo else {}))
        assert r.status_code == 403, ruta
        r = getattr(c, metodo)(ruta, headers=BODEGA, **({"json": cuerpo} if cuerpo else {}))
        assert r.status_code == 503, (ruta, r.text)  # pasa el permiso; sin base


def test_validaciones_de_entrada(monkeypatch):
    monkeypatch.setattr(tablero_fila, "_dsn", "")
    c = _cliente()
    assert c.put("/turnos-bodega/lluvia/zonas/productores", headers=BODEGA,
                 json={"cuits": ["123"], "zona": None}).status_code == 422
    assert c.put("/turnos-bodega/lluvia/general", headers=BODEGA,
                 json={"zonas": [], "pedido_habilitado": True, "dias_busqueda": 6, "permite_hoy": True,
                       "hora_limite_hoy": 10, "pedidos_por_temporada": 3}).status_code == 422
    assert c.put("/turnos-bodega/lluvia/general", headers=BODEGA,
                 json={"zonas": ["Sarmiento"], "pedido_habilitado": True, "dias_busqueda": 31, "permite_hoy": True,
                       "hora_limite_hoy": 10, "pedidos_por_temporada": 3}).status_code == 422
    assert c.get("/turnos-bodega/lluvia/pedidos?sede=otra", headers=BODEGA).status_code == 404
