"""Asistencia a capacitación por QR desde el celular de quien asiste (datos ficticios)."""

import pickle
import tempfile
from dataclasses import dataclass
from datetime import datetime, time
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from suite_juviar.modulos.capacitacion.api.app import crear_app, crear_router_asistencia_qr
from suite_juviar.modulos.capacitacion.application.asistencia_qr import (
    ERROR_GENERICO,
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


def armar(hora="08:30"):
    base = str(Path(tempfile.mkdtemp()) / "modulos.sqlite3")
    gestion = TestClient(crear_app(ConfiguracionCapacitacionYAML(CONFIG), ruta_base=base, padron=Padron(),
                                   correo_de=lambda _l: None, enviar_correo=None,
                                   url_publica="https://gestion.prueba"), headers=RRHH)
    tema = gestion.post("/temas", json={"nombre": "Uso de extintores", "horas": 2}).json()
    dictado = gestion.post("/dictados", json={
        "tema_id": tema["id"], "fecha": "2026-12-10", "instructor": "HyS",
        "hora_desde": "08:00", "hora_hasta": "10:00"}).json()
    reloj = Reloj(hora)
    repo = CapacitacionSQLite(base)
    servicio = AsistenciaPorQR(repo, repo.qr_codigos, repo.qr_por_dictado, repo.parametros, PERSONAS.get,
                               ahora=reloj)
    publica = FastAPI()
    publica.include_router(crear_router_asistencia_qr(servicio=servicio))
    return gestion, TestClient(publica), dictado, reloj, base


def codigo(gestion, dictado):
    qr = gestion.get(f"/dictados/{dictado['id']}/qr").json()
    return qr["url"].split("?c=")[1], qr


def test_cada_dictado_tiene_su_qr_estable_para_proyectar_e_imprimir():
    gestion, _publica, dictado, _reloj, _base = armar()
    c1, qr = codigo(gestion, dictado)
    c2, _ = codigo(gestion, dictado)
    assert c1 == c2 and len(c1) >= 20
    assert qr["url"] == f"https://gestion.prueba/asistencia/?c={c1}"
    assert qr["svg"].startswith("<svg") and qr["registrados_qr"] == 0
    assert (qr["abre"], qr["cierra"]) == ("07:30", "10:30")
    planilla = gestion.get(f"/dictados/{dictado['id']}/planilla", params={"formato": "html"})
    assert planilla.headers["content-type"].startswith("text/html")
    assert "<svg" in planilla.text and "Horario: 08:00 a 10:00" in planilla.text
    assert "de 07:30 a 10:30" in planilla.text
    # La planilla de texto de siempre no cambia.
    assert "<svg" not in gestion.get(f"/dictados/{dictado['id']}/planilla").text


def test_registra_una_sola_vez_con_hora_del_celular_y_se_distingue_de_la_firma():
    gestion, publica, dictado, _reloj, _base = armar("08:30")
    cod, _ = codigo(gestion, dictado)
    resumen = publica.get(f"/{cod}").json()
    assert resumen["tema"] == "Uso de extintores" and resumen["estado"] == "abierta"
    r = publica.post(f"/{cod}", json={"legajo": "1", "dni": "30111222", "hora_dispositivo": "2026-12-10T08:29:50-03:00"})
    assert r.status_code == 200 and r.json() == {"registrado": True, "mensaje": "Registrado ✓"}
    # Segunda vez: mismo mensaje, sigue habiendo una sola asistencia.
    assert publica.post(f"/{cod}", json={"legajo": "1", "dni": "1222"}).json()["mensaje"] == "Registrado ✓"
    asistencias = gestion.get(f"/dictados/{dictado['id']}/asistencias").json()
    assert len(asistencias) == 1
    a = asistencias[0]
    assert a["estado_firma"] == QR_CELULAR and a["presente"] is True
    assert a["hora_dispositivo"] == "2026-12-10T08:29:50-03:00" and a["registrada_en"]
    assert a["participante"]["nombre_completo"] == "Prueba, Ana"
    assert gestion.get(f"/dictados/{dictado['id']}/qr").json()["registrados_qr"] == 1
    # Quien ya firmó en la planilla no se duplica al escanear.
    gestion.post(f"/dictados/{dictado['id']}/asistencias",
                 json={"legajo": "2", "nombre_completo": "Prueba, Juan", "presente": True})
    publica.post(f"/{cod}", json={"legajo": "2", "dni": "30222333"})
    estados = {x["participante"]["legajo"]: x["estado_firma"]
               for x in gestion.get(f"/dictados/{dictado['id']}/asistencias").json()}
    assert estados == {"1": QR_CELULAR, "2": "PENDIENTE_FIRMA_PAPEL"}


def test_la_pagina_publica_no_muestra_datos_de_nadie():
    gestion, publica, dictado, _reloj, _base = armar()
    cod, _ = codigo(gestion, dictado)
    for cuerpo in ({"legajo": "1", "dni": "99999999"}, {"legajo": "77", "dni": "30111222"}):
        r = publica.post(f"/{cod}", json=cuerpo)
        assert r.status_code == 400 and r.json()["detail"] == ERROR_GENERICO
    ok = publica.post(f"/{cod}", json={"legajo": "1", "dni": "30111222"}).text
    for texto in (publica.get(f"/{cod}").text, ok):
        assert "Ana" not in texto and "30111222" not in texto
    assert publica.get("/codigo-inventado").status_code == 404
    assert publica.post("/codigo-inventado", json={"legajo": "1", "dni": "30111222"}).status_code == 404


def test_solo_dentro_de_la_ventana_configurable_en_parametros():
    gestion, publica, dictado, reloj, _base = armar("07:20")
    cod, _ = codigo(gestion, dictado)
    r = publica.post(f"/{cod}", json={"legajo": "1", "dni": "30111222"})
    assert r.status_code == 409 and "07:30" in r.json()["detail"]
    reloj.momento = Reloj.en("10:31")
    assert publica.post(f"/{cod}", json={"legajo": "1", "dni": "30111222"}).status_code == 409
    assert publica.get(f"/{cod}").json()["estado"] == "cerrada"
    # RRHH no cambia la ventana; quien administra Parámetros sí.
    assert gestion.put("/parametros-qr", json={"minutos_antes": 30, "minutos_despues": 60}).status_code == 403
    admin = {"X-Perfil-Simulado": "SUPERADMIN", "X-Actor-Simulado": "admin-1"}
    r = gestion.put("/parametros-qr", json={"minutos_antes": 30, "minutos_despues": 60}, headers=admin)
    assert r.status_code == 200 and r.json()["minutos_despues"] == 60
    assert gestion.get("/parametros-qr").json()["actualizado_por"] == "admin-1"
    assert publica.post(f"/{cod}", json={"legajo": "1", "dni": "30111222"}).status_code == 200


def test_corta_los_intentos_fallidos_por_legajo():
    gestion, publica, dictado, _reloj, _base = armar()
    cod, _ = codigo(gestion, dictado)
    for _ in range(5):
        assert publica.post(f"/{cod}", json={"legajo": "1", "dni": "0000"}).status_code == 400
    r = publica.post(f"/{cod}", json={"legajo": "1", "dni": "30111222"})
    assert r.status_code == 429
    # Otra persona del mismo grupo puede seguir anotándose.
    assert publica.post(f"/{cod}", json={"legajo": "2", "dni": "30222333"}).status_code == 200


def test_limite_por_equipo_se_libera_con_el_tiempo():
    ahora = [0.0]
    limite = LimiteIntentos(2, 60, reloj=lambda: ahora[0])
    limite.fallo("x")
    limite.fallo("x")
    assert limite.bloqueado("x")
    ahora[0] = 61
    assert not limite.bloqueado("x")


def test_dni_completo_o_ultimos_numeros():
    assert dni_coincide("30.111.222", "30111222")
    assert dni_coincide("30111222", "1222")
    assert dni_coincide("30111222", "111222")
    assert not dni_coincide("30111222", "222")
    assert not dni_coincide("30111222", "31111222")
    assert not dni_coincide("", "1222")


def test_asistencia_guardada_antes_del_qr_se_lee_sin_hora():
    a = Asistencia("d1", Participante("1", "Prueba, Ana"), True, None, "PENDIENTE_FIRMA_PAPEL")
    funcion, args, estado = a.__reduce_ex__(pickle.HIGHEST_PROTOCOL)[:3]
    vieja = funcion(*args)
    vieja.__setstate__(estado[:5])
    assert vieja.registrada_en is None and vieja.hora_dispositivo is None
    assert pickle.loads(pickle.dumps(a)) == a
