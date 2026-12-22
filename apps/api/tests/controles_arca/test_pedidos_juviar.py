"""Pedidos de JUVIAR (02/12/2026): Reproweb automático, control de actividad en facturas de uva,
la factura en PDF que llegó por mail y todas las constancias en un solo archivo."""

import base64
import io
import pickle
import zipfile

import pytest
from reportlab.pdfgen import canvas

from suite_juviar.modulos.controles_arca.domain.modelos import (
    CalificacionReproweb,
    Constancia,
    Control,
    ErrorARCA,
    Estado,
    Parametros,
    evaluar_actividad,
)
from suite_juviar.modulos.controles_arca.infrastructure.arca import (
    SinPermisoReproweb,
    leer_codigos_agr,
    leer_constancia,
    leer_reproweb,
)
from suite_juviar.modulos.controles_arca.infrastructure.pdf_factura import PaginasPDFLocal

from .test_controles_arca import (
    ENAV,
    PROVEEDOR,
    Conector,
    alta,
    cliente,
    configurado,
    estados,
    parametros,
    servicio,
)
from .test_factura_celular import TEXTO_FACTURA, url_qr

UVA, OTRA = "11211", "11121"
VINEDO = Constancia(True, "Viñas SA", "ACTIVO", ("IVA",), actividades=((UVA, "CULTIVO DE UVA PARA VINIFICAR"),
                                                                       ("461011", "VENTA AL POR MAYOR")))


class ConectorReproweb(Conector):
    def __init__(self, falla_reproweb=None, **kwargs):
        super().__init__(**kwargs)
        self.falla_reproweb = falla_reproweb

    def reproweb(self, acceso, cuit_consultante, cuit, periodo):
        self.llamadas.append(("reproweb", cuit_consultante, cuit, periodo))
        if self.falla_reproweb:
            raise self.falla_reproweb
        return CalificacionReproweb(periodo, "3", "Sin retención", "", "396548827831086429172", "18/11/2026")


def con_reproweb(**kwargs):
    conector = ConectorReproweb(**kwargs)
    s = servicio(conector)
    configurado(s)
    return s, conector


# --- Reproweb (control 1) ------------------------------------------------------------------

def test_reproweb_automatico_con_el_cuit_de_la_empresa_y_su_pdf():
    s, conector = con_reproweb()
    factura = s.correr(alta(s).id, "administracion")
    assert estados(factura)[1] == "ok"
    assert ("reproweb", ENAV, PROVEEDOR, "11/2026") in conector.llamadas
    r = factura.resultado(Control.IMPOSITIVO)
    assert "3 - Sin retención" in r.detalle and "396548827831086429172" in r.detalle
    assert "wsagr" in r.fuente and ENAV in r.fuente
    assert s.archivo(factura.id, 1)[0] == f"{PROVEEDOR}_1_18-11-2026.pdf"


def test_sin_autorizacion_de_reproweb_queda_a_mano_y_explica_que_falta():
    s, _ = con_reproweb(falla_reproweb=SinPermisoReproweb("Falta que la empresa autorice en ARCA el servicio «Reproweb (AGR)»"))
    factura = s.correr(alta(s).id, "administracion")
    r = factura.resultado(Control.IMPOSITIVO)
    assert r.estado is Estado.PENDIENTE and "autorice en ARCA" in r.detalle
    assert s.vista(factura)["controles"][0]["puede_subir"] is True
    # Lo que se sube a mano no se pisa con la consulta automática.
    pdf = b"%PDF-1.4 constancia" + b"0" * 300 + b"%%EOF"
    s.subir_constancia(factura.id, 1, pdf, "ok", "", "administracion")
    otra = s.correr(factura.id, "administracion")
    assert otra.resultado(Control.IMPOSITIVO).fuente.startswith("ARCA con clave fiscal")


def test_reproweb_apagado_en_parametros_no_consulta():
    s, conector = con_reproweb()
    parametros(s, reproweb_automatico=False)
    factura = s.correr(alta(s).id, "administracion")
    assert estados(factura)[1] == "pendiente" and not any(x[0] == "reproweb" for x in conector.llamadas)


def test_lectura_de_las_respuestas_de_reproweb():
    ok = b"""<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>
    <ConsultaResponse xmlns="http://servicios1.afip.gob.ar/wsagr/"><Respuesta><Det><DetalleCuits>
    <Cuit>30693135679</Cuit><Pdo>11/2026</Pdo><Rsp>3</Rsp><RTran>123</RTran><FTran>18/11/2026</FTran><CodObs/>
    </DetalleCuits></Det></Respuesta></ConsultaResponse></soap:Body></soap:Envelope>"""
    assert leer_reproweb(ok, PROVEEDOR) == ("11/2026", "3", "", "123", "18/11/2026")
    sin_permiso = b"""<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>
    <ConsultaResponse xmlns="http://servicios1.afip.gob.ar/wsagr/"><Respuesta><Err><Code>501</Code>
    <Msg>No autorizado</Msg></Err></Respuesta></ConsultaResponse></soap:Body></soap:Envelope>"""
    with pytest.raises(SinPermisoReproweb):
        leer_reproweb(sin_permiso, PROVEEDOR)
    otro_error = sin_permiso.replace(b"501", b"113")
    with pytest.raises(ErrorARCA, match="113"):
        leer_reproweb(otro_error, PROVEEDOR)
    codigos = b"""<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>
    <ConsultaCodRespResponse xmlns="http://servicios1.afip.gob.ar/wsagr/"><Respuesta><Rsp>
    <WsResp><Code>3</Code><Msg>Sin retencion</Msg></WsResp><WsResp><Code>1</Code><Msg>Retener 100%</Msg></WsResp>
    </Rsp></Respuesta></ConsultaCodRespResponse></soap:Body></soap:Envelope>"""
    assert leer_codigos_agr(codigos) == {"3": "Sin retencion", "1": "Retener 100%"}


# --- Actividad del proveedor en facturas de uva (control 6) --------------------------------

def test_actividad_solo_en_facturas_de_uva_y_contra_los_codigos_de_parametros():
    s, conector = con_reproweb(constancia=VINEDO)
    comun = s.correr(alta(s).id, "administracion")
    assert estados(comun)[6] == "no_aplica"
    uva = s.correr(alta(s, numero=2, es_uva=True).id, "administracion")
    assert uva.tipo_actividad == "uva"
    # Sin códigos cargados van los de siempre, que no incluyen el del proveedor de la prueba.
    assert estados(uva)[6] == "alerta"
    parametros(s, actividades_uva=[UVA, "11212", "11213"])
    conector.llamadas.clear()
    uva = s.correr(uva.id, "administracion")
    assert estados(uva)[6] == "ok" and "CULTIVO DE UVA" in uva.resultado(Control.ACTIVIDAD).detalle
    # Una sola consulta de la constancia sirve para los controles 2 y 6.
    assert [x[0] for x in conector.llamadas].count("constancia") == 1
    parametros(s, actividades_uva=[OTRA])
    assert estados(s.correr(uva.id, "administracion"))[6] == "alerta"


def test_marcar_como_uva_vuelve_a_controlar():
    s, _ = con_reproweb(constancia=VINEDO)
    parametros(s, actividades_uva=[UVA])
    factura = s.correr(alta(s).id, "administracion")
    marcada = s.marcar_uva(factura.id, True, "administracion")
    assert marcada.es_uva and estados(marcada)[6] == "ok"
    c = cliente("ADMINISTRACION", s)
    r = c.post(f"/controles-arca/facturas/{factura.id}/uva", json={"es_uva": False})
    assert r.status_code == 200 and r.json()["es_uva"] is False
    assert {x["numero"]: x["estado"] for x in r.json()["controles"]}[6] == "no_aplica"


def test_reglas_de_la_actividad():
    assert evaluar_actividad(VINEDO, (UVA,))[0] is Estado.OK
    assert evaluar_actividad(VINEDO, (OTRA,))[0] is Estado.ALERTA
    assert evaluar_actividad(Constancia(True, "X", "ACTIVO"), (UVA,))[0] is Estado.ALERTA
    assert evaluar_actividad(Constancia(False), (UVA,))[0] is Estado.ALERTA


def test_la_constancia_trae_las_actividades():
    xml = b"""<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>
    <ns2:getPersona_v2Response xmlns:ns2="http://a5.soap.ws.server.puc.sr/"><personaReturn>
    <datosGenerales><razonSocial>VINAS SA</razonSocial><estadoClave>ACTIVO</estadoClave></datosGenerales>
    <datosRegimenGeneral><actividad><descripcionActividad>CULTIVO DE UVA</descripcionActividad>
    <idActividad>11211</idActividad></actividad><impuesto><descripcionImpuesto>IVA</descripcionImpuesto></impuesto>
    </datosRegimenGeneral></personaReturn></ns2:getPersona_v2Response></soap:Body></soap:Envelope>"""
    assert leer_constancia(xml).actividades == (("11211", "CULTIVO DE UVA"),)


def test_parametros_de_actividades_y_los_guardados_antes_tienen_el_control_6():
    with pytest.raises(ValueError, match="códigos de actividad"):
        Parametros(actividades_uva=("uva",))
    assert Parametros(actividades_uva=(" 11211 ", "11211")).actividades_uva == ("11211",)
    viejos = Parametros(controles_activos=frozenset({1, 2, 3, 4, 5}))
    estado = viejos.__getstate__()[:10]  # como se guardaban antes de este cambio (10 campos)
    leidos = object.__new__(Parametros)
    leidos.__setstate__(estado)
    assert 6 in leidos.controles_activos and leidos.reproweb_automatico is True
    # Ida y vuelta de datos armados en la misma prueba (como los guarda el servidor).
    assert pickle.loads(pickle.dumps(Parametros())).controles_activos == Parametros().controles_activos


# --- La factura en PDF que llegó por mail ---------------------------------------------------

def pdf_con_texto(texto: str) -> bytes:
    salida = io.BytesIO()
    hoja = canvas.Canvas(salida)
    y = 800
    for linea in texto.strip().splitlines():
        hoja.drawString(40, y, linea)
        y -= 16
    hoja.save()
    return salida.getvalue()


class LectorQRFalso:
    def __init__(self, textos=()):
        self.textos, self.leidas = list(textos), []

    def leer(self, contenido):
        self.leidas.append(contenido[:8])
        return self.textos


def test_pdf_sin_qr_se_lee_su_texto_sin_ocr():
    s, _ = con_reproweb()
    s.paginas_pdf, s.lector_qr = PaginasPDFLocal(), LectorQRFalso()
    pdf = pdf_con_texto(TEXTO_FACTURA)
    r = s.leer_foto(pdf, "administracion")
    assert r["motor"] == "pdf" and r["datos"]["cuit_emisor"] == PROVEEDOR and r["datos"]["numero"] == 1234
    # El QR se buscó en las hojas del PDF dibujadas como imagen.
    assert s.lector_qr.leidas and all(x.startswith(b"\x89PNG") for x in s.lector_qr.leidas)


def test_pdf_con_qr_da_de_alta_y_guarda_el_pdf():
    s, _ = con_reproweb()
    s.paginas_pdf, s.lector_qr = PaginasPDFLocal(), LectorQRFalso([url_qr()])
    pdf = pdf_con_texto("Factura con QR")
    c = cliente("ADMINISTRACION", s)
    r = c.post("/controles-arca/celular/leer", json={"foto_base64": base64.b64encode(pdf).decode()})
    assert r.status_code == 200 and r.json()["estado"] == "listo"
    factura = r.json()["factura"]
    assert factura["archivo_factura"] == "pdf"
    foto = c.get(f"/controles-arca/facturas/{factura['id']}/foto")
    assert foto.headers["content-type"] == "application/pdf" and foto.content == pdf


def test_pdf_cortado_no_se_acepta():
    s, _ = con_reproweb()
    c = cliente("ADMINISTRACION", s)
    cortado = base64.b64encode(pdf_con_texto(TEXTO_FACTURA)[:400]).decode()
    r = c.post("/controles-arca/celular/leer", json={"foto_base64": cortado})
    assert r.status_code == 400 and "dañado" in r.json()["detail"]


# --- Todas las constancias juntas --------------------------------------------------------------

def test_todas_las_constancias_y_la_factura_en_un_zip():
    s, _ = con_reproweb()
    s.paginas_pdf, s.lector_qr = PaginasPDFLocal(), LectorQRFalso([url_qr()])
    pdf = pdf_con_texto("Factura con QR")
    factura_id = s.leer_foto(pdf, "administracion")["factura"]["id"]
    c = cliente("ADMINISTRACION", s)
    r = c.get(f"/controles-arca/facturas/{factura_id}/constancias.zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    nombres = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert f"{PROVEEDOR}_1_18-11-2026.pdf" in nombres and f"{PROVEEDOR}_2_18-11-2026.pdf" in nombres
    assert any(n.startswith("factura_") and n.endswith(".pdf") for n in nombres)


# --- Facturas de uva y de mosto, cada una con su lista (control 6) --------------------------

# ARCA manda el código como número: sin el cero de adelante de la lista de Parámetros.
CULTIVO_VID, MOSTO = "12110", "110211"
BODEGA = Constancia(True, "Bodega SA", "ACTIVO", ("IVA",), actividades=((MOSTO, "ELABORACION DE MOSTO"),))
VID = Constancia(True, "Finca SA", "ACTIVO", ("IVA",), actividades=((CULTIVO_VID, "CULTIVO DE VID PARA VINIFICAR"),))


def test_mosto_y_uva_con_listas_distintas_y_los_codigos_de_siempre():
    s, _ = con_reproweb(constancia=BODEGA)
    p = s.parametros()
    assert p.actividades_uva == ("012110", "012121")
    assert p.actividades_mosto == ("012110", "012121", "110211", "103020")
    mosto = s.correr(alta(s, tipo_actividad="mosto").id, "administracion")
    r = mosto.resultado(Control.ACTIVIDAD)
    assert mosto.tipo_actividad == "mosto" and not mosto.es_uva
    assert r.estado is Estado.OK and "mosto" in r.detalle and "lista de mosto" in r.fuente
    # El mismo proveedor en una factura de uva: elaborar mosto no está en la lista de uva.
    uva = s.marcar_tipo(mosto.id, "uva", "administracion")
    r = uva.resultado(Control.ACTIVIDAD)
    assert uva.es_uva and r.estado is Estado.ALERTA and "lista de uva" in r.fuente and "012110" in r.detalle
    assert estados(s.marcar_tipo(uva.id, "ninguna", "administracion"))[6] == "no_aplica"


def test_el_cero_de_adelante_no_cambia_el_codigo():
    assert evaluar_actividad(VID, ("012110",), "uva")[0] is Estado.OK
    assert evaluar_actividad(VID, ("012110",), "mosto")[1].startswith("Factura de mosto")


def test_api_acepta_el_tipo_y_sigue_aceptando_es_uva():
    s, _ = con_reproweb(constancia=VID)
    c = cliente("ADMINISTRACION", s)
    factura = s.correr(alta(s).id, "administracion")
    r = c.post(f"/controles-arca/facturas/{factura.id}/tipo", json={"tipo_actividad": "mosto"})
    assert r.status_code == 200 and r.json()["tipo_actividad"] == "mosto" and r.json()["es_uva"] is False
    assert {x["numero"]: x["estado"] for x in r.json()["controles"]}[6] == "ok"
    r = c.post(f"/controles-arca/facturas/{factura.id}/uva", json={"es_uva": True})
    assert r.json()["tipo_actividad"] == "uva" and r.json()["tipo_actividad_nombre"] == "Uva"
    assert c.post(f"/controles-arca/facturas/{factura.id}/tipo", json={"tipo_actividad": "vino"}).status_code == 422
    assert c.post(f"/controles-arca/facturas/{factura.id}/tipo", json={}).status_code == 422


def test_parametros_de_mosto_y_listas_vacias():
    with pytest.raises(ValueError, match="códigos de actividad"):
        Parametros(actividades_mosto=("mosto",))
    assert Parametros(actividades_uva=(), actividades_mosto=()).actividades_uva == ("012110", "012121")
    s, _ = con_reproweb()
    parametros(s, actividades_uva=[], actividades_mosto=["110211"])
    assert s.vista_parametros()["actividades_mosto"] == ["110211"]
    assert s.vista_parametros()["actividades_uva"] == ["012110", "012121"]


def test_guardados_antes_del_mosto():
    # Parámetros de antes: sin la lista de mosto y con la de uva vacía.
    viejos = Parametros().__getstate__()[:12]
    viejos[10] = ()
    leidos = object.__new__(Parametros)
    leidos.__setstate__(viejos)
    assert leidos.actividades_uva == ("012110", "012121")
    assert leidos.actividades_mosto == ("012110", "012121", "110211", "103020")
    # Facturas de antes: sin tipo, con «es_uva».
    s, _ = con_reproweb()
    factura = alta(s, es_uva=True)
    vieja = factura.__getstate__()[:-1]
    leida = object.__new__(type(factura))
    leida.__setstate__(vieja)
    assert leida.tipo_actividad == "uva" and leida.es_uva
    comun = alta(s, numero=9).__getstate__()[:-1]
    leida.__setstate__(comun)
    assert leida.tipo_actividad == "ninguna" and not leida.es_uva
    assert pickle.loads(pickle.dumps(factura)).tipo_actividad == "uva"


def test_constancia_de_reproweb_con_los_campos_de_la_consulta_de_arca():
    from suite_juviar.modulos.controles_arca.domain.modelos import filas_consulta_reproweb
    c = CalificacionReproweb("12/2026", "1", "Retención General vigente R.G. 2854", "", "744907", "21/12/2026")
    filas = filas_consulta_reproweb(c, PROVEEDOR, "PROVEEDOR SA", ENAV, "EMPRESA SA")
    assert [k for k, _ in filas] == ["CUIT", "Periodo de pago", "Respuesta", "CUIT del consultante",
                                     "Codigo de Transaccion", "Fecha de Transaccion"]
    assert dict(filas)["Respuesta"] == "1 - Retención General vigente R.G. 2854"
    assert dict(filas)["CUIT"] == f"{PROVEEDOR} PROVEEDOR SA"
    s, _ = con_reproweb()
    factura = s.correr(alta(s).id, "administracion")
    _, contenido = s.archivo(factura.id, 1)
    assert contenido.startswith(b"%PDF") and len(contenido) > 1500
