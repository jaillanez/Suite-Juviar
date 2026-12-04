"""Fase 3 de la fila de uva (infra/052), sin base: censo, límite del INV, orgánica por orden de
compra, lagares, orden de la fila con número y reporte con °Brix.

Los datos son ficticios: CUIT y viñedos inventados.
"""

import base64
import io
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from modulos.fila.lagares import buscar, compatible, lagares_compatibles, para_lagar
from modulos.fila.orden import EnEspera, elegir_llamado, ordenar
from openpyxl import Workbook

from suite_juviar.plataforma.terceros.api import fila_uva, ofertas_uva, tablero_fila
from suite_juviar.plataforma.terceros.domain.fila_uva import (
    CAMPOS_CENSO,
    control_inv,
    detectar_columnas,
    es_organica,
    exceso_inv,
    kilos,
    leer_censo,
    leer_ordenes_compra,
    normalizar_cuit,
    normalizar_vinedo,
)

BODEGA = {"X-Perfil-Simulado": "BODEGA"}
CUIT_A, CUIT_B = "20111111112", "27222222223"
LAGARES = [
    {"numero": 1, "origen": "propia", "destino": "vino"},
    {"numero": 2, "origen": "propia", "destino": "mosto"},
    {"numero": 3, "origen": "terceros", "destino": "ambos"},
]


# --- Censo -----------------------------------------------------------------------------------


def test_columnas_con_nombres_distintos_se_reconocen():
    encabezados = ["Razón Social", "C.U.I.T.", "N.º de Viñedo", "Kg. Máximos (censo)"]
    assert detectar_columnas(encabezados, CAMPOS_CENSO) == {"razonsocial": 0, "cuit": 1, "vinedo": 2, "kg_maximo": 3}


def test_el_censo_salta_el_titulo_suma_repetidos_y_explica_las_filas_malas():
    filas = [
        ["Censo de viñedos 2027", None, None, None],
        [None, None, None, None],
        ["Productor", "CUIT", "Viñedo", "Kilos"],
        ["PRODUCTOR UNO", "20-11111111-2", "A-0123", "12.000"],
        ["PRODUCTOR UNO", 20111111112, "a0123", 3000.0],
        ["PRODUCTOR DOS", "27222222223", 456.0, "8.500,5"],
        ["SIN CUIT", "123", "9", "100"],
        [None, None, None, None],
    ]
    lectura = leer_censo(filas)
    assert lectura.faltan == []
    assert lectura.filas == [
        {"cuit": CUIT_A, "razonsocial": "PRODUCTOR UNO", "vinedo": "A0123", "kg_maximo": 15_000},
        {"cuit": CUIT_B, "razonsocial": "PRODUCTOR DOS", "vinedo": "456", "kg_maximo": 8_500},
    ]
    assert [e["fila"] for e in lectura.errores] == [7] and "CUIT" in lectura.errores[0]["motivo"]
    assert lectura.avisos and "repetido" in lectura.avisos[0]


def test_censo_sin_la_columna_de_kilos_pide_elegirla_y_el_mapeo_a_mano_la_resuelve():
    filas = [["CUIT", "Viñedo", "Total"], [CUIT_A, "12", "5000"]]
    assert leer_censo(filas).faltan == ["kg_maximo"]
    assert leer_censo(filas, {"cuit": 0, "vinedo": 1, "kg_maximo": 2}).filas[0]["kg_maximo"] == 5_000


@pytest.mark.parametrize(("texto", "esperado"), [
    ("12.000", 12_000), ("12,000 kg", 12_000), ("12.000,5", 12_000), ("1.234.567", 1_234_567),
    (12000.0, 12_000), ("", None), ("sin dato", None),
])
def test_kilos_de_una_celda(texto, esperado):
    assert kilos(texto) == esperado


def test_normalizaciones():
    assert normalizar_vinedo(" 0-0123 ") == "123" and normalizar_vinedo(456.0) == "456" and normalizar_vinedo("--") is None
    assert normalizar_cuit("20-11111111-2") == CUIT_A and normalizar_cuit("2011") is None


# --- Límite del INV: sólo avisa --------------------------------------------------------------


def test_exceso_contra_censo_y_tolerancia():
    assert exceso_inv(100_000, 0, 100_000, 0) == 0
    assert exceso_inv(110_000, 0, 100_000, 0) == 10_000
    assert exceso_inv(110_000, 0, 100_000, 10) == 0
    # Lo que ya entró de una oferta no se cuenta dos veces; entrar de más sí suma.
    assert exceso_inv(80_000, 50_000, 100_000, 0) == 0
    assert exceso_inv(80_000, 120_000, 100_000, 0) == 20_000
    assert exceso_inv(80_000, 0, None, 0) is None


def test_control_por_vinedo_suma_todas_las_ofertas():
    ofertas = [{"clientecuit": CUIT_A, "vinedo": "0123", "kg": 60_000},
               {"clientecuit": CUIT_A, "vinedo": "123", "kg": 50_000},
               {"clientecuit": CUIT_B, "vinedo": "9", "kg": 1_000}]
    control = control_inv(ofertas, {(CUIT_A, "123"): 100_000}, {(CUIT_A, "123"): 5_000}, 0)
    assert control[(CUIT_A, "123")]["exceso_kg"] == 10_000
    assert control[(CUIT_B, "9")]["censo_kg"] is None and control[(CUIT_B, "9")]["exceso_kg"] is None


# --- Orgánica por orden de compra ------------------------------------------------------------


def test_orden_de_compra_organica_por_palabras_sin_acentos():
    palabras = ["orgánica", "organica"]
    assert es_organica("UVA MALBEC ORGANICA CERTIFICADA", palabras)
    assert es_organica("Uva Orgánica", ["organica"])
    assert not es_organica("UVA MALBEC", palabras)


def test_ordenes_de_compra_desde_excel():
    lectura = leer_ordenes_compra([["Nro OC", "CUIT Proveedor", "Descripción producto"],
                                   [4501.0, "20-11111111-2", "UVA ORGANICA"],
                                   ["", CUIT_B, "UVA"]])
    assert lectura.filas == [{"cuit": CUIT_A, "numero": "4501", "descripcion": "UVA ORGANICA"}]
    assert len(lectura.errores) == 1


# --- Lagares y orden de la fila ---------------------------------------------------------------

T0 = datetime(2027, 2, 1, 7, tzinfo=UTC)


def e(id_, numero=None, origen=None, destino=None, minutos=0, turno=True):
    return EnEspera(id_, "20-9", False, turno, T0 + timedelta(minutes=minutos), numero, origen, destino)


def test_con_numero_de_orden_va_por_numero_y_sin_numero_por_llegada():
    fila = [e(1, minutos=0), e(2, numero=8, minutos=5), e(3, numero=3, minutos=9), e(4, turno=False)]
    assert [x.id for x in ordenar(fila, frozenset())] == [3, 2, 1, 4]


def test_sin_numeros_se_ordena_como_antes():
    fila = [e(2, minutos=5), e(1, minutos=0)]
    assert [x.id for x in ordenar(fila, frozenset())] == [1, 2]


def test_lagar_segun_origen_y_destino():
    assert compatible(LAGARES[0], "propia", "vino") and not compatible(LAGARES[0], "propia", "mosto")
    assert compatible(LAGARES[2], None, "mosto")  # sin origen: terceros
    assert lagares_compatibles(LAGARES, "propia", None) == [1, 2]
    assert lagares_compatibles(LAGARES, "terceros", "vino") == [3]
    assert buscar(LAGARES, 2)["destino"] == "mosto" and buscar(LAGARES, 9) is None


def test_llamar_para_un_lagar_solo_saltea_a_los_de_ese_lagar():
    fila = [e(1, numero=1, origen="propia", destino="vino"), e(2, numero=2, origen="terceros", destino="vino"),
            e(3, numero=3, origen="terceros", destino="mosto")]
    del_lagar = para_lagar(fila, LAGARES[2])
    assert [x.id for x in del_lagar] == [2, 3]
    elegido, salteados = elegir_llamado(del_lagar, frozenset())
    assert elegido.id == 2 and salteados == []
    elegido, salteados = elegir_llamado(del_lagar, frozenset(), 3, "no_responde")
    assert elegido.id == 3 and salteados == [2]  # el 1 es de otro lagar: no se lo saltea


# --- API sin base: lo que se valida antes de llegar a la base ---------------------------------


def _cliente(router) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    return TestClient(app)


def _excel(filas) -> str:
    libro = Workbook()
    for fila in filas:
        libro.active.append(fila)
    memoria = io.BytesIO()
    libro.save(memoria)
    return base64.b64encode(memoria.getvalue()).decode()


def test_vista_previa_del_censo_desde_excel():
    contenido = _excel([["CUIT", "Viñedo", "Kilos máximos"], [CUIT_A, "12", 5000], [CUIT_B, "34", 7000]])
    r = _cliente(fila_uva.router).post("/api/v1/turnos-bodega/censo/vista-previa", headers=BODEGA,
                                       json={"nombre": "censo.xlsx", "contenido_base64": contenido})
    assert r.status_code == 200, r.text
    datos = r.json()
    assert datos["total"] == 2 and datos["kg"] == 12_000 and datos["productores"] == 2 and datos["faltan"] == []


def test_planilla_vieja_o_rara_se_explica():
    c = _cliente(fila_uva.router)
    r = c.post("/api/v1/turnos-bodega/censo/vista-previa", headers=BODEGA,
               json={"nombre": "censo.xls", "contenido_base64": base64.b64encode(b"x").decode()})
    assert r.status_code == 422 and ".xlsx" in r.json()["detail"]
    r = c.post("/api/v1/turnos-bodega/censo/vista-previa", headers=BODEGA,
               json={"nombre": "censo.xlsx", "contenido_base64": _excel([["a"]]), "mapeo": {"cuit": 0, "vinedo": 0}})
    assert r.status_code == 422 and "misma columna" in r.json()["detail"]


def test_parametros_de_planta_validan_los_lagares(monkeypatch):
    monkeypatch.setattr(tablero_fila, "_dsn", "")
    c = _cliente(fila_uva.router)
    repetidos = {"recibe_organica": True, "cupo_organica_kg": 7_000_000,
                 "lagares": [{"numero": 1, "origen": "propia", "destino": "vino"},
                             {"numero": 1, "origen": "terceros", "destino": "mosto"}]}
    assert c.put("/api/v1/fila-parametros/plantas/chimbas", headers=BODEGA, json=repetidos).status_code == 422
    malo = {"recibe_organica": True, "lagares": [{"numero": 1, "origen": "vecino", "destino": "vino"}]}
    assert c.put("/api/v1/fila-parametros/plantas/chimbas", headers=BODEGA, json=malo).status_code == 422


def test_la_oferta_sin_planta_no_se_asigna(monkeypatch):
    monkeypatch.setattr(ofertas_uva, "_oferta", lambda _id: {"id": 1, "sede": None, "clientecuit": CUIT_A})
    r = _cliente(ofertas_uva.router).post("/api/v1/turnos-bodega/ofertas/1/vista-previa", headers=BODEGA,
                                          json={"inicio": "2099-02-01", "kg_dia": 10_000})
    assert r.status_code == 422 and "planta" in r.json()["detail"]


def test_reporte_de_descargas_con_brix():
    filas = tablero_fila.filas_reporte([{
        "fecha": datetime(2027, 2, 1, 13, 5, tzinfo=UTC), "sede": "chimbas", "numero_dia": 4, "numero_orden": 12,
        "patente": "AB123CD", "productor": "PRODUCTOR UNO", "nroinscripto": "A0123", "variedad": "Malbec",
        "neto": 11_000, "azucar": 230, "brix": 22.4, "destino": "vino", "origen_uva": "terceros", "lagar": 3,
        "recibida_como": "convencional",
    }])
    assert filas[0]["fecha"] == "01/02/2027 10:05" and filas[0]["brix"] == "22,4"
    assert filas[0]["destino"] == "Vino" and filas[0]["origen"] == "Terceros" and filas[0]["lagar"] == 3
