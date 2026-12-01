import tempfile
from dataclasses import fields
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from suite_juviar.modulos.activos.api.app import crear_router
from suite_juviar.modulos.activos.application.preventivo import GestionarPreventivo
from suite_juviar.modulos.activos.application.servicios import GestionarActivos, fecha_local
from suite_juviar.modulos.activos.domain.modelos import (
    Activo,
    EstadoActivo,
    Reparacion,
    RepuestoCambiado,
)
from suite_juviar.modulos.activos.domain.preventivo import (
    EstadoVencimiento,
    Frecuencia,
    ParametrosPreventivo,
    calcular_por_horas,
    estado_por_fecha,
    proximo_por_dias,
    proximo_por_vendimia,
    ritmo_horas,
)
from suite_juviar.modulos.activos.infrastructure.sqlite import ActivosSQLite, PreventivoSQLite

MANTENIMIENTO = {"X-Perfil-Simulado": "MANTENIMIENTO", "X-Actor-Simulado": "operario"}
ENCARGADO = {"X-Perfil-Simulado": "ENCARGADO_MANTENIMIENTO", "X-Actor-Simulado": "encargado"}
ADMIN = {"X-Perfil-Simulado": "SUPERADMIN", "X-Actor-Simulado": "admin"}
USUARIOS = [
    {"id": "u1", "nombre": "Ana Encargada", "email": "ana@enav.com.ar", "perfil": "ENCARGADO_MANTENIMIENTO",
     "activo": True},
    {"id": "u2", "nombre": "Beto Baja", "email": "beto@enav.com.ar", "perfil": "MANTENIMIENTO", "activo": False},
    {"id": "u3", "nombre": "Sin Mail", "email": "", "perfil": "MANTENIMIENTO", "activo": True},
]


class Correo:
    def __init__(self, responde=True):
        self.enviados: list[tuple[str, str, str]] = []
        self.responde = responde

    def __call__(self, destino, asunto, cuerpo):
        self.enviados.append((destino, asunto, cuerpo))
        return self.responde


class Reloj:
    def __init__(self, momento: datetime):
        self.momento = momento

    def __call__(self) -> datetime:
        return self.momento


def _local(anio, mes, dia, hora=10) -> datetime:
    """Hora de San Juan (UTC−3) pasada a UTC."""
    return datetime(anio, mes, dia, hora, tzinfo=UTC) + timedelta(hours=3)


# --- Dominio -----------------------------------------------------------------
def test_vencimiento_por_dias_cuenta_desde_la_ultima_o_desde_la_instalacion():
    assert proximo_por_dias(None, date(2026, 1, 10), 30) == date(2026, 2, 9)
    assert proximo_por_dias(date(2026, 3, 1), date(2026, 1, 10), 7) == date(2026, 3, 8)


def test_estados_vencida_este_mes_y_al_dia():
    hoy = date(2026, 11, 10)
    assert estado_por_fecha(date(2026, 11, 9), hoy) is EstadoVencimiento.VENCIDA
    assert estado_por_fecha(date(2026, 11, 10), hoy) is EstadoVencimiento.ESTE_MES
    assert estado_por_fecha(date(2026, 11, 30), hoy) is EstadoVencimiento.ESTE_MES
    assert estado_por_fecha(date(2026, 12, 1), hoy) is EstadoVencimiento.AL_DIA


def test_antes_de_vendimia_una_vez_por_anio():
    # Nunca se hizo: la primera vendimia desde la instalación.
    assert proximo_por_vendimia(None, date(2026, 3, 1), 1, 15) == date(2027, 1, 15)
    assert proximo_por_vendimia(None, date(2027, 1, 15), 1, 15) == date(2027, 1, 15)
    # Hecho en diciembre: cubre la vendimia de enero; la próxima es la del año siguiente.
    assert proximo_por_vendimia(date(2026, 12, 20), date(2020, 1, 1), 1, 15) == date(2028, 1, 15)
    # Hecho unos días tarde: igual cuenta para esa vendimia.
    assert proximo_por_vendimia(date(2027, 1, 20), date(2020, 1, 1), 1, 15) == date(2028, 1, 15)
    # Hecho en junio: ya es preparación para la vendimia siguiente.
    assert proximo_por_vendimia(date(2027, 6, 1), date(2020, 1, 1), 1, 15) == date(2029, 1, 15)
    # Otra fecha de vendimia en Parámetros.
    assert proximo_por_vendimia(None, date(2026, 3, 1), 2, 1) == date(2027, 2, 1)


def test_vencimiento_por_horas():
    hoy = date(2026, 11, 10)
    assert calcular_por_horas(None, 100, 250, None, hoy).estado is EstadoVencimiento.SIN_HORAS
    vencida = calcular_por_horas(1000, 1260, 250, None, hoy)
    assert vencida.estado is EstadoVencimiento.VENCIDA and vencida.horas_restantes == -10
    # Con 10 horas por día y 100 horas por delante vence en 10 días: este mes.
    pronto = calcular_por_horas(1000, 1150, 250, 10, hoy)
    assert pronto.estado is EstadoVencimiento.ESTE_MES and pronto.proximo == date(2026, 11, 20)
    assert calcular_por_horas(1000, 1010, 250, 1, hoy).estado is EstadoVencimiento.AL_DIA
    # Sin saber cuánto se usa: avisa cuando falta menos del 10 %.
    assert calcular_por_horas(1000, 1230, 250, None, hoy).estado is EstadoVencimiento.ESTE_MES
    assert calcular_por_horas(1000, 1100, 250, None, hoy).estado is EstadoVencimiento.AL_DIA
    assert ritmo_horas([(date(2026, 11, 1), 100), (date(2026, 11, 11), 200)]) == 10
    assert ritmo_horas([(date(2026, 11, 1), 100)]) is None


def test_parametros_validan_valores():
    with pytest.raises(ValueError):
        ParametrosPreventivo(vendimia_mes=2, vendimia_dia=30)
    with pytest.raises(ValueError):
        ParametrosPreventivo(dia_resumen=31)
    with pytest.raises(ValueError):
        ParametrosPreventivo(dia_semanal=7)
    assert ParametrosPreventivo().vendimia_dia == 15


class _Viejo:
    """Arma el pickle tal como quedaba guardado antes de agregar campos."""

    def __init__(self, clase, estado):
        self.clase, self.estado = clase, estado

    def __reduce__(self):
        return object.__new__, (self.clase,), self.estado


def test_equipos_y_reparaciones_guardados_antes_siguen_cargando(tmp_path):
    repo = ActivosSQLite(tmp_path / "m.sqlite3")
    viejo = ["BOM-0001", "t", "Bomba", "s", "Marca", "", "", EstadoActivo.EN_PLANTA, datetime.now(UTC), "op",
             "", None, ""]
    assert len(viejo) == 13 < len(fields(Activo))
    repo.activos["BOM-0001"] = _Viejo(Activo, viejo)
    leido = repo.activos["BOM-0001"]
    assert leido.marca == "Marca" and leido.usa_horometro is False and leido.horas_actuales is None
    assert leido.importancia == "" and leido.fecha_instalacion is None

    rep_vieja = ["r1", "BOM-0001", "Taller", "Pierde", datetime.now(UTC), "op", None, None, None, "", None]
    repo.reparaciones["r1"] = _Viejo(Reparacion, rep_vieja)
    assert repo.reparaciones["r1"].repuestos == ()
    # Y se puede seguir usando: se edita y se guarda con los datos nuevos.
    servicio = GestionarActivos(repo)
    editado = servicio.editar("BOM-0001", "op", descripcion="Bomba 2", importancia="alta")
    assert repo.activos["BOM-0001"].importancia == "alta" and editado.descripcion == "Bomba 2"


# --- Servicio ----------------------------------------------------------------
@pytest.fixture
def entorno(tmp_path):
    activos = GestionarActivos(ActivosSQLite(tmp_path / "m.sqlite3"))
    reloj = Reloj(_local(2026, 11, 10))
    correo = Correo()
    dias_taller = {"valor": 10}
    preventivo = GestionarPreventivo(PreventivoSQLite(tmp_path / "m.sqlite3"), activos, lambda: USUARIOS, correo,
                                     reloj, lambda: dias_taller["valor"])
    tipo = activos.guardar_tipo("Bombas", "BOM")
    sector = activos.guardar_sector("Molienda", "chimbas")
    return activos, preventivo, reloj, correo, tipo, sector


def _equipo(activos, tipo, sector, **ficha):
    ficha.setdefault("fecha_instalacion", date(2026, 10, 1))
    return activos.dar_de_alta(tipo.id, "Bomba centrífuga", sector.id, "op", **ficha)


def test_vencimientos_por_dias_y_registro(entorno):
    activos, preventivo, _, _, tipo, sector = entorno
    equipo = _equipo(activos, tipo, sector)
    tarea = preventivo.guardar_tarea(tipo.id, "Revisión", "dias", 30, ["Sello", "Ruidos"], "enc")
    (fila,) = preventivo.vencimientos()
    assert fila["proximo"] == date(2026, 10, 31) and fila["estado"] == "VENCIDA"

    hecho = preventivo.registrar(equipo.codigo, tarea.id, date(2026, 11, 5), "Juan", "op", minutos=40,
                                 pasos_hechos=["Sello"],
                                 repuestos=[RepuestoCambiado("Sello mecánico", 1, 15000)])
    assert hecho.costo_repuestos == 15000
    (fila,) = preventivo.vencimientos()
    assert fila["ultima"] == date(2026, 11, 5) and fila["proximo"] == date(2026, 12, 5)
    assert fila["estado"] == "AL_DIA"
    with pytest.raises(ValueError, match="posterior a hoy"):
        preventivo.registrar(equipo.codigo, tarea.id, date(2026, 11, 11), "Juan", "op")
    with pytest.raises(ValueError, match="pasos"):
        preventivo.registrar(equipo.codigo, tarea.id, date(2026, 11, 5), "Juan", "op", pasos_hechos=["Otro"])
    otro = preventivo.registrar(equipo.codigo, None, date(2026, 11, 6), "Juan", "op", otro="Cambio de manguera")
    assert otro.tarea_nombre == "Cambio de manguera"
    assert [h["tarea_nombre"] for h in preventivo.plan_equipo(equipo.codigo)["hechos"]] == [
        "Cambio de manguera", "Revisión"]


def test_sin_instalacion_cuenta_desde_el_alta_y_las_bajas_no_figuran(entorno):
    activos, preventivo, _, _, tipo, sector = entorno
    equipo = activos.dar_de_alta(tipo.id, "Bomba", sector.id, "op")
    preventivo.guardar_tarea(tipo.id, "Anual", "dias", 365, [], "enc")
    (fila,) = preventivo.vencimientos(hoy=date(2026, 11, 10))
    assert fila["proximo"] == fecha_local(equipo.alta_en) + timedelta(days=365)
    activos.dar_de_baja(equipo.codigo, "Rota", "op")
    assert preventivo.vencimientos() == []


def test_por_horas_con_horometro(entorno):
    activos, preventivo, _, _, tipo, sector = entorno
    sin_horometro = _equipo(activos, tipo, sector)
    con = _equipo(activos, tipo, sector, usa_horometro=True)
    tarea = preventivo.guardar_tarea(tipo.id, "Service", "horas", 250, [], "enc")
    filas = preventivo.vencimientos()
    assert [f["codigo"] for f in filas] == [con.codigo]  # sin horómetro no le aplica
    assert filas[0]["estado"] == "SIN_HORAS"
    plan = preventivo.plan_equipo(sin_horometro.codigo)["plan"]
    assert plan[0]["aplica"] is False and "horómetro" in plan[0]["motivo"]

    activos.cargar_horas(con.codigo, 1000, "op", momento=_local(2026, 11, 1))
    activos.cargar_horas(con.codigo, 1100, "op", momento=_local(2026, 11, 9))
    (fila,) = preventivo.vencimientos()
    assert fila["proximas_horas"] == 1250 and fila["horas_restantes"] == 150
    assert fila["proximo"] == date(2026, 11, 22) and fila["estado"] == "ESTE_MES"  # 12,5 h por día

    with pytest.raises(ValueError, match="horómetro"):
        preventivo.registrar(con.codigo, tarea.id, date(2026, 11, 10), "Juan", "op")
    preventivo.registrar(con.codigo, tarea.id, date(2026, 11, 10), "Juan", "op", horas=1120)
    assert activos.obtener(con.codigo).horas_actuales == 1120
    assert [x.origen for x in activos.lecturas_de(con.codigo)] == ["ficha", "ficha", "mantenimiento"]
    (fila,) = preventivo.vencimientos()
    assert fila["proximas_horas"] == 1370 and fila["estado"] == "AL_DIA"
    with pytest.raises(ValueError, match="no tiene horómetro"):
        preventivo.registrar(sin_horometro.codigo, None, date(2026, 11, 10), "Juan", "op", otro="x", horas=5)


def test_antes_de_vendimia_usa_la_fecha_de_parametros(entorno):
    activos, preventivo, _, _, tipo, sector = entorno
    equipo = _equipo(activos, tipo, sector)
    tarea = preventivo.guardar_tarea(tipo.id, "Puesta a punto", "vendimia", None, [], "enc")
    assert preventivo.vencimientos()[0]["proximo"] == date(2027, 1, 15)
    preventivo.guardar_parametros("admin", vendimia_mes=2, vendimia_dia=1)
    assert preventivo.vencimientos()[0]["proximo"] == date(2027, 2, 1)
    preventivo.registrar(equipo.codigo, tarea.id, date(2026, 11, 10), "Juan", "op")
    assert preventivo.vencimientos()[0]["proximo"] == date(2028, 2, 1)


def test_ajuste_por_equipo(entorno):
    activos, preventivo, _, _, tipo, sector = entorno
    uno, dos = _equipo(activos, tipo, sector), _equipo(activos, tipo, sector)
    tarea = preventivo.guardar_tarea(tipo.id, "Revisión", "dias", 30, [], "enc")
    preventivo.ajustar(uno.codigo, tarea.id, False, None, None, "enc")
    assert [f["codigo"] for f in preventivo.vencimientos()] == [dos.codigo]
    assert preventivo.plan_equipo(uno.codigo)["plan"][0]["motivo"] == "Desactivada para este equipo"

    preventivo.ajustar(uno.codigo, tarea.id, True, "dias", 60, "enc")
    filas = {f["codigo"]: f for f in preventivo.vencimientos()}
    assert filas[uno.codigo]["proximo"] == date(2026, 11, 30) and filas[uno.codigo]["ajustada"]
    assert filas[uno.codigo]["frecuencia_texto"] == "Cada 60 días"
    assert filas[dos.codigo]["proximo"] == date(2026, 10, 31)
    # Volver a la del tipo borra el ajuste.
    preventivo.ajustar(uno.codigo, tarea.id, True, "dias", 30, "enc")
    assert preventivo.repo.ajustes == {} or len(preventivo.repo.ajustes) == 0
    preventivo.ajustar(uno.codigo, tarea.id, False, None, None, "enc")
    preventivo.eliminar_tarea(tarea.id)
    assert len(preventivo.repo.ajustes) == 0


def test_tareas_no_se_repiten_y_el_plan_de_ejemplo_no_pisa(entorno):
    activos, preventivo, _, _, tipo, _ = entorno
    activos.guardar_tipo("Muebles", "MUE")
    activos.guardar_tipo("Compresores de aire", "CMP")
    propia = preventivo.guardar_tarea(tipo.id, "Revisión semanal de la bomba", "dias", 3, ["Mirar"], "enc")
    with pytest.raises(ValueError, match="ya tiene"):
        preventivo.guardar_tarea(tipo.id, "revisión semanal de la BOMBA", "dias", 3, [], "enc")
    with pytest.raises(ValueError, match="días"):
        preventivo.guardar_tarea(tipo.id, "Otra", "dias", None, [], "enc")

    resultado = preventivo.cargar_ejemplo("enc")
    assert resultado["sin_ejemplo"] == ["Muebles"]
    assert set(resultado["por_tipo"]) == {"Bombas", "Compresores de aire"}
    assert preventivo.repo.tareas[propia.id].cada == 3  # la propia quedó igual
    bombas = preventivo.tareas(tipo.id)
    assert sum(t.nombre == "Revisión semanal de la bomba" for t in bombas) == 1
    assert all(t.ejemplo for t in bombas if t.id != propia.id)
    assert any(t.frecuencia is Frecuencia.VENDIMIA for t in bombas)
    assert preventivo.cargar_ejemplo("enc")["creadas"] == 0
    # Editada deja de ser de ejemplo.
    ejemplo = next(t for t in bombas if t.ejemplo)
    assert not preventivo.guardar_tarea(tipo.id, ejemplo.nombre, "dias", 10, [], "enc", ejemplo.id).ejemplo


def test_resumen_mensual_con_vencidas_taller_y_costos(entorno):
    activos, preventivo, _reloj, _, tipo, sector = entorno
    equipo = _equipo(activos, tipo, sector, importancia="alta")
    tarea = preventivo.guardar_tarea(tipo.id, "Revisión", "dias", 30, [], "enc")
    preventivo.guardar_tarea(tipo.id, "Engrase", "dias", 50, [], "enc")  # 1/10 + 50 = 20/11: este mes
    preventivo.registrar(equipo.codigo, tarea.id, date(2026, 10, 5), "Juan", "op",
                         repuestos=[RepuestoCambiado("Rodamiento", 2, 8000.5)])
    taller = _equipo(activos, tipo, sector)
    activos.enviar_a_taller(taller.codigo, "Taller Pérez", "Pierde", "op")
    asunto, cuerpo = preventivo.armar_resumen("mensual")
    assert asunto == "Resumen de mantenimiento de noviembre 2026"
    assert "VENCIDAS (2)" in cuerpo and "importancia alta" in cuerpo
    assert "VENCEN EN NOVIEMBRE (2)" in cuerpo
    assert "EN TALLER EXTERNO HACE MÁS DE 10 DÍAS (0)" in cuerpo
    assert "Repuestos de mantenimientos en planta: $ 8.000,50" in cuerpo

    asunto, cuerpo = preventivo.armar_resumen("semanal")
    assert "hasta el 17/11/2026" in asunto


def test_envios_automaticos_no_se_repiten(entorno):
    activos, preventivo, reloj, correo, tipo, sector = entorno
    _equipo(activos, tipo, sector)
    preventivo.guardar_tarea(tipo.id, "Revisión", "dias", 30, [], "enc")
    # Sin nadie elegido no sale ni se marca.
    assert preventivo.revisar_envios() == [] and len(preventivo.repo.envios) == 0
    with pytest.raises(ValueError, match="no está activa"):
        preventivo.guardar_parametros("admin", destinatarios=["u2"])
    preventivo.guardar_parametros("admin", destinatarios=["u1"], dia_resumen=10, aviso_semanal=True,
                                  dia_semanal=1, hora_envio=8)
    assert [u["id"] for u in preventivo.usuarios_para_avisos()] == ["u1"]

    reloj.momento = _local(2026, 11, 10, 7)  # antes de la hora de envío
    assert preventivo.revisar_envios() == []
    reloj.momento = _local(2026, 11, 10, 9)  # martes 10: toca el mensual y el semanal
    assert [e.clave for e in preventivo.revisar_envios()] == ["mensual:2026-11", "semanal:2026-W46"]
    assert [d for d, *_ in correo.enviados] == ["ana@enav.com.ar", "ana@enav.com.ar"]
    reloj.momento = _local(2026, 11, 10, 15)
    assert preventivo.revisar_envios() == [] and len(correo.enviados) == 2
    reloj.momento = _local(2026, 11, 16, 9)  # lunes de la semana siguiente: todavía no es martes
    assert preventivo.revisar_envios() == []
    reloj.momento = _local(2026, 11, 18, 9)  # si el servidor estuvo apagado el martes, sale el miércoles
    assert [e.clave for e in preventivo.revisar_envios()] == ["semanal:2026-W47"]
    reloj.momento = _local(2026, 12, 10, 9)
    assert "mensual:2026-12" in [e.clave for e in preventivo.revisar_envios()]

    # Si el correo no está configurado no se marca: se vuelve a intentar.
    correo.responde = False
    reloj.momento = _local(2027, 1, 12, 9)
    assert preventivo.revisar_envios() == []
    assert "mensual:2027-01" not in preventivo.repo.envios
    correo.responde = True
    assert "mensual:2027-01" in [e.clave for e in preventivo.revisar_envios()]


def test_enviar_ahora_es_prueba_y_no_cuenta_como_el_del_mes(entorno):
    _, preventivo, _, correo, _, _ = entorno
    with pytest.raises(ValueError, match="quién recibe"):
        preventivo.enviar_ahora("mensual", "admin")
    preventivo.guardar_parametros("admin", destinatarios=["u1"])
    envio = preventivo.enviar_ahora("mensual", "admin")
    assert envio.prueba and correo.enviados[0][1].startswith("[Prueba]")
    assert [c for c, _ in preventivo.pendientes()] == ["mensual"]


# --- API ---------------------------------------------------------------------
def _cliente(correo=None, ruta=None):
    ruta = ruta or str(Path(tempfile.mkdtemp()) / "modulos.sqlite3")
    app = FastAPI()
    app.include_router(crear_router("prueba", ruta, enviar_correo=correo or Correo(),
                                    listar_usuarios=lambda: USUARIOS), prefix="/activos")
    return TestClient(app)


def _preparar(c):
    tipo = c.post("/activos/tipos", json={"nombre": "Bombas", "prefijo": "BOM"}, headers=MANTENIMIENTO).json()
    sector = c.post("/activos/sectores", json={"nombre": "Molienda", "bodega": "chimbas"},
                    headers=MANTENIMIENTO).json()
    return tipo, sector


def test_api_ficha_ampliada_y_horometro():
    c = _cliente()
    tipo, sector = _preparar(c)
    alta = c.post("/activos/equipos", headers=MANTENIMIENTO, json={
        "tipo_id": tipo["id"], "sector_id": sector["id"], "descripcion": "Bomba", "proveedor": "Rotor SA",
        "fecha_instalacion": "2025-03-01", "garantia_hasta": "2027-03-01", "valor": 1500000,
        "importancia": "alta", "usa_horometro": True, "horas_actuales": 120, "datos_tecnicos": "5,5 kW"})
    assert alta.status_code == 201, alta.text
    codigo = alta.json()["codigo"]
    # Una pantalla vieja que manda sólo los cuatro datos de antes no borra la ficha ampliada.
    assert c.put(f"/activos/equipos/{codigo}", headers=MANTENIMIENTO,
                 json={"descripcion": "Bomba de trasiego", "marca": "X"}).status_code == 200
    ficha = c.get(f"/activos/equipos/{codigo}", headers=MANTENIMIENTO).json()
    assert ficha["descripcion"] == "Bomba de trasiego" and ficha["proveedor"] == "Rotor SA"
    assert ficha["importancia"] == "alta" and ficha["fecha_instalacion"] == "2025-03-01"
    assert ficha["horas_actuales"] == 120 and len(ficha["lecturas_horometro"]) == 1
    assert c.post(f"/activos/equipos/{codigo}/horometro", headers=MANTENIMIENTO,
                  json={"horas": 150}).json()["horas_actuales"] == 150
    lecturas = c.get(f"/activos/equipos/{codigo}", headers=MANTENIMIENTO).json()["lecturas_horometro"]
    assert [x["horas"] for x in lecturas] == [150, 120] and lecturas[0]["actor"] == "operario"
    assert c.put(f"/activos/equipos/{codigo}", headers=MANTENIMIENTO,
                 json={"descripcion": "B", "importancia": "urgente"}).status_code == 422
    assert c.put(f"/activos/equipos/{codigo}", headers=MANTENIMIENTO,
                 json={"descripcion": "B", "fecha_instalacion": "2099-01-01"}).status_code == 400


def test_api_plan_permisos_registro_y_regreso_con_repuestos():
    c = _cliente()
    tipo, sector = _preparar(c)
    codigo = c.post("/activos/equipos", headers=MANTENIMIENTO, json={
        "tipo_id": tipo["id"], "sector_id": sector["id"], "descripcion": "Bomba"}).json()["codigo"]
    # Cada 40 días: el próximo siempre cae el mes que viene (AL_DIA), sea cual sea el día de hoy.
    tarea = {"tipo_id": tipo["id"], "nombre": "Revisión", "frecuencia": "dias", "cada": 40, "pasos": ["Sello"]}
    # El plan lo arma el Encargado; Mantenimiento lo ve y registra lo hecho.
    assert c.post("/activos/preventivo/tareas", json=tarea, headers=MANTENIMIENTO).status_code == 403
    assert c.post("/activos/preventivo/plan-de-ejemplo", headers=MANTENIMIENTO).status_code == 403
    creada = c.post("/activos/preventivo/tareas", json=tarea, headers=ENCARGADO)
    assert creada.status_code == 201 and creada.json()["frecuencia_texto"] == "Cada 40 días"
    assert c.get("/activos/preventivo/tareas", headers=MANTENIMIENTO).json()[0]["tipo"] == "Bombas"
    assert c.post("/activos/preventivo/plan-de-ejemplo", headers=ENCARGADO).json()["creadas"] >= 1

    hecho = c.post("/activos/preventivo/hechos", headers=MANTENIMIENTO, json={
        "codigo": codigo, "tarea_id": creada.json()["id"], "hecho_por": "Juan", "pasos_hechos": ["Sello"],
        "repuestos": [{"descripcion": "Junta", "cantidad": 2, "costo": 500}]})
    assert hecho.status_code == 201, hecho.text
    assert hecho.json()["fecha"] == fecha_local(datetime.now(UTC)).isoformat()  # sin fecha: hoy
    plan = c.get(f"/activos/equipos/{codigo}/preventivo", headers=MANTENIMIENTO).json()
    revision = next(f for f in plan["plan"] if f["tarea"] == "Revisión")
    assert revision["estado"] == "AL_DIA" and len(plan["hechos"]) == 1
    venc = c.get("/activos/preventivo/vencimientos?bodega=lavalle", headers=MANTENIMIENTO).json()
    assert venc == []
    assert c.get("/activos/preventivo/vencimientos?bodega=chimbas", headers=MANTENIMIENTO).json()

    ruta_ajuste = f"/activos/equipos/{codigo}/preventivo/{creada.json()['id']}"
    assert c.put(ruta_ajuste, json={"activa": False}, headers=MANTENIMIENTO).status_code == 403
    assert c.put(ruta_ajuste, json={"activa": True, "frecuencia": "dias", "cada": 14},
                 headers=ENCARGADO).status_code == 200
    plan = c.get(f"/activos/equipos/{codigo}/preventivo", headers=MANTENIMIENTO).json()
    assert next(f for f in plan["plan"] if f["tarea"] == "Revisión")["frecuencia_texto"] == "Cada 14 días"
    assert c.delete(ruta_ajuste, headers=ENCARGADO).status_code == 204

    assert c.post(f"/activos/equipos/{codigo}/taller", headers=MANTENIMIENTO,
                  json={"taller": "Taller Pérez", "motivo": "Pierde"}).status_code == 200
    regreso = c.post(f"/activos/equipos/{codigo}/regreso", headers=MANTENIMIENTO, json={
        "costo": 30000, "trabajo_realizado": "Sello", "sector_id": sector["id"], "empresa": "ENAV",
        "repuestos": [{"descripcion": "Sello mecánico", "cantidad": 1, "costo": 12000}]})
    assert regreso.status_code == 200 and regreso.json()["repuestos"][0]["descripcion"] == "Sello mecánico"
    ficha = c.get(f"/activos/equipos/{codigo}", headers=MANTENIMIENTO).json()
    assert ficha["detalle_reparaciones"][0]["repuestos"][0]["costo"] == 12000


def test_api_parametros_y_enviar_resumen_ahora():
    correo = Correo()
    c = _cliente(correo)
    assert c.get("/activos/parametros-preventivo/usuarios", headers=ENCARGADO).status_code == 403
    usuarios = c.get("/activos/parametros-preventivo/usuarios", headers=ADMIN).json()
    assert [u["email"] for u in usuarios] == ["ana@enav.com.ar"]
    assert c.get("/activos/parametros-preventivo", headers=MANTENIMIENTO).json()["vendimia_dia"] == 15
    datos = {"vendimia_mes": 1, "vendimia_dia": 20, "destinatarios": ["u1"], "dia_resumen": 5,
             "aviso_semanal": True, "dia_semanal": 0, "dias_anticipacion": 10, "hora_envio": 7}
    assert c.put("/activos/parametros-preventivo", json=datos, headers=ENCARGADO).status_code == 403
    guardado = c.put("/activos/parametros-preventivo", json=datos, headers=ADMIN)
    assert guardado.status_code == 200 and guardado.json()["destinatarios"] == ["u1"]
    assert c.put("/activos/parametros-preventivo", headers=ADMIN,
                 json={**datos, "vendimia_mes": 2, "vendimia_dia": 31}).status_code == 400
    enviado = c.post("/activos/parametros-preventivo/enviar-ahora", json={"tipo": "semanal"}, headers=ADMIN)
    assert enviado.status_code == 200 and enviado.json()["prueba"] is True
    assert correo.enviados[0][0] == "ana@enav.com.ar"
    assert len(c.get("/activos/parametros-preventivo/envios", headers=ADMIN).json()) == 1


def test_cada_paso_queda_bien_con_problema_o_sin_hacer(entorno):
    from suite_juviar.modulos.activos.domain.preventivo import PasoResultado

    activos, preventivo, _, _, tipo, sector = entorno
    equipo = _equipo(activos, tipo, sector)
    tarea = preventivo.guardar_tarea(tipo.id, "Revisión", "dias", 30, ["Sello", "Ruidos", "Filtro"], "enc")
    with pytest.raises(ValueError, match="Falta: «Filtro»"):
        preventivo.registrar(equipo.codigo, tarea.id, date(2026, 11, 5), "Juan", "op",
                             pasos_resultado=[PasoResultado("Sello"), PasoResultado("Ruidos")])
    with pytest.raises(ValueError, match="qué problema"):
        PasoResultado("Ruidos", "problema")
    hecho = preventivo.registrar(equipo.codigo, tarea.id, date(2026, 11, 5), "Juan", "op", pasos_resultado=[
        PasoResultado("Filtro", "no_hecho", "No había filtro"), PasoResultado("Sello"),
        PasoResultado("Ruidos", "problema", "Rodamiento con ruido")])
    assert [p.paso for p in hecho.pasos_resultado] == ["Sello", "Ruidos", "Filtro"]  # en el orden de la tarea
    assert hecho.cumplimiento == 33 and hecho.con_problemas
    assert hecho.pasos_hechos == ("Sello", "Ruidos")
    (fila,) = preventivo.hechos()
    assert fila["cumplimiento"] == 33 and fila["con_problemas"] is True
    todo_bien = preventivo.registrar(equipo.codigo, tarea.id, date(2026, 11, 6), "Juan", "op",
                                     pasos_resultado=[PasoResultado(p) for p in tarea.pasos])
    assert todo_bien.cumplimiento == 100 and not todo_bien.con_problemas


def test_quien_lo_hizo_sale_del_personal_de_mantenimiento(tmp_path):
    activos = GestionarActivos(ActivosSQLite(tmp_path / "m.sqlite3"))
    usuarios = [
        {"id": 1, "nombre": "Pérez, Juan", "perfil": "MANTENIMIENTO", "activo": True, "email": ""},
        {"id": 2, "nombre": "Gómez, Ana", "perfil": "ENCARGADO_MANTENIMIENTO", "activo": True, "email": "a@x"},
        {"id": 3, "nombre": "Baja, Luis", "perfil": "MANTENIMIENTO", "activo": False, "email": ""},
        {"id": 4, "nombre": "Ruiz, Eva", "perfil": "ADMINISTRACION", "activo": True, "email": "e@x"},
    ]
    preventivo = GestionarPreventivo(PreventivoSQLite(tmp_path / "m.sqlite3"), activos, lambda: usuarios)
    assert preventivo.personal_mantenimiento() == ["Gómez, Ana", "Pérez, Juan"]
