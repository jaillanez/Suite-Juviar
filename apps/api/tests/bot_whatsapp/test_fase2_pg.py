"""infra/051 contra PostgreSQL: cierre de la cosecha orgánica, día de lluvia y «Confirmo» / «No puedo».

Requiere una base DMZ con las migraciones aplicadas hasta 051 y un usuario administrador:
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
from consulta_publica.bot.repositorio import RepositorioBot, TurnosBot
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from suite_juviar.plataforma.terceros.api import lluvia, ofertas_uva, sesion_organica, tablero_fila

DSN = os.environ.get("FASE2_TEST_DSN_ADMIN")
pytestmark = pytest.mark.skipif(not DSN, reason="sin FASE2_TEST_DSN_ADMIN")
BODEGA = {"X-Perfil-Simulado": "BODEGA"}
BASCULA = {"X-Perfil-Simulado": "BASCULA"}
HOY = datetime.now(ZoneInfo("America/Argentina/San_Juan")).date()


def _admin(sql: str, *parametros):
    with psycopg.connect(DSN, autocommit=True) as cn:
        cursor = cn.execute(sql, parametros)
        return cursor.fetchall() if cursor.description else None


def _rol(rol: str) -> str:
    return make_conninfo(DSN, options=f"-c role={rol}")


def _celular() -> str:
    return f"549264{random.randrange(10**6, 10**7)}"


def _productor(organico: bool = False, tareas: str = "{ver_informes,pedir_turnos}") -> tuple[str, str]:
    cuit = f"20{random.randrange(10**8, 10**9)}"
    telefono = _celular()
    _admin("INSERT INTO fila.productor (clientecuit, razonsocial, busqueda, codigos) "
           "VALUES (%s, 'PRUEBA FASE DOS', 'prueba fase dos', '{G99999}')", cuit)
    _admin("INSERT INTO consulta.telefono_productor (telefono, clientecuit, tareas) VALUES (%s, %s, %s)",
           telefono, cuit, tareas)
    if organico:
        _admin("INSERT INTO fila.productor_organico (clientecuit, certificadora, cargado_por) "
               "VALUES (%s, 'PRUEBA', 'prueba')", cuit)
    return cuit, telefono


def _turno(sede: str, fecha: date, cuit: str, camiones: int = 1, kg: int = 10_000, organica: bool = False) -> int:
    return _admin("""INSERT INTO fila.turno (sede, fecha, clientecuit, camiones, kg_por_camion, declara_organica,
                                             pedido_por, canal)
                     VALUES (%s, %s, %s, %s, %s, %s, 'prueba', 'bodega') RETURNING id""",
                  sede, fecha, cuit, camiones, kg, organica)[0][0]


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
    return nombre


def _gestion() -> TestClient:
    app = FastAPI()
    for r in (lluvia.router, sesion_organica.router, ofertas_uva.router, tablero_fila.turnos):
        app.include_router(r)
    return TestClient(app)


# --- E2. Cierre de la cosecha orgánica -----------------------------------------------------

def test_cerrar_y_reabrir_la_cosecha_organica(sede):
    _admin("INSERT INTO fila.parametro_organica (sede, recibe_organica, quien_abre, actualizado_por) "
           "VALUES (%s, true, 'guardia', 'prueba')", sede)
    cuit, telefono = _productor(organico=True)
    manana = _habil(HOY)
    turno = _turno(sede, manana, cuit, organica=True)
    oferta = _admin("""INSERT INTO fila.oferta (pedido, temporada, sede, clientecuit, variedad, kg, kg_a_programar,
                                                organica, canal, pedido_por)
                       VALUES (%s, fila._temporada_oferta(), %s, %s, 'Syrah', 22000, 22000, true, 'bodega', 'prueba')
                       RETURNING id""", uuid.uuid4(), sede, cuit)[0][0]
    c = _gestion()
    _admin("SELECT fila.abrir_sesion_organica(%s, 'guardia:x', 'guardia')", sede)

    afectados = c.get(f"/fila-organica/{sede}/cosecha", headers=BODEGA).json()
    assert (afectados["turnos"], afectados["ofertas"], afectados["productores"]) == (1, 1, 1)
    # Báscula no puede: los parámetros dicen que la sesión la maneja sólo la guardia.
    r = c.post(f"/fila-organica/{sede}/cosecha/cerrar", headers=BASCULA)
    assert r.status_code == 409 and "la guardia" in r.json()["detail"]
    r = c.post(f"/fila-organica/{sede}/cosecha/cerrar", headers=BODEGA)
    assert r.status_code == 200, r.text
    assert r.json()["turnos"] == 1 and r.json()["estado"]["cosecha_cerrada"] is True
    assert c.post(f"/fila-organica/{sede}/cosecha/cerrar", headers=BODEGA).status_code == 409

    assert _admin("SELECT declara_organica FROM fila.turno WHERE id = %s", turno) == [(False,)]
    assert _admin("SELECT organica FROM fila.oferta WHERE id = %s", oferta) == [(False,)]
    # La sesión que estaba abierta se cerró y no se puede volver a abrir.
    assert _admin("SELECT cerrada_desde FROM fila.sesion_organica WHERE sede = %s", sede) == [("cierre_cosecha",)]
    with pytest.raises(psycopg.errors.RaiseException, match="cosecha orgánica de esta bodega está cerrada"):
        _admin("SELECT fila.abrir_sesion_organica(%s, 'guardia:x', 'guardia')", sede)
    tipos = {x for (x,) in _admin("SELECT tipo FROM fila.evento WHERE turno_id = %s OR oferta_id = %s", turno, oferta)}
    assert {"turno_a_convencional", "oferta_a_convencional"} <= tipos
    [(conf_id, estado, plantilla)] = _admin(
        """SELECT c.id, c.estado, a.plantilla FROM fila.confirmacion c JOIN fila.aviso_productor a
             ON a.confirmacion_id = c.id WHERE c.clientecuit = %s""", cuit)
    assert estado == "pendiente" and plantilla == "cosecha_organica_cerrada"

    # Lo nuevo de esta bodega entra como convencional, venga de donde venga.
    nuevo = _turno(sede, manana, cuit, organica=True)
    assert _admin("SELECT declara_organica FROM fila.turno WHERE id = %s", nuevo) == [(False,)]
    assert TurnosBot(_rol("consulta_bot"), telefono).organica_cerrada(sede) is True
    r = c.post("/turnos-bodega", headers=BODEGA, json={"sede": sede, "fecha": manana.isoformat(), "cuit": cuit,
                                                     "camiones": 1, "kg_por_camion": 10000, "organica": True})
    assert r.status_code == 409 and "convencional" in r.json()["detail"]

    # El productor contesta desde el bot.
    bot = RepositorioBot(_rol("consulta_bot"))
    [pendiente] = bot.confirmaciones_pendientes(telefono)
    assert pendiente["id"] == conf_id and pendiente["motivo"] == "cierre_organica"
    assert bot.responder_confirmacion(_celular(), conf_id, True)["estado"] == "inexistente"  # otro celular
    assert bot.responder_confirmacion(telefono, conf_id, False)["estado"] == "no_puede"

    r = c.post(f"/fila-organica/{sede}/cosecha/reabrir", headers=BASCULA)
    assert r.status_code == 403
    r = c.post(f"/fila-organica/{sede}/cosecha/reabrir", headers=BODEGA)
    assert r.status_code == 200, r.text
    assert _admin("SELECT declara_organica FROM fila.turno WHERE id = %s", turno) == [(True,)]
    assert _admin("SELECT organica FROM fila.oferta WHERE id = %s", oferta) == [(True,)]
    assert _admin("SELECT estado FROM fila.confirmacion WHERE id = %s", conf_id) == [("anulada",)]
    assert _admin("SELECT count(*) FROM fila.aviso_productor WHERE confirmacion_id = %s AND intentos < 5",
                  conf_id) == [(0,)]  # el aviso que no salió ya no se manda
    assert bot.confirmaciones_pendientes(telefono) == []


# --- F1 + F2. Día de lluvia ----------------------------------------------------------------

def test_dia_de_lluvia_con_cupo_respuestas_y_deshacer(sede):
    lluvia_dia = _habil(HOY)
    d1, d2 = _habil(lluvia_dia), _habil(lluvia_dia, 2)
    _admin("INSERT INTO fila.capacidad (sede, fecha, kg_dia, actualizado_por) VALUES (%s, NULL, 30000, 'prueba')", sede)
    _admin("INSERT INTO fila.parametro_lluvia (sede, estrategia, dias_maximos, actualizado_por) "
           "VALUES (%s, 'repartir', 2, 'prueba')", sede)
    uno, tel_uno = _productor()
    dos, tel_dos = _productor()
    tres, _ = _productor()
    org, tel_org = _productor(organico=True)
    _turno(sede, d1, uno, camiones=2, kg=10_000)  # el primer día ya tiene 20 t de 30
    t_uno = _turno(sede, lluvia_dia, uno, kg=20_000)
    t_dos = _turno(sede, lluvia_dia, dos, kg=10_000)
    t_tres = _turno(sede, lluvia_dia, tres, camiones=2, kg=20_000)  # 40 t: no entra en ningún día
    t_org = _turno(sede, lluvia_dia, org, kg=10_000, organica=True)
    c = _gestion()

    previa = c.post("/turnos-bodega/lluvia/vista-previa", headers=BODEGA,
                    json={"sede": sede, "fecha": lluvia_dia.isoformat()})
    assert previa.status_code == 200, previa.text
    destino = {x["turno_id"]: x["fecha_nueva"] for x in previa.json()["turnos"]}
    assert previa.json()["turnos"][0]["turno_id"] == t_org  # la orgánica primero
    assert destino == {t_org: d1.isoformat(), t_uno: d2.isoformat(), t_dos: d2.isoformat(), t_tres: None}
    assert previa.json()["sin_lugar"] == 1

    # Si el calendario cambia entre la vista previa y la confirmación, la base no acepta un reparto viejo.
    with pytest.raises(psycopg.errors.RaiseException, match="cupo"):
        _admin("SELECT fila.reprogramar_lluvia(%s, %s, %s::bigint[], %s::date[], 'prueba')",
               sede, lluvia_dia, [t_uno, t_dos, t_tres, t_org], [d1, d1, None, d1])
    hecha = c.post("/turnos-bodega/lluvia", headers=BODEGA, json={"sede": sede, "fecha": lluvia_dia.isoformat()})
    assert hecha.status_code == 200, hecha.text
    assert hecha.json()["movidos"] == 3 and hecha.json()["sin_lugar"] == 1
    assert _admin("SELECT fecha, estado FROM fila.turno WHERE id = %s", t_uno) == [(d2, "activo")]
    assert _admin("SELECT estado FROM fila.turno WHERE id = %s", t_tres) == [("cancelado",)]
    for dia in (d1, d2):
        [(reservado,)] = _admin("SELECT sum(camiones * kg_por_camion) FROM fila.turno "
                                "WHERE sede = %s AND fecha = %s AND estado = 'activo'", sede, dia)
        assert reservado <= 30_000
    [(plantilla, parametros)] = _admin(
        "SELECT a.plantilla, a.parametros FROM fila.aviso_productor a JOIN fila.confirmacion c "
        "ON c.id = a.confirmacion_id WHERE a.telefono = %s", tel_uno)
    assert plantilla == "turno_reprogramado_lluvia" and parametros[0] == "PRUEBA FASE DOS"
    assert _admin("SELECT count(*) FROM fila.evento WHERE turno_id = %s AND tipo = 'turno_reprogramado_lluvia'",
                  t_uno) == [(1,)]

    # Respuestas: «Confirmo» y «No puedo».
    bot = RepositorioBot(_rol("consulta_bot"))
    [p_uno] = bot.confirmaciones_pendientes(tel_uno)
    assert bot.responder_confirmacion(tel_uno, p_uno["id"], True)["estado"] == "confirmado"
    [p_dos] = bot.confirmaciones_pendientes(tel_dos)
    assert bot.responder_confirmacion(tel_dos, p_dos["id"], False)["estado"] == "no_puede"
    para_reasignar = c.get("/turnos-bodega/confirmaciones", params={"sede": sede}, headers=BODEGA).json()
    assert {x["clientecuit"] for x in para_reasignar["confirmaciones"]} == {dos, tres}
    assert para_reasignar["resumen"]["confirmado"] == 1
    mes = c.get("/turnos-bodega/mes", params={"sede": sede, "mes": d2.strftime("%Y-%m")}, headers=BODEGA).json()
    estados = {t["id"]: t["confirmacion"] for d in mes["dias"] for t in d["turnos"]}
    assert estados[t_uno] == "confirmado" and estados[t_dos] == "no_puede"
    resuelta = next(x for x in para_reasignar["confirmaciones"] if x["clientecuit"] == dos)
    assert c.post(f"/turnos-bodega/confirmaciones/{resuelta['id']}/resuelta", params={"sede": sede},
                  headers=BODEGA).status_code == 200
    assert bot.responder_confirmacion(tel_dos, p_dos["id"], True)["estado"] == "no_puede"  # ya resuelta

    # Deshacer: vuelve todo a su día; a quien ya le llegó el aviso se le avisa.
    _admin("UPDATE fila.aviso_productor SET enviado_en = now() WHERE telefono = %s", tel_org)
    [ultima] = c.get("/turnos-bodega/lluvia/historial", params={"sede": sede}, headers=BODEGA).json()
    assert ultima["se_puede_deshacer"]
    r = c.post(f"/turnos-bodega/lluvia/{ultima['id']}/deshacer", params={"sede": sede}, headers=BODEGA)
    assert r.status_code == 200, r.text
    assert _admin("SELECT fecha, estado FROM fila.turno WHERE id = ANY(%s) ORDER BY id",
                  [t_uno, t_dos, t_tres, t_org]) == [(lluvia_dia, "activo")] * 4
    assert _admin("SELECT plantilla FROM fila.aviso_productor WHERE telefono = %s AND intentos < 5 "
                  "AND enviado_en IS NULL", tel_org) == [("reprogramacion_anulada",)]
    assert _admin("SELECT DISTINCT estado FROM fila.confirmacion WHERE reprogramacion_id = %s",
                  ultima["id"]) == [("anulada",)]
    assert c.post(f"/turnos-bodega/lluvia/{ultima['id']}/deshacer", params={"sede": sede},
                  headers=BODEGA).status_code == 409


def test_no_se_deshace_si_ya_llego_un_camion(sede):
    lluvia_dia = _habil(HOY)
    _admin("INSERT INTO fila.capacidad (sede, fecha, kg_dia, actualizado_por) VALUES (%s, NULL, 50000, 'prueba')", sede)
    cuit, _ = _productor()
    turno = _turno(sede, lluvia_dia, cuit)
    c = _gestion()
    assert c.post("/turnos-bodega/lluvia", headers=BODEGA,
                  json={"sede": sede, "fecha": lluvia_dia.isoformat()}).status_code == 200
    _admin("UPDATE fila.turno SET camiones_usados = 1 WHERE id = %s", turno)
    [ultima] = c.get("/turnos-bodega/lluvia/historial", params={"sede": sede}, headers=BODEGA).json()
    assert not ultima["se_puede_deshacer"] and "llegaron camiones" in ultima["por_que_no"]
    r = c.post(f"/turnos-bodega/lluvia/{ultima['id']}/deshacer", params={"sede": sede}, headers=BODEGA)
    assert r.status_code == 409 and "llegaron camiones" in r.json()["detail"]


def test_parametros_de_lluvia(sede):
    c = _gestion()
    r = c.put(f"/turnos-bodega/lluvia/parametros/{sede}", headers=BODEGA,
              json={"estrategia": "siguiente_dia", "dias_maximos": 4})
    assert r.status_code == 200, r.text
    datos = c.get("/turnos-bodega/lluvia/parametros", headers=BODEGA).json()
    assert next(s for s in datos["sedes"] if s["sede"] == sede)["estrategia"] == "siguiente_dia"
    assert next(s for s in datos["sedes"] if s["sede"] == "chimbas")["dias_maximos"] in range(1, 31)
