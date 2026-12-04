"""Asistencia a capacitación por QR desde el celular de quien asiste (datos ficticios)."""

import pickle
import tempfile
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from suite_juviar.modulos.capacitacion.api.app import crear_app, crear_router_asistencia_qr
from suite_juviar.modulos.capacitacion.application.asistencia_qr import (
    ERROR_GENERICO,
    ERROR_VENCIDO,
    ZONA,
    AsistenciaPorQR,
    LimiteIntentos,
    dni_coincide,
)
from suite_juviar.modulos.capacitacion.domain.modelos import QR_CELULAR, Asistencia, Participante
from suite_juviar.modulos.capacitacion.infrastructure.configuracion_yaml import (
    ConfiguracionCapacitacionYAML,
)
from suite_juviar.modulos.capacitacion.infrastructure.sqlite import CapacitacionSQLite

CONFIG = Path(__file__).parents[2] / "src/suite_juviar/modulos/capacitacion/data/configuracion.yaml"
RRHH = {"X-Perfil-Simulado": "RRHH", "X-Actor-Simulado": "rrhh-1"}


@dataclass
class Persona:
    legajo: str
    nombre_completo: str
    dni: str
    empresa: str = "ENAV"
    sector: str = "Bodega"
    puesto: str = "Operario"


PERSONAS = {"1": Persona("1", "Prueba, Ana", "30111222"), "2": Persona("2", "Prueba, Juan", "30222333")}


class Padron:
    simulada = True

    def buscar(self, *, sector=None, empresa=None):
        return list(PERSONAS.values())


class Reloj:
    def __init__(self, hora: str):
        self.momento = self.en(hora)

    @staticmethod
    def en(hora: str) -> datetime:
        return datetime.combine(datetime(2026, 12, 10).date(), time.fromisoformat(hora), ZONA)

    def __call__(self) -> datetime:
        return self.momento


def armar(hora="08:30", convocados=()):
    base = str(Path(tempfile.mkdtemp()) / "modulos.sqlite3")
    gestion = TestClient(crear_app(ConfiguracionCapacitacionYAML(CONFIG), ruta_base=base, padron=Padron(),
                                   correo_de=lambda _l: None, enviar_correo=None,
                                   url_publica="https://gestion.prueba"), headers=RRHH)
    tema = gestion.post("/temas", json={"nombre": "Uso de extintores", "horas": 2}).json()
    cuerpo = {"tema_id": tema["id"], "fecha": "2026-12-10", "instructor": "HyS",
              "hora_desde": "08:00", "hora_hasta": "10:00"}
    if convocados:
        cuerpo |= {"convocatoria_tipo": "LISTA", "convocatoria_detalle": "Bodega", "convocados": list(convocados)}
    dictado = gestion.post("/dictados", json=cuerpo).json()
    reloj = Reloj(hora)
    repo = CapacitacionSQLite(base)
    servicio = AsistenciaPorQR(repo, repo.qr_codigos, repo.qr_por_dictado, repo.parametros, PERSONAS.get,
                               ahora=reloj)
    publica = FastAPI()
    publica.include_router(crear_router_asistencia_qr(servicio=servicio))
    return gestion, TestClient(publica), dictado, reloj, servicio


def escanear(servicio, publica, dictado_id):
    """Lo que hace el celular: abrir la dirección del QR que está en la pantalla en este minuto."""
    dictado = servicio._repo.obtener_dictado(dictado_id)
    cod = servicio.codigo_de(dictado)
    clave, _ = servicio.clave_rotativa(dictado)
    r = publica.get(f"/{cod}", params={"t": clave})
    assert r.status_code == 200, r.text
    return cod, r.json()["pase"]


def registrar(publica, cod, pase, legajo, dni, **extra):
    return publica.post(f"/{cod}", json={"pase": pase, "legajo": legajo, "dni": dni, **extra})


def test_el_qr_de_la_pantalla_cambia_cada_minuto_y_no_va_en_la_planilla():
    gestion, publica, dictado, reloj, servicio = armar()
    qr = gestion.get(f"/dictados/{dictado['id']}/qr").json()
    assert qr["url"].startswith("https://gestion.prueba/asistencia/?c=") and "&t=" in qr["url"]
    assert qr["svg"].startswith("<svg") and qr["registrados_qr"] == 0 and 0 < qr["segundos_restantes"] <= 60
    assert (qr["abre"], qr["cierra"]) == ("07:30", "10:30")
    d = servicio._repo.obtener_dictado(dictado["id"])
    cod = servicio.codigo_de(d)
    clave, _ = servicio.clave_rotativa(d)
    assert publica.get(f"/{cod}", params={"t": clave}).status_code == 200
    reloj.momento += timedelta(seconds=60)
    assert servicio.clave_rotativa(d)[0] != clave
    # La del minuto anterior todavía sirve (quien escaneó justo al cambiar); la de hace dos, no.
    assert publica.get(f"/{cod}", params={"t": clave}).status_code == 200
    reloj.momento += timedelta(seconds=60)
    r = publica.get(f"/{cod}", params={"t": clave})
    assert r.status_code == 410 and r.json()["detail"] == ERROR_VENCIDO
    assert publica.get(f"/{cod}").status_code == 410
    planilla = gestion.get(f"/dictados/{dictado['id']}/planilla", params={"formato": "html"})
    assert planilla.headers["content-type"].startswith("text/html")
    assert "<svg" not in planilla.text and "Horario: 08:00 a 10:00" in planilla.text
    assert "El QR no va impreso" in planilla.text


def test_el_pase_dura_cinco_minutos_para_completar_el_formulario():
    _gestion, publica, dictado, reloj, servicio = armar()
    cod, pase = escanear(servicio, publica, dictado["id"])
    reloj.momento += timedelta(minutes=4)
    assert registrar(publica, cod, pase, "1", "30111222").status_code == 200
    _gestion, publica, dictado, reloj, servicio = armar()
    cod, pase = escanear(servicio, publica, dictado["id"])
    reloj.momento += timedelta(minutes=6)
    assert registrar(publica, cod, pase, "1", "30111222").status_code == 410
    assert registrar(publica, cod, pase[:-2] + "xx", "1", "30111222").status_code == 410


def test_registra_una_sola_vez_con_hora_del_celular_y_se_distingue_de_la_firma():
    gestion, publica, dictado, _reloj, servicio = armar("08:30")
    cod, pase = escanear(servicio, publica, dictado["id"])
    assert publica.get(f"/{cod}", params={"t": servicio.clave_rotativa(
        servicio._repo.obtener_dictado(dictado["id"]))[0]}).json()["solo_convocados"] is False
    r = registrar(publica, cod, pase, "1", "30.111.222", hora_dispositivo="2026-12-10T08:29:50-03:00")
    assert r.status_code == 200 and r.json() == {"registrado": True, "mensaje": "Registrado ✓"}
    assert registrar(publica, cod, pase, "1", "30111222").json()["mensaje"] == "Registrado ✓"
    asistencias = gestion.get(f"/dictados/{dictado['id']}/asistencias").json()
    assert len(asistencias) == 1
    a = asistencias[0]
    assert a["estado_firma"] == QR_CELULAR and a["presente"] is True
    assert a["hora_dispositivo"] == "2026-12-10T08:29:50-03:00" and a["registrada_en"]
    assert gestion.get(f"/dictados/{dictado['id']}/qr").json()["registrados_qr"] == 1
    # Quien ya firmó en la planilla no se duplica al escanear.
    gestion.post(f"/dictados/{dictado['id']}/asistencias",
                 json={"legajo": "2", "nombre_completo": "Prueba, Juan", "presente": True})
    registrar(publica, cod, pase, "2", "30222333")
    estados = {x["participante"]["legajo"]: x["estado_firma"]
               for x in gestion.get(f"/dictados/{dictado['id']}/asistencias").json()}
    assert estados == {"1": QR_CELULAR, "2": "PENDIENTE_FIRMA_PAPEL"}


def test_el_instructor_anula_una_asistencia_por_qr_y_no_se_puede_volver_a_marcar():
    gestion, publica, dictado, _reloj, servicio = armar()
    cod, pase = escanear(servicio, publica, dictado["id"])
    registrar(publica, cod, pase, "1", "30111222")
    r = gestion.post(f"/dictados/{dictado['id']}/asistencias/1/anular", json={"motivo": "No estaba en la sala"})
    assert r.status_code == 200
    fila = gestion.get(f"/dictados/{dictado['id']}/asistencias").json()[0]
    assert fila["anulada"] is True and fila["anulacion"]["anulada_por"] == "rrhh-1"
    assert gestion.get(f"/dictados/{dictado['id']}/qr").json()["registrados_qr"] == 0
    r = registrar(publica, cod, pase, "1", "30111222")
    assert r.status_code == 409 and "anulada" in r.json()["detail"]


def test_exige_el_dni_completo():
    _gestion, publica, dictado, _reloj, servicio = armar()
    cod, pase = escanear(servicio, publica, dictado["id"])
    r = registrar(publica, cod, pase, "1", "1222")
    assert r.status_code == 400 and r.json()["detail"] == ERROR_GENERICO


def test_con_convocados_solo_ellos_se_registran():
    _gestion, publica, dictado, _reloj, servicio = armar(convocados=["2"])
    cod, pase = escanear(servicio, publica, dictado["id"])
    r = registrar(publica, cod, pase, "1", "30111222")
    assert r.status_code == 400 and r.json()["detail"] == ERROR_GENERICO
    assert registrar(publica, cod, pase, "2", "30222333").status_code == 200


def test_la_pagina_publica_no_muestra_datos_de_nadie():
    _gestion, publica, dictado, _reloj, servicio = armar()
    cod, pase = escanear(servicio, publica, dictado["id"])
    for legajo, dni in (("1", "99999999"), ("77", "30111222")):
        r = registrar(publica, cod, pase, legajo, dni)
        assert r.status_code == 400 and r.json()["detail"] == ERROR_GENERICO
    ok = registrar(publica, cod, pase, "1", "30111222").text
    clave = servicio.clave_rotativa(servicio._repo.obtener_dictado(dictado["id"]))[0]
    for texto in (publica.get(f"/{cod}", params={"t": clave}).text, ok):
        assert "Ana" not in texto and "30111222" not in texto
    assert publica.get("/codigo-inventado", params={"t": clave}).status_code == 404
    assert publica.post("/codigo-inventado", json={"pase": pase, "legajo": "1", "dni": "30111222"}).status_code == 404


def test_solo_dentro_de_la_ventana_configurable_en_parametros():
    gestion, publica, dictado, reloj, servicio = armar("07:20")
    cod, pase = escanear(servicio, publica, dictado["id"])
    r = registrar(publica, cod, pase, "1", "30111222")
    assert r.status_code == 409 and "07:30" in r.json()["detail"]
    reloj.momento = Reloj.en("10:31")
    cod, pase = escanear(servicio, publica, dictado["id"])
    assert registrar(publica, cod, pase, "1", "30111222").status_code == 409
    assert gestion.put("/parametros-qr", json={"minutos_antes": 30, "minutos_despues": 60}).status_code == 403
    admin = {"X-Perfil-Simulado": "SUPERADMIN", "X-Actor-Simulado": "admin-1"}
    r = gestion.put("/parametros-qr", json={"minutos_antes": 30, "minutos_despues": 60}, headers=admin)
    assert r.status_code == 200 and r.json()["minutos_despues"] == 60
    assert gestion.get("/parametros-qr").json()["actualizado_por"] == "admin-1"
    assert registrar(publica, cod, pase, "1", "30111222").status_code == 200


def test_corta_los_intentos_fallidos_por_legajo_escrito_y_real():
    _gestion, publica, dictado, _reloj, servicio = armar()
    cod, pase = escanear(servicio, publica, dictado["id"])
    for _ in range(5):
        assert registrar(publica, cod, pase, "1", "00000000").status_code == 400
    assert registrar(publica, cod, pase, "1", "30111222").status_code == 429
    # Otra persona del mismo grupo puede seguir anotándose.
    assert registrar(publica, cod, pase, "2", "30222333").status_code == 200


def test_limite_por_equipo_se_libera_con_el_tiempo():
    ahora = [0.0]
    limite = LimiteIntentos(2, 60, reloj=lambda: ahora[0])
    limite.fallo("x")
    limite.fallo("x")
    assert limite.bloqueado("x")
    ahora[0] = 61
    assert not limite.bloqueado("x")


def test_dni_completo():
    assert dni_coincide("30.111.222", "30111222")
    assert dni_coincide("7111222", "07111222")
    assert not dni_coincide("30111222", "1222")
    assert not dni_coincide("30111222", "111222")
    assert not dni_coincide("30111222", "31111222")
    assert not dni_coincide("", "1222")


def test_asistencia_guardada_antes_del_qr_se_lee_sin_hora():
    a = Asistencia("d1", Participante("1", "Prueba, Ana"), True, None, "PENDIENTE_FIRMA_PAPEL")
    funcion, args, estado = a.__reduce_ex__(pickle.HIGHEST_PROTOCOL)[:3]
    vieja = funcion(*args)
    vieja.__setstate__(estado[:5])
    assert vieja.registrada_en is None and vieja.hora_dispositivo is None
    assert pickle.loads(pickle.dumps(a)) == a
