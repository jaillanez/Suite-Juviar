"""Proceso después del CV: etapas, link público, avisos, entrevistas, evaluación, ingreso,
métricas y retención (sin datos reales: nombres y celulares inventados)."""

import base64
import io
import sqlite3
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from suite_juviar.modulos.seleccion.api import proceso as api_proceso
from suite_juviar.modulos.seleccion.api.app import construir_proceso_local, crear_router
from suite_juviar.modulos.seleccion.application import proceso as app_proceso
from suite_juviar.modulos.seleccion.infrastructure.perfiles_yaml import CriteriosPerfilYAML

from .test_api_gestion import pdf

CELULAR = "2640000001"  # inventado
CELULAR_WA = "5492640000001"


class PuertaFalsa:
    def __init__(self):
        self.encolados = []
        self.pendientes = []
        self.confirmadas = []

    def encolar(self, ref, telefono, texto, plantilla, parametros, clave):
        self.encolados.append({"ref": ref, "telefono": telefono, "texto": texto, "plantilla": plantilla,
                               "parametros": parametros, "clave": clave})
        return len(self.encolados)

    def envios(self, ids):
        return [{"id": i, "enviado_en": "2026-12-01", "fallo": False} for i in ids]

    def respuestas(self):
        filas, self.pendientes = self.pendientes, []
        return filas

    def confirmar_respuestas(self, ids):
        self.confirmadas += ids


@pytest.fixture()
def entorno(monkeypatch):
    monkeypatch.setattr(app_proceso, "FORMULARIO_MINIMO_S", 0)
    ruta = str(Path(tempfile.mkdtemp()) / "modulos.sqlite3")
    perfiles = CriteriosPerfilYAML(Path(__file__).parents[2] / "src/suite_juviar/modulos/seleccion/data/criterios_perfil.yaml")
    servicio = construir_proceso_local(ruta, "prueba", url_publica="https://gestion.ejemplo.com",
                                       legajo_por_dni=lambda dni: "1234" if dni == "30111222" else None)
    puerta = PuertaFalsa()
    servicio._puerta = puerta
    app = FastAPI()
    app.include_router(crear_router(perfiles, "prueba", ruta, proceso=servicio), prefix="/seleccion")
    app.include_router(api_proceso.crear_router_publico(servicio, "https://gestion.ejemplo.com"),
                       prefix="/seleccion-publica")
    rrhh = TestClient(app, headers={"X-Perfil-Simulado": "RRHH"})
    publico = TestClient(app)
    return {"rrhh": rrhh, "publico": publico, "servicio": servicio, "puerta": puerta, "ruta": ruta,
            "admin": TestClient(app, headers={"X-Perfil-Simulado": "SUPERADMIN"})}


def busqueda(c) -> str:
    return c.post("/seleccion/busquedas", json={"nombre": "Operario de bodega", "perfil": "BODEGA"}).json()["id"]


def subir(c, texto="Oficio: bodeguero") -> str:
    contenido = base64.b64encode(pdf(texto)).decode()
    return c.post("/seleccion/cvs/lote", json={"archivos": [{"nombre": "cv.pdf", "contenido_base64": contenido}]}
                  ).json()["incorporados"][0]


def configurar_link(c, b, ponderar=True):
    preguntas = [
        {"texto": "¿Tenés carnet de conducir?", "tipo": "SI_NO", "esperadas": ["SI"], "peso": 2},
        {"texto": "¿Qué turno preferís?", "tipo": "OPCION", "opciones": ["Mañana", "Tarde"], "esperadas": ["Mañana"],
         "excluyente": True},
        {"texto": "¿Dónde vivís?", "tipo": "TEXTO", "obligatoria": False},
    ]
    r = c.put(f"/seleccion/busquedas/{b}/link", json={"activo": True, "preguntas": preguntas, "ponderar": ponderar})
    assert r.status_code == 200, r.text
    return r.json()


def postular(e, link, *, texto="Oficio: bodeguero", respuestas=None, **extra):
    token = link["url"].split("t=")[1]
    abierto = e["publico"].post("/seleccion-publica/postulacion/abrir", json={"token": token}).json()
    ids = [p["id"] for p in abierto["preguntas"]]
    cuerpo = {"token": token, "formulario": abierto["formulario"], "nombre": "Persona De Prueba",
              "telefono": CELULAR, "correo": "persona@ejemplo.com", "consentimiento": True,
              "respuestas": respuestas or {ids[0]: "SI", ids[1]: "Mañana", ids[2]: "Barrio inventado"},
              "archivo": {"nombre": "mi-cv.pdf", "contenido_base64": base64.b64encode(pdf(texto)).decode()},
              **extra}
    return e["publico"].post("/seleccion-publica/postulacion/enviar", json=cuerpo)


def test_etapas_con_motivo_historial_y_contratado_compatible(entorno):
    c = entorno["rrhh"]
    b, cv = busqueda(c), subir(c)
    assert c.put(f"/seleccion/busquedas/{b}/proceso/{cv}/etapa", json={"etapa": "PRESELECCIONADO"}).status_code == 200
    sin_motivo = c.put(f"/seleccion/busquedas/{b}/proceso/{cv}/etapa", json={"etapa": "DESCARTADO"})
    assert sin_motivo.status_code == 400 and "motivo" in sin_motivo.json()["detail"]
    assert c.put(f"/seleccion/busquedas/{b}/proceso/{cv}/etapa", json={"etapa": "CONTRATADO"}).status_code == 200
    # Contratado sigue siendo el estado global de siempre y arma la lista de ingreso.
    assert c.get(f"/seleccion/cvs/{cv}").json()["estado"]["estado"] == "CONTRATADO"
    ingreso = c.get(f"/seleccion/busquedas/{b}/ingresos").json()[0]
    assert [i["texto"] for i in ingreso["items"]] == ["Alta en Nexus", "Examen preocupacional", "Entrega de EPP",
                                                     "Capacitación de inducción"]
    assert ingreso["items"][0]["enlace"] == "/personal"
    detalle = c.get(f"/seleccion/busquedas/{b}/proceso/{cv}").json()
    assert [h["etapa"] for h in detalle["historial"]] == ["PRESELECCIONADO", "CONTRATADO"]
    assert all(h["por"] == "rrhh-prueba" and h["en"] for h in detalle["historial"])
    # Volver atrás devuelve el estado global a disponible.
    c.put(f"/seleccion/busquedas/{b}/proceso/{cv}/etapa", json={"etapa": "OFERTA"})
    assert c.get(f"/seleccion/cvs/{cv}").json()["estado"]["estado"] == "DISPONIBLE"


def test_no_convocar_no_se_puede_citar(entorno):
    c = entorno["rrhh"]
    b, cv = busqueda(c), subir(c)
    c.put(f"/seleccion/cvs/{cv}/estado", json={"estado": "NO_CONVOCAR", "motivo": "abandonó el puesto en 2025"})
    r = c.put(f"/seleccion/busquedas/{b}/proceso/{cv}/etapa", json={"etapa": "ENTREVISTA"})
    assert r.status_code == 400 and "No volver a convocar" in r.json()["detail"]


def test_postulacion_publica_cifra_pondera_y_avisa(entorno):
    c, puerta = entorno["rrhh"], entorno["puerta"]
    b = busqueda(c)
    link = configurar_link(c, b)
    assert link["qr_svg"].startswith("<svg") and link["url"].startswith("https://gestion.ejemplo.com/postular/?t=")
    r = postular(entorno, link)
    assert r.status_code == 201, r.text
    assert "cv_id" not in r.text and "id" not in r.json()
    [fila] = c.get(f"/seleccion/busquedas/{b}/proceso").json()
    assert fila["etapa"] == "NUEVO" and fila["origen"] == "LINK" and fila["nombre"] == "Persona De Prueba"
    razones = fila["resultado"]["razones"]
    assert any("«Sí» a «¿Tenés carnet de conducir?» (suma 2)" in r for r in razones)
    detalle = c.get(f"/seleccion/busquedas/{b}/proceso/{fila['cv_id']}").json()
    assert detalle["postulacion"]["telefono"] == CELULAR_WA
    assert {"pregunta": "¿Dónde vivís?", "respuesta": "Barrio inventado"} in detalle["postulacion"]["respuestas"]
    # Aviso «recibido» a la cola del bot con la plantilla y el texto de Parámetros.
    assert puerta.encolados[0]["plantilla"] == "seleccion_postulacion_recibida"
    assert puerta.encolados[0]["telefono"] == CELULAR_WA and "BAJA" in puerta.encolados[0]["texto"]
    # En la base, ni el nombre, ni el celular, ni las respuestas quedan en claro.
    crudo = b"".join(v for (v,) in sqlite3.connect(entorno["ruta"]).execute(
        "SELECT valor FROM objeto_persistente WHERE espacio IN "
        "('seleccion.postulaciones', 'seleccion.contactos', 'seleccion.publico')"))
    for dato in (b"Persona De Prueba", CELULAR_WA.encode(), b"Barrio inventado", link["url"].split("t=")[1].encode()):
        assert dato not in crudo


def test_postulacion_publica_rechaza_abusos(entorno):
    c = entorno["rrhh"]
    b = busqueda(c)
    link = configurar_link(c, b)
    assert postular(entorno, link, consentimiento=False).status_code == 400
    assert postular(entorno, link, sitio_web="https://spam").status_code == 400
    assert postular(entorno, link, formulario="1.abc").status_code == 400
    falso = postular(entorno, link, archivo={"nombre": "cv.pdf", "contenido_base64": base64.b64encode(b"MZ" * 300).decode()})
    assert falso.status_code == 400 and "PDF o una foto" in falso.json()["detail"]
    otro_sitio = entorno["publico"].post("/seleccion-publica/postulacion/abrir", json={"token": "x" * 43},
                                         headers={"Origin": "https://malo.ejemplo.net"})
    assert otro_sitio.status_code == 403
    assert entorno["publico"].post("/seleccion-publica/postulacion/abrir", json={"token": "x" * 43}).status_code == 404
    # El link anterior deja de servir al regenerarlo.
    nuevo = c.post(f"/seleccion/busquedas/{b}/link/regenerar").json()
    assert nuevo["url"] != link["url"]
    viejo = link["url"].split("t=")[1]
    assert entorno["publico"].post("/seleccion-publica/postulacion/abrir", json={"token": viejo}).status_code == 404
    # Tope por equipo: 5 postulaciones por hora.
    estados = [postular(entorno, nuevo, texto=f"Oficio: bodeguero {i}").status_code for i in range(6)]
    assert estados[:5] == [201] * 5 and estados[5] == 429
    # Link vencido o apagado.
    c.put(f"/seleccion/busquedas/{b}/link", json={"activo": False, "preguntas": []})
    token = nuevo["url"].split("t=")[1]
    assert entorno["publico"].post("/seleccion-publica/postulacion/abrir", json={"token": token}).status_code == 410


def test_entrevista_confirmacion_recordatorio_y_baja(entorno):
    c, puerta, servicio = entorno["rrhh"], entorno["puerta"], entorno["servicio"]
    b = busqueda(c)
    postular(entorno, configurar_link(c, b))
    cv = c.get(f"/seleccion/busquedas/{b}/proceso").json()[0]["cv_id"]
    manana = date.today() + timedelta(days=1)
    r = c.post(f"/seleccion/busquedas/{b}/entrevistas", json={
        "cv_id": cv, "fecha": manana.isoformat(), "hora": "09:30", "lugar": "Oficina de RRHH",
        "entrevistador": {"nombre": "Jefa de bodega", "telefono": "2640000002"}})
    assert r.status_code == 201, r.text
    entrevista = r.json()
    assert c.get(f"/seleccion/busquedas/{b}/proceso").json()[0]["etapa"] == "ENTREVISTA"
    cita = puerta.encolados[-1]
    assert cita["plantilla"] == "seleccion_entrevista_citada" and cita["ref"] == entrevista["id"]
    assert "09:30" in cita["parametros"][2] and cita["parametros"][3] == "Oficina de RRHH"
    puerta.pendientes = [{"id": 7, "ref": entrevista["id"], "telefono": CELULAR_WA, "respuesta": "otro_horario"}]
    servicio.sincronizar()
    assert puerta.confirmadas == [7]
    assert c.get("/seleccion/entrevistas").json()[0]["estado"] == "PIDE_OTRO_HORARIO"
    # Recordatorio del día anterior, una sola vez.
    servicio._ahora = lambda: datetime.now(app_proceso.ZONA).replace(hour=11)
    c.put(f"/seleccion/entrevistas/{entrevista['id']}", json={
        "fecha": manana.isoformat(), "hora": "10:00", "lugar": "Oficina de RRHH",
        "entrevistador": {"nombre": "Jefa de bodega"}})
    assert servicio.recordatorios() == 1 and servicio.recordatorios() == 0
    assert puerta.encolados[-1]["plantilla"] == "seleccion_entrevista_recordatorio"
    # BAJA: no sale nada más a ese celular.
    puerta.pendientes = [{"id": 8, "ref": None, "telefono": CELULAR_WA, "respuesta": "baja"}]
    servicio.sincronizar()
    antes = len(puerta.encolados)
    c.put(f"/seleccion/busquedas/{b}/proceso/{cv}/etapa", json={"etapa": "DESCARTADO", "motivo": "eligió otro turno"})
    assert len(puerta.encolados) == antes
    detalle = c.get(f"/seleccion/busquedas/{b}/proceso/{cv}").json()
    assert detalle["dado_de_baja"] and "BAJA" in detalle["avisos"][-1]["detalle"]


def test_evaluacion_por_enlace_un_solo_uso_y_vencimiento(entorno):
    c, servicio = entorno["rrhh"], entorno["servicio"]
    b, cv = busqueda(c), subir(c)
    entrevista = c.post(f"/seleccion/busquedas/{b}/entrevistas", json={
        "cv_id": cv, "fecha": date.today().isoformat(), "hora": "15:00", "lugar": "Planta",
        "entrevistador": {"nombre": "Jefe de área"}}).json()
    enlace = c.post(f"/seleccion/entrevistas/{entrevista['id']}/enlace-evaluacion", json={}).json()
    token = enlace["url"].split("t=")[1]
    abierto = entorno["publico"].post("/seleccion-publica/evaluacion/abrir", json={"token": token}).json()
    criterios = abierto["criterios"]
    assert abierto["busqueda"] == "Operario de bodega" and len(criterios) == 5
    incompleta = entorno["publico"].post("/seleccion-publica/evaluacion/enviar", json={
        "token": token, "puntajes": {criterios[0]: 4}, "recomienda": True})
    assert incompleta.status_code == 400
    cuerpo = {"token": token, "puntajes": {k: 4 for k in criterios}, "comentario": "Buena actitud", "recomienda": True}
    assert entorno["publico"].post("/seleccion-publica/evaluacion/enviar", json=cuerpo).status_code == 201
    assert entorno["publico"].post("/seleccion-publica/evaluacion/enviar", json=cuerpo).status_code == 404
    [evaluacion] = c.get(f"/seleccion/busquedas/{b}/evaluaciones").json()
    assert evaluacion["promedio"] == 4 and evaluacion["comentario"] == "Buena actitud" and evaluacion["via"] == "enlace"
    # Un enlace vencido no sirve.
    otra = c.post(f"/seleccion/busquedas/{b}/entrevistas", json={
        "cv_id": subir(c, "Oficio: tonelero"), "fecha": date.today().isoformat(), "hora": "16:00", "lugar": "Planta",
        "entrevistador": {"nombre": "Jefe de área"}}).json()
    token2 = c.post(f"/seleccion/entrevistas/{otra['id']}/enlace-evaluacion", json={}).json()["url"].split("t=")[1]
    servicio._ahora = lambda: datetime.now(UTC) + timedelta(days=30)
    assert entorno["publico"].post("/seleccion-publica/evaluacion/abrir", json={"token": token2}).status_code == 410


def test_ingreso_con_nexus_metricas_y_excel(entorno):
    c = entorno["rrhh"]
    b, cv = busqueda(c), subir(c)
    c.put(f"/seleccion/busquedas/{b}/proceso/{subir(c, 'Oficio: tonelero')}/etapa",
          json={"etapa": "DESCARTADO", "motivo": "sin experiencia"})
    c.put(f"/seleccion/busquedas/{b}/proceso/{cv}/etapa", json={"etapa": "CONTRATADO"})
    no_esta = c.put(f"/seleccion/busquedas/{b}/ingresos/{cv}/alta-en-nexus", json={"hecho": True, "dni": "20999888"})
    assert no_esta.status_code == 400
    hecho = c.put(f"/seleccion/busquedas/{b}/ingresos/{cv}/alta-en-nexus", json={"hecho": True, "dni": "30.111.222"})
    item = hecho.json()["items"][0]
    assert item["hecho"] and item["nota"] == "Legajo 1234 en Nexus" and item["por"] == "rrhh-prueba"
    metricas = c.get(f"/seleccion/busquedas/{b}/metricas").json()
    assert metricas["postulantes"] == 2 and metricas["contratados"] == 1
    assert {"origen": "LOTE", "nombre": "Carga en lote", "cantidad": 2} in metricas["por_origen"]
    assert metricas["dias_hasta_contratar"]["promedio"] == 0
    excel = c.get(f"/seleccion/busquedas/{b}/metricas/excel")
    libro = load_workbook(io.BytesIO(excel.content))
    assert libro.sheetnames == ["Resumen", "Por origen", "Por etapa", "Postulantes"]


def test_parametros_y_retencion(entorno):
    c, admin, servicio = entorno["rrhh"], entorno["admin"], entorno["servicio"]
    parametros = c.get("/seleccion/proceso/parametros").json()
    assert parametros["retencion_meses"] == 12 and parametros["avisos"]["entrevista"]["activo"]
    cuerpo = {k: parametros[k] for k in api_proceso.ParametrosProcesoEntrada.model_fields}
    assert c.put("/seleccion/proceso/parametros", json=cuerpo).status_code == 403  # sólo Parámetros
    cuerpo["avisos"]["recibido"]["activo"] = False
    assert admin.put("/seleccion/proceso/parametros", json=cuerpo).json()["avisos"]["recibido"]["activo"] is False
    b = busqueda(c)
    viejo, contratado = subir(c), subir(c, "Oficio: tonelero")
    c.put(f"/seleccion/busquedas/{b}/proceso/{contratado}/etapa", json={"etapa": "CONTRATADO"})
    assert c.get("/seleccion/proceso/retencion").json()["candidatos"] == 0
    servicio._ahora = lambda: datetime.now(app_proceso.ZONA) + timedelta(days=400)
    assert c.get("/seleccion/proceso/retencion").json()["candidatos"] == 1  # el contratado no
    assert c.post("/seleccion/proceso/retencion/ejecutar").status_code == 403
    assert admin.post("/seleccion/proceso/retencion/ejecutar").json()["borrados"] == 1
    assert c.get(f"/seleccion/cvs/{viejo}").status_code == 404
    assert c.get(f"/seleccion/cvs/{contratado}").status_code == 200
    vista = c.get("/seleccion/proceso/retencion").json()
    assert vista["candidatos"] == 0 and vista["ejecuciones"][0]["por"] == "superadmin-prueba"
    # El mismo archivo no vuelve a entrar por la misma referencia.
    assert servicio._originales.existe_referencia(f"carga-manual:{viejo}")
