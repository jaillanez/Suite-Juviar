"""Cartelera del personal: publicar, a quién le llega, por dónde, tope por hora y lectura (infra/056)."""

import base64
import hashlib
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from suite_juviar.modulos.cartelera.api.app import crear_router
from suite_juviar.modulos.cartelera.application.servicios import GestionarCartelera
from suite_juviar.modulos.cartelera.domain import modelos as m
from suite_juviar.modulos.cartelera.infrastructure.sqlite import CarteleraMemoria
from suite_juviar.plataforma.identidad.api.dependencias import PERMISOS_POR_PERFIL

AHORA = datetime(2026, 12, 8, 13, tzinfo=UTC)  # 10 h en San Juan
HOY = date(2026, 12, 8)
PDF = b"%PDF-1.4 aviso de prueba " + b"0" * 500
PERSONAS = [
    {"legajo": "9001", "empresa": "ENAV", "nombre": "PRUEBA, ANA", "sector": "Bodega", "puesto": "Operaria",
     "correo": "ana@prueba.invalid"},
    {"legajo": "9002", "empresa": "ENAV", "nombre": "PRUEBA, BETO", "sector": "Bodega", "puesto": "Chofer",
     "correo": None},
    {"legajo": "9003", "empresa": "JUVIAR", "nombre": "PRUEBA, CARLA", "sector": "Administración",
     "puesto": "Operaria", "correo": "carla@prueba.invalid"},
    {"legajo": "9004", "empresa": "JUVIAR", "nombre": "PRUEBA, DANI", "sector": "Bódega", "puesto": "Peón",
     "correo": None},
]
CELULARES = {"ENAV:9001": "5492640000001", "ENAV:9002": "5492640000002"}


class DMZFalsa:
    def __init__(self):
        self.publicados, self.retirados, self.altas, self.cola = [], [], [], []
        self.filas_estado: list[dict] = []
        self.falla_celulares = False

    def celulares(self):
        if self.falla_celulares:
            raise OSError("sin base")
        return dict(CELULARES)

    def publicar(self, ref, *resto):
        self.publicados.append((ref, *resto))

    def retirar(self, ref, actor):
        self.retirados.append(ref)

    def destinatario(self, ref, empresa, legajo, nombre, canal, telefono, token_hash):
        self.altas.append((ref, empresa, legajo, canal, telefono, token_hash))
        return len(self.altas)

    def encolar(self, destinatario_id, texto, parametros):
        self.cola.append((destinatario_id, texto, parametros))
        return len(self.cola)

    def estado(self, refs):
        return [f for f in self.filas_estado if f["aviso_ref"] in refs]


class Reloj:
    def __init__(self):
        self.momento = AHORA

    def __call__(self):
        return self.momento


@pytest.fixture
def armado():
    dmz, correos, reloj = DMZFalsa(), [], Reloj()
    servicio = GestionarCartelera(CarteleraMemoria(), dmz, lambda: PERSONAS,
                                  lambda destino, asunto, cuerpo: correos.append((destino, asunto, cuerpo)) or True,
                                  ahora=reloj)
    return servicio, dmz, correos, reloj


def _datos(**cambios):
    return {"titulo": "Cambio de horario", "texto": "Desde el lunes el comedor abre a las 12.",
            "desde": HOY, "hasta": HOY + timedelta(days=7), "pide_confirmacion": True,
            "criterios": {"todos": True}, **cambios}


def test_elegir_combina_filtros_y_suma_personas_sueltas():
    assert [p["legajo"] for p in m.elegir(PERSONAS, {"todos": True})] == ["9001", "9002", "9003", "9004"]
    # Sector sin tildes ni mayúsculas, y dentro de la empresa elegida.
    elegidas = m.elegir(PERSONAS, {"empresas": ["ENAV"], "sectores": ["bodega"]})
    assert [p["legajo"] for p in elegidas] == ["9001", "9002"]
    elegidas = m.elegir(PERSONAS, {"puestos": ["operaria"], "personas": ["JUVIAR:9004"]})
    assert [p["legajo"] for p in elegidas] == ["9001", "9003", "9004"]
    with pytest.raises(ValueError, match="Elegí a quién"):
        m.validar_criterios({})


def test_canal_preferido_y_vista_previa(armado):
    servicio, *_ = armado
    assert m.canal_para("whatsapp", "549", "a@b") == m.WHATSAPP
    assert m.canal_para("mail", "549", "a@b") == m.MAIL
    assert m.canal_para("whatsapp", None, "a@b") == m.MAIL
    assert m.canal_para("whatsapp", None, None) == m.SIN_CONTACTO
    vista = servicio.vista_previa({"todos": True})
    assert (vista["total"], vista["por_whatsapp"], vista["por_mail"], vista["sin_contacto"]) == (4, 2, 1, 1)


def test_publicar_manda_whatsapp_y_mail_con_enlace_personal(armado):
    servicio, dmz, correos, _ = armado
    aviso = servicio.publicar(_datos(), ("circular.pdf", PDF), "rrhh-1")
    assert aviso["adjunto_tipo"] == "application/pdf" and aviso["adjunto_nombre"] == "circular.pdf"
    assert dmz.publicados[0][0] == aviso["id"] and aviso["en_dmz"]
    assert servicio.despachar() == 3
    # WhatsApp: [remitente, título, código]; en la DMZ sólo queda el SHA-256 del código.
    assert len(dmz.cola) == 2
    _, texto, parametros = dmz.cola[0]
    assert parametros[:2] == ["Recursos Humanos", "Cambio de horario"]
    token = parametros[2]
    assert len(token) >= 40 and f"?t={token}" in texto and "Leído" in texto
    assert hashlib.sha256(token.encode()).hexdigest() in [a[5] for a in dmz.altas]
    [(destino, asunto, cuerpo)] = correos
    assert destino == "carla@prueba.invalid" and "Cambio de horario" in asunto and "?t=" in cuerpo
    resumen = servicio.detalle(aviso["id"])["resumen"]
    assert (resumen["enviados"], resumen["en_espera"], resumen["sin_contacto"], resumen["pendientes"]) == (1, 2, 1, 3)


def test_estado_de_la_dmz_entregado_leido_y_reenvio(armado):
    servicio, dmz, _, _ = armado
    aviso = servicio.publicar(_datos(), None, "rrhh-1")
    servicio.despachar()
    ref = aviso["id"]
    dmz.filas_estado = [
        {"aviso_ref": ref, "empresa": "ENAV", "legajo": "9001", "canal": "whatsapp", "envios": 1,
         "enviado_en": AHORA, "entregado_en": AHORA, "fallo": False, "error": None,
         "leido_en": AHORA, "leido_por": "whatsapp"},
        {"aviso_ref": ref, "empresa": "ENAV", "legajo": "9002", "canal": "whatsapp", "envios": 1,
         "enviado_en": None, "entregado_en": None, "fallo": True, "error": "sin conexión", "leido_en": None,
         "leido_por": None},
        {"aviso_ref": ref, "empresa": "JUVIAR", "legajo": "9003", "canal": "mail", "envios": 1,
         "enviado_en": None, "entregado_en": None, "fallo": False, "error": None,
         "leido_en": AHORA, "leido_por": "enlace"},
    ]
    servicio.sincronizar()
    resumen = servicio.detalle(ref)["resumen"]
    assert (resumen["enviados"], resumen["entregados"], resumen["leidos"], resumen["errores"],
            resumen["pendientes"]) == (2, 1, 2, 1, 1)
    # Reenviar: sólo a quien no leyó (y tiene contacto); sale con otro código.
    resultado = servicio.reenviar(ref, "rrhh-1")
    assert resultado["reenviados"] == 1
    servicio.despachar()
    assert len(dmz.cola) == 3 and dmz.cola[-1][2][2] != dmz.cola[1][2][2]
    # El estado viejo (envío 1) no pisa el reenvío (envío 2).
    servicio.sincronizar()
    beto = next(d for d in servicio.detalle(ref)["destinatarios"] if d["legajo"] == "9002")
    assert beto["estado"] == m.EN_COLA and beto["envios"] == 2 and beto["celular"] == "…0002"


def test_tope_por_hora(armado):
    servicio, dmz, _, reloj = armado
    servicio.cambiar_parametros({**servicio.parametros(), "tope_whatsapp_hora": 1, "tope_mail_hora": 1}, "admin")
    servicio.publicar(_datos(), None, "rrhh-1")
    assert servicio.despachar() == 2 and len(dmz.cola) == 1
    assert servicio.despachar() == 0
    reloj.momento = AHORA + timedelta(minutes=61)
    assert servicio.despachar() == 1 and len(dmz.cola) == 2


def test_aviso_que_empieza_despues_espera_su_dia(armado):
    servicio, dmz, _, reloj = armado
    servicio.publicar(_datos(desde=HOY + timedelta(days=2)), None, "rrhh-1")
    assert servicio.despachar() == 0 and not dmz.cola
    reloj.momento = AHORA + timedelta(days=2)
    assert servicio.despachar() == 3


def test_adjunto_y_validaciones(armado):
    servicio, *_ = armado
    with pytest.raises(ValueError, match="PDF o una imagen"):
        servicio.publicar(_datos(), ("virus.pdf", b"MZ" + b"0" * 500), "rrhh-1")
    with pytest.raises(ValueError, match="más de 5 MB"):
        servicio.publicar(_datos(), ("grande.pdf", b"%PDF-" + b"0" * (5 * 1024 * 1024)), "rrhh-1")
    with pytest.raises(ValueError, match="ya terminó"):
        servicio.publicar(_datos(desde=HOY - timedelta(days=5), hasta=HOY - timedelta(days=1)), None, "rrhh-1")
    assert m.validar_adjunto("foto<script>.png", b"\x89PNG\r\n\x1a\n" + b"0" * 200, 5) == ("fotoscript.png", "image/png")


def test_sin_personal_en_el_bot_no_se_publica(armado):
    servicio, dmz, *_ = armado
    dmz.falla_celulares = True
    with pytest.raises(RuntimeError, match="Personal en el bot"):
        servicio.publicar(_datos(), None, "rrhh-1")
    assert not servicio.repo.avisos


def test_dar_de_baja_cancela_lo_que_falta(armado):
    servicio, dmz, *_ = armado
    aviso = servicio.publicar(_datos(), None, "rrhh-1")
    detalle = servicio.retirar(aviso["id"], "rrhh-1")
    assert dmz.retirados == [aviso["id"]] and detalle["estado"] == "dado_de_baja"
    assert {d["estado"] for d in detalle["destinatarios"]} == {m.CANCELADO, m.SIN_CONTACTO}
    assert servicio.despachar() == 0
    with pytest.raises(ValueError, match="vigente"):
        servicio.reenviar(aviso["id"], "rrhh-1")


def test_csv_neutraliza_formulas(armado):
    servicio, *_ = armado
    personas = [{**PERSONAS[0], "nombre": "=HYPERLINK(1)", "sector": "+malo"}]
    servicio._personal = lambda: personas
    aviso = servicio.publicar(_datos(), None, "rrhh-1")
    nombre, contenido = servicio.csv(aviso["id"])
    assert nombre.endswith(".csv") and contenido.startswith("﻿")
    assert "'=HYPERLINK(1)" in contenido and "'+malo" in contenido


def test_parametros_validados(armado):
    servicio, *_ = armado
    assert servicio.parametros()["canal_preferido"] == "whatsapp"
    with pytest.raises(ValueError, match="https"):
        servicio.cambiar_parametros({**servicio.parametros(), "url_enlace": "http://x"}, "admin")
    with pytest.raises(ValueError, match="entre 1 y 10"):
        servicio.cambiar_parametros({**servicio.parametros(), "adjunto_max_mb": 50}, "admin")


# --- API y permisos ------------------------------------------------------------------------------

def _cliente(servicio, perfil):
    app = FastAPI()
    app.include_router(crear_router(servicio, "prueba"), prefix="/cartelera")
    return TestClient(app, headers={"X-Perfil-Simulado": perfil, "X-Actor-Simulado": f"{perfil.lower()}-1"})


def test_permisos_por_perfil():
    assert {"rrhh.cartelera.publicar", "rrhh.cartelera.ver"} <= PERMISOS_POR_PERFIL["RRHH"]
    assert {"rrhh.cartelera.publicar", "rrhh.cartelera.ver"} <= PERMISOS_POR_PERFIL["SUPERADMIN"]
    otros = [p for p, permisos in PERMISOS_POR_PERFIL.items() if p not in {"RRHH", "SUPERADMIN"}
             and permisos & {"rrhh.cartelera.publicar", "rrhh.cartelera.ver"}]
    assert otros == []


def test_api_publicar_listar_y_exportar(armado, monkeypatch):
    servicio, *_ = armado
    rrhh = _cliente(servicio, "RRHH")
    assert _cliente(servicio, "BODEGA").get("/cartelera/avisos?desde=2026-12-01&hasta=2026-12-08").status_code == 403
    vista = rrhh.post("/cartelera/vista-previa", json={"empresas": ["ENAV"]})
    assert vista.status_code == 200 and vista.json()["total"] == 2
    cuerpo = {"titulo": "Cambio de horario", "texto": "Texto", "desde": str(HOY), "hasta": str(HOY),
              "criterios": {"todos": True},
              "adjunto": {"nombre": "a.pdf", "contenido_base64": base64.b64encode(PDF).decode()}}
    creado = rrhh.post("/cartelera/avisos", json=cuerpo)
    assert creado.status_code == 201, creado.text
    aviso_id = creado.json()["id"]
    lista = rrhh.get("/cartelera/avisos?desde=2026-12-01&hasta=2026-12-08").json()
    assert [a["id"] for a in lista] == [aviso_id] and lista[0]["resumen"]["destinatarios"] == 4
    adjunto = rrhh.get(f"/cartelera/avisos/{aviso_id}/adjunto")
    assert adjunto.content == PDF and adjunto.headers["x-content-type-options"] == "nosniff"
    exportado = rrhh.get(f"/cartelera/avisos/{aviso_id}/csv")
    assert exportado.status_code == 200 and "attachment" in exportado.headers["content-disposition"]
    malo = rrhh.post("/cartelera/avisos", json={**cuerpo, "adjunto": {"nombre": "x", "contenido_base64": "%%%"}})
    assert malo.status_code == 400
    assert rrhh.put("/cartelera/parametros", json=servicio.parametros()).status_code == 403
