from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from suite_juviar.modulos.legajo.api.app import crear_app
from suite_juviar.modulos.legajo.application.servicios import GestionarLegajo
from suite_juviar.modulos.legajo.domain.modelos import PersonaLegajo, dni_buscado
from suite_juviar.modulos.legajo.infrastructure.simulados import (
    AdjuntosCifradosMemoria,
    FuenteLegajosDesdePuerto,
    FuenteLegajosSimulada,
)
from suite_juviar.modulos.legajo.infrastructure.sqlite import correos_sqlite
from suite_juviar.modulos.rrhh_epp.infrastructure.legajos_yaml import LegajosYAML

YAML = Path(__file__).parents[2] / "src/suite_juviar/modulos/rrhh_epp/data/nexus_simulado.yaml"


def servicio(correos=None):
    fuente = FuenteLegajosSimulada([
        PersonaLegajo("1", "Pérez, Ana", "ENAV", "Bodega", "Operaria", "27443110"),
        PersonaLegajo("2", "Díaz, Juan", "Juviar", "Finca", "Operario", "7123456"),
        PersonaLegajo("3", "Sosa, Eva", "ENAV", "Bodega", "Operaria"),
    ])
    return GestionarLegajo(fuente, AdjuntosCifradosMemoria(b"0" * 32), correos)


def cliente(s=None):
    return TestClient(crear_app(s or servicio()), headers={"X-Perfil-Simulado": "RRHH"})


def legajos(respuesta):
    assert respuesta.status_code == 200
    return [p["legajo"] for p in respuesta.json()]


@pytest.mark.parametrize("texto,esperado", [
    ("27443110", "27443110"), ("27.443.110", "27443110"), ("20-27443110-3", "27443110"),
    ("20274431103", "27443110"), ("20 27443110 3", "27443110"), ("20-07123456-8", "7123456"),
    ("Pérez", None), ("1042", None), ("2744311", "2744311"),
])
def test_dni_buscado_reconoce_dni_y_cuil(texto, esperado):
    assert dni_buscado(texto) == esperado


def test_busqueda_por_dni_cuil_apellido_y_legajo_en_un_solo_cuadro():
    c = cliente()
    assert legajos(c.get("/personas", params={"texto": "27443110"})) == ["1"]
    assert legajos(c.get("/personas", params={"texto": "27.443.110"})) == ["1"]
    assert legajos(c.get("/personas", params={"texto": "20-27443110-3"})) == ["1"]
    assert legajos(c.get("/personas", params={"texto": "20274431103"})) == ["1"]
    # DNI de 7 cifras: el CUIL lo trae con un cero adelante.
    assert legajos(c.get("/personas", params={"texto": "20-07123456-8"})) == ["2"]
    assert legajos(c.get("/personas", params={"texto": "díaz"})) == ["2"]
    assert legajos(c.get("/personas", params={"texto": "3"})) == ["3"]
    assert legajos(c.get("/personas", params={"texto": "27443"})) == ["1"]
    assert legajos(c.get("/personas", params={"texto": "20-99999999-1"})) == []
    # Se combina con los otros filtros.
    assert legajos(c.get("/personas", params={"texto": "27443110", "empresa": "juviar"})) == []
    assert legajos(c.get("/personas", params={"dni": "20-27443110-3"})) == ["1"]


def test_filtros_anteriores_siguen_funcionando():
    c = cliente()
    assert legajos(c.get("/personas", params={"apellido": "pérez", "legajo": "1"})) == ["1"]


def test_busqueda_sobre_la_fuente_maestra_simulada_trae_el_dni():
    s = GestionarLegajo(FuenteLegajosDesdePuerto(LegajosYAML(YAML)), AdjuntosCifradosMemoria(b"0" * 32))
    c = cliente(s)
    encontrados = c.get("/personas", params={"texto": "20-27443110-3"}).json()
    assert [p["legajo"] for p in encontrados] == ["1042"]
    assert encontrados[0]["dni"] == "27443110"
    assert c.get("/personas/1042").json()["dni"] == "27443110"


def test_correo_se_carga_en_la_ficha_se_valida_y_se_borra():
    s = servicio()
    c = cliente(s)
    assert c.get("/personas/1").json()["correo"] is None
    respuesta = c.put("/personas/1/correo", json={"correo": "  Prueba@Example.com "})
    assert respuesta.status_code == 200
    assert respuesta.json()["correo"] == "prueba@example.com"
    assert c.get("/personas/1").json()["correo"] == "prueba@example.com"
    assert s.correo_de("1") == "prueba@example.com"
    assert c.put("/personas/1/correo", json={"correo": "sin-arroba"}).status_code == 400
    assert c.put("/personas/99/correo", json={"correo": "prueba@example.com"}).status_code == 404
    assert c.put("/personas/1/correo", json={"correo": ""}).json()["correo"] is None
    assert s.correo_de("1") is None


def test_correo_exige_permiso_de_gestion_del_legajo():
    c = TestClient(crear_app(servicio()), headers={"X-Perfil-Simulado": "MEDICO"})
    assert c.put("/personas/1/correo", json={"correo": "prueba@example.com"}).status_code == 403


def test_correo_persiste_en_sqlite(tmp_path):
    ruta = tmp_path / "modulos.sqlite3"
    servicio(correos_sqlite(ruta)).cambiar_correo("1", "prueba@example.com")
    assert servicio(correos_sqlite(ruta)).correo_de("1") == "prueba@example.com"
