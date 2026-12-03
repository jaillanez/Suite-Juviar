import pickle
import tempfile
from dataclasses import fields
from datetime import date, time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from suite_juviar.modulos.capacitacion.api.app import crear_app
from suite_juviar.modulos.capacitacion.domain.modelos import Dictado
from suite_juviar.modulos.capacitacion.infrastructure.configuracion_yaml import (
    ConfiguracionCapacitacionYAML,
)
from suite_juviar.modulos.capacitacion.infrastructure.sqlite import CapacitacionSQLite

CONFIG = Path(__file__).parents[2] / "src/suite_juviar/modulos/capacitacion/data/configuracion.yaml"


class Persona:
    def __init__(self, legajo, nombre):
        self.legajo, self.nombre_completo = legajo, nombre
        self.empresa, self.sector, self.puesto = "ENAV", "Bodega", "Operario"


class Padron:
    simulada = True

    def buscar(self, *, sector=None, empresa=None):
        return [Persona("1", "Prueba, Ana"), Persona("2", "Prueba, Juan"), Persona("3", "Prueba, Eva")]


CORREOS = {"1": "prueba@example.com", "2": "prueba2@example.com"}


def cliente(enviar, correos=CORREOS, base=None):
    base = base or str(Path(tempfile.mkdtemp()) / "modulos.sqlite3")
    app = crear_app(ConfiguracionCapacitacionYAML(CONFIG), ruta_base=base, padron=Padron(),
                    correo_de=correos.get, enviar_correo=enviar)
    return TestClient(app, headers={"X-Perfil-Simulado": "RRHH", "X-Actor-Simulado": "rrhh-1"})


def crear(c, **extra):
    tema = c.post("/temas", json={"nombre": "Uso de extintores", "horas": 2}).json()
    cuerpo = {"tema_id": tema["id"], "fecha": "2026-12-10", "instructor": "HyS",
              "hora_desde": "08:00", "hora_hasta": "10:00", "convocatoria_tipo": "LISTA",
              "convocatoria_detalle": "Bodega", "convocados": ["1", "2", "3"], **extra}
    return c.post("/dictados", json=cuerpo)


def test_dictado_guarda_el_turno_y_lo_imprime_en_la_planilla():
    c = cliente(lambda *a: True)
    respuesta = crear(c)
    assert respuesta.status_code == 201
    dictado = respuesta.json()
    assert dictado["horario"] == "08:00 a 10:00"
    assert c.get("/temas").json()[0]["dictados"][0]["horario"] == "08:00 a 10:00"
    planilla = c.get(f"/dictados/{dictado['id']}/planilla").text
    assert "Horario: 08:00 a 10:00" in planilla


@pytest.mark.parametrize("desde,hasta", [("10:00", "08:00"), ("08:00", None)])
def test_horario_invalido_se_rechaza(desde, hasta):
    c = cliente(lambda *a: True)
    assert crear(c, hora_desde=desde, hora_hasta=hasta).status_code == 400


def test_invitacion_sale_sola_al_crear_y_cuenta_quienes_no_tienen_correo():
    enviados = []
    c = cliente(lambda destino, asunto, cuerpo: enviados.append((destino, asunto, cuerpo)) or True)
    dictado = crear(c).json()
    assert sorted(d for d, _, _ in enviados) == ["prueba2@example.com", "prueba@example.com"]
    _destino, asunto, cuerpo = next(e for e in enviados if e[0] == "prueba@example.com")
    assert "Uso de extintores" in asunto and "10/12/2026" in asunto
    assert "Hola Prueba, Ana" in cuerpo and "Horario: 08:00 a 10:00" in cuerpo and "Instructor: HyS" in cuerpo
    invitacion = dictado["invitacion"]
    assert invitacion["enviados"] == 2 and invitacion["sin_correo"] == ["3"]
    assert invitacion["correo_configurado"] is True
    estado = c.get(f"/dictados/{dictado['id']}/invitacion").json()
    assert estado["invitados"] == 3 and estado["con_correo"] == 2
    assert estado["sin_correo"] == [{"legajo": "3", "nombre_completo": "Prueba, Eva"}]
    assert estado["ultimo_envio"]["enviado_por"] == "rrhh-1"
    # Los correos no viajan a la pantalla.
    assert "example.com" not in str(estado)


def test_reenviar_invitacion_vuelve_a_mandar():
    enviados = []
    c = cliente(lambda destino, *_: enviados.append(destino) or True)
    dictado = crear(c).json()
    respuesta = c.post(f"/dictados/{dictado['id']}/invitacion")
    assert respuesta.status_code == 200
    assert len(enviados) == 4
    assert respuesta.json()["ultimo_envio"]["enviados"] == 2


def test_sin_correo_configurado_el_dictado_se_crea_igual_con_mensaje_claro():
    c = cliente(lambda *a: False)
    respuesta = crear(c)
    assert respuesta.status_code == 201
    invitacion = respuesta.json()["invitacion"]
    assert invitacion["correo_configurado"] is False and invitacion["enviados"] == 0
    assert "Parámetros" in invitacion["mensaje"]


def test_si_el_correo_falla_no_se_cae_el_alta():
    llamadas = []

    def falla(*args):
        llamadas.append(args)
        raise OSError("sin conexión")

    respuesta = crear(cliente(falla))
    assert respuesta.status_code == 201
    invitacion = respuesta.json()["invitacion"]
    assert invitacion["enviados"] == 0 and sorted(invitacion["fallidos"]) == ["1", "2"]
    assert "No se pudo mandar" in invitacion["mensaje"]
    assert len(llamadas) == 1  # no insiste con cada convocado


def test_sin_convocados_no_se_manda_nada_y_reenviar_avisa():
    enviados = []
    c = cliente(lambda *a: enviados.append(a) or True)
    dictado = crear(c, convocatoria_tipo=None, convocados=[]).json()
    assert dictado["invitacion"] is None and not enviados
    assert c.post(f"/dictados/{dictado['id']}/invitacion").status_code == 400


def test_dictado_guardado_antes_del_turno_se_sigue_leyendo(tmp_path):
    """Un dictado guardado con la versión anterior (8 campos) se lee sin horario.

    Se arma el mismo pickle que dejaba la versión anterior: crear el objeto y pasarle su estado."""
    viejos = [
        "d-viejo", "t-1", date(2026, 3, 1), "HyS", 1.0, "LISTA", "Bodega", ("1",),
    ]

    class DictadoViejo:
        def __reduce_ex__(self, protocolo):
            return (object.__new__, (Dictado,), viejos)

    leido = pickle.loads(pickle.dumps(DictadoViejo()))
    assert leido.id == "d-viejo" and leido.convocados == ("1",)
    assert leido.hora_desde is None and leido.hora_hasta is None and leido.horario is None

    nuevo = Dictado("d", "t", date(2026, 3, 1), "HyS", 1.0, None, None, (), time(8), time(9))
    assert pickle.loads(pickle.dumps(nuevo)) == nuevo
    assert [f.name for f in fields(Dictado)][-2:] == ["hora_desde", "hora_hasta"]

    # Y desde la base: lo guardado como estaba antes se lista en la API.
    base = str(tmp_path / "modulos.sqlite3")
    repo = CapacitacionSQLite(base)
    c = cliente(lambda *a: True, base=base)
    tema = c.post("/temas", json={"nombre": "Viejo", "horas": 1}).json()
    viejos[1] = tema["id"]
    repo.dictados["d-viejo"] = DictadoViejo()
    dictados = c.get("/temas").json()[0]["dictados"]
    assert dictados[0]["id"] == "d-viejo" and dictados[0]["horario"] is None
