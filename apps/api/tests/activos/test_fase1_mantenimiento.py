"""Fase 1 de Mantenimiento: OTT, presupuesto y factura de la reparación, y lo invertido en cada equipo.
Datos ficticios."""

import base64
from dataclasses import fields
from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from PIL import Image

from suite_juviar.modulos.activos.application.servicios import GestionarActivos
from suite_juviar.modulos.activos.domain.costos import ParametrosCostos
from suite_juviar.modulos.activos.domain.modelos import (
    AdjuntoReparacion,
    Reparacion,
    numero_ott,
    texto_ott,
    tipo_de_archivo,
)
from suite_juviar.modulos.activos.domain.puertos import MensajeEntrante, Salida
from suite_juviar.modulos.activos.domain.remitos import MensajeWhatsapp
from suite_juviar.modulos.activos.infrastructure.remito_pdf import remito_pdf
from suite_juviar.modulos.activos.infrastructure.sqlite import (
    ActivosSQLite,
    CostosSQLite,
    RemitosSQLite,
)

from .test_preventivo import _Viejo
from .test_remitos import ADMIN, ENCARGADO, cliente, remito


def _foto() -> bytes:
    salida = BytesIO()
    Image.new("RGB", (40, 30), "white").save(salida, "JPEG")
    return salida.getvalue()


PDF = b"%PDF-1.4\n" + b"1 0 obj << /Type /Catalog >> endobj\n" * 10 + b"trailer << >>\n%%EOF\n"


def b64(contenido: bytes) -> str:
    return base64.b64encode(contenido).decode()


def a_taller(c, codigo="BOM-0001", taller="Taller Pérez"):
    return c.post(f"/activos/equipos/{codigo}/taller", json={"taller": taller, "motivo": "Pierde agua"}).json()


# --- B2: orden de taller (OTT) --------------------------------------------------------------
def test_ott_se_escribe_y_se_lee_de_varias_formas():
    assert texto_ott(3) == "OTT-0003" and texto_ott(None) == ""
    for escrito in ("OTT-0003", "ott 3", "OTT3", "ott-003"):
        assert numero_ott(escrito) == 3
    assert numero_ott("BOM-0003") is None and numero_ott("OTT-0") is None


def test_cada_salida_a_taller_lleva_su_ott_correlativa_y_se_busca():
    c, _, bomba, sector = cliente()
    tipo_id = bomba["tipo_id"]
    c.post("/activos/equipos", json={"tipo_id": tipo_id, "descripcion": "Bomba de pileta", "sector_id": sector["id"]})
    primera = a_taller(c)
    segunda = a_taller(c, "BOM-0002")
    assert (primera["ott"], segunda["ott"]) == ("OTT-0001", "OTT-0002")
    ficha = c.get("/activos/equipos/BOM-0002").json()
    assert ficha["detalle_reparaciones"][0]["ott"] == "OTT-0002"
    assert ficha["historial"][0]["detalle"].startswith("OTT-0002 · Taller Pérez")
    # Se encuentra escribiendo la OTT, con o sin ceros.
    assert [e["codigo"] for e in c.get("/activos/equipos", params={"texto": "ott 2"}).json()] == ["BOM-0002"]
    assert c.get("/activos/reparaciones/ott/OTT2").json()["codigo"] == "BOM-0002"
    assert c.get("/activos/reparaciones/ott/OTT-0099").status_code == 404
    # La que vuelve sigue con su número; la siguiente no lo repite.
    c.post("/activos/equipos/BOM-0001/regreso", json={"costo": 100, "sector_id": sector["id"], "empresa": "ENAV"})
    assert a_taller(c)["ott"] == "OTT-0003"


def test_las_reparaciones_guardadas_antes_reciben_su_ott_por_orden_de_salida(tmp_path):
    repo = ActivosSQLite(tmp_path / "m.sqlite3")
    ahora = datetime.now(UTC)
    # Como quedaban guardadas antes: sin número ni papeles.
    repo.reparaciones["b"] = _Viejo(Reparacion, ["b", "BOM-0002", "T", "M", ahora, "op", None, None, None, "",
                                                 None, ()])
    repo.reparaciones["a"] = _Viejo(Reparacion, ["a", "BOM-0001", "T", "M", ahora - timedelta(days=5), "op",
                                                 ahora, "op", 10.0, "", "ENAV", ()])
    assert repo.reparaciones["a"].numero is None and repo.reparaciones["a"].adjuntos == ()
    GestionarActivos(repo)
    assert (repo.reparaciones["a"].ott, repo.reparaciones["b"].ott) == ("OTT-0001", "OTT-0002")
    GestionarActivos(repo)  # no se renumeran
    assert repo.reparaciones["b"].numero == 2


def test_mensajes_y_adjuntos_guardados_antes_siguen_cargando(tmp_path):
    repo = RemitosSQLite(tmp_path / "m.sqlite3")
    viejo = ["m1", "5492640000000", "Pedro", "hola", datetime.now(UTC), None, "", None, "", None]
    assert len(viejo) == len(fields(MensajeWhatsapp)) - 1
    repo.mensajes["m1"] = _Viejo(MensajeWhatsapp, viejo)
    assert repo.mensajes["m1"].reparacion_id is None
    adjunto = AdjuntoReparacion("x", "factura", "application/pdf", "op", datetime.now(UTC))
    assert adjunto.origen == "gestion" and adjunto.monto is None
    costos = CostosSQLite(tmp_path / "m.sqlite3")
    costos.parametros["costos"] = _Viejo(ParametrosCostos, [None])
    assert costos.parametros["costos"].porcentaje_reemplazo == 60


def test_la_ott_sale_en_el_remito_y_se_busca_el_remito_por_ott():
    c, puerta, _, _ = cliente()
    r = remito(c).json()
    assert r["items"][0]["ott"] == ""  # todavía no salió
    c.post(f"/activos/remitos/{r['id']}/firma", json={"modo": "papel"}, headers=ENCARGADO)
    puerta.salieron[r["id"]] = Salida(datetime.now(UTC) - timedelta(minutes=1), "guardia:juan")
    c.get("/activos/remitos")
    visto = c.get(f"/activos/remitos/{r['id']}").json()
    assert visto["items"][0]["ott"] == "OTT-0001" and visto["items"][1]["ott"] == ""
    assert [x["id"] for x in c.get("/activos/remitos", params={"texto": "ott 1"}).json()] == [r["id"]]
    assert c.get("/activos/remitos", params={"texto": "OTT-0002"}).json() == []
    assert len(c.get("/activos/remitos", params={"texto": "amoladora"}).json()) == 1
    assert len(c.get("/activos/remitos", params={"texto": str(r["numero"])}).json()) == 1
    pdf = c.get(f"/activos/remitos/{r['id']}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_pdf_del_remito_con_la_orden_de_taller():
    c, puerta, _, _ = cliente()
    r = remito(c).json()
    c.post(f"/activos/remitos/{r['id']}/firma", json={"modo": "papel"}, headers=ENCARGADO)
    puerta.salieron[r["id"]] = Salida(datetime.now(UTC) - timedelta(minutes=1), "guardia:juan")
    c.get("/activos/remitos")
    guardado = next(iter(puerta.publicados.values()))
    assert remito_pdf(guardado, {"BOM-0001": "OTT-0001"}).startswith(b"%PDF")


# --- C2 y C3: presupuesto y factura de la reparación ----------------------------------------
def test_archivos_que_se_aceptan():
    assert tipo_de_archivo(_foto()) == "image/jpeg"
    assert tipo_de_archivo(PDF) == "application/pdf"
    for malo in (b"", b"hola", b"%PDF-1.4 cortado", PDF[:-10] + b"x" * 3000, b"%PDF-" + b"x" * (11 * 1024 * 1024)):
        with pytest.raises(ValueError):
            tipo_de_archivo(malo)


def test_presupuesto_del_proveedor_en_la_reparacion():
    c, _, _, _ = cliente()
    rep = a_taller(c)
    ruta = f"/activos/reparaciones/{rep['id']}/adjuntos"
    hecho = c.post(ruta, json={"clase": "presupuesto", "contenido_base64": b64(_foto()), "monto": 85000}).json()
    c.post(ruta, json={"clase": "presupuesto", "contenido_base64": b64(PDF), "nombre": "presupuesto.pdf"})
    ficha = c.get("/activos/equipos/BOM-0001").json()["detalle_reparaciones"][0]
    assert [(a["clase"], a["tipo"], a["monto"]) for a in ficha["adjuntos"]] == [
        ("presupuesto", "image/jpeg", 85000), ("presupuesto", "application/pdf", None)]
    archivo = c.get(f"{ruta}/{hecho['adjuntos'][0]['id']}")
    assert archivo.content == _foto() and archivo.headers["content-type"] == "image/jpeg"
    assert c.get(f"{ruta}/otro").status_code == 404
    assert c.post(ruta, json={"clase": "presupuesto", "contenido_base64": b64(b"%PDF-1.4 cortado")}).status_code == 400
    assert c.post(ruta, json={"clase": "presupuesto", "contenido_base64": "no es base64!"}).status_code == 400
    assert c.post(ruta, json={"clase": "otra", "contenido_base64": b64(PDF)}).status_code == 422


def test_factura_al_registrar_el_regreso_desde_el_remito():
    c, puerta, _, sector = cliente()
    r = remito(c, [{"codigo": "BOM-0001"}]).json()
    c.post(f"/activos/remitos/{r['id']}/firma", json={"modo": "papel"}, headers=ENCARGADO)
    puerta.salieron[r["id"]] = Salida(datetime.now(UTC) - timedelta(minutes=1), "guardia:juan")
    c.get("/activos/remitos")
    ruta = f"/activos/remitos/{r['id']}/equipos/BOM-0001/regreso"
    cuerpo = {"costo": 15000, "sector_id": sector["id"], "empresa": "ENAV"}
    # Una factura dañada no deja el regreso a medias.
    roto = c.post(ruta, json={**cuerpo, "factura": {"contenido_base64": b64(b"%PDF-1.4 cortado")}})
    assert roto.status_code == 400 and c.get("/activos/equipos/BOM-0001").json()["estado"] == "EN_TALLER"
    vuelta = c.post(ruta, json={**cuerpo, "factura": {"contenido_base64": b64(PDF), "numero": "0003-00001234",
                                                      "monto": 15000, "nombre": "factura.pdf"}})
    assert vuelta.json()["estado"] == "CERRADO"
    rep = c.get("/activos/equipos/BOM-0001").json()["detalle_reparaciones"][0]
    assert [(a["clase"], a["numero"], a["monto"]) for a in rep["adjuntos"]] == [("factura", "0003-00001234", 15000)]
    # También se puede agregar después (por ejemplo, el remito valorizado).
    otra = c.post(f"/activos/reparaciones/{rep['id']}/adjuntos",
                  json={"clase": "factura", "contenido_base64": b64(_foto())})
    assert otra.status_code == 201 and len(otra.json()["adjuntos"]) == 2


def test_factura_al_registrar_el_regreso_desde_la_ficha_es_opcional():
    c, _, _, sector = cliente()
    a_taller(c)
    vuelta = c.post("/activos/equipos/BOM-0001/regreso", json={
        "costo": 900, "sector_id": sector["id"], "empresa": "JUVIAR",
        "factura": {"contenido_base64": b64(_foto()), "numero": "A-1"}}).json()
    assert vuelta["ott"] == "OTT-0001" and vuelta["adjuntos"][0]["numero"] == "A-1"
    a_taller(c)
    sin = c.post("/activos/equipos/BOM-0001/regreso", json={"costo": 0, "sector_id": sector["id"], "empresa": "ENAV"})
    assert sin.json()["adjuntos"] == []


def test_la_foto_que_llego_por_whatsapp_se_asigna_como_presupuesto():
    c, puerta, _, sector = cliente()
    rep = a_taller(c)
    puerta.entrantes = [MensajeEntrante("w1", "5492644000001", "Pedro", "Presupuesto de Pérez", datetime.now(UTC),
                                        _foto(), "image/jpeg"),
                        MensajeEntrante("w2", "5492644000001", "Pedro", "Sin foto", datetime.now(UTC))]
    mensajes = {m["id"]: m for m in c.get("/activos/mensajes-whatsapp").json()}
    assert mensajes["w1"]["pendiente"]
    assert c.get("/activos/reparaciones").json()[0]["ott"] == "OTT-0001"
    assert c.post("/activos/mensajes-whatsapp/w2/presupuesto", json={"reparacion_id": rep["id"]}).status_code == 400
    assert c.post("/activos/mensajes-whatsapp/w1/presupuesto", json={"reparacion_id": "nada"}).status_code == 404
    hecho = c.post("/activos/mensajes-whatsapp/w1/presupuesto", json={"reparacion_id": rep["id"], "monto": 50000})
    assert hecho.status_code == 204
    m = next(x for x in c.get("/activos/mensajes-whatsapp").json() if x["id"] == "w1")
    assert not m["pendiente"] and m["presupuesto_de"] == "OTT-0001" and m["presupuesto_codigo"] == "BOM-0001"
    adjunto = c.get("/activos/equipos/BOM-0001").json()["detalle_reparaciones"][0]["adjuntos"][0]
    assert (adjunto["clase"], adjunto["origen"], adjunto["monto"]) == ("presupuesto", "whatsapp", 50000)
    # Ya usado: no se vuelve a usar, ni para un remito ni se descarta.
    assert c.post("/activos/mensajes-whatsapp/w1/presupuesto", json={"reparacion_id": rep["id"]}).status_code == 400
    assert c.post("/activos/mensajes-whatsapp/w1/remito").status_code == 400
    assert c.post("/activos/mensajes-whatsapp/w1/descartar").status_code == 400
    # A una reparación que ya volvió no se le asigna desde WhatsApp.
    c.post("/activos/equipos/BOM-0001/regreso", json={"costo": 0, "sector_id": sector["id"], "empresa": "ENAV"})
    puerta.entrantes = [MensajeEntrante("w3", "5492644000001", "Pedro", "Otro", datetime.now(UTC), _foto(),
                                        "image/jpeg")]
    c.get("/activos/mensajes-whatsapp")
    assert c.post("/activos/mensajes-whatsapp/w3/presupuesto", json={"reparacion_id": rep["id"]}).status_code == 400
    assert c.get("/activos/reparaciones").json() == []


# --- A2: lo invertido y «¿reparar o comprar?» -------------------------------------------------
def _gastos_de_ejemplo(c, sector):
    c.put("/activos/equipos/BOM-0001", json={"descripcion": "Bomba de trasiego", "valor": 100000})
    a_taller(c)
    c.post("/activos/equipos/BOM-0001/regreso", json={
        "costo": 50000, "sector_id": sector["id"], "empresa": "ENAV",
        "repuestos": [{"descripcion": "Sello mecánico", "costo": 5000}, {"descripcion": "Junta"}]})
    c.post("/activos/preventivo/hechos", json={
        "codigo": "BOM-0001", "otro": "Cambio de rodamientos", "hecho_por": "Juan Pérez", "minutos": 120,
        "repuestos": [{"descripcion": "Rodamiento", "cantidad": 2, "costo": 10000}]})
    c.post("/activos/preventivo/hechos", json={"codigo": "BOM-0001", "otro": "Limpieza", "hecho_por": "Juan Pérez"})


def test_lo_invertido_suma_taller_repuestos_y_tiempo_sin_inventar_costo():
    c, _, _, sector = cliente()
    _gastos_de_ejemplo(c, sector)
    g = c.get("/activos/equipos/BOM-0001/gastos").json()
    assert (g["taller"], g["repuestos_taller"], g["repuestos_propios"]) == (50000, 5000, 10000)
    assert g["minutos"] == 120 and g["sin_tiempo"] == 1
    assert g["mano_de_obra"] is None and g["total"] == 65000  # sin costo de la hora, sólo el tiempo
    assert g["porcentaje"] == 65 and g["evaluar_reemplazo"]
    assert [m["origen"] for m in g["movimientos"]].count("taller") == 1 and len(g["movimientos"]) == 3
    assert g["por_anio"][0]["total"] == 65000
    lista = c.get("/activos/costos/para-reemplazo").json()
    assert [e["codigo"] for e in lista["equipos"]] == ["BOM-0001"]

    # Con el costo de la hora en Parámetros, el tiempo se suma como mano de obra.
    assert c.put("/activos/parametros-costos", json={"costo_hora": 3000}).status_code == 403
    c.put("/activos/parametros-costos", json={"costo_hora": 3000, "porcentaje_reemplazo": 80}, headers=ADMIN)
    g = c.get("/activos/equipos/BOM-0001/gastos").json()
    assert g["mano_de_obra"] == 6000 and g["total"] == 71000 and g["porcentaje"] == 71
    assert not g["evaluar_reemplazo"] and g["porcentaje_aviso"] == 80
    assert c.get("/activos/costos/para-reemplazo").json()["equipos"] == []

    # El aviso se puede apagar.
    c.put("/activos/parametros-costos", json={"aviso_reemplazo": False, "porcentaje_reemplazo": 10}, headers=ADMIN)
    assert not c.get("/activos/equipos/BOM-0001/gastos").json()["evaluar_reemplazo"]
    p = c.get("/activos/parametros-costos").json()
    assert p["costo_hora"] is None and p["aviso_reemplazo"] is False and p["actualizado_por"] == "admin"


def test_sin_valor_cargado_no_compara_y_queda_en_la_lista_para_cargarlo():
    c, _, _, sector = cliente()
    a_taller(c)
    c.post("/activos/equipos/BOM-0001/regreso", json={"costo": 1000, "sector_id": sector["id"], "empresa": "ENAV"})
    g = c.get("/activos/equipos/BOM-0001/gastos").json()
    assert g["valor"] is None and g["porcentaje"] is None and not g["evaluar_reemplazo"]
    lista = c.get("/activos/costos/para-reemplazo").json()
    assert lista["equipos"] == [] and [e["codigo"] for e in lista["sin_valor"]] == ["BOM-0001"]


def test_parametros_de_costos_validados():
    with pytest.raises(ValueError):
        ParametrosCostos(porcentaje_reemplazo=0)
    with pytest.raises(ValueError):
        ParametrosCostos(costo_hora=-1)
    c, _, _, _ = cliente()
    assert c.put("/activos/parametros-costos", json={"porcentaje_reemplazo": 0}, headers=ADMIN).status_code == 422
    assert c.get("/activos/parametros-costos").json()["porcentaje_reemplazo"] == 60
