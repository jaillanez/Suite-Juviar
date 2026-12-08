"""Precios de los artículos de EPP: carga a mano y por archivo, historial y precio vigente."""

import io
import zipfile
from base64 import b64encode
from datetime import date
from decimal import Decimal
from types import SimpleNamespace as N

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook

from suite_juviar.modulos.rrhh_epp.api.precios import crear_router
from suite_juviar.modulos.rrhh_epp.application.precios import GestionarPrecios
from suite_juviar.modulos.rrhh_epp.domain.precios import detectar_columnas, leer_precio
from suite_juviar.modulos.rrhh_epp.infrastructure.precios import PreciosMemoria, leer_planilla

HOY = date(2026, 6, 15)


class Catalogo:
    def __init__(self):
        self.items = [
            N(codigo_interno="B-1", elemento_codigo="68", marca="Marca A", modelo="Bota", talle="42", activo=True),
            N(codigo_interno="B-2", elemento_codigo="68", marca="Marca A", modelo="Bota", talle="43", activo=True),
            N(codigo_interno="G-1", elemento_codigo="40", marca="Marca G", modelo="Nitrilo", talle="SIN_DATO",
              activo=True),
        ]
        self.elementos = {"68": N(producto="Calzado de seguridad"), "40": N(producto="Guantes")}

    def listar_items(self):
        return self.items

    def obtener_elemento(self, codigo):
        return self.elementos.get(codigo)


def servicio():
    return GestionarPrecios(PreciosMemoria(), Catalogo(), hoy=lambda: HOY)


def cliente(perfil="COMPRAS", s=None):
    app = FastAPI()
    app.include_router(crear_router(s or servicio()), prefix="/precios")
    return TestClient(app, headers={"X-Perfil-Simulado": perfil, "X-Actor-Simulado": f"{perfil.lower()}-prueba"})


def xlsx(filas):
    libro = Workbook()
    hoja = libro.active
    for fila in filas:
        hoja.append(fila)
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


@pytest.mark.parametrize("texto,esperado", [
    ("1234.5", "1234.50"), ("$ 1.234,50", "1234.50"), ("1,234.50", "1234.50"), ("12.500", "12500.00"),
    (1500, "1500.00"), ("2500,7", "2500.70"),
])
def test_lee_precios_escritos_de_muchas_formas(texto, esperado):
    assert leer_precio(texto) == Decimal(esperado)


@pytest.mark.parametrize("texto", ["", "0", "-5", "abc", None])
def test_rechaza_precios_invalidos(texto):
    with pytest.raises(ValueError):
        leer_precio(texto)


def test_precio_vigente_segun_la_fecha_de_la_entrega():
    s = servicio()
    s.cargar("B-1", "1000", date(2026, 1, 1), "compras")
    s.cargar("B-1", "1500", date(2026, 4, 1), "compras")
    assert s.obtener("B-1", date(2025, 12, 31)) is None
    assert s.obtener("B-1", date(2026, 3, 31)) == Decimal("1000.00")
    assert s.obtener("B-1", date(2026, 4, 1)) == Decimal("1500.00")
    # Mismo día cargado dos veces: manda el último (corrección).
    s.cargar("B-1", "1600", date(2026, 4, 1), "compras")
    assert s.obtener("B-1", date(2026, 5, 1)) == Decimal("1600.00")
    assert len(s.historial("B-1")["precios"]) == 3


def test_anular_un_precio_vuelve_al_anterior():
    s = servicio()
    s.cargar("B-1", "1000", date(2026, 1, 1), "compras")
    error = s.cargar("B-1", "15000", date(2026, 2, 1), "compras")
    s.anular(str(error["id"]), "compras")
    assert s.obtener("B-1", date(2026, 3, 1)) == Decimal("1000.00")
    with pytest.raises(ValueError):
        s.anular(str(error["id"]), "compras")


def test_listado_marca_sin_precio():
    s = servicio()
    s.cargar("G-1", "300", date(2026, 1, 1), "compras")
    listado = s.listado()
    por_codigo = {f["codigo"]: f for f in listado["filas"]}
    assert por_codigo["B-1"]["sin_precio"] is True and por_codigo["B-1"]["precio"] is None
    assert por_codigo["G-1"]["precio"] == "300.00"
    assert listado["sin_precio"] == 2


def test_carga_manual_valida_articulo_y_fecha():
    s = servicio()
    with pytest.raises(LookupError):
        s.cargar("NO-EXISTE", "10", HOY, "compras")
    with pytest.raises(ValueError):
        s.cargar("B-1", "10", date(2028, 1, 1), "compras")


def test_detecta_columnas_con_titulos_distintos_y_filas_de_encabezado():
    filas = [["Lista de precios EPP"], [], ["Cód.", "Descripción", "Precio unitario", "Vigente desde"], ["B-1"]]
    fila, columnas = detectar_columnas(filas)
    assert fila == 2
    assert columnas == {"codigo": 0, "nombre": 1, "precio": 2, "desde": 3}


def test_archivo_identifica_por_codigo_o_por_nombre_y_avisa_errores():
    s = servicio()
    filas = [
        ["Código", "Artículo", "Precio", "Desde"],
        ["b-1", "", "$ 1.000,00", "01/03/2026"],
        ["", "Guantes · Marca G · Nitrilo", "250", ""],
        ["", "Calzado de seguridad Marca A Bota", "999", ""],  # dos talles: ambiguo
        ["X-9", "", "10", ""],
        ["B-2", "", "cero", ""],
    ]
    previa = s.vista_previa("precios.csv", filas, HOY, "compras")
    assert [(v["codigo"], v["precio"], v["desde"]) for v in previa["validas"]] == [
        ("B-1", "1000.00", "2026-03-01"), ("G-1", "250.00", HOY.isoformat())]
    motivos = {e["fila"]: e["motivo"] for e in previa["errores"]}
    assert "varios artículos" in motivos[4] and "no está en el catálogo" in motivos[5] and "precio" in motivos[6]
    assert s.obtener("B-1", HOY) is None  # todavía no se confirmó
    assert s.confirmar(previa["codigo"], "compras")["cargados"] == 2
    assert s.obtener("B-1", HOY) == Decimal("1000.00")
    assert s.historial("B-1")["precios"][0]["origen"] == "ARCHIVO"
    with pytest.raises(LookupError):
        s.confirmar(previa["codigo"], "compras")


def test_sin_titulos_reconocibles_pide_elegir_columnas():
    s = servicio()
    filas = [["Cod. interno", "Importe final $"], ["B-1", "100"]]
    previa = s.vista_previa("p.csv", filas, HOY, "compras")
    assert previa["listo"] is True  # «importe» se reconoce dentro del título
    filas = [["A", "B"], ["B-1", "100"]]
    previa = s.vista_previa("p.csv", filas, HOY, "compras")
    assert previa["listo"] is False and previa["encabezados"] == ["A", "B"]
    previa = s.vista_previa("p.csv", filas, HOY, "compras", {"codigo": 0, "precio": 1})
    assert previa["listo"] is True and previa["validas"][0]["codigo"] == "B-1"


def test_tope_de_filas_desde_parametros():
    s = servicio()
    s.cambiar_parametros({"tamano_maximo_mb": 1, "filas_maximas": 10, "dias_futuro": 30}, "admin")
    filas = [["Código", "Precio"], *[["B-1", "1"] for _ in range(11)]]
    with pytest.raises(ValueError, match="más de 10 filas"):
        s.vista_previa("p.csv", filas, HOY, "compras")
    with pytest.raises(ValueError):
        s.cambiar_parametros({"tamano_maximo_mb": 0, "filas_maximas": 10, "dias_futuro": 30}, "admin")


def test_lectura_de_archivos_valida_tamano_tipo_y_zip():
    assert leer_planilla("p.xlsx", xlsx([["Código", "Precio"], ["B-1", 10]]), 1024 * 1024)[1] == ["B-1", 10]
    assert leer_planilla("p.csv", "Código;Precio\nB-1;10,5\n".encode(), 1024)[1] == ["B-1", "10,5"]
    with pytest.raises(ValueError, match="pesa más"):
        leer_planilla("p.csv", b"x" * 2048, 1024)
    with pytest.raises(ValueError, match="un Excel"):
        leer_planilla("p.pdf", b"%PDF-1.4", 1024 * 1024)
    bomba = io.BytesIO()
    with zipfile.ZipFile(bomba, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", b"0" * (3 * 1024 * 1024))
    with pytest.raises(ValueError, match="demasiado grande"):
        leer_planilla("p.xlsx", bomba.getvalue(), 200 * 1024)


def test_api_permisos_compras_y_rrhh_cargan_y_hys_solo_ve():
    s = servicio()
    for perfil in ("COMPRAS", "RRHH"):
        r = cliente(perfil, s).post("/precios", json={"codigo": "B-1", "precio": "1200,50", "desde": "2026-01-01"})
        assert r.status_code == 201, r.text
    hys = cliente("HYS", s)
    assert hys.get("/precios").json()["puede_gestionar"] is False
    assert hys.post("/precios", json={"codigo": "B-1", "precio": "1", "desde": "2026-01-01"}).status_code == 403
    assert cliente("COMPRAS", s).get("/precios").json()["puede_gestionar"] is True
    assert cliente("MANTENIMIENTO", s).get("/precios").status_code == 403


def test_api_vista_previa_y_confirmacion_por_archivo():
    c = cliente("COMPRAS")
    contenido = b64encode(xlsx([["Código", "Precio", "Desde"], ["G-1", 300, date(2026, 2, 1)]])).decode()
    previa = c.post("/precios/vista-previa", json={"nombre_archivo": "lista.xlsx", "contenido_base64": contenido})
    assert previa.status_code == 200, previa.text
    assert previa.json()["validas"][0]["desde"] == "2026-02-01"
    assert c.post("/precios/confirmar", json={"codigo": previa.json()["codigo"]}).json()["cargados"] == 1
    fila = next(f for f in c.get("/precios").json()["filas"] if f["codigo"] == "G-1")
    assert fila["precio"] == "300.00"
    danado = c.post("/precios/vista-previa", json={"nombre_archivo": "x.xlsx", "contenido_base64": "%%%"})
    assert danado.status_code == 400
