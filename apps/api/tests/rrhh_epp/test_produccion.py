"""RRHH/EPP en producción: sin ítems SIM-*, sin stock simulado y con la firma de pantalla o papel."""

from __future__ import annotations

import base64
import io
import json

import pytest
from PIL import Image

from suite_juviar.modulos.rrhh_epp.domain.modelos_mvp import FirmaFaltante, ItemCatalogo
from suite_juviar.modulos.rrhh_epp.infrastructure.firma_pantalla import FirmaEnPantallaOPapel
from suite_juviar.modulos.rrhh_epp.mvp import ErrorDeConfiguracion, construir


class PadronDePrueba:
    def __init__(self, personas: dict[str, dict[str, object]]) -> None:
        self._personas = personas

    def empresas_cargadas(self) -> set[str]:
        return {"ENAV"}

    def por_legajo(self) -> dict[str, dict[str, object]]:
        return self._personas


PERSONA = {"legajo": "9001", "nombre": "Ana", "apellido": "Prueba", "dni": "1", "empresa": "ENAV",
           "sector": "Depósito", "puesto": "Operario", "activo": True}


def _png() -> str:
    salida = io.BytesIO()
    Image.new("RGB", (20, 10), "white").save(salida, format="PNG")
    return "data:image/png;base64," + base64.b64encode(salida.getvalue()).decode()


@pytest.fixture
def produccion(monkeypatch, tmp_path):
    monkeypatch.setenv("SJ_IDENTIDAD_REAL", "1")
    monkeypatch.setenv("SJ_RRHH_EPP_MATRIZ_CAMBIOS_PATH", str(tmp_path / "cambios.json"))

    def armar():
        return construir(entorno="produccion", ruta_base=str(tmp_path / "epp.sqlite3"),
                         padron=PadronDePrueba({"9001": PERSONA}))

    return armar


def test_sin_identidad_real_la_guarda_sigue_frenando(monkeypatch, tmp_path):
    monkeypatch.delenv("SJ_IDENTIDAD_REAL", raising=False)
    with pytest.raises(ErrorDeConfiguracion, match="autenticación real"):
        construir(entorno="produccion", ruta_base=str(tmp_path / "epp.sqlite3"),
                  padron=PadronDePrueba({}))


def test_produccion_arranca_sin_simulados(produccion):
    c = produccion()
    assert c.modo_simulado is False
    assert c.catalogo.listar_items() == []
    assert not c.catalogo.tiene_items_simulados
    assert c.stock.listar() == []
    assert c.stock.estado != "SIMULADO"
    assert set(c.firma.metodos_habilitados) == {"TRAZO_TABLET", "PAPEL"}
    assert c.legajos.obtener("1210") is None  # el personal simulado no aparece


def test_entrega_real_con_firma_en_pantalla_y_catalogo_que_persiste(produccion):
    c = produccion()
    elemento = c.catalogo.listar_elementos()[0].codigo
    c.catalogo.guardar_item(ItemCatalogo("ENAV-001", elemento, "Marca", "Modelo", "M", "Azul", "ACTIVO"))
    c.stock.alta("ENAV-001")
    c.stock.configurar("ENAV-001", 10, 2)

    entrega = c.registrar_entrega.ejecutar(
        numero_legajo="9001", items=[{"codigo": elemento, "item_codigo": "ENAV-001", "cantidad": 1}],
        metodo_firma="TRAZO_TABLET", evidencia_firma=_png(), usuario_deposito="deposito@ejemplo.com",
    )
    assert entrega.firma_trabajador.simulada is False
    documento = c.obtener_constancia_pdf.ejecutar(entrega.id)
    assert documento.simulado is False
    assert c.stock.obtener("ENAV-001").disponible == 9

    # Al reiniciar, el ítem cargado desde Gestión sigue y los SIM-* no vuelven.
    otra = produccion()
    assert [i.codigo_interno for i in otra.catalogo.listar_items()] == ["ENAV-001"]


def test_los_sim_guardados_en_prueba_no_se_cargan_en_produccion(produccion, tmp_path):
    (tmp_path / "cambios.json").write_text(json.dumps({"items": [
        {"codigo_interno": "SIM-1", "elemento_codigo": "110", "marca": "x", "modelo": "x",
         "talle": "x", "color": "x", "estado": "SIMULADO"},
    ]}), encoding="utf-8")
    assert produccion().catalogo.listar_items() == []


def test_firma_en_pantalla_exige_la_imagen_y_papel_acepta_la_nota():
    motor = FirmaEnPantallaOPapel()
    with pytest.raises(FirmaFaltante):
        motor.firmar_trabajador("TRAZO_TABLET", "trazo", {})
    with pytest.raises(FirmaFaltante):
        motor.firmar_trabajador("TRAZO_TABLET", "data:image/png;base64,AAAA", {})
    assert motor.firmar_trabajador("TRAZO_TABLET", _png(), {}).simulada is False
    papel = motor.firmar_trabajador("PAPEL", "Firmó la constancia impresa.", {})
    assert papel.simulada is False and papel.metodo == "PAPEL"
