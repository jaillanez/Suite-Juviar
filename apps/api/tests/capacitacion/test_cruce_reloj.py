"""Cruce de la asistencia a capacitaciones con las fichadas del reloj (datos ficticios)."""

from __future__ import annotations

import io
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from suite_juviar.modulos.capacitacion.api.app import crear_app
from suite_juviar.modulos.capacitacion.application.cruce_reloj import CruceConReloj
from suite_juviar.modulos.capacitacion.domain.cruce_reloj import (
    EN_PLANTA,
    FUERA_DE_HORARIO,
    SIN_DATOS,
    SIN_FICHADA,
    Marca,
    evaluar,
    intervalos_en_planta,
)
from suite_juviar.modulos.capacitacion.domain.modelos import Asistencia, Dictado, Participante, Tema
from suite_juviar.modulos.capacitacion.infrastructure.configuracion_yaml import (
    ConfiguracionCapacitacionYAML,
)
from suite_juviar.modulos.capacitacion.infrastructure.memoria import CapacitacionEnMemoria
from suite_juviar.modulos.turnos.domain.entidades import Fichada
from suite_juviar.modulos.turnos.infrastructure.sqlite import FuenteFichadasSQLite
from suite_juviar.plataforma.identidad.api import dependencias

DIA = date(2026, 12, 3)


def dictado(desde: time | None = time(10), hasta: time | None = time(12)) -> Dictado:
    return Dictado("d1", "t1", DIA, "HyS", 2, hora_desde=desde, hora_hasta=hasta)


def marca(hora: int, minuto: int, tipo: str, dia: date = DIA) -> Marca:
    return Marca(datetime.combine(dia, time(hora, minuto)), tipo)


# --- Lógica del cruce ---------------------------------------------------------------------------


def test_en_planta_si_entro_antes_y_salio_despues_del_dictado():
    marcas = [marca(7, 58, "ENTRADA"), marca(16, 2, "SALIDA")]
    assert evaluar(dictado(), marcas, True, 15) == EN_PLANTA


def test_la_tolerancia_perdona_llegar_o_irse_unos_minutos():
    marcas = [marca(10, 10, "ENTRADA"), marca(11, 50, "SALIDA")]
    assert evaluar(dictado(), marcas, True, 15) == EN_PLANTA
    assert evaluar(dictado(), marcas, True, 5) == FUERA_DE_HORARIO


def test_fuera_de_horario_si_salio_a_mitad_del_dictado_o_fichó_a_otra_hora():
    salio = [marca(7, 0, "ENTRADA"), marca(10, 30, "SALIDA"), marca(13, 0, "ENTRADA"), marca(16, 0, "SALIDA")]
    assert evaluar(dictado(), salio, True, 15) == FUERA_DE_HORARIO
    tarde = [marca(14, 0, "ENTRADA"), marca(22, 0, "SALIDA")]
    assert evaluar(dictado(), tarde, True, 15) == FUERA_DE_HORARIO


def test_sin_fichada_y_sin_datos_del_reloj():
    assert evaluar(dictado(), [], True, 15) == SIN_FICHADA
    assert evaluar(dictado(), [], False, 15) == SIN_DATOS


def test_dictado_sin_horario_alcanza_con_una_fichada_del_dia():
    sin_horario = dictado(None, None)
    assert evaluar(sin_horario, [marca(7, 0, "ENTRADA")], True, 15) == EN_PLANTA
    assert evaluar(sin_horario, [marca(7, 0, "ENTRADA", date(2026, 12, 2))], True, 15) == SIN_FICHADA


def test_turno_noche_y_entrada_sin_salida():
    noche = [marca(22, 0, "ENTRADA", date(2026, 12, 2)), marca(6, 0, "SALIDA")]
    assert evaluar(dictado(time(1), time(2)), noche, True, 0) == EN_PLANTA
    # Entrada sin salida (el Excel todavía no la trae): cuenta hasta el final del día.
    assert evaluar(dictado(), [marca(8, 0, "ENTRADA")], True, 15) == EN_PLANTA
    # Una entrada sin salida de hace más de una jornada no se estira.
    vieja = [marca(6, 0, "ENTRADA", date(2026, 12, 1)), marca(9, 0, "SALIDA")]
    assert evaluar(dictado(), vieja, True, 0) == FUERA_DE_HORARIO
    assert intervalos_en_planta([marca(8, 0, "INTERMEDIA"), marca(17, 0, "INTERMEDIA")]) == [
        (datetime.combine(DIA, time(8)), datetime.combine(DIA, time(17)))]


# --- API ----------------------------------------------------------------------------------------


@dataclass
class Persona:
    legajo: str
    nombre_completo: str
    empresa: str
    sector: str
    puesto: str = "Operario"


class Padron:
    simulada = False

    def buscar(self, *, sector=None, empresa=None):
        return [Persona("9001", "PRUEBA, Ana", "ENAV", "Bodega"), Persona("9002", "EJEMPLO, Juan", "ENAV", "Finca"),
                Persona("9003", "FICTICIO, Luis", "JUVIAR", "Bodega")]


def cliente(perfil: str = "RRHH", con_reloj: bool = True) -> tuple[TestClient, FuenteFichadasSQLite]:
    ruta = Path(__file__).parents[2] / "src/suite_juviar/modulos/capacitacion/data/configuracion.yaml"
    base = str(Path(tempfile.mkdtemp()) / "modulos.sqlite3")
    reloj = FuenteFichadasSQLite(base)
    app = crear_app(ConfiguracionCapacitacionYAML(ruta), ruta_base=base, padron=Padron(),
                    enviar_correo=None, reloj=reloj if con_reloj else None)
    return TestClient(app, headers={"X-Perfil-Simulado": perfil, "X-Actor-Simulado": f"{perfil.lower()}-1"}), reloj


def preparar(c: TestClient, reloj: FuenteFichadasSQLite) -> None:
    tema = c.post("/temas", json={"nombre": "Uso de extintores", "horas": 2}).json()
    d = c.post("/dictados", json={"tema_id": tema["id"], "fecha": DIA.isoformat(), "instructor": "HyS",
                                  "hora_desde": "10:00", "hora_hasta": "12:00"}).json()
    for legajo, nombre in (("9001", "PRUEBA, Ana"), ("9002", "EJEMPLO, Juan"), ("9003", "FICTICIO, Luis")):
        assert c.post(f"/dictados/{d['id']}/asistencias",
                      json={"legajo": legajo, "nombre_completo": nombre, "presente": True}).status_code == 201
    reloj.guardar_lote([
        (Fichada("9001", datetime.combine(DIA, time(7, 55)), "ENTRADA", False, "ENAV"), False),
        (Fichada("9001", datetime.combine(DIA, time(16, 5)), "SALIDA", False, "ENAV"), False),
        # Mismo legajo en la otra empresa: no cuenta para la persona de ENAV.
        (Fichada("9002", datetime.combine(DIA, time(7, 0)), "ENTRADA", False, "JUVIAR"), False),
        (Fichada("9003", datetime.combine(DIA, time(13, 0)), "ENTRADA", False, "JUVIAR"), False),
    ])


def test_api_semaforo_por_persona_filtros_y_exportacion():
    c, reloj = cliente()
    preparar(c, reloj)
    datos = c.get("/cruce-reloj", params={"desde": "2026-12-01", "hasta": "2026-12-31"}).json()
    estados = {f["legajo"]: f["estado"] for f in datos["filas"]}
    assert estados == {"9001": EN_PLANTA, "9002": SIN_FICHADA, "9003": FUERA_DE_HORARIO}
    assert datos["resumen"][EN_PLANTA] == 1 and datos["tolerancia_minutos"] == 15
    fila = next(f for f in datos["filas"] if f["legajo"] == "9001")
    assert fila["fichadas"] == "07:55 entrada · 16:05 salida" and fila["sector"] == "Bodega" and not fila["alerta"]
    solo_enav = c.get("/cruce-reloj", params={"desde": "2026-12-01", "hasta": "2026-12-31", "empresa": "ENAV"}).json()
    assert {f["legajo"] for f in solo_enav["filas"]} == {"9001", "9002"}
    bodega = c.get("/cruce-reloj", params={"desde": "2026-12-01", "hasta": "2026-12-31", "sector": "bodega",
                                           "estado": FUERA_DE_HORARIO}).json()
    assert [f["legajo"] for f in bodega["filas"]] == ["9003"]
    excel = c.get("/cruce-reloj/excel", params={"desde": "2026-12-01", "hasta": "2026-12-31"})
    hoja = load_workbook(io.BytesIO(excel.content)).active
    assert hoja.cell(5, 8).value == "Semáforo" and hoja.max_row == 8
    csv = c.get("/cruce-reloj/csv", params={"desde": "2026-12-01", "hasta": "2026-12-31"})
    assert csv.status_code == 200 and "Sin fichada ese día" in csv.text


def test_api_fechas_por_defecto_y_dias_sin_reloj():
    c, _ = cliente(con_reloj=False)
    datos = c.get("/cruce-reloj").json()
    hoy = date.today()
    # Hoy en San Juan (puede diferir un día de la hora de la máquina de pruebas).
    assert datos["hasta"] in {(hoy + timedelta(days=d)).isoformat() for d in (-1, 0, 1)}
    assert datos["desde"].endswith("-01") and datos["reloj_conectado"] is False
    assert c.get("/cruce-reloj", params={"desde": "2026-12-31", "hasta": "2026-12-01"}).status_code == 400
    assert c.get("/cruce-reloj", params={"estado": "OTRO"}).status_code == 400


def test_api_sin_fichadas_subidas_ese_dia_no_acusa_a_nadie():
    c, _ = cliente()
    tema = c.post("/temas", json={"nombre": "Bloqueo", "horas": 1}).json()
    d = c.post("/dictados", json={"tema_id": tema["id"], "fecha": "2026-12-05", "instructor": "HyS",
                                  "hora_desde": "10:00", "hora_hasta": "11:00"}).json()
    c.post(f"/dictados/{d['id']}/asistencias", json={"legajo": "9001", "nombre_completo": "PRUEBA, Ana",
                                                     "presente": True})
    datos = c.get("/cruce-reloj", params={"desde": "2026-12-01", "hasta": "2026-12-31"}).json()
    assert [f["estado"] for f in datos["filas"]] == [SIN_DATOS]


def test_api_permisos_y_tolerancia_en_parametros():
    c, _ = cliente("DEPOSITO")
    assert c.get("/cruce-reloj").status_code == 403
    rrhh, _ = cliente("RRHH")
    assert rrhh.get("/parametros-cruce-reloj").json()["tolerancia_minutos"] == 15
    assert rrhh.put("/parametros-cruce-reloj", json={"tolerancia_minutos": 5}).status_code == 403
    admin, reloj = cliente("SUPERADMIN")
    guardado = admin.put("/parametros-cruce-reloj", json={"tolerancia_minutos": 5})
    assert guardado.status_code == 200 and guardado.json()["actualizado_por"] == "superadmin-1"
    assert admin.put("/parametros-cruce-reloj", json={"tolerancia_minutos": 999}).status_code == 422
    preparar(admin, reloj)
    datos = admin.get("/cruce-reloj", params={"desde": "2026-12-01", "hasta": "2026-12-31"}).json()
    assert datos["tolerancia_minutos"] == 5


def test_sin_acceso_a_legajos_no_cruza_con_fichadas_de_la_otra_empresa():
    # HyS ve el cruce pero no los legajos: la empresa se resuelve igual (sin mostrarla) y una
    # fichada del mismo legajo en la otra empresa nunca la pone «en planta».
    c, reloj = cliente("HYS")
    preparar(c, reloj)
    reloj.guardar_lote([
        (Fichada("9002", datetime.combine(DIA, time(7, 0)), "ENTRADA", False, "JUVIAR"), False),
        (Fichada("9002", datetime.combine(DIA, time(17, 0)), "SALIDA", False, "JUVIAR"), False),
    ])
    datos = c.get("/cruce-reloj", params={"desde": "2026-12-01", "hasta": "2026-12-31", "empresa": "JUVIAR"}).json()
    estados = {f["legajo"]: f["estado"] for f in datos["filas"]}
    assert estados["9002"] == SIN_FICHADA and estados["9001"] == EN_PLANTA
    assert datos["padron_sin_permiso"] is True and len(datos["filas"]) == 3  # el filtro de empresa no se aplica
    assert all(f["empresa"] == "" and f["sector"] == "" for f in datos["filas"])
    csv = c.get("/cruce-reloj/csv", params={"desde": "2026-12-01", "hasta": "2026-12-31"}).text
    assert "Sin acceso a legajos" in csv
    hoja = load_workbook(io.BytesIO(c.get("/cruce-reloj/excel", params={"desde": "2026-12-01"}).content)).active
    assert "Sin acceso a legajos" in hoja.cell(4, 1).value


def test_persona_sin_empresa_conocida_no_queda_en_planta_por_fichadas_ajenas():
    repo = CapacitacionEnMemoria()
    repo.guardar_tema(Tema("t1", "Extintores", 1))
    repo.guardar_dictado(dictado())
    repo.guardar_asistencia(Asistencia("d1", Participante("8888", "SIN PADRON, Ana"), True, None, "PENDIENTE"))

    class Reloj:
        def listar(self, desde, hasta):
            return [Fichada("8888", datetime.combine(DIA, time(7)), "ENTRADA", False, "ENAV"),
                    Fichada("8888", datetime.combine(DIA, time(17)), "SALIDA", False, "ENAV")]

    cruce = CruceConReloj(repo, lambda: list(repo.dictados.values()), Reloj(), {})
    assert cruce.cruzar(DIA, DIA, Padron())["filas"][0]["estado"] == SIN_DATOS


def test_ver_el_cruce_pide_su_propio_permiso(monkeypatch):
    for perfil in ("RRHH", "HYS", "SUPERADMIN"):
        assert "capacitacion.cruce_reloj.leer" in dependencias.PERMISOS_POR_PERFIL[perfil]
    sin_cruce = dependencias.PERMISOS_POR_PERFIL["HYS"] - {"capacitacion.cruce_reloj.leer"}
    monkeypatch.setitem(dependencias.PERMISOS_POR_PERFIL, "HYS", sin_cruce)
    c, _ = cliente("HYS")
    for ruta in ("/cruce-reloj", "/cruce-reloj/excel", "/cruce-reloj/csv"):
        assert c.get(ruta).status_code == 403
    assert c.get("/temas").status_code == 200  # el resto de Capacitaciones sigue igual
