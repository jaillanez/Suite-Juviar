"""Cambios de turno, banco de horas y permisos excepcionales (datos ficticios)."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from suite_juviar.modulos.turnos.api.app import crear_app
from suite_juviar.modulos.turnos.application.novedades import GestionarNovedades
from suite_juviar.modulos.turnos.application.servicios import ConciliarTurnos
from suite_juviar.modulos.turnos.domain.entidades import EstadoDia, Fichada
from suite_juviar.modulos.turnos.domain.novedades import EstadoCambioTurno, FormaDevolucion
from suite_juviar.modulos.turnos.infrastructure.simulados import (
    ExportadorArchivoSimulado,
    FuenteFichadasSimulada,
)
from suite_juviar.modulos.turnos.infrastructure.sqlite import EstadoNovedadesSQLite

RRHH = {"X-Perfil-Simulado": "RRHH", "X-Actor-Simulado": "rrhh-prueba"}
SUPERVISOR = {"X-Perfil-Simulado": "SUPERVISOR", "X-Actor-Simulado": "sup-prueba"}
ADMIN = {"X-Perfil-Simulado": "SUPERADMIN"}


@dataclass
class Persona:
    legajo: str
    nombre_completo: str
    empresa: str
    sector: str


class PadronFicticio:
    def __init__(self):
        self._personas = {p.legajo: p for p in (
            Persona("9001", "Pérez, Ana Ficticia", "ENAV", "Bodega"),
            Persona("9002", "Gómez, Luis Ficticio", "ENAV", "Bodega"),
            Persona("9003", "Ruiz, Eva Ficticia", "JUVIAR", "Fraccionamiento"),
        )}

    def obtener(self, legajo):
        return self._personas.get(legajo)


def armar(tmp_path, reloj=None, estado=None):
    reloj = reloj or [datetime(2026, 9, 10, 15, tzinfo=UTC)]
    fuente = FuenteFichadasSimulada([
        Fichada("9001", datetime(2026, 9, 15, 14, tzinfo=UTC), "ENTRADA"),
        Fichada("9001", datetime(2026, 9, 15, 22, tzinfo=UTC), "SALIDA"),
    ])
    turnos = ConciliarTurnos(fuente, ExportadorArchivoSimulado(tmp_path), lambda: reloj[0])
    return turnos, GestionarNovedades(turnos, PadronFicticio(), estado, lambda: reloj[0]), reloj


# --- Cambios de turno ---------------------------------------------------------------------


def test_cambio_aprobado_se_refleja_en_el_cronograma_y_la_conciliacion(tmp_path):
    turnos, s, _ = armar(tmp_path)
    turnos.cargar_cronograma("9001", "Bodega", date(2026, 9, 15), time(6), time(14), "sup")
    pedido = s.pedir_cambio("9001", date(2026, 9, 15), time(14), time(22), "Trámite a la mañana", "sup")
    assert pedido.estado is EstadoCambioTurno.PEDIDO
    assert (pedido.desde_original, pedido.hasta_original) == (time(6), time(14))
    aprobado = s.resolver_cambio(pedido.id, True, "rrhh")
    assert aprobado.estado is EstadoCambioTurno.APROBADO and aprobado.resuelto_por == "rrhh"
    vigente = turnos.cronograma_del_dia("9001", date(2026, 9, 15))
    assert (vigente.desde, vigente.hasta) == (time(14), time(22)) and vigente.reemplaza_id
    assert turnos.historial()[-1].tardio is False
    dia = turnos.conciliar(date(2026, 9, 15), date(2026, 9, 15))[0]
    assert dia.minutos_desvio == 0 and dia.estado_dia is EstadoDia.PLANIFICADO


def test_intercambio_con_companero_y_dia_cerrado_queda_como_cambio_tardio(tmp_path):
    turnos, s, reloj = armar(tmp_path)
    turnos.cargar_cronograma("9001", "Bodega", date(2026, 9, 11), time(6), time(14), "sup")
    turnos.cargar_cronograma("9002", "Bodega", date(2026, 9, 11), time(14), time(22), "sup")
    pedido = s.pedir_cambio("9001", date(2026, 9, 11), time(14), time(22), "Intercambio", "sup", companero="9002")
    reloj[0] = datetime(2026, 9, 12, 15, tzinfo=UTC)
    aprobado = s.resolver_cambio(pedido.id, True, "rrhh")
    assert "cambio tardío" in aprobado.reflejo and "Compañero 9002" in aprobado.reflejo
    assert turnos.cronograma_del_dia("9002", date(2026, 9, 11)).desde == time(6)
    assert turnos.cronograma_del_dia("9001", date(2026, 9, 11)).cambio_tardio is True


def test_tope_mensual_bloquea_y_solo_rrhh_marca_excepcion(tmp_path):
    _, s, _ = armar(tmp_path)
    s.pedir_cambio("9001", date(2026, 9, 15), time(14), time(22), "Primero", "sup",
                   desde_original=time(6), hasta_original=time(14))
    with pytest.raises(ValueError, match="tope de 1"):
        s.pedir_cambio("9001", date(2026, 9, 20), time(14), time(22), "Segundo", "sup",
                       desde_original=time(6), hasta_original=time(14))
    with pytest.raises(PermissionError):
        s.pedir_cambio("9001", date(2026, 9, 20), time(14), time(22), "Segundo", "sup",
                       desde_original=time(6), hasta_original=time(14), excepcion_motivo="Urgencia")
    excepcion = s.pedir_cambio("9001", date(2026, 9, 20), time(14), time(22), "Segundo", "rrhh",
                               desde_original=time(6), hasta_original=time(14),
                               excepcion_motivo="Enfermedad familiar", puede_exceptuar=True)
    assert excepcion.excepcion_por == "rrhh"
    # Otro mes no cuenta; y el tope sale de Parámetros.
    s.pedir_cambio("9001", date(2026, 10, 1), time(14), time(22), "Octubre", "sup",
                   desde_original=time(6), hasta_original=time(14))
    s.guardar_parametros(3, None, ["Médico"], ["Otro"], True, "admin")
    s.pedir_cambio("9001", date(2026, 9, 25), time(14), time(22), "Tercero", "sup",
                   desde_original=time(6), hasta_original=time(14))


def test_rechazo_y_anulacion_de_aprobado_vuelve_al_turno_original(tmp_path):
    turnos, s, _ = armar(tmp_path)
    turnos.cargar_cronograma("9001", "Bodega", date(2026, 9, 15), time(6), time(14), "sup")
    pedido = s.pedir_cambio("9001", date(2026, 9, 15), time(14), time(22), "Motivo", "sup")
    with pytest.raises(ValueError, match="por qué"):
        s.resolver_cambio(pedido.id, False, "rrhh")
    s.resolver_cambio(pedido.id, True, "rrhh")
    anulado = s.anular_cambio(pedido.id, "rrhh", "Se cargó por error")
    assert anulado.estado is EstadoCambioTurno.ANULADO
    assert turnos.cronograma_del_dia("9001", date(2026, 9, 15)).desde == time(6)
    # Un anulado no cuenta para el tope.
    otro = s.pedir_cambio("9001", date(2026, 9, 16), time(14), time(22), "Otro", "sup",
                          desde_original=time(6), hasta_original=time(14))
    assert s.resolver_cambio(otro.id, False, "sup", "No hay reemplazo").estado is EstadoCambioTurno.RECHAZADO


def test_sin_turno_cargado_pide_el_original_y_legajo_inexistente(tmp_path):
    _, s, _ = armar(tmp_path)
    with pytest.raises(ValueError, match="turno original"):
        s.pedir_cambio("9001", date(2026, 9, 15), time(14), time(22), "Motivo", "sup")
    with pytest.raises(LookupError):
        s.pedir_cambio("1234", date(2026, 9, 15), time(14), time(22), "Motivo", "sup",
                       desde_original=time(6), hasta_original=time(14))


# --- Banco de horas -----------------------------------------------------------------------


def test_banco_acredita_devuelve_y_no_deja_saldo_negativo(tmp_path):
    _, s, _ = armar(tmp_path)
    s.acreditar("9001", date(2026, 9, 2), 4, "Capacitación fuera de horario", "", "Jefa de RRHH", "rrhh")
    s.acreditar("9001", date(2026, 9, 5), 8, "Feriado trabajado en cosecha", "", "Supervisor", "rrhh")
    with pytest.raises(ValueError, match="detalle"):
        s.acreditar("9001", date(2026, 9, 5), 2, "Otro", "", "Supervisor", "rrhh")
    s.devolver("9001", date(2026, 9, 8), 8, FormaDevolucion.DIA_FRANCO, "", "Supervisor", "rrhh")
    with pytest.raises(ValueError, match="No alcanza el saldo"):
        s.devolver("9001", date(2026, 9, 9), 5, FormaDevolucion.HORAS, "", "Supervisor", "rrhh")
    saldo = s.saldo("9001")
    assert (saldo.acreditadas, saldo.devueltas, saldo.saldo) == (12, 8, 4)
    assert [x.persona.legajo for x in s.saldos(sector="bodega")] == ["9001"]
    assert s.saldos(empresa="JUVIAR") == []


def test_banco_vencimiento_configurable_y_anulacion(tmp_path):
    _, s, reloj = armar(tmp_path)
    s.guardar_parametros(1, 30, ["Médico"], ["Capacitación fuera de horario"], True, "admin")
    credito = s.acreditar("9001", date(2026, 9, 1), 6, "Capacitación fuera de horario", "", "RRHH", "rrhh")
    assert credito.vence_el == date(2026, 10, 1)
    devolucion = s.devolver("9001", date(2026, 9, 3), 2, FormaDevolucion.HORAS, "", "RRHH", "rrhh")
    with pytest.raises(ValueError, match="anulá primero la devolución"):
        s.anular_movimiento(credito.id, "rrhh", "Error")
    reloj[0] = datetime(2026, 10, 5, 15, tzinfo=UTC)
    saldo = s.saldo("9001")
    assert (saldo.saldo, saldo.vencidas) == (0, 4)
    s.anular_movimiento(devolucion.id, "rrhh", "Se cargó dos veces")
    assert s.saldo("9001").vencidas == 6


# --- Permisos excepcionales ---------------------------------------------------------------


def test_permiso_calcula_horas_usa_catalogo_y_goce_por_defecto(tmp_path):
    _, s, _ = armar(tmp_path)
    permiso = s.registrar_permiso("9003", date(2026, 9, 4), time(9), time(11, 30), "médico", "", "Sup. Ruiz", "rrhh")
    assert permiso.horas == 2.5 and permiso.motivo == "Médico" and permiso.con_goce is True
    assert permiso.persona.sector == "Fraccionamiento"
    editado = s.registrar_permiso("9001", date(2026, 9, 4), time(9), time(12), "Estudio", "", "Sup", "rrhh",
                                  horas=2, con_goce=False)
    assert editado.horas == 2 and editado.con_goce is False
    with pytest.raises(ValueError, match="de la lista"):
        s.registrar_permiso("9001", date(2026, 9, 4), time(9), time(12), "Vacaciones", "", "Sup", "rrhh")
    with pytest.raises(ValueError, match="detalle"):
        s.registrar_permiso("9001", date(2026, 9, 4), time(9), time(12), "Otro", "", "Sup", "rrhh")
    assert len(s.listar_permisos(date(2026, 9, 1), date(2026, 9, 10), empresa="ENAV")) == 1
    assert len(s.listar_permisos(date(2026, 9, 1), date(2026, 9, 10), motivo="Médico")) == 1


def test_persistencia_sqlite_sobrevive_reinicio(tmp_path):
    ruta = tmp_path / "modulos.sqlite3"
    _, s, _ = armar(tmp_path, estado=EstadoNovedadesSQLite(ruta))
    s.guardar_parametros(2, None, ["Médico"], ["Otro"], False, "admin")
    s.acreditar("9001", date(2026, 9, 2), 4, "Otro", "Inventario", "RRHH", "rrhh")
    pedido = s.pedir_cambio("9001", date(2026, 9, 15), time(14), time(22), "Motivo", "sup",
                            desde_original=time(6), hasta_original=time(14))
    s.resolver_cambio(pedido.id, False, "rrhh", "No")
    _, otro, _ = armar(tmp_path, estado=EstadoNovedadesSQLite(ruta))
    assert otro.parametros().tope_cambios_mes == 2 and otro.saldo("9001").saldo == 4
    assert otro.listar_cambios()[0].estado is EstadoCambioTurno.RECHAZADO


# --- HTTP y permisos ----------------------------------------------------------------------


def test_api_permisos_por_perfil_y_excel(tmp_path):
    turnos, s, _ = armar(tmp_path)
    cliente = TestClient(crear_app(turnos, novedades=s))
    turnos.cargar_cronograma("9001", "Bodega", date(2026, 9, 15), time(6), time(14), "sup")
    pedido = cliente.post("/cambios-turno", headers=SUPERVISOR, json={
        "legajo": "9001", "fecha": "2026-09-15", "desde_nuevo": "14:00", "hasta_nuevo": "22:00", "motivo": "Turno"})
    assert pedido.status_code == 200 and pedido.json()["nombre"] == "Pérez, Ana Ficticia"
    assert cliente.post(f"/cambios-turno/{pedido.json()['id']}/resolver", headers=SUPERVISOR,
                        json={"aprobar": True}).json()["estado"] == "APROBADO"
    # El supervisor no puede pasar el tope; RRHH sí, con motivo.
    segundo = {"legajo": "9001", "fecha": "2026-09-20", "desde_original": "06:00", "hasta_original": "14:00",
               "desde_nuevo": "14:00", "hasta_nuevo": "22:00", "motivo": "Otro", "excepcion_motivo": "Urgente"}
    assert cliente.post("/cambios-turno", headers=SUPERVISOR, json=segundo).status_code == 403
    assert cliente.post("/cambios-turno", headers=RRHH, json=segundo).status_code == 200
    # Banco y permisos son de RRHH.
    credito = {"legajo": "9001", "fecha": "2026-09-02", "horas": 3, "origen": "Feriado trabajado en cosecha",
               "autorizado_por": "Jefe de bodega"}
    assert cliente.post("/banco-horas/creditos", headers=SUPERVISOR, json=credito).status_code == 403
    assert cliente.post("/banco-horas/creditos", headers=RRHH, json=credito).status_code == 200
    assert cliente.get("/banco-horas/9001", headers=RRHH).json()["saldo"]["saldo"] == 3
    permiso = {"legajo": "9001", "fecha": "2026-09-04", "desde": "09:00", "hasta": "11:00",
               "motivo": "Trámite personal", "autorizado_por": "Sup. Gómez"}
    assert cliente.post("/permisos", headers=RRHH, json=permiso).json()["horas"] == 2
    # Sin fechas: del 1.º del mes a hoy (10/09/2026).
    assert len(cliente.get("/permisos", headers=RRHH).json()) == 1
    excel = cliente.get("/permisos/excel", headers=RRHH)
    hoja = load_workbook(BytesIO(excel.content)).active
    assert hoja["A1"].value == "Permisos excepcionales" and hoja["C6"].value == "Pérez, Ana Ficticia"
    assert cliente.get("/banco-horas/saldos/excel", headers=RRHH).status_code == 200
    # Parámetros: los lee quien opera, los cambia sólo quien administra Parámetros.
    nuevos = {"tope_cambios_mes": 2, "vencimiento_horas_dias": None, "motivos_permiso": ["Médico"],
              "origenes_credito": ["Otro"], "permiso_con_goce_por_defecto": False}
    assert cliente.put("/parametros-novedades", headers=RRHH, json=nuevos).status_code == 403
    assert cliente.put("/parametros-novedades", headers=ADMIN, json=nuevos).json()["motivos_permiso"] == [
        "Médico", "Otro"]
    assert cliente.get("/personas/9001", params={"fecha": "2026-09-15"}, headers=SUPERVISOR).json()[
        "turno_desde"] == "14:00:00"
    assert cliente.get("/permisos", headers={"X-Perfil-Simulado": "DEPOSITO"}).status_code == 403
