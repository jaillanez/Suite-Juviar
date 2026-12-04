"""Cambios de turno, banco de horas y permisos excepcionales (datos ficticios)."""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from io import BytesIO

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from suite_juviar.modulos.turnos.api.app import crear_app, crear_router
from suite_juviar.modulos.turnos.application.novedades import GestionarNovedades
from suite_juviar.modulos.turnos.application.servicios import ConciliarTurnos
from suite_juviar.modulos.turnos.domain.entidades import EstadoDia, Fichada
from suite_juviar.modulos.turnos.domain.novedades import EstadoCambioTurno, FormaDevolucion
from suite_juviar.modulos.turnos.infrastructure.simulados import (
    ExportadorArchivoSimulado,
    FuenteFichadasSimulada,
)
from suite_juviar.modulos.turnos.infrastructure.sqlite import EstadoNovedadesSQLite
from suite_juviar.plataforma.identidad.api import ingreso as api_ingreso
from suite_juviar.plataforma.identidad.api.dependencias import (
    COOKIE_SESION,
    PERMISOS_POR_PERFIL,
    configurar_ingreso,
    resolver_sesion,
)
from suite_juviar.plataforma.identidad.application.ingreso import ServicioIngreso, cifrar_clave
from suite_juviar.plataforma.identidad.infrastructure.usuarios_sqlite import UsuariosSQLite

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

    def buscar(self):
        return list(self._personas.values())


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


# --- Alcance por sector, días cerrados y excepciones (revisión de seguridad) --------------


def test_supervisor_solo_opera_y_ve_su_sector(tmp_path):
    turnos, s, _ = armar(tmp_path)
    cliente = TestClient(crear_app(turnos, novedades=s))
    sup = {**SUPERVISOR, "X-Sector-Simulado": "Bodega"}
    otro_sector = {"legajo": "9003", "fecha": "2026-09-15", "desde_original": "06:00", "hasta_original": "14:00",
                   "desde_nuevo": "14:00", "hasta_nuevo": "22:00", "motivo": "x"}
    assert cliente.post("/cambios-turno", headers=sup, json=otro_sector).status_code == 404
    # El compañero del intercambio también tiene que ser del sector.
    con_companero = {**otro_sector, "legajo": "9001", "companero": "9003"}
    assert cliente.post("/cambios-turno", headers=sup, json=con_companero).status_code == 404
    # La búsqueda de legajos no revela personas de otro sector: mismo 404 que un legajo inexistente.
    ajeno = cliente.get("/personas/9003", headers=sup)
    inexistente = cliente.get("/personas/7777", headers=sup)
    assert ajeno.status_code == inexistente.status_code == 404
    assert "9003" in ajeno.json()["detail"] and "sector" not in ajeno.json()["detail"]
    assert cliente.get("/personas/9003", headers=RRHH).status_code == 200
    # Un cambio de otro sector (cargado por RRHH) no lo ve ni lo resuelve el supervisor de Bodega.
    ajeno_id = cliente.post("/cambios-turno", headers=RRHH, json=otro_sector).json()["id"]
    propio_id = cliente.post("/cambios-turno", headers=sup, json={**otro_sector, "legajo": "9001"}).json()["id"]
    assert [c["id"] for c in cliente.get("/cambios-turno", headers=sup).json()] == [propio_id]
    assert len(cliente.get("/cambios-turno", headers=RRHH).json()) == 2
    assert cliente.get("/cambios-turno", params={"sector": "Fraccionamiento"}, headers=sup).status_code == 403
    assert cliente.post(f"/cambios-turno/{ajeno_id}/resolver", headers=sup, json={"aprobar": True}).status_code == 404
    assert cliente.post(f"/cambios-turno/{ajeno_id}/anular", headers=sup, json={"motivo": "x"}).status_code == 404


def test_dia_ya_pasado_lo_resuelve_rrhh_no_el_supervisor(tmp_path):
    turnos, s, reloj = armar(tmp_path)
    cliente = TestClient(crear_app(turnos, novedades=s))
    pedido = cliente.post("/cambios-turno", headers=SUPERVISOR, json={
        "legajo": "9001", "fecha": "2026-09-11", "desde_original": "06:00", "hasta_original": "14:00",
        "desde_nuevo": "14:00", "hasta_nuevo": "22:00", "motivo": "x"}).json()["id"]
    reloj[0] = datetime(2026, 9, 12, 15, tzinfo=UTC)
    assert cliente.post(f"/cambios-turno/{pedido}/resolver", headers=SUPERVISOR,
                        json={"aprobar": True}).status_code == 403
    assert turnos.cronograma_del_dia("9001", date(2026, 9, 11)) is None
    assert cliente.post(f"/cambios-turno/{pedido}/resolver", headers=RRHH, json={"aprobar": True}).status_code == 200
    # Anular uno aprobado de un día pasado también toca el cronograma: sólo RRHH.
    assert cliente.post(f"/cambios-turno/{pedido}/anular", headers=SUPERVISOR, json={"motivo": "x"}).status_code == 403
    assert cliente.post(f"/cambios-turno/{pedido}/anular", headers=RRHH, json={"motivo": "x"}).status_code == 200


def test_motivo_de_excepcion_sin_permiso_se_rechaza_siempre_y_tope_se_revisa_al_aprobar(tmp_path):
    _, s, _ = armar(tmp_path)
    base = {"desde_original": time(6), "hasta_original": time(14)}
    # Aunque no llegue al tope, quien no puede exceptuar no deja motivo de excepción.
    with pytest.raises(PermissionError):
        s.pedir_cambio("9001", date(2026, 9, 15), time(14), time(22), "x", "sup", excepcion_motivo="Truco", **base)
    primero = s.pedir_cambio("9001", date(2026, 9, 15), time(14), time(22), "x", "sup", **base)
    # RRHH carga un segundo pedido como excepción (tope 1).
    segundo = s.pedir_cambio("9001", date(2026, 9, 16), time(14), time(22), "x", "rrhh",
                             excepcion_motivo="Autorizado", puede_exceptuar=True, **base)
    s.resolver_cambio(primero.id, True, "sup")
    # Al aprobar el segundo ya hay uno aprobado: el supervisor no puede, aunque el pedido traiga excepción.
    with pytest.raises(PermissionError):
        s.resolver_cambio(segundo.id, True, "sup")
    with pytest.raises(PermissionError):
        s.resolver_cambio(segundo.id, True, "sup", excepcion_motivo="Igual", puede_exceptuar=False)
    aprobado = s.resolver_cambio(segundo.id, True, "rrhh", puede_exceptuar=True)
    assert aprobado.estado is EstadoCambioTurno.APROBADO and aprobado.excepcion_por == "rrhh"
    # Un pedido sin excepción que al aprobar ya pasa el tope exige motivo a RRHH.
    s.guardar_parametros(3, None, ["Médico"], ["Otro"], True, "admin")
    tercero = s.pedir_cambio("9001", date(2026, 9, 17), time(14), time(22), "x", "sup", **base)
    s.guardar_parametros(1, None, ["Médico"], ["Otro"], True, "admin")
    with pytest.raises(ValueError, match="motivo de la excepción"):
        s.resolver_cambio(tercero.id, True, "rrhh", puede_exceptuar=True)


def _con_identidad_real(app, perfil):
    from suite_juviar.plataforma.identidad.api.dependencias import (
        PERMISOS_POR_PERFIL,
        resolver_sesion,
    )
    from suite_juviar.plataforma.identidad.domain.sesion import Sesion

    app.dependency_overrides[resolver_sesion] = lambda: Sesion(
        f"{perfil.lower()}@empresa.test", "ENAV", PERMISOS_POR_PERFIL[perfil], identidad_simulada=False)
    return TestClient(app)


def test_con_identidad_real_la_cabecera_de_sector_no_vale_y_el_supervisor_queda_sin_acceso(tmp_path):
    turnos, s, _ = armar(tmp_path)
    turnos.cargar_cronograma("9001", "Bodega", date(2026, 9, 15), time(6), time(14), "sup")
    pedido = {"legajo": "9003", "fecha": "2026-09-15", "desde_original": "06:00", "hasta_original": "14:00",
              "desde_nuevo": "14:00", "hasta_nuevo": "22:00", "motivo": "x"}
    sup = _con_identidad_real(crear_app(turnos, novedades=s), "SUPERVISOR")
    cabecera = {"X-Sector-Simulado": "Fraccionamiento"}
    for respuesta in (
        sup.post("/cambios-turno", headers=cabecera, json=pedido),
        sup.get("/cambios-turno", headers=cabecera),
        sup.get("/personas/9003", headers=cabecera),
        sup.get("/cronogramas", headers=cabecera),
        sup.post("/cronogramas", headers=cabecera, json={
            "legajo": "9003", "sector": "Fraccionamiento", "fecha": "2026-09-20", "desde": "06:00", "hasta": "14:00"}),
    ):
        assert respuesta.status_code == 403 and "no tiene sector asignado" in respuesta.json()["detail"]
    # RRHH no depende del sector: sigue operando con identidad real.
    rrhh = _con_identidad_real(crear_app(turnos, novedades=s), "RRHH")
    assert rrhh.post("/cambios-turno", json=pedido).status_code == 200
    assert rrhh.get("/personas/9003").status_code == 200
    assert rrhh.get("/cronogramas").status_code == 200


# --- Sector de cada usuario (lo asigna el administrador en Usuarios) -----------------------

ADMIN_USUARIOS = {"X-Perfil-Simulado": "SUPERADMIN", "X-Actor-Simulado": "admin@enav.com"}
CLAVE = "clave-larga-ficticia-1"
PEDIDO = {"fecha": "2026-09-15", "desde_original": "06:00", "hasta_original": "14:00",
          "desde_nuevo": "14:00", "hasta_nuevo": "22:00", "motivo": "x"}


@pytest.fixture
def entorno_usuarios(monkeypatch, tmp_path):
    monkeypatch.delenv("SJ_IDENTIDAD_REAL", raising=False)
    usuarios = UsuariosSQLite(tmp_path / "usuarios.sqlite3")
    ingreso = ServicioIngreso(usuarios, frozenset(PERMISOS_POR_PERFIL))
    configurar_ingreso(ingreso)
    turnos, novedades, _ = armar(tmp_path)
    turnos.cargar_cronograma("9001", "Bodega", date(2026, 9, 15), time(6), time(14), "sup")
    app = FastAPI()
    app.include_router(api_ingreso.usuarios)
    app.include_router(crear_router(turnos, "prueba", novedades), prefix="/turnos")
    yield ingreso, app, monkeypatch
    configurar_ingreso(None)


def alta(cliente, email, **extra):
    respuesta = cliente.post("/usuarios", headers=ADMIN_USUARIOS, json={
        "email": email, "nombre": "Supervisor Ficticio", "perfil": "SUPERVISOR", "empresas": ["ENAV"],
        "clave_inicial": CLAVE, **extra})
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()


def ingresar(ingreso, app, email) -> TestClient:
    usuario, _ = ingreso.repositorio.obtener_por_email(email)
    ingreso.repositorio.cambiar_clave(usuario.id, cifrar_clave(CLAVE), debe_cambiar=False)
    token, _ = ingreso.ingresar(email, CLAVE)
    cliente = TestClient(app)
    cliente.cookies.set(COOKIE_SESION, token)
    return cliente


def test_el_administrador_asigna_el_sector_y_se_ve_en_la_lista(entorno_usuarios):
    _, app, _ = entorno_usuarios
    admin = TestClient(app)
    creado = alta(admin, "sup1@enav.com", sector="  Bodega ")
    assert creado["sector"] == "Bodega"
    cambiado = admin.put(f"/usuarios/{creado['id']}", headers=ADMIN_USUARIOS, json={
        "nombre": "Supervisor Ficticio", "perfil": "SUPERVISOR", "empresas": ["ENAV"], "activo": True,
        "sector": "Fraccionamiento"}).json()
    assert cambiado["sector"] == "Fraccionamiento"
    # Si el cambio no trae el sector, no se toca.
    sin_tocar = admin.put(f"/usuarios/{creado['id']}", headers=ADMIN_USUARIOS, json={
        "nombre": "Otro nombre", "perfil": "SUPERVISOR", "empresas": ["ENAV"], "activo": True}).json()
    assert sin_tocar["sector"] == "Fraccionamiento"
    assert [u["sector"] for u in admin.get("/usuarios", headers=ADMIN_USUARIOS).json()] == ["Fraccionamiento"]
    # La lista de sectores para elegir sale de los legajos, no de una lista aparte.
    assert admin.get("/turnos/sectores", headers=ADMIN_USUARIOS).json() == ["Bodega", "Fraccionamiento"]


def test_la_sesion_lleva_el_sector_y_limita_al_supervisor(entorno_usuarios):
    ingreso, app, monkeypatch = entorno_usuarios
    alta(TestClient(app), "sup1@enav.com", sector="Bodega")
    monkeypatch.setenv("SJ_IDENTIDAD_REAL", "1")
    sup = ingresar(ingreso, app, "sup1@enav.com")
    sesion = resolver_sesion(perfil="SUPERADMIN", actor=None, empresa="ENAV", legajo_declarado=None,
                             token=sup.cookies.get(COOKIE_SESION), subida=None, token_subida=None)
    assert sesion.sector == "Bodega" and sesion.identidad_simulada is False
    # Su sector: puede. Otro sector: no lo ve, aunque mande la cabecera de prueba.
    falsa = {"X-Sector-Simulado": "Fraccionamiento"}
    assert sup.post("/turnos/cambios-turno", json={**PEDIDO, "legajo": "9001"}, headers=falsa).status_code == 200
    assert sup.post("/turnos/cambios-turno", json={**PEDIDO, "legajo": "9003"}, headers=falsa).status_code == 404
    assert sup.get("/turnos/personas/9003", headers=falsa).status_code == 404
    assert {c["sector"] for c in sup.get("/turnos/cambios-turno", headers=falsa).json()} == {"Bodega"}
    assert sup.get("/turnos/cronogramas", params={"sector": "Fraccionamiento"}).status_code == 403
    assert [p["legajo"] for p in sup.get("/turnos/cronogramas").json()] == ["9001"]


def test_supervisor_sin_sector_recibe_403(entorno_usuarios):
    ingreso, app, monkeypatch = entorno_usuarios
    alta(TestClient(app), "sup2@enav.com")
    monkeypatch.setenv("SJ_IDENTIDAD_REAL", "1")
    sup = ingresar(ingreso, app, "sup2@enav.com")
    for respuesta in (sup.get("/turnos/cambios-turno", headers={"X-Sector-Simulado": "Bodega"}),
                      sup.post("/turnos/cambios-turno", json={**PEDIDO, "legajo": "9001"}),
                      sup.get("/turnos/cronogramas")):
        assert respuesta.status_code == 403
        assert "pedile al administrador que te lo asigne en Usuarios" in respuesta.json()["detail"]


def test_base_de_usuarios_vieja_se_lee_sin_sector(tmp_path):
    ruta = tmp_path / "usuarios.sqlite3"
    cn = sqlite3.connect(ruta)
    cn.execute("CREATE TABLE usuario (id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, nombre TEXT NOT NULL, "
               "perfil TEXT NOT NULL, empresa TEXT NOT NULL, clave TEXT NOT NULL, activo INTEGER NOT NULL DEFAULT 1, "
               "debe_cambiar_clave INTEGER NOT NULL DEFAULT 1, creado_en TEXT NOT NULL, celular TEXT)")
    cn.execute("INSERT INTO usuario VALUES ('u1','viejo@enav.com','Viejo','RRHH','ENAV','x',1,0,"
               "'2026-11-01T00:00:00',NULL)")
    cn.commit()
    cn.close()
    assert UsuariosSQLite(ruta).listar()[0].sector is None
