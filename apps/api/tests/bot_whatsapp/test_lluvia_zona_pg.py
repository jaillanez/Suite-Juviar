"""infra/059 contra PostgreSQL: zonas, lluvia por zona y el pedido del productor por el bot.

Requiere una base DMZ con las migraciones aplicadas hasta 059 y un usuario administrador:
FASE2_TEST_DSN_ADMIN=postgresql://postgres@127.0.0.1:55443/dmz
Gestión entra con el rol gestion_tablero y el bot con consulta_bot, como en producción.
Cada corrida usa una bodega, productores y celulares nuevos (ficticios).
"""

import os
import random
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest
from consulta_publica.bot.repositorio import TurnosBot
from consulta_publica.bot.turnos import OfertaRechazada
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from suite_juviar.plataforma.terceros.api import lluvia, tablero_fila
from suite_juviar.plataforma.terceros.domain.lluvia import TurnoLluvia, correr_pedido

DSN = os.environ.get("FASE2_TEST_DSN_ADMIN")
pytestmark = pytest.mark.skipif(not DSN, reason="sin FASE2_TEST_DSN_ADMIN")
BODEGA = {"X-Perfil-Simulado": "BODEGA"}
HOY = datetime.now(ZoneInfo("America/Argentina/San_Juan")).date()


def _admin(sql: str, *parametros):
    with psycopg.connect(DSN, autocommit=True) as cn:
        cursor = cn.execute(sql, parametros)
        return cursor.fetchall() if cursor.description else None


def _rol(rol: str) -> str:
    return make_conninfo(DSN, options=f"-c role={rol}")


def _celular() -> str:
    return f"549264{random.randrange(10**6, 10**7)}"


def _productor(tareas: str = "{ver_informes,pedir_turnos}") -> tuple[str, str]:
    cuit = f"20{random.randrange(10**8, 10**9)}"
    telefono = _celular()
    _admin("INSERT INTO fila.productor (clientecuit, razonsocial, busqueda, codigos) "
           "VALUES (%s, 'PRUEBA LLUVIA', 'prueba lluvia', '{G99998}')", cuit)
    _admin("INSERT INTO consulta.telefono_productor (telefono, clientecuit, tareas) VALUES (%s, %s, %s)",
           telefono, cuit, tareas)
    return cuit, telefono


def _turno(sede: str, fecha: date, cuit: str, camiones: int = 1, kg: int = 10_000) -> int:
    return _admin("""INSERT INTO fila.turno (sede, fecha, clientecuit, camiones, kg_por_camion, pedido_por, canal)
                     VALUES (%s, %s, %s, %s, %s, 'prueba', 'bodega') RETURNING id""",
                  sede, fecha, cuit, camiones, kg)[0][0]


def _fecha(turno: int):
    return _admin("SELECT fecha, estado FROM fila.turno WHERE id = %s", turno)[0]


def _habil(desde: date, n: int = 1) -> date:
    dia, contados = desde, 0
    while contados < n:
        dia += timedelta(days=1)
        if dia.weekday() != 6:
            contados += 1
    return dia


@pytest.fixture()
def sede(monkeypatch):
    nombre = f"prueba-{random.randrange(10**5, 10**6)}"
    monkeypatch.setenv("SJ_FILA_SEDES", f"chimbas,{nombre}")
    monkeypatch.setattr(tablero_fila, "_dsn", _rol("gestion_tablero"))
    _admin("INSERT INTO fila.capacidad (sede, fecha, kg_dia, actualizado_por) VALUES (%s, NULL, 20000, 'prueba')",
           nombre)
    previo = _admin("SELECT pedidos_por_temporada, permite_hoy FROM fila.parametro_lluvia_general WHERE id = 1")[0]
    _admin("UPDATE fila.parametro_lluvia_general SET pedido_habilitado = true, dias_busqueda = 6, "
           "pedidos_por_temporada = 3 WHERE id = 1")
    yield nombre
    _admin("UPDATE fila.parametro_lluvia_general SET pedidos_por_temporada = %s, permite_hoy = %s WHERE id = 1",
           *previo)


def _gestion() -> TestClient:
    app = FastAPI()
    app.include_router(lluvia.router)
    return TestClient(app)


def test_zonas_y_lluvia_por_zona(sede):
    c = _gestion()
    sarmiento, tel_s = _productor()
    pocito, _ = _productor()
    sin_zona, _ = _productor()
    dia = _habil(HOY, 2)
    t_s = _turno(sede, dia, sarmiento)
    t_p = _turno(sede, dia, pocito)
    t_z = _turno(sede, dia, sin_zona)

    # Parámetros por defecto: los departamentos de San Juan.
    general = c.get("/turnos-bodega/lluvia/general", headers=BODEGA).json()
    assert "Sarmiento" in general["zonas"] and "Albardón" in general["zonas"]
    # Zona fuera de la lista: no.
    r = c.put("/turnos-bodega/lluvia/zonas/productores", headers=BODEGA, json={"cuits": [sarmiento], "zona": "Marte"})
    assert r.status_code == 422
    assert c.put("/turnos-bodega/lluvia/zonas/productores", headers=BODEGA,
                 json={"cuits": [sarmiento], "zona": "sarmiento"}).json() == {"cambiados": 1, "zona": "Sarmiento"}
    c.put("/turnos-bodega/lluvia/zonas/productores", headers=BODEGA, json={"cuits": [pocito], "zona": "Pocito"})
    lista = c.get("/turnos-bodega/lluvia/zonas/productores", headers=BODEGA, params={"q": "PRUEBA LLUVIA"}).json()
    assert sin_zona in {p["cuit"] for p in lista["productores"]}
    assert sarmiento not in {p["cuit"] for p in lista["productores"]}  # «Sin zona» por defecto
    assert lista["resumen"]["sin_zona"] >= 1

    cuerpo = {"sede": sede, "fecha": dia.isoformat(), "zonas": ["Sarmiento"]}
    plan = c.post("/turnos-bodega/lluvia/vista-previa", headers=BODEGA, json=cuerpo).json()
    assert [t["turno_id"] for t in plan["turnos"]] == [t_s]
    assert [s["cuit"] for s in plan["sin_zona"]] == [sin_zona]
    r = c.post("/turnos-bodega/lluvia", headers=BODEGA, json=cuerpo)
    assert r.status_code == 200, r.text
    assert _fecha(t_s)[0] > dia and _fecha(t_p)[0] == dia and _fecha(t_z)[0] == dia
    [(origen, zonas)] = _admin("SELECT origen, zonas FROM fila.reprogramacion WHERE id = %s", r.json()["id"])
    assert origen == "zona" and zonas == ["Sarmiento"]
    # Mismo «Confirmo» / «No puedo» que el día entero.
    [(plantilla,)] = _admin("SELECT plantilla FROM fila.aviso_productor WHERE telefono = %s", tel_s)
    assert plantilla == "turno_reprogramado_lluvia"
    # La base no acepta un reparto que no coincide con los turnos de esa zona.
    with pytest.raises(psycopg.errors.RaiseException, match="volvé a calcular"):
        _admin("SELECT fila.reprogramar_lluvia_zona(%s, %s, '{Pocito}', %s::bigint[], %s::date[], 'prueba')",
               sede, dia, [t_p, t_z], [_habil(dia), _habil(dia)])
    historial = c.get("/turnos-bodega/lluvia/historial", headers=BODEGA, params={"sede": sede}).json()
    assert historial[0]["origen"] == "zona" and historial[0]["se_puede_deshacer"]
    assert c.post(f"/turnos-bodega/lluvia/{r.json()['id']}/deshacer", headers=BODEGA,
                  params={"sede": sede}).status_code == 200
    assert _fecha(t_s)[0] == dia


def test_pedido_del_productor_por_el_bot(sede):
    cuit, telefono = _productor()
    otro, tel_otro = _productor()
    bot = TurnosBot(_rol("consulta_bot"), telefono)
    d1 = _habil(HOY, 2)
    d2 = _habil(d1)
    t1 = _turno(sede, d1, cuit, 1, 15_000)
    t2 = _turno(sede, d1, cuit, 1, 10_000)
    ajeno = _turno(sede, d1, otro)
    _turno(sede, d2, otro, 1, 10_000)  # d2 queda con 10.000 libres

    assert bot.estado_lluvia(cuit).quedan == 3
    assert {x.turno_id for x in bot.turnos_lluvia([cuit])} == {t1, t2}
    assert bot.turnos_lluvia([otro]) == []  # ese celular no es de esa cuenta
    with pytest.raises(OfertaRechazada, match="no es de esta cuenta"):
        bot.correr_por_lluvia(str(uuid.uuid4()), cuit, [ajeno])

    # Lo mismo que calcula Gestión sin base.
    libre = {}
    for i in range(1, 7):
        d = _habil(d1, i)
        libre[d] = 20_000 - (10_000 if d == d2 else 0)
    esperado = correr_pedido([TurnoLluvia(t1, cuit, "X", 15_000, False), TurnoLluvia(t2, cuit, "X", 10_000, False)],
                             {t1: d1, t2: d1}, libre, 6)

    pedido = str(uuid.uuid4())
    corridos = bot.correr_por_lluvia(pedido, cuit, [t1, t2])
    assert {c.turno_id: c.fecha_nueva for c in corridos} == {m.turno.id: m.fecha for m in esperado}
    assert {c.turno_id: c.fecha_nueva for c in corridos} == {t1: _habil(d2), t2: d2}
    assert bot.correr_por_lluvia(pedido, cuit, [t1, t2]) == [
        type(c)(c.turno_id, c.sede, c.fecha_original, c.fecha_nueva, 0) for c in corridos]  # mismo pedido
    assert bot.estado_lluvia(cuit).quedan == 2
    # El de otro celular, con el mismo pedido, no.
    with pytest.raises(OfertaRechazada):
        TurnosBot(_rol("consulta_bot"), tel_otro).correr_por_lluvia(pedido, otro, [ajeno])

    # Gestión lo ve en «Pedidos de productores».
    c = _gestion()
    datos = c.get("/turnos-bodega/lluvia/pedidos", headers=BODEGA, params={"sede": sede}).json()
    [p] = [x for x in datos["pedidos"] if x["clientecuit"] == cuit]
    assert {t["turno_id"] for t in p["turnos"]} == {t1, t2} and p["se_puede_deshacer"]
    # No aparece en el historial de la bodega.
    assert all(h["origen"] != "productor" for h in
               c.get("/turnos-bodega/lluvia/historial", headers=BODEGA, params={"sede": sede}).json())
    dias = c.get(f"/turnos-bodega/lluvia/pedidos/{p['id']}/dias", headers=BODEGA,
                 params={"sede": sede, "turno_id": t2}).json()
    assert dias and all(date.fromisoformat(d["fecha"]).weekday() != 6 for d in dias)
    destino = next(date.fromisoformat(d["fecha"]) for d in dias if date.fromisoformat(d["fecha"]) not in (d2,))
    r = c.post(f"/turnos-bodega/lluvia/pedidos/{p['id']}/mover", headers=BODEGA, params={"sede": sede},
               json={"turno_id": t2, "fecha": destino.isoformat()})
    assert r.status_code == 200, r.text
    assert _fecha(t2)[0] == destino
    assert _admin("SELECT plantilla FROM fila.aviso_productor a JOIN fila.confirmacion c ON c.id = a.confirmacion_id "
                  "WHERE c.clientecuit = %s AND c.estado = 'pendiente'", cuit) == [("turno_reprogramado_lluvia",)]
    # Otra bodega no puede tocarlo.
    assert c.post(f"/turnos-bodega/lluvia/pedidos/{p['id']}/deshacer", headers=BODEGA,
                  params={"sede": "chimbas"}).status_code == 404
    assert c.post(f"/turnos-bodega/lluvia/pedidos/{p['id']}/deshacer", headers=BODEGA,
                  params={"sede": sede}).status_code == 200
    assert _fecha(t1)[0] == d1 and _fecha(t2)[0] == d1
    assert _admin("SELECT count(*) FROM fila.aviso_productor WHERE telefono = %s AND plantilla = 'reprogramacion_anulada'",
                  telefono) == [(1,)]
    assert bot.estado_lluvia(cuit).quedan == 3  # lo deshecho por la bodega no cuenta


def test_sin_lugar_y_tope_de_pedidos(sede):
    cuit, telefono = _productor()
    bot = TurnosBot(_rol("consulta_bot"), telefono)
    d1 = _habil(HOY, 2)
    _admin("UPDATE fila.parametro_lluvia_general SET dias_busqueda = 1, pedidos_por_temporada = 1 WHERE id = 1")
    _admin("INSERT INTO fila.capacidad (sede, fecha, kg_dia, actualizado_por) VALUES (%s, %s, 0, 'prueba')",
           sede, _habil(d1))
    t = _turno(sede, d1, cuit)
    [corrido] = bot.correr_por_lluvia(str(uuid.uuid4()), cuit, [t])
    assert corrido.fecha_nueva is None
    assert _fecha(t)[1] == "cancelado"
    [(estado,)] = _admin("SELECT estado FROM fila.confirmacion WHERE clientecuit = %s", cuit)
    assert estado == "sin_lugar"  # queda «Para reasignar»
    otro = _turno(sede, _habil(d1, 2), cuit)
    assert bot.estado_lluvia(cuit).quedan == 0
    with pytest.raises(OfertaRechazada, match="pedidos por lluvia"):
        bot.correr_por_lluvia(str(uuid.uuid4()), cuit, [otro])
    _admin("UPDATE fila.parametro_lluvia_general SET dias_busqueda = 6 WHERE id = 1")


def test_el_bot_no_toca_tablas_directamente(sede):
    for sql in ("UPDATE fila.zona_productor SET zona = 'x'",
                "SELECT fila.fijar_zona_productores('{20000000001}', 'Pocito', 'x')",
                "UPDATE fila.reprogramacion SET revisada_por = 'x', revisada_en = now()"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), \
                psycopg.connect(_rol("consulta_bot"), autocommit=True) as cn:
            cn.execute(sql)
