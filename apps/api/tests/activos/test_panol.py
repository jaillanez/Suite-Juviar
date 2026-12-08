"""Pañol de Mantenimiento: catálogo, stock por bodega, vales, mínimos con aviso a Compras y kits del
preventivo. Datos ficticios."""

import tempfile
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from suite_juviar.modulos.activos.api.app import crear_router
from suite_juviar.modulos.activos.domain.panol import ParametrosPanol
from suite_juviar.modulos.activos.infrastructure.sqlite import PanolSQLite
from suite_juviar.plataforma.exportar_csv import armar_csv, celda_csv

from .test_preventivo import ADMIN, ENCARGADO, MANTENIMIENTO, USUARIOS, Correo, _Viejo

PANOL = {"X-Perfil-Simulado": "PANOL", "X-Actor-Simulado": "panolero"}
COMPRAS = {"X-Perfil-Simulado": "COMPRAS", "X-Actor-Simulado": "compras"}
RRHH = {"X-Perfil-Simulado": "RRHH", "X-Actor-Simulado": "rrhh"}
USUARIOS_PANOL = [*USUARIOS, {"id": "c1", "nombre": "Compras Uno", "email": "compras@enav.com.ar",
                              "perfil": "COMPRAS", "activo": True}]


def _cliente(correo=None, ruta=None):
    ruta = ruta or str(Path(tempfile.mkdtemp()) / "modulos.sqlite3")
    app = FastAPI()
    router = crear_router("prueba", ruta, enviar_correo=correo or Correo(), listar_usuarios=lambda: USUARIOS_PANOL)
    app.include_router(router, prefix="/activos")
    cliente = TestClient(app)
    cliente.panol = router.panol
    return cliente


def _equipo(c, bodega="chimbas", medidor=None):
    tipo = c.post("/activos/tipos", json={"nombre": "Bombas", "prefijo": "BOM"}, headers=MANTENIMIENTO).json()
    sector = c.post("/activos/sectores", json={"nombre": "Molienda", "bodega": bodega}, headers=MANTENIMIENTO).json()
    datos = {"tipo_id": tipo["id"], "sector_id": sector["id"], "descripcion": "Bomba"}
    if medidor:
        datos.update(usa_horometro=True, medidor=medidor, horas_actuales=0)
    alta = c.post("/activos/equipos", headers=MANTENIMIENTO, json=datos)
    assert alta.status_code == 201, alta.text
    return alta.json(), tipo


def _insumo(c, codigo="SELLO-01", minimo=2, **extra):
    r = c.post("/activos/panol/insumos", headers=PANOL, json={
        "codigo": codigo, "nombre": f"Insumo {codigo}", "unidad": "unidad", "stock_minimo": minimo, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _ingresar(c, insumo, cantidad, precio=None, bodega="chimbas"):
    r = c.post("/activos/panol/ingresos", headers=PANOL, json={
        "bodega": bodega, "remito": "R-0001", "orden_compra": "OC-77",
        "items": [{"insumo_id": insumo["id"], "cantidad": cantidad, "precio_unitario": precio}]})
    assert r.status_code == 201, r.text
    return r.json()


def _stock(c, insumo, bodega="chimbas"):
    fila = next(f for f in c.get("/activos/panol/stock", headers=PANOL).json()["insumos"] if f["id"] == insumo["id"])
    return fila["stock"].get(bodega, 0)


# --- Catálogo ---------------------------------------------------------------------------
def test_catalogo_vacio_alta_edicion_y_baja_logica():
    c = _cliente()
    assert c.get("/activos/panol/insumos", headers=PANOL).json() == []  # no se precarga nada
    assert c.post("/activos/panol/insumos", headers=MANTENIMIENTO, json={
        "codigo": "X1", "nombre": "x", "unidad": "u"}).status_code == 403
    insumo = _insumo(c, "filtro aceite", ubicacion="Estante A")
    assert insumo["codigo"] == "FILTRO-ACEITE" and insumo["ubicacion"] == "Estante A"
    assert c.post("/activos/panol/insumos", headers=PANOL, json={
        "codigo": "FILTRO-ACEITE", "nombre": "Otro", "unidad": "u"}).status_code == 400
    editado = c.put(f"/activos/panol/insumos/{insumo['id']}", headers=PANOL, json={
        "codigo": "FILTRO-ACEITE", "nombre": "Filtro de aceite", "unidad": "unidad", "stock_minimo": 3}).json()
    assert editado["nombre"] == "Filtro de aceite" and editado["stock_minimo"] == 3
    baja = c.delete(f"/activos/panol/insumos/{insumo['id']}", headers=PANOL).json()
    assert baja["activo"] is False
    assert [i["codigo"] for i in c.get("/activos/panol/insumos", headers=MANTENIMIENTO).json()] == ["FILTRO-ACEITE"]
    assert c.get("/activos/panol/insumos?incluir_bajas=false", headers=MANTENIMIENTO).json() == []
    # Dado de baja no se ingresa.
    assert c.post("/activos/panol/ingresos", headers=PANOL, json={
        "bodega": "chimbas", "items": [{"insumo_id": insumo["id"], "cantidad": 1}]}).status_code == 400


def test_permisos_por_perfil():
    c = _cliente()
    insumo = _insumo(c)
    # Compras ve stock y la lista para reponer; no ingresa ni ve vales.
    assert c.get("/activos/panol/stock", headers=COMPRAS).status_code == 200
    assert c.get("/activos/panol/para-reponer", headers=COMPRAS).status_code == 200
    assert c.post("/activos/panol/ingresos", headers=COMPRAS, json={
        "bodega": "chimbas", "items": [{"insumo_id": insumo["id"], "cantidad": 1}]}).status_code == 403
    assert c.get("/activos/panol/vales?estado=pendiente", headers=COMPRAS).status_code == 403
    # Mantenimiento pide pero no gestiona; el pañolero gestiona pero no pide.
    assert c.post("/activos/panol/ajustes", headers=MANTENIMIENTO, json={
        "bodega": "chimbas", "insumo_id": insumo["id"], "contado": 3, "motivo": "x"}).status_code == 403
    assert c.post("/activos/panol/vales", headers=PANOL, json={
        "codigo": "BOM-0001", "items": [{"insumo_id": insumo["id"], "cantidad": 1}]}).status_code == 403
    assert c.get("/activos/panol/movimientos", headers=ENCARGADO).status_code == 200
    assert c.get("/activos/panol/stock", headers=RRHH).status_code == 403


# --- Movimientos y stock ----------------------------------------------------------------
def test_ingreso_ajuste_y_stock_por_bodega_sin_negativos():
    c = _cliente()
    insumo = _insumo(c, minimo=0)
    _ingresar(c, insumo, 10, 150)
    _ingresar(c, insumo, 4, 160, bodega="lavalle")
    assert _stock(c, insumo) == 10 and _stock(c, insumo, "lavalle") == 4
    ajuste = c.post("/activos/panol/ajustes", headers=PANOL, json={
        "bodega": "chimbas", "insumo_id": insumo["id"], "contado": 8, "motivo": "Inventario de diciembre"})
    assert ajuste.status_code == 201 and ajuste.json()["cantidad"] == -2 and ajuste.json()["actor"] == "panolero"
    assert c.post("/activos/panol/ajustes", headers=PANOL, json={
        "bodega": "chimbas", "insumo_id": insumo["id"], "contado": 8, "motivo": "x"}).status_code == 400
    assert c.post("/activos/panol/ajustes", headers=PANOL, json={
        "bodega": "chimbas", "insumo_id": insumo["id"], "contado": -1, "motivo": "x"}).status_code == 400
    assert _stock(c, insumo) == 8
    movimientos = c.get("/activos/panol/movimientos", headers=PANOL).json()
    assert [m["tipo"] for m in movimientos] == ["ajuste", "ingreso", "ingreso"]
    assert movimientos[-1]["remito"] == "R-0001" and movimientos[-1]["orden_compra"] == "OC-77"
    assert all(m["actor"] == "panolero" and m["fecha"] for m in movimientos)
    assert len(c.get("/activos/panol/movimientos?bodega=lavalle", headers=PANOL).json()) == 1
    # CSV con el rango por defecto.
    csv = c.get("/activos/panol/movimientos.csv", headers=PANOL)
    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    assert csv.text.startswith("﻿N.º;") and "Inventario de diciembre" in csv.text and ";-2;" in csv.text


def test_stock_negativo_solo_si_el_parametro_lo_permite():
    c = _cliente()
    equipo, _ = _equipo(c)
    insumo = _insumo(c, minimo=0)
    _ingresar(c, insumo, 1, 100)
    vale = c.post("/activos/panol/vales", headers=MANTENIMIENTO, json={
        "codigo": equipo["codigo"], "items": [{"insumo_id": insumo["id"], "cantidad": 3}]}).json()
    assert vale["sin_stock"] is True and vale["bodega"] == "chimbas"
    sin = c.post(f"/activos/panol/vales/{vale['id']}/entregar", headers=PANOL, json={})
    assert sin.status_code == 400 and "No alcanza el stock" in sin.json()["detail"]
    assert c.put("/activos/parametros-panol", headers=ADMIN, json={
        "permitir_negativo": True, "canal_reposicion": "mail", "destinatarios": [], "kit_modo": "pedido"}
                 ).status_code == 200
    entregado = c.post(f"/activos/panol/vales/{vale['id']}/entregar", headers=PANOL, json={}).json()
    assert entregado["estado"] == "entregado" and _stock(c, insumo) == -2


# --- Vales y costo al equipo ------------------------------------------------------------
def test_vale_para_equipo_entrega_parcial_devolucion_y_gastos():
    c = _cliente()
    equipo, _ = _equipo(c)
    insumo = _insumo(c, minimo=0)
    _ingresar(c, insumo, 5, 100)
    _ingresar(c, insumo, 5, 120)  # el último precio de ingreso es el que vale
    vale = c.post("/activos/panol/vales", headers=MANTENIMIENTO, json={
        "codigo": "bom 1", "items": [{"insumo_id": insumo["id"], "cantidad": 4}], "origen": "celular"}).json()
    assert (vale["vale"], vale["estado"], vale["pedido_por"]) == ("VC-0001", "pendiente", "operario")
    pendientes = c.get("/activos/panol/vales?estado=pendiente", headers=PANOL).json()
    assert [v["vale"] for v in pendientes] == ["VC-0001"] and pendientes[0]["items"][0]["alcanza"] is True
    assert c.post(f"/activos/panol/vales/{vale['id']}/entregar", headers=MANTENIMIENTO, json={}).status_code == 403
    entregado = c.post(f"/activos/panol/vales/{vale['id']}/entregar", headers=PANOL, json={
        "items": [{"insumo_id": insumo["id"], "cantidad": 3}]}).json()
    assert entregado["estado"] == "entregado" and entregado["entregado_por"] == "panolero"
    assert entregado["items"][0]["entregada"] == 3 and entregado["costo"] == 360
    assert _stock(c, insumo) == 7
    # Lo que sobró vuelve al pañol y se descuenta del gasto del equipo.
    assert c.post(f"/activos/panol/vales/{vale['id']}/devolver", headers=PANOL, json={
        "insumo_id": insumo["id"], "cantidad": 5}).status_code == 400
    assert c.post(f"/activos/panol/vales/{vale['id']}/devolver", headers=PANOL, json={
        "insumo_id": insumo["id"], "cantidad": 1, "motivo": "Sobró"}).status_code == 201
    assert _stock(c, insumo) == 8
    gastos = c.get(f"/activos/equipos/{equipo['codigo']}/gastos", headers=MANTENIMIENTO).json()
    assert gastos["repuestos_panol"] == 240 and gastos["total"] == 240
    assert gastos["movimientos"][0]["que"] == "Pañol: VC-0001"
    centro = c.get("/activos/costos/por-centro", headers=MANTENIMIENTO).json()
    assert centro["total"] == 240 and centro["equipos"][0]["repuestos"] == 240
    # Ya entregado no se anula.
    assert c.post(f"/activos/panol/vales/{vale['id']}/anular", headers=PANOL, json={"motivo": "x"}).status_code == 400


def test_anular_vale_solo_quien_lo_pidio_o_el_panol():
    c = _cliente()
    equipo, _ = _equipo(c)
    insumo = _insumo(c)
    vale = c.post("/activos/panol/vales", headers=MANTENIMIENTO, json={
        "codigo": equipo["codigo"], "items": [{"insumo_id": insumo["id"], "cantidad": 1}]}).json()
    otro = {"X-Perfil-Simulado": "MANTENIMIENTO", "X-Actor-Simulado": "otro"}
    assert c.post(f"/activos/panol/vales/{vale['id']}/anular", headers=otro, json={"motivo": "x"}).status_code == 403
    anulado = c.post(f"/activos/panol/vales/{vale['id']}/anular", headers=MANTENIMIENTO, json={"motivo": "No va"})
    assert anulado.json()["estado"] == "anulado"


def test_cierre_de_ot_saca_del_panol_y_suma_al_equipo_y_centro():
    correo = Correo()
    c = _cliente(correo)
    centro = c.post("/activos/centros-costo", json={"codigo": "CC1", "nombre": "Molienda"}, headers=ADMIN).json()
    equipo, _ = _equipo(c)
    c.put(f"/activos/equipos/{equipo['codigo']}", headers=MANTENIMIENTO,
          json={"descripcion": "Bomba", "centro_costo_id": centro["id"]})
    insumo = _insumo(c, minimo=0)
    _ingresar(c, insumo, 10, 50)
    ot = c.post("/activos/ordenes-trabajo", json={"codigo": equipo["codigo"], "pedido": "Cambiar sello"},
                headers=MANTENIMIENTO).json()
    # Vale pedido para la OT antes de cerrarla.
    vale = c.post("/activos/panol/vales", headers=MANTENIMIENTO, json={
        "orden_id": ot["ot"], "items": [{"insumo_id": insumo["id"], "cantidad": 2}]}).json()
    assert vale["ot"] == "OT-0001" and vale["codigo"] == equipo["codigo"]
    c.post(f"/activos/panol/vales/{vale['id']}/entregar", headers=PANOL, json={})
    c.post(f"/activos/ordenes-trabajo/{ot['id']}/aprobar", json={}, headers=ENCARGADO)
    cierre = {"hecho_por": "Juan", "trabajo_realizado": "Cambio de sello", "minutos": 30,
              "repuestos": [{"descripcion": "Junta comprada aparte", "costo": 70}],
              "panol": [{"insumo_id": insumo["id"], "cantidad": 3}]}
    sin_stock = {**cierre, "panol": [{"insumo_id": insumo["id"], "cantidad": 99}]}
    assert c.post(f"/activos/ordenes-trabajo/{ot['id']}/cerrar", json=sin_stock, headers=ENCARGADO
                  ).status_code == 400
    assert c.get(f"/activos/ordenes-trabajo/{ot['id']}", headers=MANTENIMIENTO).json()["estado"] == "aprobada"
    cerrada = c.post(f"/activos/ordenes-trabajo/{ot['id']}/cerrar", json=cierre, headers=ENCARGADO)
    assert cerrada.status_code == 200, cerrada.text
    datos = cerrada.json()
    assert datos["costo_repuestos"] == 70 and datos["costo_panol"] == 250
    assert [v["origen"] for v in datos["vales"]] == ["gestion", "ot"]
    assert _stock(c, insumo) == 5
    gastos = c.get(f"/activos/equipos/{equipo['codigo']}/gastos", headers=MANTENIMIENTO).json()
    assert gastos["repuestos_propios"] == 70 and gastos["repuestos_panol"] == 250
    por_centro = c.get(f"/activos/costos/por-centro?centro_costo={centro['id']}", headers=MANTENIMIENTO).json()
    assert por_centro["centros"][0]["repuestos"] == 320


def test_ot_rechazada_anula_sus_vales_pendientes():
    c = _cliente()
    equipo, _ = _equipo(c)
    insumo = _insumo(c)
    ot = c.post("/activos/ordenes-trabajo", json={"codigo": equipo["codigo"], "pedido": "Ruido"},
                headers=MANTENIMIENTO).json()
    vale = c.post("/activos/panol/vales", headers=MANTENIMIENTO, json={
        "orden_id": ot["id"], "items": [{"insumo_id": insumo["id"], "cantidad": 1}]}).json()
    c.post(f"/activos/ordenes-trabajo/{ot['id']}/rechazar", json={"motivo": "No corresponde"}, headers=ENCARGADO)
    assert c.get(f"/activos/panol/vales/{vale['id']}", headers=PANOL).json()["estado"] == "anulado"
    # Una OT cerrada o rechazada ya no recibe vales.
    assert c.post("/activos/panol/vales", headers=MANTENIMIENTO, json={
        "orden_id": ot["id"], "items": [{"insumo_id": insumo["id"], "cantidad": 1}]}).status_code == 400


# --- Mínimos y aviso a Compras ----------------------------------------------------------
def test_minimo_avisa_a_compras_una_vez_y_aparece_para_reponer():
    correo = Correo()
    c = _cliente(correo)
    equipo, _ = _equipo(c)
    insumo = _insumo(c, minimo=3)
    _ingresar(c, insumo, 5, 10)
    assert correo.enviados == [] and c.get("/activos/panol/para-reponer", headers=COMPRAS).json() == []
    for _ in range(2):
        vale = c.post("/activos/panol/vales", headers=MANTENIMIENTO, json={
            "codigo": equipo["codigo"], "items": [{"insumo_id": insumo["id"], "cantidad": 1}]}).json()
        c.post(f"/activos/panol/vales/{vale['id']}/entregar", headers=PANOL, json={})
    # Llegó a 3 (el mínimo): un solo aviso, por defecto a Compras.
    assert [d for d, _, _ in correo.enviados] == ["compras@enav.com.ar"]
    assert "SELLO-01" in correo.enviados[0][1] and "Chimbas" in correo.enviados[0][1]
    vale = c.post("/activos/panol/vales", headers=MANTENIMIENTO, json={
        "codigo": equipo["codigo"], "items": [{"insumo_id": insumo["id"], "cantidad": 1}]}).json()
    c.post(f"/activos/panol/vales/{vale['id']}/entregar", headers=PANOL, json={})
    assert len(correo.enviados) == 1  # sigue debajo: no repite
    reponer = c.get("/activos/panol/para-reponer", headers=COMPRAS).json()
    assert [(r["codigo"], r["bodega"], r["stock_actual"], r["faltan"], r["consumo_30_dias"]) for r in reponer] == [
        ("SELLO-01", "chimbas", 2, 1, 3)]
    # Repuesto y vuelto a bajar: avisa de nuevo, a quien se eligió en Parámetros.
    c.put("/activos/parametros-panol", headers=ADMIN, json={
        "permitir_negativo": False, "canal_reposicion": "mail", "destinatarios": ["u1"], "kit_modo": "pedido"})
    _ingresar(c, insumo, 5, 10)
    c.post("/activos/panol/ajustes", headers=PANOL, json={
        "bodega": "chimbas", "insumo_id": insumo["id"], "contado": 1, "motivo": "Rotura"})
    assert [d for d, _, _ in correo.enviados] == ["compras@enav.com.ar", "ana@enav.com.ar"]


def test_aviso_que_no_sale_queda_para_reintentar_y_canal_apagado():
    correo = Correo(responde=False)
    c = _cliente(correo)
    insumo = _insumo(c, minimo=5)
    _ingresar(c, insumo, 6)
    c.post("/activos/panol/ajustes", headers=PANOL, json={
        "bodega": "chimbas", "insumo_id": insumo["id"], "contado": 2, "motivo": "Inventario"})
    avisos = c.get("/activos/panol/avisos", headers=PANOL).json()
    assert len(avisos) == 1 and avisos[0]["pendiente"] and avisos[0]["error"]
    c.put("/activos/parametros-panol", headers=ADMIN, json={
        "permitir_negativo": False, "canal_reposicion": "ninguno", "destinatarios": [], "kit_modo": "pedido"})
    _ingresar(c, insumo, 10)
    c.post("/activos/panol/ajustes", headers=PANOL, json={
        "bodega": "chimbas", "insumo_id": insumo["id"], "contado": 1, "motivo": "Inventario"})
    assert len(c.get("/activos/panol/avisos", headers=PANOL).json()) == 1  # apagado: sólo la lista
    assert len(c.get("/activos/panol/para-reponer", headers=PANOL).json()) == 1


# --- Kit del preventivo -----------------------------------------------------------------
def _kit_listo(c, kit_modo="pedido", stock=10):
    equipo, tipo = _equipo(c, medidor="ciclos")
    tarea = c.post("/activos/preventivo/tareas", headers=ENCARGADO, json={
        "tipo_id": tipo["id"], "nombre": "Cambio de sellos", "frecuencia": "ciclos", "cada": 1000})
    assert tarea.status_code == 201, tarea.text
    insumo = _insumo(c, minimo=0)
    if stock:
        _ingresar(c, insumo, stock, 30)
    assert c.put(f"/activos/panol/kits/{tarea.json()['id']}", headers=MANTENIMIENTO, json={
        "items": [{"insumo_id": insumo["id"], "cantidad": 2}]}).status_code == 403
    kit = c.put(f"/activos/panol/kits/{tarea.json()['id']}", headers=ENCARGADO, json={
        "items": [{"insumo_id": insumo["id"], "cantidad": 2}]})
    assert kit.status_code == 200 and kit.json()["items"][0]["codigo"] == "SELLO-01"
    c.put("/activos/parametros-panol", headers=ADMIN, json={
        "permitir_negativo": False, "canal_reposicion": "mail", "destinatarios": [], "kit_modo": kit_modo})
    c.post(f"/activos/equipos/{equipo['codigo']}/horometro", headers=MANTENIMIENTO, json={"horas": 0})
    return equipo, tarea.json(), insumo


def _panol_de(c):
    """El servicio del pañol (lo que corre el proceso de fondo)."""
    return c.panol


def test_kit_del_preventivo_arma_el_pedido_al_llegar_al_porcentaje():
    c = _cliente()
    equipo, tarea, _ = _kit_listo(c)
    panol = _panol_de(c)
    assert panol.revisar_kits() == []  # al 0 % no pasa nada
    c.post(f"/activos/equipos/{equipo['codigo']}/horometro", headers=MANTENIMIENTO, json={"horas": 950})
    armados = panol.revisar_kits()
    assert len(armados) == 1
    pendientes = c.get("/activos/panol/vales?estado=pendiente", headers=PANOL).json()
    assert len(pendientes) == 1 and pendientes[0]["origen"] == "preventivo" and not pendientes[0]["sin_stock"]
    assert pendientes[0]["items"][0]["cantidad"] == 2 and pendientes[0]["tarea_id"] == tarea["id"]
    assert panol.revisar_kits() == []  # una sola vez por ciclo
    assert c.get("/activos/panol/kits", headers=PANOL).json()[tarea["id"]]["items"][0]["cantidad"] == 2


def test_kit_sin_stock_se_marca_y_avisa_y_modo_aviso():
    correo = Correo()
    c = _cliente(correo)
    equipo, _, _ = _kit_listo(c, stock=1)
    panol = _panol_de(c)
    c.post(f"/activos/equipos/{equipo['codigo']}/horometro", headers=MANTENIMIENTO, json={"horas": 1200})  # ya vencida
    panol.revisar_kits()
    vale = c.get("/activos/panol/vales?estado=pendiente", headers=PANOL).json()[0]
    assert vale["sin_stock"] is True and vale["items"][0]["sin_stock"] is True
    assert any("Kit sin stock" in asunto for _, asunto, _ in correo.enviados)

    correo2 = Correo()
    c2 = _cliente(correo2)
    equipo2, _, _ = _kit_listo(c2, kit_modo="aviso")
    panol2 = _panol_de(c2)
    c2.post(f"/activos/equipos/{equipo2['codigo']}/horometro", headers=MANTENIMIENTO, json={"horas": 900})
    assert panol2.revisar_kits() == ["aviso"]
    assert c2.get("/activos/panol/vales?estado=pendiente", headers=PANOL).json() == []
    assert any("Preparar el kit" in asunto for _, asunto, _ in correo2.enviados)


# --- Varios -----------------------------------------------------------------------------
def test_parametros_guardados_antes_siguen_cargando(tmp_path):
    repo = PanolSQLite(tmp_path / "m.sqlite3")
    p = ParametrosPanol(True, "ninguno", (), "aviso", "admin", datetime.now(UTC))
    repo.parametros["panol"] = _Viejo(ParametrosPanol, [p.permitir_negativo, p.canal_reposicion])
    leido = repo.parametros["panol"]
    assert leido.permitir_negativo is True and leido.kit_modo == "pedido"


def test_csv_neutraliza_formulas_y_deja_numeros():
    assert celda_csv("=SUMA(A1)") == "'=SUMA(A1)" and celda_csv("@x") == "'@x" and celda_csv("+1x") == "'+1x"
    assert celda_csv("-2") == "-2" and celda_csv("-1.250,5") == "-1.250,5" and celda_csv("a\nb") == "a b"
    assert armar_csv(["A"], [["-cmd"]]).splitlines()[1] == "'-cmd"


def test_parametros_panol_solo_admin_y_destinatarios_validos():
    c = _cliente()
    assert c.get("/activos/parametros-panol", headers=PANOL).status_code == 403
    vista = c.get("/activos/parametros-panol", headers=ADMIN).json()
    assert vista["permitir_negativo"] is False and vista["kit_modo"] == "pedido" and vista["compras"] == ["Compras Uno"]
    assert c.put("/activos/parametros-panol", headers=ADMIN, json={
        "permitir_negativo": False, "canal_reposicion": "mail", "destinatarios": ["nadie"], "kit_modo": "pedido"}
                 ).status_code == 400
