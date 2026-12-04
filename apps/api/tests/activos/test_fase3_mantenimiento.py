"""Fase 3 de Mantenimiento: centros de costos, Orden de Compra en la OTT y órdenes de trabajo internas (OT).
Datos ficticios."""

import tempfile
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from suite_juviar.modulos.activos.api.app import crear_router
from suite_juviar.modulos.activos.domain.costos import ParametrosCostos
from suite_juviar.modulos.activos.domain.modelos import Activo, Reparacion
from suite_juviar.modulos.activos.domain.ordenes import numero_ot, texto_ot
from suite_juviar.modulos.activos.infrastructure.sqlite import ActivosSQLite, CostosSQLite

from .test_preventivo import ADMIN, ENCARGADO, MANTENIMIENTO, USUARIOS, Correo, _Viejo

COMPRAS = {"X-Perfil-Simulado": "COMPRAS", "X-Actor-Simulado": "compras"}
RRHH = {"X-Perfil-Simulado": "RRHH", "X-Actor-Simulado": "rrhh"}
JEFE_CELULAR = "5490000000001"


class PuertaFalsa:
    """La base de la fila: sólo lo que usan las OT."""

    def __init__(self):
        self.avisos: list[tuple[str, int, str, list[str]]] = []

    def tomar_trabajos(self):
        return []

    def confirmar_trabajos(self, ids):
        return None

    def tomar_mensajes(self):
        return []

    def confirmar_mensajes(self, ids):
        return None

    def salidas(self, ids):
        return {}

    def personal_mantenimiento(self):
        return [{"telefono": JEFE_CELULAR, "nombre": "Jefe de prueba", "bodega": "chimbas"}]

    def encolar_aviso_ot(self, telefono, numero, texto, parametros):
        self.avisos.append((telefono, numero, texto, parametros))
        return True


def _cliente(correo=None, puerta=None, ruta=None):
    ruta = ruta or str(Path(tempfile.mkdtemp()) / "modulos.sqlite3")
    app = FastAPI()
    app.include_router(crear_router("prueba", ruta, enviar_correo=correo or Correo(), puerta=puerta,
                                    listar_usuarios=lambda: USUARIOS), prefix="/activos")
    return TestClient(app)


def _equipo(c, centro_id=""):
    tipo = c.post("/activos/tipos", json={"nombre": "Bombas", "prefijo": "BOM"}, headers=MANTENIMIENTO).json()
    sector = c.post("/activos/sectores", json={"nombre": "Molienda", "bodega": "chimbas"},
                    headers=MANTENIMIENTO).json()
    alta = c.post("/activos/equipos", headers=MANTENIMIENTO, json={
        "tipo_id": tipo["id"], "sector_id": sector["id"], "descripcion": "Bomba", "centro_costo_id": centro_id})
    assert alta.status_code == 201, alta.text
    return alta.json(), sector


# --- Lo guardado antes sigue cargando -------------------------------------------------------
def test_equipos_reparaciones_y_parametros_guardados_antes_siguen_cargando(tmp_path):
    repo = ActivosSQLite(tmp_path / "m.sqlite3")
    activo = Activo("BOM-0001", "t", "Bomba", "s", alta_en=datetime.now(UTC))
    repo.activos["BOM-0001"] = _Viejo(Activo, [getattr(activo, f.name) for f in fields(Activo)][:-1])
    assert repo.activos["BOM-0001"].centro_costo_id == ""
    reparacion = Reparacion("r1", "BOM-0001", "Taller", "Sello", datetime.now(UTC), "op", numero=1)
    repo.reparaciones["r1"] = _Viejo(Reparacion, [getattr(reparacion, f.name) for f in fields(Reparacion)][:-4])
    leida = repo.reparaciones["r1"]
    assert (leida.oc_numero, leida.oc_importe, leida.tiene_oc) == ("", None, False)
    costos = CostosSQLite(tmp_path / "m.sqlite3")
    p = ParametrosCostos()
    costos.parametros["costos"] = _Viejo(ParametrosCostos, [getattr(p, f.name) for f in fields(p)][:-1])
    assert costos.parametros["costos"].porcentaje_diferencia_oc == 10


# --- 1. Centros de costos ------------------------------------------------------------------
def test_centros_de_costos_en_parametros_con_baja_logica():
    c = _cliente()
    assert c.post("/activos/centros-costo", json={"codigo": "CC1", "nombre": "Uno"}, headers=MANTENIMIENTO
                  ).status_code == 403
    uno = c.post("/activos/centros-costo", json={"codigo": "cc1", "nombre": "Molienda"}, headers=ADMIN).json()
    assert uno["codigo"] == "CC1" and uno["activo"]
    assert c.post("/activos/centros-costo", json={"codigo": "CC1", "nombre": "Otro"}, headers=ADMIN).status_code == 400
    editado = c.put(f"/activos/centros-costo/{uno['id']}", json={"codigo": "CC1", "nombre": "Molienda y prensa"},
                    headers=ADMIN).json()
    assert editado["nombre"] == "Molienda y prensa"
    equipo, _ = _equipo(c, uno["id"])
    assert equipo["centro_costo"] == "CC1 · Molienda y prensa"
    baja = c.delete(f"/activos/centros-costo/{uno['id']}", headers=ADMIN).json()
    assert baja["activo"] is False
    # Sigue en la lista (marcado de baja) y el equipo lo sigue mostrando.
    lista = c.get("/activos/centros-costo", headers=MANTENIMIENTO).json()
    assert [x["codigo"] for x in lista] == ["CC1"] and lista[0]["activo"] is False
    assert c.get("/activos/centros-costo?incluir_bajas=false", headers=MANTENIMIENTO).json() == []
    ficha = c.get(f"/activos/equipos/{equipo['codigo']}", headers=MANTENIMIENTO).json()
    assert ficha["centro_costo"] == "CC1 · Molienda y prensa" and ficha["centro_costo_activo"] is False
    # Editar otros datos no choca con el centro dado de baja; elegirlo para otro equipo, sí.
    assert c.put(f"/activos/equipos/{equipo['codigo']}", json={"descripcion": "Bomba 2"},
                 headers=MANTENIMIENTO).status_code == 200
    dos = c.post("/activos/centros-costo", json={"codigo": "CC2", "nombre": "Fraccionamiento"}, headers=ADMIN).json()
    assert c.put(f"/activos/equipos/{equipo['codigo']}", json={"descripcion": "Bomba", "centro_costo_id": dos["id"]},
                 headers=MANTENIMIENTO).json()["centro_costo"] == "CC2 · Fraccionamiento"
    assert c.put(f"/activos/equipos/{equipo['codigo']}", json={"descripcion": "Bomba", "centro_costo_id": uno["id"]},
                 headers=MANTENIMIENTO).status_code == 400


def test_listado_y_gastos_por_centro_de_costos():
    c = _cliente()
    cc = c.post("/activos/centros-costo", json={"codigo": "CC1", "nombre": "Molienda"}, headers=ADMIN).json()
    con, sector = _equipo(c, cc["id"])
    tipo_id = con["tipo_id"]
    sin = c.post("/activos/equipos", headers=MANTENIMIENTO, json={
        "tipo_id": tipo_id, "sector_id": sector["id"], "descripcion": "Bomba sin centro"}).json()
    assert [e["codigo"] for e in c.get(f"/activos/equipos?centro_costo={cc['id']}", headers=MANTENIMIENTO).json()
            ] == [con["codigo"]]
    assert [e["codigo"] for e in c.get("/activos/equipos?centro_costo=sin", headers=MANTENIMIENTO).json()
            ] == [sin["codigo"]]
    for equipo, costo in ((con, 1000), (sin, 300)):
        c.post(f"/activos/equipos/{equipo['codigo']}/taller", json={"taller": "Taller", "motivo": "Sello"},
               headers=MANTENIMIENTO)
        c.post(f"/activos/equipos/{equipo['codigo']}/regreso", headers=MANTENIMIENTO, json={
            "costo": costo, "sector_id": sector["id"], "empresa": "ENAV",
            "repuestos": [{"descripcion": "Sello", "costo": 50}]})
    gastos = c.get("/activos/costos/por-centro", headers=MANTENIMIENTO).json()
    assert gastos["desde"].endswith("-01")  # sin fechas: del 1.º del mes a hoy
    assert [(t["centro_costo"], t["total"]) for t in gastos["centros"]] == [
        ("CC1 · Molienda", 1050), ("Sin centro de costos", 350)]
    assert gastos["total"] == 1400
    solo = c.get(f"/activos/costos/por-centro?centro_costo={cc['id']}", headers=MANTENIMIENTO).json()
    assert [e["codigo"] for e in solo["equipos"]] == [con["codigo"]]
    viejo = c.get("/activos/costos/por-centro?desde=2020-01-01&hasta=2020-01-31", headers=MANTENIMIENTO).json()
    assert viejo["centros"] == [] and viejo["total"] == 0
    assert c.get("/activos/costos/por-centro?desde=2026-02-01&hasta=2026-01-01",
                 headers=MANTENIMIENTO).status_code == 400


# --- 2. Orden de Compra en la OTT ---------------------------------------------------------
def test_oc_en_la_ott_por_permiso_y_aviso_de_diferencia():
    c = _cliente()
    equipo, sector = _equipo(c)
    ott = c.post(f"/activos/equipos/{equipo['codigo']}/taller", json={"taller": "Taller", "motivo": "Sello"},
                 headers=MANTENIMIENTO).json()
    assert ott["tiene_oc"] is False
    sin_oc = c.get("/activos/ordenes-taller?sin_oc=true", headers=COMPRAS).json()
    assert [o["ott"] for o in sin_oc] == ["OTT-0001"]
    assert c.put(f"/activos/reparaciones/{ott['id']}/oc", json={"numero": "1", "importe": 1},
                 headers=RRHH).status_code == 403
    # Compras entra sólo a las OTT, no al resto de Mantenimiento.
    assert c.get("/activos/equipos", headers=COMPRAS).status_code == 403
    con_oc = c.put(f"/activos/reparaciones/{ott['id']}/oc", json={"numero": "oc-4500123", "importe": 1000},
                   headers=COMPRAS).json()
    assert con_oc["tiene_oc"] and con_oc["oc_numero"] == "OC-4500123" and con_oc["oc_por"] == "compras"
    assert c.get("/activos/ordenes-taller?sin_oc=true", headers=MANTENIMIENTO).json() == []
    # Vuelve con un costo 15 % arriba de la OC: avisa (por defecto, desde el 10 %).
    regreso = c.post(f"/activos/equipos/{equipo['codigo']}/regreso", headers=MANTENIMIENTO, json={
        "costo": 1150, "sector_id": sector["id"], "empresa": "ENAV"}).json()
    assert regreso["oc_aviso"] and "15 % más" in regreso["oc_aviso_texto"]
    c.put("/activos/parametros-costos", json={"costo_hora": None, "aviso_reemplazo": True,
                                              "porcentaje_reemplazo": 60, "porcentaje_diferencia_oc": 20},
          headers=ADMIN)
    assert c.get("/activos/parametros-costos", headers=MANTENIMIENTO).json()["porcentaje_diferencia_oc"] == 20
    fila = c.get("/activos/ordenes-taller", headers=MANTENIMIENTO).json()[0]
    assert fila["oc_aviso"] is False and fila["porcentaje_oc"] == 20
    # Guardar los costos sin mandar el porcentaje de la OC no lo pisa.
    c.put("/activos/parametros-costos", json={"costo_hora": None, "aviso_reemplazo": True,
                                              "porcentaje_reemplazo": 60}, headers=ADMIN)
    assert c.get("/activos/parametros-costos", headers=MANTENIMIENTO).json()["porcentaje_diferencia_oc"] == 20


# --- 3. Órdenes de trabajo internas ---------------------------------------------------------
def test_numero_de_ot():
    assert texto_ot(12) == "OT-0012" and numero_ot("ot 12") == 12 and numero_ot("OTT-0012") is None


def test_circuito_de_la_ot_con_aprobacion_del_jefe_y_gastos_al_cerrar():
    correo = Correo()
    c = _cliente(correo)
    equipo, _ = _equipo(c)
    pedida = c.post("/activos/ordenes-trabajo", json={"codigo": "bom 1", "pedido": "Pierde aceite por el sello",
                                                       "origen": "celular"}, headers=MANTENIMIENTO)
    assert pedida.status_code == 201, pedida.text
    ot = pedida.json()
    assert (ot["ot"], ot["estado"], ot["origen"], ot["pedida_por"]) == ("OT-0001", "pedida", "celular", "operario")
    # Sin nadie elegido, el mail le llega al Encargado de Mantenimiento.
    assert [d for d, _, _ in correo.enviados] == ["ana@enav.com.ar"] and "OT-0001" in correo.enviados[0][1]
    assert ot["aviso"].startswith("Aviso por mail")
    # El operario no aprueba ni cierra; tampoco puede empezar sin aprobación.
    assert c.post(f"/activos/ordenes-trabajo/{ot['id']}/aprobar", json={}, headers=MANTENIMIENTO).status_code == 403
    assert c.post(f"/activos/ordenes-trabajo/{ot['id']}/empezar", headers=MANTENIMIENTO).status_code == 400
    aprobada = c.post(f"/activos/ordenes-trabajo/{ot['id']}/aprobar", json={"asignada_a": "Juan"},
                      headers=ENCARGADO).json()
    assert aprobada["estado"] == "aprobada" and aprobada["aprobada_por"] == "encargado"
    en_curso = c.post(f"/activos/ordenes-trabajo/{ot['id']}/empezar", headers=MANTENIMIENTO).json()
    assert en_curso["estado"] == "en_curso"
    cierre = {"hecho_por": "Juan", "trabajo_realizado": "Cambio de sello", "minutos": 90,
              "repuestos": [{"descripcion": "Sello mecánico", "costo": 2500}]}
    assert c.post(f"/activos/ordenes-trabajo/{ot['id']}/cerrar", json=cierre, headers=MANTENIMIENTO
                  ).status_code == 403
    cerrada = c.post(f"/activos/ordenes-trabajo/{ot['id']}/cerrar", json=cierre, headers=ENCARGADO).json()
    assert cerrada["estado"] == "cerrada" and cerrada["minutos"] == 90 and cerrada["costo_repuestos"] == 2500
    # Suma al historial de gastos del equipo como trabajo hecho en planta.
    gastos = c.get(f"/activos/equipos/{equipo['codigo']}/gastos", headers=MANTENIMIENTO).json()
    assert gastos["repuestos_propios"] == 2500 and gastos["minutos"] == 90
    assert gastos["movimientos"][0]["que"].startswith("OT-0001")
    assert c.post(f"/activos/ordenes-trabajo/{ot['id']}/rechazar", json={"motivo": "x"},
                  headers=ENCARGADO).status_code == 400
    # Listados: las abiertas sin mirar fechas; por número.
    assert c.get("/activos/ordenes-trabajo?estado=abiertas", headers=MANTENIMIENTO).json() == []
    assert c.get("/activos/ordenes-trabajo?estado=cerrada", headers=MANTENIMIENTO).json()[0]["ot"] == "OT-0001"
    assert c.get("/activos/ordenes-trabajo/OT-1", headers=MANTENIMIENTO).json()["id"] == ot["id"]


def test_ot_rechazada_con_motivo_y_correlativo():
    c = _cliente()
    _equipo(c)
    uno = c.post("/activos/ordenes-trabajo", json={"codigo": "BOM-0001", "pedido": "Ruido"}, headers=MANTENIMIENTO
                 ).json()
    dos = c.post("/activos/ordenes-trabajo", json={"codigo": "BOM-0001", "pedido": "Pintar"}, headers=MANTENIMIENTO
                 ).json()
    assert (uno["ot"], dos["ot"]) == ("OT-0001", "OT-0002")
    assert c.post(f"/activos/ordenes-trabajo/{uno['id']}/rechazar", json={"motivo": " "},
                  headers=ENCARGADO).status_code == 400
    rechazada = c.post(f"/activos/ordenes-trabajo/{uno['id']}/rechazar", json={"motivo": "Ya se arregló"},
                       headers=ENCARGADO).json()
    assert rechazada["estado"] == "rechazada" and rechazada["rechazo_motivo"] == "Ya se arregló"
    abiertas = c.get("/activos/ordenes-trabajo?estado=abiertas", headers=MANTENIMIENTO).json()
    assert [o["ot"] for o in abiertas] == ["OT-0002"]


def test_aviso_de_ot_por_whatsapp_o_apagado_segun_parametros():
    puerta, correo = PuertaFalsa(), Correo()
    c = _cliente(correo, puerta)
    _equipo(c)
    assert c.get("/activos/parametros-ordenes", headers=ADMIN).json()["canal"] == "mail"
    assert c.get("/activos/parametros-ordenes/celulares", headers=ADMIN).json()[0]["telefono"] == JEFE_CELULAR
    assert c.put("/activos/parametros-ordenes", json={"canal": "whatsapp", "telefonos": []},
                 headers=ADMIN).status_code == 400
    assert c.put("/activos/parametros-ordenes", json={"canal": "whatsapp", "telefonos": ["5490000000999"]},
                 headers=ADMIN).status_code == 400
    assert c.put("/activos/parametros-ordenes", json={"canal": "whatsapp", "telefonos": [JEFE_CELULAR]},
                 headers=MANTENIMIENTO).status_code == 403
    c.put("/activos/parametros-ordenes", json={"canal": "whatsapp", "telefonos": [JEFE_CELULAR]}, headers=ADMIN)
    ot = c.post("/activos/ordenes-trabajo", json={"codigo": "BOM-0001", "pedido": "Ruido"}, headers=MANTENIMIENTO
                ).json()
    assert ot["aviso"].startswith("Aviso por WhatsApp") and correo.enviados == []
    telefono, numero, _, parametros = puerta.avisos[0]
    assert (telefono, numero, parametros[0], parametros[2]) == (JEFE_CELULAR, 1, "OT-0001", "Ruido")
    c.put("/activos/parametros-ordenes", json={"canal": "ninguno"}, headers=ADMIN)
    otra = c.post("/activos/ordenes-trabajo", json={"codigo": "BOM-0001", "pedido": "Pintar"},
                  headers=MANTENIMIENTO).json()
    assert otra["aviso"].startswith("Sin aviso") and len(puerta.avisos) == 1


def test_la_ot_queda_pedida_aunque_el_aviso_no_salga():
    c = _cliente(Correo(responde=False))
    _equipo(c)
    ot = c.post("/activos/ordenes-trabajo", json={"codigo": "BOM-0001", "pedido": "Ruido"}, headers=MANTENIMIENTO)
    assert ot.status_code == 201 and ot.json()["aviso"].startswith("No salió el aviso")
