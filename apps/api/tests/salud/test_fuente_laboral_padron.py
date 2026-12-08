"""Art. 208 en producción: la antigüedad sale del padrón de Nexus, nunca de datos simulados."""

from datetime import date

from suite_juviar.modulos.salud.application.servicios import GestionarSalud
from suite_juviar.modulos.salud.infrastructure.padron import FuenteLaboralDesdePadron
from suite_juviar.modulos.salud.infrastructure.simulados import (
    AdjuntosSaludCifradosMemoria,
    CatalogoDiagnosticoSimulado,
    SaludMemoria,
)


def test_antiguedad_del_padron_y_calculo_preliminar_sin_cargas_de_familia():
    padron = {"9001": {"fecha_ingreso": "2016-01-01"}, "9002": {"fecha_ingreso": ""}}
    fuente = FuenteLaboralDesdePadron(lambda: padron, hoy=lambda: date(2026, 1, 1))
    assert fuente.simulada is False
    assert fuente.obtener("9001") == (3653, 0)
    assert fuente.obtener("9002") is None
    assert fuente.obtener("1042") is None  # los legajos de ejemplo no existen

    salud = GestionarSalud(CatalogoDiagnosticoSimulado(), SaludMemoria(),
                           AdjuntosSaludCifradosMemoria(b"0" * 32), fuente)
    aviso = salud.aviso_articulo_208("9001")
    assert aviso["meses_remunerados"] == 6
    assert aviso["preliminar"] is True and aviso["imprimible"] is False
    assert "simulad" not in aviso["leyenda"]
