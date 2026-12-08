"""Costo acumulado de EPP con precios reales: por persona, sector y centro de costos."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace as N

from fastapi.testclient import TestClient

from suite_juviar.modulos.epp_analitica.api.app import crear_app
from suite_juviar.modulos.epp_analitica.application.servicios import AnalizarEPP
from suite_juviar.modulos.epp_analitica.domain.modelos import MovimientoEPP
from suite_juviar.modulos.epp_analitica.infrastructure.simulados import (
    FuenteEntregasDesdePuerto,
    FuenteEntregasSimulada,
)
from suite_juviar.modulos.rrhh_epp.application.precios import GestionarPrecios
from suite_juviar.modulos.rrhh_epp.infrastructure.precios import PreciosMemoria


class FuenteReal(FuenteEntregasSimulada):
    simulada = False


class Catalogo:
    def listar_items(self):
        return [N(codigo_interno=c, elemento_codigo="68", marca="M", modelo=c, talle="", activo=True)
                for c in ("B-1", "G-1", "C-1")]

    def obtener_elemento(self, codigo):
        return N(producto="Elemento")


def mov(n, fecha, legajo, item, cantidad=1, empresa="ENAV", sector="BOD", centro="CC-10"):
    return MovimientoEPP(str(n), fecha, legajo, sector, "OPE", "68", item, cantidad, None, "DESGASTE",
                         empresa, f"Persona {legajo}", f"Sector {sector}", centro)


MOVS = [
    mov(1, date(2026, 2, 10), "10", "B-1", 2),
    mov(2, date(2026, 5, 10), "10", "B-1"),
    mov(3, date(2026, 5, 11), "20", "G-1", 1, "JUVIAR", "VIN", ""),
    mov(4, date(2026, 5, 12), "20", "C-1", 3, "JUVIAR", "VIN", ""),
]


def servicio():
    precios = GestionarPrecios(PreciosMemoria(), Catalogo(), hoy=lambda: date(2026, 6, 1))
    precios.cargar("B-1", "100", date(2026, 1, 1), "compras")
    precios.cargar("B-1", "150", date(2026, 4, 1), "compras")
    precios.cargar("G-1", "40", date(2026, 1, 1), "compras")
    return AnalizarEPP(FuenteReal(MOVS), precios, 2)


def test_costo_usa_el_precio_vigente_el_dia_de_cada_entrega_y_avisa_sin_precio():
    filas = {c.clave: c for c in servicio().costos(date(2026, 1, 1), date(2026, 12, 31), "persona")}
    assert filas["10"].costo == Decimal("350.00") and filas["10"].completo  # 2×100 + 1×150
    assert filas["10"].nombre == "Persona 10"
    assert filas["20"].costo == Decimal("40.00")
    assert filas["20"].unidades_sin_precio == 3 and filas["20"].articulos_sin_precio == ("C-1",)
    assert not filas["20"].completo


def test_por_sector_centro_de_costos_y_empresa():
    s = servicio()
    sectores = {c.clave: c for c in s.costos(date(2026, 1, 1), date(2026, 12, 31), "sector")}
    assert sectores["BOD"].nombre == "Sector BOD" and sectores["BOD"].costo == Decimal("350.00")
    centros = {c.clave: c.costo for c in s.costos(date(2026, 1, 1), date(2026, 12, 31), "centro_costos")}
    assert centros == {"CC-10": Decimal("350.00"), "Sin centro de costos": Decimal("40.00")}
    solo = s.costos(date(2026, 1, 1), date(2026, 12, 31), "persona", "juviar")
    assert [c.clave for c in solo] == ["20"]
    marzo = s.costos(date(2026, 3, 1), date(2026, 12, 31), "persona", "ENAV")
    assert marzo[0].costo == Decimal("150.00")


def test_api_costos_csv_y_tablero_con_precios_reales():
    c = TestClient(crear_app(servicio()), headers={"X-Perfil-Simulado": "COMPRAS"})
    r = c.get("/costos", params={"desde": "2026-01-01", "hasta": "2026-12-31", "por": "persona"})
    assert r.status_code == 200
    datos = r.json()
    assert datos["total"] == 390.0 and datos["unidades_sin_precio"] == 3 and datos["articulos_sin_precio"] == ["C-1"]
    assert c.get("/costos", params={"desde": "2026-01-01", "hasta": "2026-12-31", "por": "otro"}).status_code == 400
    csv = c.get("/costos/exportar", params={"desde": "2026-01-01", "hasta": "2026-12-31", "por": "sector"})
    assert csv.headers["content-type"].startswith("text/csv")
    texto = csv.content.decode("utf-8-sig")
    assert "Sector;Código;Empresa" in texto and "350,00" in texto
    tablero = c.get("/tablero", params={"desde": "2026-01-01", "hasta": "2026-12-31"}).json()
    assert tablero["costo"] == 390.0 and tablero["unidades_sin_precio"] == 3
    assert "sin precio" in tablero["costo_leyenda"]
    rrhh = c.get("/costos", params={"desde": "2026-01-01", "hasta": "2026-12-31"},
                 headers={"X-Perfil-Simulado": "RRHH"})
    assert rrhh.status_code == 403


def test_csv_neutraliza_formulas():
    peligroso = [MovimientoEPP("1", date(2026, 2, 1), "=HYPERLINK(1)", "BOD", "OPE", "68", "B-1", 1, None,
                               "DESGASTE", "ENAV", "=cmd|' /C calc'!A0", "Bodega", "")]
    precios = GestionarPrecios(PreciosMemoria(), Catalogo(), hoy=lambda: date(2026, 6, 1))
    c = TestClient(crear_app(AnalizarEPP(FuenteReal(peligroso), precios, 2)),
                   headers={"X-Perfil-Simulado": "COMPRAS"})
    texto = c.get("/costos/exportar", params={"desde": "2026-01-01", "hasta": "2026-12-31"}).content.decode("utf-8-sig")
    assert "'=cmd" in texto and "'=HYPERLINK" in texto


def test_fuente_desde_rrhh_trae_empresa_persona_y_centro_del_padron():
    legajo = N(legajo="10", sector_codigo="BOD", puesto_codigo="OPE", empresa="ENAV",
               nombre_completo="Apellido, Nombre", sector="Bodega")
    entrega = N(id="E1", fecha_entrega=date(2026, 2, 1), legajo=legajo, motivo="DESGASTE",
                lineas=[N(codigo="68", item_codigo="B-1", cantidad=1, reclamo_calidad=None)])
    repo = N(listar_periodo=lambda desde, hasta: [entrega])
    fuente = FuenteEntregasDesdePuerto(repo, extras=lambda: {"10": {"centro_costos": "CC-7"}})
    m = fuente.listar(date(2026, 1, 1), date(2026, 12, 31))[0]
    assert (m.empresa, m.persona, m.sector_nombre, m.centro_costos) == ("ENAV", "Apellido, Nombre", "Bodega", "CC-7")


def test_en_produccion_las_lineas_sim_que_quedaron_de_las_pruebas_no_cuentan():
    legajo = N(legajo="10", sector_codigo="BOD", puesto_codigo="OPE", empresa="ENAV",
               nombre_completo="Apellido, Nombre", sector="Bodega")
    entrega = N(id="E1", fecha_entrega=date(2026, 2, 1), legajo=legajo, motivo="DESGASTE",
                lineas=[N(codigo="68", item_codigo="SIM-68-01", cantidad=1, reclamo_calidad=None),
                        N(codigo="68", item_codigo="B-1", cantidad=2, reclamo_calidad=None)])
    repo = N(listar_periodo=lambda desde, hasta: [entrega])
    assert FuenteEntregasDesdePuerto(repo).simulada is True
    fuente = FuenteEntregasDesdePuerto(repo, excluir_simulados=True)
    assert fuente.simulada is False
    assert [m.item_codigo for m in fuente.listar(date(2026, 1, 1), date(2026, 12, 31))] == ["B-1"]
