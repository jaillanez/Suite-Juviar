"""Horas a favor por capacitación fuera del turno y feriados en cosecha (datos ficticios)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from io import BytesIO

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from suite_juviar.composicion.creditos_capacitacion.api import crear_router
from suite_juviar.composicion.creditos_capacitacion.calculo import (
    CERCANO,
    ParametrosCreditos,
    a_acreditar,
    ampliar,
    en_cosecha,
    minutos_en_comun,
    minutos_en_el_dia,
    minutos_fuera_de_turno,
    redondear,
    repartir_tope,
    restar,
    unir,
)
from suite_juviar.composicion.creditos_capacitacion.servicio import (
    APROBADA,
    PROPUESTA,
    RECHAZADA,
    CreditosCapacitacion,
)
from suite_juviar.modulos.turnos.application.novedades import GestionarNovedades
from suite_juviar.modulos.turnos.application.servicios import ConciliarTurnos
from suite_juviar.modulos.turnos.domain.entidades import Fichada
from suite_juviar.modulos.turnos.infrastructure.simulados import (
    ExportadorArchivoSimulado,
    FuenteFichadasSimulada,
)

DIA = date(2026, 12, 3)  # jueves
HOY = datetime(2026, 12, 10, 15, tzinfo=UTC)


def m(hora: int, minuto: int = 0, dia: date = DIA) -> datetime:
    return datetime.combine(dia, time(hora, minuto))


# --- Cuentas puras ----------------------------------------------------------------------------


def test_restar_el_turno_deja_lo_de_antes_y_lo_de_despues():
    assert restar((m(12), m(16)), (m(6), m(14))) == [(m(14), m(16))]
    assert restar((m(5), m(15)), (m(6), m(14))) == [(m(5), m(6)), (m(14), m(15))]
    assert restar((m(8), m(10)), (m(6), m(14))) == []
    assert restar((m(15), m(17)), (m(6), m(14))) == [(m(15), m(17))]
    assert restar((m(15), m(17)), None) == [(m(15), m(17))]


def test_unir_no_cuenta_dos_veces_el_mismo_minuto():
    assert unir([(m(8), m(10)), (m(9), m(12)), (m(12), m(13)), (m(15), m(16))]) == [
        (m(8), m(13)), (m(15), m(16))]
    assert minutos_en_comun([(m(8), m(12))], [(m(9), m(10)), (m(9, 30), m(10, 30))]) == 90


def test_solapamiento_con_el_reloj_y_la_tolerancia():
    turno = (m(6), m(14))
    dictado = (m(14), m(16))
    # Estuvo de 06:00 a 15:50: sin tolerancia, 110 minutos; con 15, el dictado completo.
    en_planta = [(m(6), m(15, 50))]
    assert minutos_fuera_de_turno(dictado, turno, en_planta, 0) == 110
    assert minutos_fuera_de_turno(dictado, turno, en_planta, 15) == 120
    # La tolerancia nunca da más que el dictado fuera del turno.
    assert minutos_fuera_de_turno(dictado, turno, [(m(6), m(20))], 60) == 120
    # Dentro del turno no suma nada; sin fichadas tampoco.
    assert minutos_fuera_de_turno((m(8), m(10)), turno, [(m(6), m(14))], 15) == 0
    assert minutos_fuera_de_turno(dictado, turno, [], 15) == 0
    # Franco (sin turno): cuenta todo el dictado en planta.
    assert minutos_fuera_de_turno((m(9), m(11)), None, [(m(8, 55), m(11, 5))], 0) == 120
    assert ampliar([(m(9), m(10))], 10) == [(m(8, 50), m(10, 10))]


def test_redondeo_minimo_y_multiplicador():
    assert redondear(59, 15) == 45
    assert redondear(53, 15, CERCANO) == 60
    assert redondear(52, 15, CERCANO) == 45
    assert redondear(37, 1) == 37
    p = ParametrosCreditos()
    assert a_acreditar(29, p, 1.0) is None  # 15 min redondeado: menos que el mínimo de 30
    assert a_acreditar(44, p, 1.0) == (30, 0.5)
    assert a_acreditar(120, p, 1.5) == (120, 3.0)
    assert a_acreditar(10, ParametrosCreditos(minimo_minutos=0), 1.0) is None  # redondea a cero


def test_tope_por_dia():
    assert repartir_tope([2.0, 2.0], 0, None) == [2.0, 2.0]
    assert repartir_tope([2.0, 2.0], 0, 3.0) == [2.0, 1.0]
    assert repartir_tope([2.0], 2.5, 3.0) == [0.5]
    assert repartir_tope([1.0], 4.0, 3.0) == [0.0]


def test_cosecha_y_minutos_del_feriado():
    assert en_cosecha(date(2026, 2, 16), "01-15", "04-30")
    assert not en_cosecha(date(2026, 5, 1), "01-15", "04-30")
    assert en_cosecha(date(2026, 1, 5), "12-01", "03-31")  # cruza fin de año
    assert minutos_en_el_dia(DIA, [(m(22, 0, date(2026, 12, 2)), m(2))]) == 120


def test_parametros_se_validan():
    with pytest.raises(ValueError):
        ParametrosCreditos(redondeo_minutos=7).validar()
    with pytest.raises(ValueError):
        ParametrosCreditos(multiplicador=5).validar()
    with pytest.raises(ValueError):
        ParametrosCreditos(tope_horas_dia=0).validar()
    with pytest.raises(ValueError):
        ParametrosCreditos(cosecha_desde="13-40").validar()
    p = ParametrosCreditos(feriados=(date(2026, 3, 2), date(2026, 3, 2)), temas_excluidos=(" t1 ", "", "t1")).validar()
    assert p.feriados == (date(2026, 3, 2),) and p.temas_excluidos == ("t1",)


# --- Servicio ---------------------------------------------------------------------------------


@dataclass
class Persona:
    legajo: str
    nombre_completo: str
    empresa: str
    sector: str


@dataclass
class Plan:
    legajo: str
    fecha: date
    desde: time
    hasta: time


@dataclass
class Tema:
    id: str
    nombre: str


@dataclass
class Dictado:
    id: str
    tema_id: str
    fecha: date
    hora_desde: time | None
    hora_hasta: time | None


class Padron:
    def __init__(self, personas):
        self.personas = personas

    def obtener(self, legajo):
        return next((p for p in self.personas if p.legajo == legajo), None)

    def buscar(self):
        return list(self.personas)


@dataclass
class Mundo:
    personas: list = field(default_factory=lambda: [
        Persona("9001", "PRUEBA, Ana", "ENAV", "Bodega"), Persona("9002", "EJEMPLO, Juan", "ENAV", "Bodega"),
        Persona("9003", "FICTICIO, Luis", "JUVIAR", "Finca")])
    dictados: list = field(default_factory=lambda: [Dictado("d1", "t1", DIA, time(14), time(16))])
    temas: dict = field(default_factory=lambda: {"t1": Tema("t1", "Uso de extintores"),
                                                 "t2": Tema("t2", "Inducción")})
    presentes: list = field(default_factory=lambda: [("d1", "9001")])
    planes: list = field(default_factory=lambda: [Plan("9001", DIA, time(6), time(14))])
    fichadas: list = field(default_factory=lambda: [
        Fichada("9001", m(5, 55), "ENTRADA", False, "ENAV"), Fichada("9001", m(16, 5), "SALIDA", False, "ENAV")])
    correos: dict = field(default_factory=lambda: {l: f"empleado{l}@ejemplo.com" for l in ("9001", "9002", "9003")})
    propuestas: dict = field(default_factory=dict)
    parametros: dict = field(default_factory=dict)
    tolerancia: int = 15

    def servicio(self) -> CreditosCapacitacion:
        turnos = ConciliarTurnos(FuenteFichadasSimulada([]), ExportadorArchivoSimulado("/tmp"), lambda: HOY)
        self.novedades = GestionarNovedades(turnos, Padron(self.personas), None, lambda: HOY)
        return CreditosCapacitacion(
            novedades=self.novedades, dictados=lambda: self.dictados, tema=self.temas.get,
            temas=lambda: self.temas.values(), presentes=lambda: self.presentes, personas=lambda: self.personas,
            cronogramas=lambda d, h: [p for p in self.planes if d <= p.fecha <= h],
            fichadas=lambda d, h: [f for f in self.fichadas if d <= f.momento.date() <= h],
            tolerancia=lambda: self.tolerancia, correo_de=self.correos.get, propuestas=self.propuestas,
            parametros=self.parametros, reloj=lambda: HOY)


def test_propone_lo_de_fuera_del_turno_y_no_acredita_solo():
    mundo = Mundo()
    s = mundo.servicio()
    resumen = s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    assert resumen["nuevas"] == 1
    [p] = s.listar(date(2026, 12, 1), date(2026, 12, 10))
    assert (p["legajo"], p["empresa"], p["minutos"], p["horas"], p["estado"]) == ("9001", "ENAV", 120, 2.0, PROPUESTA)
    assert p["turno"] == "06:00 a 14:00" and p["tema"] == "Uso de extintores"
    assert "05:55 entrada" in p["fichadas"]
    assert not mundo.novedades.estado.banco_horas  # nada entra al banco sin aprobar


def test_volver_a_calcular_o_resubir_fichadas_no_duplica():
    mundo = Mundo()
    s = mundo.servicio()
    s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    mundo.fichadas = mundo.fichadas + list(mundo.fichadas)  # el mismo Excel otra vez
    segundo = s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    assert (segundo["nuevas"], segundo["actualizadas"]) == (0, 0)
    assert len(mundo.propuestas) == 1
    # Aprobada, no se vuelve a proponer ni se modifica.
    [p] = s.listar(date(2026, 12, 1), date(2026, 12, 10))
    assert s.aprobar([p["id"]], "rrhh@ejemplo.com")["aprobadas"] == 1
    mundo.fichadas[1] = Fichada("9001", m(15), "SALIDA", False, "ENAV")
    tercero = s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    assert tercero["nuevas"] == 0 and len(mundo.propuestas) == 1
    assert any(o["motivo"] == "resuelta" for o in tercero["omitidas"])
    assert s.listar(date(2026, 12, 1), date(2026, 12, 10))[0]["horas"] == 2.0


def test_pendiente_se_actualiza_o_se_quita_si_ya_no_corresponde():
    mundo = Mundo()
    s = mundo.servicio()
    s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    pid = s.listar(date(2026, 12, 1), date(2026, 12, 10))[0]["id"]
    mundo.fichadas[1] = Fichada("9001", m(15), "SALIDA", False, "ENAV")
    assert s.recalcular(date(2026, 12, 1), date(2026, 12, 10))["actualizadas"] == 1
    [p] = s.listar(date(2026, 12, 1), date(2026, 12, 10))
    assert (p["id"], p["minutos"]) == (pid, 75)  # 14:00 a 15:15 con la tolerancia, redondeado a 15
    mundo.presentes = []  # asistencia anulada
    assert s.recalcular(date(2026, 12, 1), date(2026, 12, 10))["quitadas"] == 1
    assert s.listar(date(2026, 12, 1), date(2026, 12, 10)) == []


def test_aprobar_acredita_en_el_banco_unida_a_la_propuesta():
    mundo = Mundo()
    s = mundo.servicio()
    s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    [p] = s.listar(date(2026, 12, 1), date(2026, 12, 10))
    resultado = s.aprobar([p["id"]], "rrhh@ejemplo.com")
    assert resultado["aprobadas"] == 1 and resultado["errores"] == []
    [mov] = mundo.novedades.estado.banco_horas.values()
    assert (mov.persona.legajo, mov.fecha, mov.horas, mov.origen) == ("9001", DIA, 2.0, "Capacitación fuera de horario")
    assert mov.autorizado_por == "rrhh@ejemplo.com"
    [p] = s.listar(date(2026, 12, 1), date(2026, 12, 10))
    assert p["estado"] == APROBADA and p["movimiento_id"] == mov.id
    # Aprobar otra vez no acredita de nuevo.
    assert s.aprobar([p["id"]], "rrhh@ejemplo.com")["errores"]
    assert len(mundo.novedades.estado.banco_horas) == 1
    # Si se anula en el banco, se ve en la propuesta.
    mundo.novedades.anular_movimiento(mov.id, "rrhh@ejemplo.com", "Error")
    assert s.listar(date(2026, 12, 1), date(2026, 12, 10))[0]["anulada_en_banco"] is True


def test_sin_el_origen_en_la_lista_se_acredita_como_otro():
    mundo = Mundo()
    s = mundo.servicio()
    mundo.novedades.guardar_parametros(1, None, ["Médico"], ["Feriado trabajado en cosecha"], True, "admin")
    s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    s.aprobar([s.listar(date(2026, 12, 1), date(2026, 12, 10))[0]["id"]], "rrhh@ejemplo.com")
    [mov] = mundo.novedades.estado.banco_horas.values()
    assert mov.origen == "Otro" and mov.detalle.startswith("Capacitación fuera del turno")


def test_nadie_aprueba_sus_propias_horas():
    mundo = Mundo(correos={"9001": "Ana@Ejemplo.com"})
    s = mundo.servicio()
    s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    pid = s.listar(date(2026, 12, 1), date(2026, 12, 10))[0]["id"]
    resultado = s.aprobar([pid], "ana@ejemplo.com")
    assert resultado["aprobadas"] == 0 and "a tu favor" in resultado["errores"][0]["mensaje"]
    assert not mundo.novedades.estado.banco_horas
    assert s.aprobar([pid], "otra@ejemplo.com")["aprobadas"] == 1


def test_sin_mail_no_se_aprueba():
    mundo = Mundo(correos={})
    s = mundo.servicio()
    s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    pid = s.listar(date(2026, 12, 1), date(2026, 12, 10))[0]["id"]
    resultado = s.aprobar([pid], "rrhh@ejemplo.com")
    assert resultado["aprobadas"] == 0 and "no tiene mail" in resultado["errores"][0]["mensaje"]
    assert not mundo.novedades.estado.banco_horas
    assert s.listar(date(2026, 12, 1), date(2026, 12, 10))[0]["estado"] == PROPUESTA


def test_rechazar_pide_motivo_y_se_puede_reabrir():
    mundo = Mundo()
    s = mundo.servicio()
    s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    pid = s.listar(date(2026, 12, 1), date(2026, 12, 10))[0]["id"]
    with pytest.raises(ValueError):
        s.rechazar([pid], " ", "rrhh")
    assert s.rechazar([pid], "Ya se pagó como extra", "rrhh")["rechazadas"] == 1
    assert s.listar(date(2026, 12, 1), date(2026, 12, 10))[0]["estado"] == RECHAZADA
    # Rechazada no se vuelve a proponer al recalcular.
    assert s.recalcular(date(2026, 12, 1), date(2026, 12, 10))["nuevas"] == 0
    assert s.aprobar([pid], "rrhh")["aprobadas"] == 0
    assert s.reabrir(pid, "rrhh")["estado"] == PROPUESTA
    assert s.aprobar([pid], "rrhh")["aprobadas"] == 1


def test_aprobacion_en_lote_informa_las_que_no_pudo():
    mundo = Mundo(presentes=[("d1", "9001"), ("d1", "9002")])
    mundo.planes.append(Plan("9002", DIA, time(6), time(14)))
    mundo.fichadas += [Fichada("9002", m(6), "ENTRADA", False, "ENAV"), Fichada("9002", m(16), "SALIDA", False, "ENAV")]
    s = mundo.servicio()
    s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    ids = [p["id"] for p in s.listar(date(2026, 12, 1), date(2026, 12, 10))]
    assert len(ids) == 2
    mundo.personas[1] = Persona("9002", "EJEMPLO, Juan", "JUVIAR", "Bodega")  # cambió de empresa en el padrón
    resultado = s.aprobar([*ids, "no-existe"], "rrhh")
    assert resultado["aprobadas"] == 1 and len(resultado["errores"]) == 2


def test_franco_sin_cronograma_y_dia_sin_turno():
    # Sin turno ese día pero con la semana cargada: franco, cuenta todo el dictado.
    mundo = Mundo(planes=[Plan("9001", date(2026, 12, 1), time(6), time(14))])
    s = mundo.servicio()
    s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    [p] = s.listar(date(2026, 12, 1), date(2026, 12, 10))
    assert p["turno"] == "Franco" and p["minutos"] == 120
    # Sin ningún turno cargado esa semana: no se propone (no se sabe si era su horario).
    mundo = Mundo(planes=[])
    s = mundo.servicio()
    resumen = s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    assert resumen["nuevas"] == 0 and resumen["omitidas"][0]["motivo"] == "sin_cronograma"
    # Con el parámetro apagado, tampoco el día sin turno.
    mundo = Mundo(planes=[Plan("9001", date(2026, 12, 1), time(6), time(14))])
    s = mundo.servicio()
    s.guardar_parametros({"dia_sin_turno_es_franco": False}, "admin")
    assert s.recalcular(date(2026, 12, 1), date(2026, 12, 10))["nuevas"] == 0


def test_empresa_fail_closed():
    # Fichadas de la otra empresa no cuentan.
    mundo = Mundo(fichadas=[Fichada("9001", m(5), "ENTRADA", False, "JUVIAR"),
                            Fichada("9001", m(17), "SALIDA", False, "JUVIAR"),
                            Fichada("9999", m(5), "ENTRADA", False, "ENAV")])
    s = mundo.servicio()
    assert s.recalcular(date(2026, 12, 1), date(2026, 12, 10))["nuevas"] == 0
    # Legajo repetido entre empresas: no se propone.
    mundo = Mundo()
    mundo.personas.append(Persona("9001", "OTRA, Persona", "JUVIAR", "Finca"))
    s = mundo.servicio()
    resumen = s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    assert resumen["nuevas"] == 0 and {o["motivo"] for o in resumen["omitidas"]} == {"legajo_repetido"}
    # Sin Excel del reloj de su empresa ese día: espera.
    mundo = Mundo(fichadas=[])
    s = mundo.servicio()
    assert s.recalcular(date(2026, 12, 1), date(2026, 12, 10))["omitidas"][0]["motivo"] == "sin_reloj"


def test_temas_excluidos_minimo_y_desactivado():
    mundo = Mundo()
    s = mundo.servicio()
    s.guardar_parametros({"temas_excluidos": ["t1"]}, "admin")
    assert s.recalcular(date(2026, 12, 1), date(2026, 12, 10))["nuevas"] == 0
    s.guardar_parametros({"temas_excluidos": [], "activo": False}, "admin")
    assert s.recalcular(date(2026, 12, 1), date(2026, 12, 10))["nuevas"] == 0
    s.guardar_parametros({"activo": True, "minimo_minutos": 180}, "admin")
    assert s.recalcular(date(2026, 12, 1), date(2026, 12, 10))["omitidas"][0]["motivo"] == "bajo_minimo"


def test_multiplicador_tope_y_aviso_de_carga_manual():
    mundo = Mundo(dictados=[Dictado("d1", "t1", DIA, time(14), time(16)), Dictado("d2", "t2", DIA, time(16), time(18))],
                  presentes=[("d1", "9001"), ("d2", "9001")])
    mundo.fichadas[1] = Fichada("9001", m(18), "SALIDA", False, "ENAV")
    s = mundo.servicio()
    s.guardar_parametros({"multiplicador": 1.5, "tope_horas_dia": 4.0}, "admin")
    mundo.novedades.acreditar("9001", DIA, 1, "Otro", "a mano", "rrhh", "rrhh")
    s.recalcular(date(2026, 12, 1), date(2026, 12, 10))
    filas = sorted(s.listar(date(2026, 12, 1), date(2026, 12, 10)), key=lambda f: f["inicio"])
    assert [f["horas"] for f in filas] == [3.0, 1.0]
    assert [f["tope_aplicado"] for f in filas] == [False, True]
    assert "a mano" in filas[0]["aviso"]


def test_feriado_en_cosecha_apagado_por_defecto():
    feriado = date(2026, 2, 16)
    mundo = Mundo(dictados=[], presentes=[], fichadas=[
        Fichada("9003", m(7, 0, feriado), "ENTRADA", False, "JUVIAR"),
        Fichada("9003", m(15, 10, feriado), "SALIDA", False, "JUVIAR")])
    s = mundo.servicio()
    assert s.recalcular(date(2026, 2, 1), date(2026, 2, 28))["nuevas"] == 0
    s.guardar_parametros({"feriados_activo": True, "feriados": [feriado], "multiplicador_feriado": 2.0}, "admin")
    assert s.recalcular(date(2026, 2, 1), date(2026, 2, 28))["nuevas"] == 1
    [p] = s.listar(date(2026, 2, 1), date(2026, 2, 28))
    assert (p["origen"], p["legajo"], p["empresa"], p["minutos"], p["horas"]) == ("FERIADO", "9003", "JUVIAR", 480, 16.0)
    # Fuera de la temporada de cosecha, no.
    s.guardar_parametros({"cosecha_desde": "03-01"}, "admin")
    assert s.recalcular(date(2026, 2, 1), date(2026, 2, 28))["quitadas"] == 1


# --- API y permisos ---------------------------------------------------------------------------


def cliente(mundo: Mundo, perfil: str = "RRHH", actor: str = "rrhh@ejemplo.com") -> TestClient:
    app = FastAPI()
    app.include_router(crear_router(mundo.servicio()), prefix="/c")
    return TestClient(app, headers={"X-Perfil-Simulado": perfil, "X-Actor-Simulado": actor})


def test_api_flujo_completo_y_excel():
    mundo = Mundo()
    c = cliente(mundo)
    r = c.post("/c/recalcular", params={"desde": "2026-12-01", "hasta": "2026-12-10"})
    assert r.status_code == 200 and r.json()["nuevas"] == 1
    filas = c.get("/c/propuestas", params={"desde": "2026-12-01", "hasta": "2026-12-10", "empresa": "ENAV"}).json()
    assert len(filas) == 1 and "clave" not in filas[0]
    assert c.get("/c/propuestas", params={"desde": "2026-12-01", "hasta": "2026-12-10",
                                         "empresa": "JUVIAR"}).json() == []
    assert c.get("/c/propuestas", params={"empresa": "OTRA"}).status_code == 400
    excel = c.get("/c/propuestas/excel", params={"desde": "2026-12-01", "hasta": "2026-12-10"})
    hoja = load_workbook(BytesIO(excel.content)).active
    assert hoja.cell(6, 3).value == "9001"
    assert c.post("/c/propuestas/rechazar", json={"ids": [filas[0]["id"]], "motivo": ""}).status_code == 422
    r = c.post("/c/propuestas/aprobar", json={"ids": [filas[0]["id"]]})
    assert r.json()["aprobadas"] == 1


def test_api_fechas_por_defecto_del_mes():
    mundo = Mundo()
    r = cliente(mundo).post("/c/recalcular")
    assert (r.json()["desde"], r.json()["hasta"]) == ("2026-12-01", "2026-12-10")


def test_api_permisos():
    mundo = Mundo()
    for perfil in ("SUPERVISOR", "HYS", "DEPOSITO"):
        c = cliente(mundo, perfil)
        assert c.post("/c/recalcular").status_code == 403
        assert c.get("/c/propuestas").status_code == 403
        assert c.post("/c/propuestas/aprobar", json={"ids": ["x"]}).status_code == 403
        assert c.get("/c/parametros").status_code == 403
    # RRHH ve los parámetros pero no los cambia; el administrador sí.
    assert cliente(mundo).get("/c/parametros").json()["redondeo_minutos"] == 15
    assert cliente(mundo).put("/c/parametros", json={"minimo_minutos": 60}).status_code == 403
    admin = cliente(mundo, "SUPERADMIN", "admin")
    assert admin.put("/c/parametros", json={"minimo_minutos": 60}).json()["minimo_minutos"] == 60
    assert admin.put("/c/parametros", json={"redondeo_minutos": 7}).status_code == 400
    datos = admin.put("/c/parametros", json={"tope_horas_dia": 3}).json()
    assert datos["tope_horas_dia"] == 3 and datos["minimo_minutos"] == 60
    assert admin.put("/c/parametros", json={"tope_horas_dia": None}).json()["tope_horas_dia"] is None


def test_se_guarda_en_sqlite_y_sobrevive_al_reinicio(tmp_path):
    from suite_juviar.composicion.creditos_capacitacion.armado import construir_creditos
    from suite_juviar.modulos.turnos.infrastructure.sqlite import (
        EstadoNovedadesSQLite,
        FuenteFichadasSQLite,
    )

    ruta = str(tmp_path / "modulos.sqlite3")

    def armar():
        turnos = ConciliarTurnos(FuenteFichadasSQLite(ruta), ExportadorArchivoSimulado("/tmp"), lambda: HOY)
        novedades = GestionarNovedades(turnos, Padron(Mundo().personas), EstadoNovedadesSQLite(ruta), lambda: HOY)
        return construir_creditos(ruta, novedades, turnos, FuenteFichadasSQLite(ruta), Padron(Mundo().personas),
                                  lambda legajo: None)

    armar().guardar_parametros({"minimo_minutos": 45, "feriados": [date(2026, 2, 16)]}, "admin")
    p = armar().parametros()
    assert (p.minimo_minutos, p.feriados, p.redondeo_minutos) == (45, (date(2026, 2, 16),), 15)
    assert armar().recalcular(date(2026, 12, 1), date(2026, 12, 10))["nuevas"] == 0
