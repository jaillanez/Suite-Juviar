"""Órdenes de compra desde Oracle (infra/052): todo configurable por entorno."""

from datetime import date, datetime

import pytest

from suite_juviar.modulos.recepcion.integracion_oracle.ordenes_compra import (
    ConfigOrdenes,
    inicio_temporada,
    main,
    normalizar,
    temporada_actual,
)

ENTORNO = {"RECEPCION_OC_VISTA": "ESQ.V_ORDENES", "RECEPCION_OC_COLUMNA_CUIT": "CUIT_PROV",
           "RECEPCION_OC_COLUMNA_NUMERO": "NRO_OC", "RECEPCION_OC_COLUMNA_DESCRIPCION": "DESC_PROD"}


def test_sin_vista_no_se_lee_oracle(monkeypatch):
    assert ConfigOrdenes.desde_entorno({}) is None
    monkeypatch.delenv("RECEPCION_OC_VISTA", raising=False)
    assert main(["x"]) == 0


def test_la_consulta_sale_de_la_configuracion():
    config = ConfigOrdenes.desde_entorno(ENTORNO)
    assert config.consulta() == "SELECT CUIT_PROV AS CUIT, NRO_OC AS NUMERO, DESC_PROD AS DESCRIPCION FROM ESQ.V_ORDENES"
    con_fecha = ConfigOrdenes.desde_entorno({**ENTORNO, "RECEPCION_OC_COLUMNA_FECHA": "FECHA_OC"})
    assert con_fecha.consulta().endswith("WHERE FECHA_OC >= :desde")


@pytest.mark.parametrize("malo", ["V; DROP TABLE X", "1VISTA", "A B", "x--"])
def test_no_acepta_nombres_que_no_son_de_oracle(malo):
    with pytest.raises(RuntimeError):
        ConfigOrdenes.desde_entorno({**ENTORNO, "RECEPCION_OC_VISTA": malo})


def test_falta_una_columna():
    with pytest.raises(RuntimeError, match="RECEPCION_OC_COLUMNA_NUMERO"):
        ConfigOrdenes.desde_entorno({k: v for k, v in ENTORNO.items() if k != "RECEPCION_OC_COLUMNA_NUMERO"})


def test_normalizar_descarta_las_incompletas_y_las_repetidas():
    filas, descartadas = normalizar([
        {"CUIT": "20-12345678-9", "NUMERO": 4501.0, "DESCRIPCION": "UVA  MALBEC   ORGÁNICA"},
        {"CUIT": "20123456789", "NUMERO": "4501", "DESCRIPCION": "UVA MALBEC ORGÁNICA"},
        {"CUIT": "123", "NUMERO": "1", "DESCRIPCION": "UVA"},
        {"CUIT": "27111111112", "NUMERO": None, "DESCRIPCION": "UVA"},
    ])
    assert filas == [{"cuit": "20123456789", "numero": "4501", "descripcion": "UVA MALBEC ORGÁNICA"}]
    assert descartadas == 2


def test_temporada_como_la_base():
    assert temporada_actual(date(2026, 12, 4)) == 2027
    assert temporada_actual(date(2027, 3, 1)) == 2027
    assert inicio_temporada(2027) == datetime(2026, 6, 1)
