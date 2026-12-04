"""Carga del personal desde el Excel de Nexus (datos ficticios)."""

from __future__ import annotations

import base64
import io
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook

from suite_juviar.modulos.legajo.application.servicios import GestionarLegajo
from suite_juviar.modulos.legajo.infrastructure.simulados import (
    AdjuntosCifradosMemoria,
    FuenteLegajosDesdePuerto,
)
from suite_juviar.modulos.rrhh_epp.infrastructure.legajos_padron import LegajosConPadron
from suite_juviar.modulos.rrhh_epp.infrastructure.legajos_yaml import LegajosYAML
from suite_juviar.modulos.rrhh_epp.mvp import RAIZ
from suite_juviar.plataforma.padron.api.app import crear_router
from suite_juviar.plataforma.padron.application.servicio import GestionarPadron
from suite_juviar.plataforma.padron.domain.modelos import leer_fecha, leer_personas, mapeo_completo
from suite_juviar.plataforma.padron.infrastructure.hoja import leer_filas
from suite_juviar.plataforma.padron.infrastructure.sqlite import PadronMemoria, PadronSQLite

RRHH = {"X-Perfil-Simulado": "RRHH", "X-Actor-Simulado": "rrhh-1"}
ADMIN = {"X-Perfil-Simulado": "SUPERADMIN", "X-Actor-Simulado": "admin-1"}
DEPOSITO = {"X-Perfil-Simulado": "DEPOSITO", "X-Actor-Simulado": "deposito-1"}

# Columnas en otro orden y con otros nombres, con un título arriba como los listados de Nexus.
TITULOS = ["Nº Legajo", "Apellido y Nombres", "C.U.I.L.", "Convenio", "Categoría", "Centro de costo",
           "Área", "Puesto", "Fecha ingreso", "E-mail", "Modalidad"]
FILAS = [
    ["9001", "PRUEBA, Ana", "27-30111222-4", "CCT 85/89", "Peón", "CC-10", "Bodega", "Operaria",
     datetime(2020, 3, 1), "ana@ejemplo.com", "Permanente"],
    ["9002", "EJEMPLO, Juan", "20302223339", "CCT 154/91", "Oficial", "CC-20", "Finca", "Tractorista",
     "15/01/2024", "", "Temporada"],
    [9003.0, "FICTICIO, Luis", "", "CCT 154/91", "Ayudante", "CC-20", "Finca", "Podador", 45000, "x", ""],
]


def excel(filas, titulos=TITULOS, encabezado=("Listado de personal — empresa de prueba",)) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.append(list(encabezado))
    hoja.append([])
    hoja.append(titulos)
    for fila in filas:
        hoja.append(fila)
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


class Reloj:
    def __init__(self) -> None:
        self.momento = datetime(2026, 12, 4, 10, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.momento


def test_lee_columnas_por_nombre_sin_importar_el_orden_ni_las_filas_de_titulo():
    filas = leer_filas("nexus.xlsx", excel(FILAS))
    lectura = leer_personas(filas, mapeo_completo(None))
    assert lectura.fila_encabezado == 3
    assert set(lectura.personas) == {"9001", "9002", "9003"}
    ana = lectura.personas["9001"]
    assert ana["apellido"] == "PRUEBA" and ana["nombre"] == "Ana"
    assert ana["cuil"] == "27-30111222-4" and ana["dni"] == "30111222"
    assert ana["convenio"] == "CCT 85/89" and ana["categoria"] == "Peón" and ana["centro_costos"] == "CC-10"
    assert ana["sector"] == "Bodega" and ana["fecha_ingreso"] == "2020-03-01"
    assert ana["condicion"] == "PERMANENTE" and ana["correo"] == "ana@ejemplo.com"
    juan = lectura.personas["9002"]
    assert juan["cuil"] == "20-30222333-9" and juan["condicion"] == "TEMPORARIO"
    assert juan["fecha_ingreso"] == "2024-01-15"
    luis = lectura.personas["9003"]
    assert luis["fecha_ingreso"] == leer_fecha(45000) and luis["correo"] == ""
    assert any("mail" in a for a in lectura.avisos)


def test_sin_columna_de_legajo_explica_que_falta():
    filas = leer_filas("nexus.xlsx", excel(FILAS, titulos=["Número", *TITULOS[1:]]))
    lectura = leer_personas(filas, mapeo_completo(None))
    assert not lectura.personas
    assert "Legajo" in lectura.errores[0] and "Parámetros" in lectura.errores[0]


def test_csv_con_punto_y_coma():
    contenido = "Legajo;Apellido;Nombre;DNI\n7001;Prueba;Ana;30.111.222\n".encode("latin-1")
    lectura = leer_personas(leer_filas("padron.csv", contenido), mapeo_completo(None))
    assert lectura.personas["7001"]["apellido"] == "Prueba"
    assert lectura.personas["7001"]["dni"] == "30111222"


def test_vista_previa_y_confirmacion_marcan_altas_cambios_y_bajas():
    reloj = Reloj()
    repo = PadronMemoria()
    padron = GestionarPadron(repo, ahora=reloj)
    primera = padron.vista_previa("ENAV", "enero.xlsx", leer_filas("x.xlsx", excel(FILAS)), "rrhh-1")
    assert [a["legajo"] for a in primera["altas"]] == ["9002", "9003", "9001"] or len(primera["altas"]) == 3
    assert primera["bajas"] == [] and primera["primera_carga"]
    # Hasta confirmar no cambia nada.
    assert padron.personas("ENAV") == []
    carga = padron.confirmar(primera["codigo"], "rrhh-1")
    assert carga["cantidad_altas"] == 3 and carga["subido_por"] == "rrhh-1"

    reloj.momento += timedelta(days=30)
    nuevas = [list(FILAS[0]), list(FILAS[1])]
    nuevas[0][4] = "Oficial"  # cambia la categoría
    segunda = padron.vista_previa("ENAV", "febrero.xlsx", leer_filas("x.xlsx", excel(nuevas)), "rrhh-2")
    assert [c["legajo"] for c in segunda["cambios"]] == ["9001"]
    assert segunda["cambios"][0]["diferencias"] == [
        {"campo": "categoria", "titulo": "Categoría", "antes": "Peón", "despues": "Oficial"}]
    assert [b["legajo"] for b in segunda["bajas"]] == ["9003"]
    assert segunda["sin_cambios"] == 1
    padron.confirmar(segunda["codigo"], "rrhh-2")

    # La baja se marca, no se borra.
    luis = repo.padron["ENAV"]["9003"]
    assert luis["activo"] is False and luis["baja_en"].startswith("2027-01-03")
    assert {p["legajo"] for p in padron.listado("ENAV")} == {"9001", "9002"}
    assert len(padron.listado("ENAV", incluir_bajas=True)) == 3
    # Queda registro de quién subió qué y cuándo.
    cargas = padron.cargas("ENAV")
    assert [(c["archivo"], c["subido_por"]) for c in cargas] == [("febrero.xlsx", "rrhh-2"), ("enero.xlsx", "rrhh-1")]
    assert cargas[0]["bajas"] == ["9003"] and cargas[0]["cambios"] == ["9001"]

    # Si vuelve, es un reingreso.
    tercera = padron.vista_previa("ENAV", "marzo.xlsx", leer_filas("x.xlsx", excel(FILAS)), "rrhh-1")
    assert tercera["altas"] == [{"legajo": "9003", "nombre": "FICTICIO, Luis", "reingreso": "si"}]


def test_la_columna_que_no_vino_no_borra_el_dato():
    padron = GestionarPadron(PadronMemoria())
    vista = padron.vista_previa("ENAV", "a.xlsx", leer_filas("x.xlsx", excel(FILAS)), "rrhh-1")
    padron.confirmar(vista["codigo"], "rrhh-1")
    sin_mail = [fila[:9] + fila[10:] for fila in FILAS]
    titulos = TITULOS[:9] + TITULOS[10:]
    vista = padron.vista_previa("ENAV", "b.xlsx", leer_filas("x.xlsx", excel(sin_mail, titulos)), "rrhh-1")
    assert vista["cambios"] == [] and "Mail" in vista["columnas_faltantes"]
    padron.confirmar(vista["codigo"], "rrhh-1")
    assert padron.persona("9001")["correo"] == "ana@ejemplo.com"


def test_la_vista_previa_vieja_no_se_confirma_si_hubo_otra_carga():
    padron = GestionarPadron(PadronMemoria())
    a = padron.vista_previa("ENAV", "a.xlsx", leer_filas("x.xlsx", excel(FILAS)), "rrhh-1")
    b = padron.vista_previa("ENAV", "b.xlsx", leer_filas("x.xlsx", excel(FILAS[:1])), "rrhh-1")
    padron.confirmar(a["codigo"], "rrhh-1")
    with pytest.raises(ValueError, match="otro Excel"):
        padron.confirmar(b["codigo"], "rrhh-1")
    with pytest.raises(LookupError):
        padron.confirmar(a["codigo"], "rrhh-1")


def test_avisa_si_da_de_baja_a_mucha_gente_y_si_el_legajo_esta_en_la_otra_empresa():
    padron = GestionarPadron(PadronMemoria())
    padron.confirmar(padron.vista_previa("ENAV", "a.xlsx", leer_filas("x", excel(FILAS)), "r")["codigo"], "r")
    vista = padron.vista_previa("ENAV", "b.xlsx", leer_filas("x", excel(FILAS[:1])), "r")
    assert vista["avisos"][0].startswith("Ojo: esta carga da de baja a 2 de 3")
    otra = padron.vista_previa("JUVIAR", "c.xlsx", leer_filas("x", excel(FILAS[:1])), "r")
    assert any("también están en ENAV" in a for a in otra["avisos"])


def test_el_mapeo_de_columnas_se_configura_en_parametros():
    padron = GestionarPadron(PadronMemoria())
    titulos = ["Ficha", *TITULOS[1:]]
    with pytest.raises(ValueError):
        padron.vista_previa("ENAV", "a.xlsx", leer_filas("x", excel(FILAS, titulos)), "r")
    mapeo = padron.mapeo()
    columnas = dict(mapeo["columnas"])
    columnas["legajo"] = [*columnas["legajo"], "Ficha"]
    padron.cambiar_mapeo(columnas, mapeo["palabras_temporario"], "admin-1")
    vista = padron.vista_previa("ENAV", "a.xlsx", leer_filas("x", excel(FILAS, titulos)), "r")
    assert vista["total"] == 3
    assert padron.mapeo()["actualizado_por"] == "admin-1"


def test_lo_cargado_reemplaza_al_simulado_solo_en_esa_empresa(tmp_path):
    padron = GestionarPadron(PadronSQLite(tmp_path / "modulos.sqlite3"))
    simulados = LegajosYAML(RAIZ / "data" / "nexus_simulado.yaml")
    legajos = LegajosConPadron(padron, simulados)
    juviar_antes = [p for p in legajos.listar_activos() if p.empresa == "JUVIAR"]
    assert any(p.empresa == "ENAV" and not p.legajo.startswith("900") for p in legajos.listar_activos())
    padron.confirmar(padron.vista_previa("ENAV", "a.xlsx", leer_filas("x", excel(FILAS)), "r")["codigo"], "r")

    enav = [p for p in legajos.listar_activos() if p.empresa == "ENAV"]
    assert {p.legajo for p in enav} == {"9001", "9002", "9003"}
    assert [p for p in legajos.listar_activos() if p.empresa == "JUVIAR"] == juviar_antes
    assert legajos.obtener("1042") is None  # simulado de ENAV: ya no está
    juan = legajos.obtener("9002")
    assert juan.tipo_vinculo == "TEMPORARIO" and juan.sector == "Finca"
    assert legajos.fuente == "SIMULADA"  # falta JUVIAR

    # Legajo: la ficha muestra CUIL, convenio, categoría y centro de costos.
    fuente = FuenteLegajosDesdePuerto(legajos, extras=padron.por_legajo)
    legajo = GestionarLegajo(fuente, AdjuntosCifradosMemoria(b"0" * 32))
    ficha = legajo.ficha("9001")
    assert (ficha["cuil"], ficha["convenio"], ficha["categoria"], ficha["centro_costos"]) == (
        "27-30111222-4", "CCT 85/89", "Peón", "CC-10")
    assert ficha["origen"] == "Excel de Nexus" and ficha["fecha_ingreso"] == "2020-03-01"
    assert legajo.correo_de("9001") == "ana@ejemplo.com"
    assert [p.legajo for p in legajo.buscar(texto="30111222")] == ["9001"]
    assert legajo.ficha(juviar_antes[0].legajo)["origen"] == "Nexus simulado"


def _app(padron: GestionarPadron) -> TestClient:
    app = FastAPI()
    app.include_router(crear_router(padron), prefix="/padron")
    return TestClient(app)


def test_api_sube_muestra_vista_previa_y_confirma():
    padron = GestionarPadron(PadronMemoria())
    cliente = _app(padron)
    cuerpo = {"empresa": "JUVIAR", "nombre_archivo": "juviar.xlsx",
              "contenido_base64": base64.b64encode(excel(FILAS)).decode()}
    assert cliente.post("/padron/vista-previa", json=cuerpo, headers=DEPOSITO).status_code == 403
    vista = cliente.post("/padron/vista-previa", json=cuerpo, headers=RRHH)
    assert vista.status_code == 200, vista.text
    assert len(vista.json()["altas"]) == 3
    assert cliente.post("/padron/confirmar", json={"codigo": vista.json()["codigo"]}, headers=RRHH).status_code == 200
    estado = {e["empresa"]: e for e in cliente.get("/padron/estado", headers=RRHH).json()}
    assert estado["JUVIAR"]["activos"] == 3 and not estado["ENAV"]["cargado"]
    assert estado["JUVIAR"]["ultima_carga"]["subido_por"] == "rrhh-1"
    malo = {**cuerpo, "nombre_archivo": "x.pdf", "contenido_base64": base64.b64encode(b"%PDF-1.4").decode()}
    assert cliente.post("/padron/vista-previa", json=malo, headers=RRHH).status_code == 400
    # El mapeo lo cambia sólo quien administra Parámetros.
    mapeo = cliente.get("/padron/mapeo", headers=RRHH).json()
    datos = {"columnas": mapeo["columnas"], "palabras_temporario": mapeo["palabras_temporario"]}
    assert cliente.put("/padron/mapeo", json=datos, headers=RRHH).status_code == 403
    assert cliente.put("/padron/mapeo", json=datos, headers=ADMIN).status_code == 200


def test_fecha_de_ingreso_en_varios_formatos():
    assert leer_fecha("31/12/2020") == "2020-12-31"
    assert leer_fecha("2020-12-31") == "2020-12-31"
    assert leer_fecha(date(2020, 12, 31)) == "2020-12-31"
    assert leer_fecha("cualquier cosa") is None
    assert leer_fecha(None) == ""
