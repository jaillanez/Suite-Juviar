"""Excel de fichadas del reloj: lectura, identificación, sin duplicados y permisos (datos ficticios)."""

from __future__ import annotations

import base64
import io
import pickle
import zipfile
from datetime import date, datetime, time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook

from suite_juviar.composicion.fichadas_reloj import DestinoEnTurnos, personas_para_identificar
from suite_juviar.modulos.turnos.application.servicios import ConciliarTurnos
from suite_juviar.modulos.turnos.domain.entidades import Fichada
from suite_juviar.modulos.turnos.infrastructure.simulados import ExportadorArchivoSimulado
from suite_juviar.modulos.turnos.infrastructure.sqlite import FuenteFichadasSQLite
from suite_juviar.plataforma.fichadas.api.app import crear_router
from suite_juviar.plataforma.fichadas.application.importar import ImportarFichadas
from suite_juviar.plataforma.fichadas.domain.lectura import (
    ENTRADA,
    INTERMEDIA,
    PRIMERA_ULTIMA,
    SALIDA,
    leer_fichadas,
    leer_momento,
    parametros_completos,
)
from suite_juviar.plataforma.fichadas.infrastructure import hoja
from suite_juviar.plataforma.fichadas.infrastructure.hoja import leer_filas
from suite_juviar.plataforma.fichadas.infrastructure.sqlite import FichadasMemoria, FichadasSQLite
from suite_juviar.plataforma.hoja_segura import ExcelDemasiadoGrande
from suite_juviar.plataforma.padron.application.servicio import GestionarPadron
from suite_juviar.plataforma.padron.infrastructure.sqlite import PadronMemoria

RRHH = {"X-Perfil-Simulado": "RRHH", "X-Actor-Simulado": "rrhh-1"}
ADMIN = {"X-Perfil-Simulado": "SUPERADMIN", "X-Actor-Simulado": "admin-1"}
SUPERVISOR = {"X-Perfil-Simulado": "SUPERVISOR", "X-Actor-Simulado": "supervisor-1"}
HYS = {"X-Perfil-Simulado": "HYS", "X-Actor-Simulado": "hys-1"}

# Personal ficticio de la empresa (como si viniera del Excel de Nexus).
PERSONAL = [
    {"legajo": "9001", "dni": "30111222", "cuil": "27-30111222-4", "activo": True},
    {"legajo": "9002", "dni": "", "cuil": "20-30222333-9", "activo": True},
    {"legajo": "9003", "dni": "30333444", "cuil": "", "activo": False},  # baja: sus fichadas valen igual
]


def excel(filas, titulos, encabezado=("Fichadas exportadas del reloj — empresa de prueba",)) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.append(list(encabezado))
    hoja.append(titulos)
    for fila in filas:
        hoja.append(fila)
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


def servicio(tmp_path, personal=PERSONAL) -> tuple[ImportarFichadas, FuenteFichadasSQLite]:
    almacen = FuenteFichadasSQLite(tmp_path / "modulos.sqlite3")
    return ImportarFichadas(FichadasMemoria(), DestinoEnTurnos(almacen), lambda empresa: personal), almacen


def importar(svc: ImportarFichadas, contenido: bytes, nombre="reloj.xlsx", empresa="ENAV") -> dict:
    return svc.importar(empresa, nombre, leer_filas(nombre, contenido), "rrhh-1")


# --- Lectura ---------------------------------------------------------------------------------


@pytest.mark.parametrize("titulos", [
    ["Nº Legajo", "Apellido y Nombre", "Fecha y hora", "Entrada/Salida", "Reloj"],
    ["LEGAJO", "NOMBRE", "FECHA/HORA", "E/S", "EQUIPO"],
    ["nro legajo", "empleado", "fecha hora", "tipo", "terminal"],
])
def test_reconoce_titulos_con_otras_mayusculas_tildes_y_signos(titulos):
    filas = [titulos, ["9001", "PRUEBA, Ana", datetime(2026, 12, 1, 7, 58), "Entrada", "Portón"]]
    lectura = leer_fichadas(filas, parametros_completos(None))
    assert set(lectura.columnas) == {"legajo", "nombre", "fecha_hora", "tipo", "reloj"}
    registro = lectura.registros[0]
    assert registro.momento == datetime(2026, 12, 1, 7, 58) and registro.tipo == ENTRADA
    assert registro.reloj == "Portón" and registro.legajo == "9001"


def test_fecha_y_hora_en_dos_celdas_y_numero_de_serie_de_excel():
    serie = (date(2026, 12, 1) - date(1899, 12, 30)).days
    filas = [
        ["Legajo", "Fecha", "Hora"],
        ["9001", serie, 0.5],  # serie de Excel y fracción del día (12:00)
        ["9001", "01/12/2026", "17:05"],  # texto día/mes/año
        ["9001", date(2026, 12, 2), time(6, 30)],  # celdas con formato de fecha y de hora
        ["9001", serie + 0.75, None],  # fecha y hora en la misma celda de serie (18:00)
    ]
    lectura = leer_fichadas(filas, parametros_completos(None))
    assert [r.momento for r in lectura.registros] == [
        datetime(2026, 12, 1, 12), datetime(2026, 12, 1, 17, 5), datetime(2026, 12, 2, 6, 30),
        datetime(2026, 12, 1, 18),
    ]
    assert not lectura.invalidas


def test_fecha_y_hora_en_una_celda_de_texto_y_orden_de_fecha():
    assert leer_momento("03/04/2026 08:05") == (date(2026, 4, 3), time(8, 5))
    assert leer_momento("03/04/2026 08:05", "mes_dia") == (date(2026, 3, 4), time(8, 5))
    assert leer_momento("2026-12-01T07:58:30") == (date(2026, 12, 1), time(7, 58, 30))
    assert leer_momento("1/12/26 5:10 p. m.") == (date(2026, 12, 1), time(17, 10))
    assert leer_momento("25/12/2026") == (date(2026, 12, 25), None)


def test_filas_con_errores_se_informan_con_el_motivo():
    filas = [
        ["Legajo", "Fecha", "Hora"],
        ["9001", "35/35/2026", "08:00"],
        ["9001", "01/12/2026", ""],
        ["", "01/12/2026", "08:00"],
        [None, None, None],  # vacía: no cuenta
    ]
    lectura = leer_fichadas(filas, parametros_completos(None))
    assert lectura.leidas == 3 and not lectura.registros
    motivos = [i["motivo"] for i in lectura.invalidas]
    assert "no se entiende" in motivos[0] and "Falta la hora" in motivos[1] and "legajo" in motivos[2]


def test_sin_columna_de_fecha_explica_que_falta():
    with pytest.raises(ValueError, match="la fecha"):
        leer_fichadas([["Legajo", "Algo"], ["9001", "x"]], parametros_completos(None))


# --- Importación -----------------------------------------------------------------------------


def test_identifica_por_legajo_dni_y_cuil_y_reporta_los_que_no_encuentra(tmp_path):
    svc, almacen = servicio(tmp_path)
    contenido = excel([
        ["0009001", "", "", "01/12/2026 07:55", "E"],  # legajo con ceros adelante
        ["", "30333444", "", "01/12/2026 08:01", "E"],  # sólo DNI (persona dada de baja)
        ["", "", "20302223339", "01/12/2026 08:03", "E"],  # sólo CUIL
        ["7777", "", "", "01/12/2026 08:04", "E"],  # no está en el padrón
    ], ["Legajo", "DNI", "CUIL", "Fecha y hora", "E/S"])
    resumen = importar(svc, contenido)
    assert resumen["leidas"] == 4 and resumen["importadas"] == 3 and resumen["sin_identificar"] == 1
    assert resumen["detalle_sin_identificar"][0]["legajo"] == "7777"
    assert {f.legajo for f in almacen.listar(date(2026, 12, 1), date(2026, 12, 1))} == {"9001", "9002", "9003"}
    assert all(f.empresa == "ENAV" and f.simulada is False for f in almacen.listar(date(2026, 12, 1), date(2026, 12, 1)))


def test_volver_a_subir_el_mismo_excel_o_uno_superpuesto_no_duplica(tmp_path):
    svc, almacen = servicio(tmp_path)
    titulos = ["Legajo", "Fecha", "Hora", "Tipo"]
    primero = excel([["9001", "01/12/2026", "07:58", "Entrada"], ["9001", "01/12/2026", "16:02", "Salida"]], titulos)
    assert importar(svc, primero)["importadas"] == 2
    otra_vez = importar(svc, primero)
    assert otra_vez["importadas"] == 0 and otra_vez["repetidas"] == 2
    superpuesto = excel([["9001", "01/12/2026", "16:02", "Salida"], ["9001", "02/12/2026", "08:00", "Entrada"],
                         ["9001", "02/12/2026", "08:00", "Entrada"]], titulos)
    resumen = importar(svc, superpuesto)
    assert resumen["importadas"] == 1 and resumen["repetidas"] == 2
    assert len(almacen.listar(date(2026, 12, 1), date(2026, 12, 2))) == 3
    assert len(svc.historial()) == 3 and svc.historial("ENAV")[0]["archivo"] == "reloj.xlsx"


def test_sin_columna_de_tipo_se_deduce_por_el_orden_del_dia(tmp_path):
    svc, almacen = servicio(tmp_path)
    contenido = excel([["9001", "01/12/2026 16:00"], ["9001", "01/12/2026 07:00"], ["9001", "01/12/2026 12:00"],
                       ["9001", "01/12/2026 12:30"]], ["Legajo", "Fecha y hora"])
    resumen = importar(svc, contenido)
    assert resumen["tipo_deducido"] == 4 and any("se deduce por el orden" in a for a in resumen["avisos"])
    tipos = [f.tipo for f in almacen.listar(date(2026, 12, 1), date(2026, 12, 1))]
    assert tipos == [ENTRADA, SALIDA, ENTRADA, SALIDA]
    # Re-subir con el tipo deducido no duplica.
    assert importar(svc, contenido)["importadas"] == 0
    # Modo «primera y última» desde Parámetros.
    svc2, almacen2 = servicio(tmp_path / "otro")
    svc2.cambiar_parametros({**svc2.parametros(), "sin_tipo": PRIMERA_ULTIMA}, "admin-1")
    importar(svc2, contenido)
    assert [f.tipo for f in almacen2.listar(date(2026, 12, 1), date(2026, 12, 1))] == [
        ENTRADA, INTERMEDIA, INTERMEDIA, SALIDA]


def test_csv_y_columnas_propias_de_parametros(tmp_path):
    svc, almacen = servicio(tmp_path)
    parametros = svc.parametros()
    columnas = {**parametros["columnas"], "legajo": ["Tarjeta del reloj"]}
    svc.cambiar_parametros({**parametros, "columnas": columnas, "palabras_entrada": ["llega"],
                            "palabras_salida": ["se va"]}, "admin-1")
    contenido = "Tarjeta del reloj;Fecha;Hora;Sentido\n9001;01/12/2026;07:00;llega\n9001;01/12/2026;15:00;se va\n"
    resumen = importar(svc, contenido.encode("latin-1"), nombre="reloj.csv")
    assert resumen["importadas"] == 2 and resumen["tipo_deducido"] == 0
    assert [f.tipo for f in almacen.listar(date(2026, 12, 1), date(2026, 12, 1))] == [ENTRADA, SALIDA]


def test_sin_padron_de_la_empresa_avisa_que_falta_el_excel_de_nexus(tmp_path):
    svc, _ = servicio(tmp_path, personal=[])
    resumen = importar(svc, excel([["9001", "01/12/2026 07:00"]], ["Legajo", "Fecha y hora"]))
    assert resumen["importadas"] == 0 and resumen["sin_identificar"] == 1
    assert "Excel de Nexus" in resumen["avisos"][0]


def test_identifica_con_el_padron_de_nexus_incluidas_las_bajas():
    padron = GestionarPadron(PadronMemoria())
    padron.repo.padron["ENAV"] = {p["legajo"]: dict(p) for p in PERSONAL}
    personas_de = personas_para_identificar(padron, list)
    assert {p["legajo"] for p in personas_de("ENAV")} == {"9001", "9002", "9003"}
    assert personas_de("JUVIAR") == []


# --- Archivos dañados o peligrosos --------------------------------------------------------------


def test_rechaza_bomba_zip_archivo_danado_y_xls_viejo():
    comprimido = io.BytesIO()
    with zipfile.ZipFile(comprimido, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", b"0" * (61 * 1024 * 1024))
    with pytest.raises(ExcelDemasiadoGrande):
        leer_filas("reloj.xlsx", comprimido.getvalue())
    with pytest.raises(ValueError, match="No se pudo abrir"):
        leer_filas("reloj.xlsx", b"PK\x03\x04 esto no es un excel")
    with pytest.raises(ValueError, match=r"\.xls"):
        leer_filas("reloj.xls", b"\xd0\xcf\x11\xe0" + b"\0" * 100)
    with pytest.raises(ValueError, match="vacío"):
        leer_filas("reloj.xlsx", b"")


# --- Almacén de Turnos -------------------------------------------------------------------------


def test_la_conciliacion_de_turnos_usa_las_fichadas_importadas(tmp_path):
    svc, almacen = servicio(tmp_path)
    importar(svc, excel([["9001", "01/12/2026 08:00", "Entrada"], ["9001", "01/12/2026 16:00", "Salida"]],
                        ["Legajo", "Fecha y hora", "Entrada/salida"]))
    turnos = ConciliarTurnos(almacen, ExportadorArchivoSimulado(tmp_path / "bandeja"),
                             hoy=lambda: datetime(2026, 11, 30, 12))
    turnos.cargar_cronograma("9001", "Bodega", date(2026, 12, 1), time(8), time(16), "supervisor")
    dia = turnos.conciliar(date(2026, 12, 1), date(2026, 12, 1))[0]
    assert dia.minutos_marcados == 480 and dia.minutos_desvio == 0
    assert turnos.simulada is True  # el exportador de la prueba es simulado; la fuente no
    assert almacen.simulada is False


def test_fichada_guardada_antes_de_los_campos_nuevos_se_sigue_leyendo():
    # Estado con los cuatro campos de antes, como lo guardaba la versión anterior.
    vieja = Fichada.__new__(Fichada)
    vieja.__setstate__(["9001", datetime(2026, 12, 1, 8), "ENTRADA", False])
    assert vieja == Fichada("9001", datetime(2026, 12, 1, 8), "ENTRADA", False)
    assert vieja.empresa == "" and vieja.reloj == ""
    # Ida y vuelta con pickle (datos propios de la suite, guardados en su SQLite).
    assert pickle.loads(pickle.dumps(vieja)) == vieja


def test_parametros_e_historial_persisten_en_sqlite(tmp_path):
    repo = FichadasSQLite(tmp_path / "modulos.sqlite3")
    almacen = FuenteFichadasSQLite(tmp_path / "modulos.sqlite3")
    svc = ImportarFichadas(repo, DestinoEnTurnos(almacen), lambda empresa: PERSONAL)
    importar(svc, excel([["9001", "01/12/2026 08:00"]], ["Legajo", "Fecha y hora"]), empresa="JUVIAR")
    otra = ImportarFichadas(FichadasSQLite(tmp_path / "modulos.sqlite3"), DestinoEnTurnos(almacen),
                            lambda empresa: PERSONAL)
    assert otra.historial()[0]["empresa"] == "JUVIAR" and otra.estado()[1]["ultima_carga"]["importadas"] == 1


# --- API y permisos -----------------------------------------------------------------------------


def cliente(tmp_path, cabeceras=RRHH) -> TestClient:
    svc, _ = servicio(tmp_path)
    app = FastAPI()
    app.include_router(crear_router(svc), prefix="/fichadas")
    return TestClient(app, headers=cabeceras)


def cuerpo(contenido: bytes, nombre="reloj.xlsx", empresa="ENAV") -> dict:
    return {"empresa": empresa, "nombre_archivo": nombre, "contenido_base64": base64.b64encode(contenido).decode()}


def test_api_rrhh_sube_y_ve_el_historial_y_lo_que_no_entro(tmp_path):
    c = cliente(tmp_path)
    contenido = excel([["9001", "01/12/2026 08:00"], ["7777", "01/12/2026 08:00"], ["9001", "xx", None]],
                      ["Legajo", "Fecha y hora"])
    resumen = c.post("/fichadas/importar", json=cuerpo(contenido))
    assert resumen.status_code == 200, resumen.text
    datos = resumen.json()
    assert (datos["importadas"], datos["sin_identificar"], datos["invalidas"]) == (1, 1, 1)
    historial = c.get("/fichadas/importaciones").json()
    assert len(historial) == 1 and "detalle_sin_identificar" not in historial[0]
    detalle = c.get(f"/fichadas/importaciones/{datos['id']}").json()
    assert detalle["detalle_sin_identificar"][0]["legajo"] == "7777"
    csv = c.get(f"/fichadas/importaciones/{datos['id']}/problemas.csv")
    assert csv.status_code == 200 and "No se encontró la persona" in csv.text
    assert c.get("/fichadas/estado").status_code == 200


def test_api_errores_claros(tmp_path):
    c = cliente(tmp_path)
    assert c.post("/fichadas/importar", json=cuerpo(b"basura", nombre="reloj.pdf")).status_code == 400
    assert c.post("/fichadas/importar", json={**cuerpo(b"x"), "contenido_base64": "%%%"}).status_code == 400
    contenido = excel([["9001", "01/12/2026 08:00"]], ["Legajo", "Fecha y hora"])
    assert c.post("/fichadas/importar", json=cuerpo(contenido, empresa="OTRA")).status_code == 400
    assert c.get("/fichadas/importaciones/no-existe").status_code == 404


def test_api_permisos(tmp_path):
    contenido = excel([["9001", "01/12/2026 08:00"]], ["Legajo", "Fecha y hora"])
    for cabeceras in (SUPERVISOR, HYS):
        c = cliente(tmp_path, cabeceras)
        assert c.post("/fichadas/importar", json=cuerpo(contenido)).status_code == 403
        assert c.get("/fichadas/importaciones").status_code == 403
    rrhh = cliente(tmp_path, RRHH)
    parametros = rrhh.get("/fichadas/parametros").json()
    datos = {k: parametros[k] for k in ("columnas", "palabras_entrada", "palabras_salida", "sin_tipo", "orden_fecha")}
    # Cambiar los parámetros es sólo de quien administra Parámetros.
    assert rrhh.put("/fichadas/parametros", json=datos).status_code == 403
    admin = cliente(tmp_path, ADMIN)
    guardado = admin.put("/fichadas/parametros", json={**datos, "sin_tipo": "primera_ultima"})
    assert guardado.status_code == 200 and guardado.json()["actualizado_por"] == "admin-1"
    malo = admin.put("/fichadas/parametros", json={**datos, "palabras_salida": ["entrada"]})
    assert malo.status_code == 400


def test_csv_con_demasiadas_filas_se_corta_sin_leerlo_entero(monkeypatch):
    monkeypatch.setattr(hoja, "TOPE_FILAS", 5)
    leidas = []
    original = hoja.csv.reader

    def lector(*args, **kwargs):
        for fila in original(*args, **kwargs):
            leidas.append(fila)
            yield fila

    monkeypatch.setattr(hoja.csv, "reader", lector)
    contenido = ("Legajo;Fecha y hora\n" + "9001;01/12/2026 08:00\n" * 1000).encode()
    with pytest.raises(ValueError, match="más de 5 filas"):
        leer_filas("reloj.csv", contenido)
    assert len(leidas) == 26  # tope + 20 + 1: no siguió leyendo


def test_api_rechaza_el_archivo_demasiado_grande_antes_de_decodificarlo(tmp_path):
    c = cliente(tmp_path)
    enorme = {"empresa": "ENAV", "nombre_archivo": "reloj.csv",
              "contenido_base64": "A" * (hoja.TOPE_ARCHIVO * 4 // 3 + 100)}
    assert c.post("/fichadas/importar", json=enorme).status_code == 422
