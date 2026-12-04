"""Fase 2 de Mantenimiento: checklist en el celular con fotos, contador de horas, ciclos o km, recordatorio
de lecturas y aviso al llegar al porcentaje del ciclo. Datos ficticios."""

import base64
from dataclasses import fields
from datetime import UTC, date, datetime
from io import BytesIO

import pytest
from PIL import Image

from suite_juviar.modulos.activos.application.whatsapp import interpretar_local
from suite_juviar.modulos.activos.domain.modelos import Activo, EstadoActivo, LecturaHorometro
from suite_juviar.modulos.activos.domain.preventivo import (
    EstadoVencimiento,
    MantenimientoHecho,
    ParametrosPreventivo,
    PasoResultado,
    calcular_por_horas,
    texto_frecuencia,
)
from suite_juviar.modulos.activos.domain.preventivo import Frecuencia as F
from suite_juviar.modulos.activos.infrastructure.sqlite import ActivosSQLite, PreventivoSQLite

from .test_mantenimiento_whatsapp import _ia
from .test_mantenimiento_whatsapp import entorno as entorno_whatsapp  # noqa: F401 - fixture
from .test_preventivo import ADMIN, MANTENIMIENTO, _cliente, _local, _preparar, _Viejo
from .test_preventivo import entorno as entorno_preventivo  # noqa: F401 - fixture


def _foto(color="white") -> bytes:
    salida = BytesIO()
    Image.new("RGB", (40, 30), color).save(salida, "JPEG")
    return salida.getvalue()


def b64(contenido: bytes) -> str:
    return base64.b64encode(contenido).decode()


@pytest.fixture
def entorno(entorno_preventivo):  # noqa: F811
    return entorno_preventivo


# --- Lo guardado antes sigue cargando -------------------------------------------------------
def test_equipos_lecturas_trabajos_y_parametros_guardados_antes_siguen_cargando(tmp_path):
    repo = ActivosSQLite(tmp_path / "m.sqlite3")
    actual = Activo("PRE-0001", "t", "Prensa", "s", usa_horometro=True, horas_actuales=1200.0,
                    alta_en=datetime.now(UTC))
    viejo = [getattr(actual, f.name) for f in fields(Activo)][:-1]  # sin `medidor`
    repo.activos["PRE-0001"] = _Viejo(Activo, viejo)
    leido = repo.activos["PRE-0001"]
    assert leido.medidor == "horas" and leido.horas_actuales == 1200 and leido.unidad == "h"

    repo._lecturas.append(_Viejo(LecturaHorometro, ["PRE-0001", 1200.0, datetime.now(UTC), "op", "ficha"]))
    assert repo.lecturas()[0].medidor == "horas"

    prev = PreventivoSQLite(tmp_path / "m.sqlite3")
    hecho = MantenimientoHecho("h1", "PRE-0001", None, "Cambio de aceite", date(2026, 11, 1), "Juan")
    prev.hechos["h1"] = _Viejo(MantenimientoHecho, [getattr(hecho, f.name) for f in fields(hecho)][:-1])
    assert prev.hechos["h1"].fotos == ()
    p = ParametrosPreventivo()
    prev.parametros["preventivo"] = _Viejo(ParametrosPreventivo, [getattr(p, f.name) for f in fields(p)][:-3])
    guardados = prev.parametros["preventivo"]
    assert (guardados.aviso_uso, guardados.recordar_lecturas, guardados.dias_lecturas) == (90, True, 7)


# --- D3: aviso al llegar al porcentaje del ciclo ----------------------------------------------
def test_aviso_al_porcentaje_del_ciclo_elegido():
    hoy = date(2026, 11, 10)
    # 90 % por defecto: igual que antes (faltaba menos del 10 %).
    v = calcular_por_horas(1000, 1230, 250, None, hoy)
    assert v.estado is EstadoVencimiento.ESTE_MES and v.usado == 92 and v.preparar
    assert calcular_por_horas(1000, 1100, 250, None, hoy).estado is EstadoVencimiento.AL_DIA
    # Al 70 % ya avisa; con ritmo lento igual avisa porque llegó al porcentaje.
    v = calcular_por_horas(0, 700_000, 1_000_000, 100, hoy, aviso=70)
    assert v.estado is EstadoVencimiento.ESTE_MES and v.preparar and v.usado == 70
    vencida = calcular_por_horas(0, 1_000_100, 1_000_000, None, hoy, aviso=70)
    assert vencida.estado is EstadoVencimiento.VENCIDA and not vencida.preparar
    with pytest.raises(ValueError):
        ParametrosPreventivo(aviso_uso=40)
    with pytest.raises(ValueError):
        ParametrosPreventivo(dias_lecturas=0)


def test_frecuencias_por_ciclos_y_km():
    assert texto_frecuencia(F.CICLOS, 1_000_000) == "Cada 1.000.000 ciclos"
    assert texto_frecuencia(F.KM, 5000) == "Cada 5.000 km"
    assert texto_frecuencia(F.HORAS, 250) == "Cada 250 horas de uso"
    assert F.CICLOS.por_uso and F.CICLOS.medidor == "ciclos" and F.DIAS.medidor is None


# --- D2: contador de ciclos (y km) ---------------------------------------------------------------
def test_prensa_por_ciclos_vence_avisa_el_kit_y_no_mezcla_contadores(entorno):
    activos, preventivo, _, _, tipo, sector = entorno
    prensa = activos.dar_de_alta(tipo.id, "Prensa neumática", sector.id, "op", usa_horometro=True,
                                 medidor="ciclos", fecha_instalacion=date(2026, 10, 1))
    con_horas = activos.dar_de_alta(tipo.id, "Bomba con horómetro", sector.id, "op", usa_horometro=True,
                                    fecha_instalacion=date(2026, 10, 1))
    sellos = preventivo.guardar_tarea(tipo.id, "Cambio de membrana", "ciclos", 1_000_000, ["Membrana"], "enc")
    preventivo.guardar_tarea(tipo.id, "Service", "horas", 250, [], "enc")
    plan = {f["tarea"]: f for f in preventivo.plan_equipo(prensa.codigo)["plan"]}
    assert plan["Cambio de membrana"]["estado"] == "SIN_HORAS"
    assert plan["Service"]["aplica"] is False and "ciclos" not in plan["Service"]["motivo"]
    assert "horómetro" in plan["Service"]["motivo"]
    otro = {f["tarea"]: f for f in preventivo.plan_equipo(con_horas.codigo)["plan"]}
    assert otro["Cambio de membrana"]["aplica"] is False and "contador de ciclos" in otro["Cambio de membrana"]["motivo"]

    activos.cargar_horas(prensa.codigo, 100_000, "op", momento=_local(2026, 11, 1))
    activos.cargar_horas(prensa.codigo, 1_000_000, "op", momento=_local(2026, 11, 9))
    fila = next(f for f in preventivo.vencimientos() if f["codigo"] == prensa.codigo)
    assert fila["usado"] == 90 and fila["preparar"] and fila["estado"] == "ESTE_MES" and fila["unidad"] == "ciclos"
    assert fila["proximas_horas"] == 1_100_000

    preventivo.guardar_parametros("admin", destinatarios=["u1"], aviso_uso=95)
    fila = next(f for f in preventivo.vencimientos() if f["codigo"] == prensa.codigo)
    assert not fila["preparar"]  # 90 % < 95 %; el ritmo lo estima para el mes que viene
    preventivo.guardar_parametros("admin", aviso_uso=80)
    _, cuerpo = preventivo.armar_resumen("semanal", date(2026, 11, 10))
    assert "LLEGARON AL 80 % DEL USO: PREPARAR EL KIT DE REPUESTOS (1)" in cuerpo
    assert f"{prensa.codigo} Prensa neumática · Cambio de membrana · va el 90 %" in cuerpo
    assert "100.000 ciclos para la próxima" in cuerpo and "prepará el kit de repuestos" in cuerpo

    with pytest.raises(ValueError, match="contador de ciclos"):
        preventivo.registrar(prensa.codigo, sellos.id, date(2026, 11, 10), "Juan", "op",
                             pasos_resultado=[PasoResultado("Membrana")])
    preventivo.registrar(prensa.codigo, sellos.id, date(2026, 11, 10), "Juan", "op", horas=1_050_000,
                         pasos_resultado=[PasoResultado("Membrana")])
    fila = next(f for f in preventivo.vencimientos() if f["codigo"] == prensa.codigo)
    assert fila["proximas_horas"] == 2_050_000 and fila["estado"] == "AL_DIA"
    assert activos.lecturas_de(prensa.codigo)[-1].medidor == "ciclos"

    # Si se cambia el contador (ciclos → km), la lectura anterior ya no vale.
    activos.editar(prensa.codigo, "op", medidor="km")
    assert activos.obtener(prensa.codigo).horas_actuales is None


def test_recordatorio_de_lecturas_cada_tantos_dias(entorno):
    activos, preventivo, _, _, tipo, sector = entorno  # hoy: 10/11/2026
    reciente = activos.dar_de_alta(tipo.id, "Autoelevador", sector.id, "op", usa_horometro=True, medidor="km")
    vieja = activos.dar_de_alta(tipo.id, "Compresor", sector.id, "op", usa_horometro=True)
    nunca = activos.dar_de_alta(tipo.id, "Llenadora", sector.id, "op", usa_horometro=True, medidor="ciclos")
    activos.dar_de_alta(tipo.id, "Bomba sin contador", sector.id, "op")
    activos.cargar_horas(reciente.codigo, 45_000, "op", momento=_local(2026, 11, 8))
    activos.cargar_horas(vieja.codigo, 300, "op", momento=_local(2026, 10, 30))
    pendientes = preventivo.lecturas_pendientes()
    assert [(f["codigo"], f["dias"]) for f in pendientes] == [(nunca.codigo, None), (vieja.codigo, 11)]
    preventivo.guardar_parametros("admin", dias_lecturas=2)
    assert {f["codigo"] for f in preventivo.lecturas_pendientes()} == {nunca.codigo, vieja.codigo, reciente.codigo}
    _, cuerpo = preventivo.armar_resumen("semanal")
    assert "CARGAR LA LECTURA DEL CONTADOR (cada 2 días) (3)" in cuerpo
    assert f"- {nunca.codigo} Llenadora · contador de ciclos · nunca se cargó" in cuerpo
    assert f"- {vieja.codigo} Compresor · horómetro · última hace 11 días" in cuerpo
    preventivo.guardar_parametros("admin", recordar_lecturas=False)
    assert "CARGAR LA LECTURA" not in preventivo.armar_resumen("semanal")[1]
    # Los equipos en el taller no se piden.
    activos.enviar_a_taller(vieja.codigo, "Taller", "Ruido", "op")
    preventivo.guardar_parametros("admin", recordar_lecturas=True)
    assert vieja.codigo not in {f["codigo"] for f in preventivo.lecturas_pendientes()}


# --- D1: checklist con fotos (lo que manda el celular) ----------------------------------------
def test_api_trabajo_con_fotos_desde_el_celular_y_contador_de_ciclos():
    c = _cliente()
    tipo, sector = _preparar(c)
    alta = c.post("/activos/equipos", headers=MANTENIMIENTO, json={
        "tipo_id": tipo["id"], "sector_id": sector["id"], "descripcion": "Llenadora", "usa_horometro": True,
        "medidor": "ciclos", "horas_actuales": 2_500_000})
    assert alta.status_code == 201, alta.text
    codigo = alta.json()["codigo"]
    ficha = c.get(f"/activos/equipos/{codigo}", headers=MANTENIMIENTO).json()
    assert ficha["medidor"] == "ciclos" and ficha["unidad"] == "ciclos"
    assert ficha["lecturas_horometro"][0]["medidor"] == "ciclos"
    assert c.post(f"/activos/equipos/{codigo}/horometro", headers=MANTENIMIENTO,
                  json={"horas": 2_600_000}).json()["horas_actuales"] == 2_600_000
    tarea = c.post("/activos/preventivo/tareas", headers=ADMIN, json={
        "tipo_id": tipo["id"], "nombre": "Cambio de válvulas", "frecuencia": "ciclos", "cada": 1_000_000,
        "pasos": ["Válvulas", "Juntas"]}).json()
    assert tarea["frecuencia_texto"] == "Cada 1.000.000 ciclos"
    plan = c.get(f"/activos/equipos/{codigo}/preventivo", headers=MANTENIMIENTO).json()
    assert plan["medidor"] == "ciclos" and plan["nombre_medidor"] == "contador de ciclos"

    cuerpo = {
        "codigo": codigo, "tarea_id": tarea["id"], "hecho_por": "Juan Pérez", "minutos": 45, "horas": 2_610_000,
        "origen": "celular",
        "pasos_resultado": [{"paso": "Válvulas", "resultado": "ok"},
                            {"paso": "Juntas", "resultado": "problema", "nota": "Una junta gastada"}],
        "repuestos": [{"descripcion": "Junta", "cantidad": 2, "costo": None}],
        "fotos": [{"contenido_base64": b64(_foto()), "paso": "Juntas"},
                  {"contenido_base64": "data:image/jpeg;base64," + b64(_foto("gray"))}],
    }
    # Una foto de un paso que no es de la tarea, o un PDF, no se aceptan.
    malo = {**cuerpo, "fotos": [{"contenido_base64": b64(_foto()), "paso": "Otro"}]}
    assert c.post("/activos/preventivo/hechos", headers=MANTENIMIENTO, json=malo).status_code == 400
    pdf = b"%PDF-1.4\n" + b"x" * 300 + b"\n%%EOF\n"
    malo = {**cuerpo, "fotos": [{"contenido_base64": b64(pdf)}]}
    assert c.post("/activos/preventivo/hechos", headers=MANTENIMIENTO, json=malo).status_code == 400
    assert c.post("/activos/preventivo/hechos", headers=MANTENIMIENTO,
                  json={**cuerpo, "fotos": [{"contenido_base64": b64(_foto())}] * 13}).status_code == 422

    hecho = c.post("/activos/preventivo/hechos", headers=MANTENIMIENTO, json=cuerpo)
    assert hecho.status_code == 201, hecho.text
    fotos = hecho.json()["fotos"]
    assert [(f["paso"], f["origen"]) for f in fotos] == [("Juntas", "celular"), ("", "celular")]
    (fila,) = c.get("/activos/preventivo/hechos", headers=MANTENIMIENTO).json()
    assert len(fila["fotos"]) == 2 and fila["unidad"] == "ciclos" and fila["con_problemas"]
    ver = c.get(f"/activos/preventivo/hechos/{fila['id']}/fotos/{fotos[0]['id']}", headers=MANTENIMIENTO)
    assert ver.status_code == 200 and ver.headers["content-type"] == "image/jpeg" and ver.content == _foto()
    assert c.get(f"/activos/preventivo/hechos/{fila['id']}/fotos/otra", headers=MANTENIMIENTO).status_code == 404
    assert c.get(f"/activos/equipos/{codigo}", headers=MANTENIMIENTO).json()["horas_actuales"] == 2_610_000

    # Al borrar el registro se borran sus fotos.
    assert c.delete(f"/activos/preventivo/hechos/{fila['id']}", headers=ADMIN).status_code == 204
    assert c.get(f"/activos/preventivo/hechos/{fila['id']}/fotos/{fotos[0]['id']}",
                 headers=MANTENIMIENTO).status_code == 404


def test_api_parametros_de_aviso_y_lecturas():
    c = _cliente()
    datos = c.get("/activos/parametros-preventivo", headers=MANTENIMIENTO).json()
    assert (datos["aviso_uso"], datos["recordar_lecturas"], datos["dias_lecturas"]) == (90, True, 7)
    cambio = {"aviso_uso": 85, "recordar_lecturas": True, "dias_lecturas": 14}
    guardado = c.put("/activos/parametros-preventivo", headers=ADMIN, json=cambio)
    assert guardado.status_code == 200 and guardado.json()["dias_lecturas"] == 14
    assert c.put("/activos/parametros-preventivo", headers=ADMIN, json={"aviso_uso": 30}).status_code == 422
    assert c.get("/activos/preventivo/lecturas-pendientes", headers=MANTENIMIENTO).json() == []


# --- WhatsApp: fotos con el trabajo, ciclos y lectura sola ------------------------------------
def test_lectura_del_contador_en_el_texto():
    assert interpretar_local("BOM-1 horómetro 1250", {})["horas"] == 1250  # antes se leía 125
    assert interpretar_local("horometro 1.250", {})["horas"] == 1250
    assert interpretar_local("PRE-1 contador 1.250.000", {})["horas"] == 1_250_000
    assert interpretar_local("la prensa 1 va 1250000 ciclos", {})["horas"] == 1_250_000
    assert interpretar_local("autoelevador 2, 45.300 km", {})["horas"] == 45_300
    assert interpretar_local("revisión 40 minutos", {})["horas"] is None


def test_la_foto_de_whatsapp_queda_con_el_trabajo(entorno_whatsapp):  # noqa: F811
    e = entorno_whatsapp
    t, puerta, ia = e["trabajos"], e["puerta"], e["ia"]
    ia["respuesta"] = _ia(codigo="BOM-0001", tarea_id=e["semanal"].id, todo_bien=True)
    foto = _foto()
    primero = puerta.llega("revisión semanal, todo bien", tipo="foto", archivo=foto, archivo_tipo="image/jpeg")
    t.sincronizar()
    puerta.llega("Confirmar", responde_a=primero)
    t.sincronizar()
    (hecho,) = e["preventivo"].hechos()
    assert [f["origen"] for f in hecho["fotos"]] == ["whatsapp"]
    contenido, _ = e["preventivo"].foto(hecho["id"], hecho["fotos"][0]["id"])
    assert contenido == foto and "foto" not in t.repo.conversaciones[primero]


def test_lectura_sola_por_whatsapp_para_un_contador_de_ciclos(entorno_whatsapp):  # noqa: F811
    e = entorno_whatsapp
    t, puerta, ia, activos = e["trabajos"], e["puerta"], e["ia"], e["activos"]
    activos.editar("PRE-0001", "op", medidor="ciclos")
    ia["respuesta"] = None  # sin IA: reglas simples
    t._interpretar = None
    primero = puerta.llega("PRE-0001 contador 1.250.000")
    t.sincronizar()
    assert "lectura del contador de ciclos: 1.250.000 ciclos" in puerta.ultimo[2]
    puerta.llega("Confirmar", responde_a=primero)
    t.sincronizar()
    assert activos.obtener("PRE-0001").horas_actuales == 1_250_000
    lectura = activos.lecturas_de("PRE-0001")[-1]
    assert (lectura.origen, lectura.medidor, lectura.actor) == ("whatsapp", "ciclos", "WhatsApp (Perez, Juan)")
    assert e["preventivo"].hechos() == []  # no es un trabajo hecho
    assert "anotada la lectura" in puerta.ultimo[2]


def test_tarea_por_ciclos_pregunta_el_contador(entorno_whatsapp):  # noqa: F811
    e = entorno_whatsapp
    t, puerta, ia, activos, preventivo = e["trabajos"], e["puerta"], e["ia"], e["activos"], e["preventivo"]
    activos.editar("PRE-0001", "op", medidor="ciclos")
    tarea = preventivo.guardar_tarea(activos.obtener("PRE-0001").tipo_id, "Membrana", "ciclos", 500_000, [], "enc")
    ia["respuesta"] = _ia(codigo="PRE-0001", tarea_id=tarea.id)
    primero = puerta.llega("cambié la membrana de la prensa 1")
    t.sincronizar()
    assert "¿Cuántos ciclos marca el contador de ciclos de PRE-0001?" in puerta.ultimo[2]
    puerta.llega("1.300.000 ciclos", responde_a=primero)
    t.sincronizar()
    assert "contador de ciclos 1.300.000 ciclos" in puerta.ultimo[2]


def test_aviso_de_los_lunes_con_kit_y_lecturas(entorno_whatsapp):  # noqa: F811
    e = entorno_whatsapp
    t, activos = e["trabajos"], e["activos"]
    tipo = activos.repo.tipos[activos.obtener("PRE-0001").tipo_id]
    sector = activos.repo.sectores[activos.obtener("PRE-0001").sector_id]
    activos.dar_de_alta(tipo.id, "Prensa continua", sector.id, "op", usa_horometro=True, medidor="ciclos")
    persona = {"telefono": "549", "nombre": "PEREZ, JUAN", "bodega": "chimbas"}
    texto, parametros = t.armar_semanal(persona, date(2026, 11, 30))
    assert "CARGÁ LA LECTURA DEL CONTADOR (1)" in texto and "PRE-0002 Prensa continua" in texto
    assert "1 lecturas para cargar" in parametros[1]
    assert activos.obtener("PRE-0002").estado is EstadoActivo.EN_PLANTA
