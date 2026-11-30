"""infra/047 contra PostgreSQL: el bot y Gestión, cada uno con su rol, en el trabajo hecho por WhatsApp.

Requiere una base DMZ con las migraciones aplicadas hasta 047 y un usuario administrador:
MANTENIMIENTO_TEST_DSN_ADMIN=postgresql://postgres@127.0.0.1:55432/dmz
"""

import os

import psycopg
import pytest
from consulta_publica.bot.meta import MensajeEntrante
from consulta_publica.bot.repositorio import RepositorioBot, RepositorioWebhook
from psycopg.conninfo import make_conninfo

from suite_juviar.modulos.activos.infrastructure.guardia_dmz import PuertaDMZ

DSN = os.environ.get("MANTENIMIENTO_TEST_DSN_ADMIN")
pytestmark = pytest.mark.skipif(not DSN, reason="sin MANTENIMIENTO_TEST_DSN_ADMIN")

TECNICO, OTRO = "5492648000001", "5492648000002"
OGG = b"OggS" + b"\x00" * 1000


def _como(rol: str) -> str:
    return make_conninfo(DSN, options=f"-c role={rol}")


@pytest.fixture(autouse=True)
def base():
    with psycopg.connect(DSN, autocommit=True) as cn:
        telefonos = [TECNICO, OTRO]
        cn.execute("DELETE FROM fila.aviso_personal WHERE telefono = ANY(%s)", (telefonos,))
        cn.execute("UPDATE fila.registro_mantenimiento SET responde_a = NULL WHERE telefono = ANY(%s)", (telefonos,))
        cn.execute("DELETE FROM fila.registro_mantenimiento WHERE telefono = ANY(%s)", (telefonos,))
        cn.execute("DELETE FROM consulta.personal_pregunta WHERE telefono = ANY(%s)", (telefonos,))
        cn.execute("DELETE FROM consulta.bot_entrada WHERE telefono = ANY(%s)", (telefonos,))
        for telefono, legajo in ((TECNICO, "8001"), (OTRO, "8002")):
            cn.execute("SELECT consulta.guardar_personal(%s, %s, 'PRUEBA, TECNICO', 'ENAV', 'personal', 'prueba')",
                       (telefono, legajo))
        cn.execute("SELECT consulta.marcar_mantenimiento_personal(%s, false, NULL, 'prueba')", (OTRO,))
    yield


def test_gestion_marca_al_personal_de_mantenimiento_y_queda_en_el_historial():
    with psycopg.connect(_como("gestion_tablero"), autocommit=True) as cn:
        fila = cn.execute("SELECT mantenimiento, bodega FROM consulta.marcar_mantenimiento_personal"
                          "(%s, true, 'chimbas', 'encargado')", (TECNICO,)).fetchone()
        assert fila == (True, "chimbas")
        historial = cn.execute("SELECT despues->>'mantenimiento' FROM consulta.personal_evento "
                               "WHERE telefono = %s ORDER BY id DESC LIMIT 1", (TECNICO,)).fetchone()
        assert historial == ("true",)
    persona = RepositorioBot(_como("consulta_bot")).personal(TECNICO)
    assert persona.mantenimiento is True and persona.bodega == "chimbas"


def test_el_webhook_acepta_notas_de_voz():
    webhook = RepositorioWebhook(_como("consulta_webhook"))
    assert webhook.encolar(MensajeEntrante("wamid.audio.1", TECNICO, "audio", None, None, "MEDIA.1", None,
                                           "audio/ogg"))


def test_conversacion_completa_entre_el_bot_y_gestion():
    with psycopg.connect(DSN, autocommit=True) as cn:
        cn.execute("SELECT consulta.marcar_mantenimiento_personal(%s, true, 'chimbas', 'prueba')", (TECNICO,))
    bot = RepositorioBot(_como("consulta_bot"))
    puerta = PuertaDMZ(_como("gestion_tablero"))
    with pytest.raises(ValueError, match="personal de Mantenimiento"):
        bot.registrar_trabajo(OTRO, "texto", "hice algo", None, None)
    with pytest.raises(ValueError, match="no admitido"):
        bot.registrar_trabajo(TECNICO, "audio", "", OGG, "image/jpeg")
    primero = bot.registrar_trabajo(TECNICO, "audio", "", OGG, "audio/ogg")
    [entrante] = [t for t in puerta.tomar_trabajos() if t.telefono == TECNICO]
    assert (entrante.id, entrante.archivo, entrante.bodega) == (str(primero), OGG, "chimbas")

    assert puerta.escribir(str(primero), f"mant:{primero}:1", "Entendimos esto: …", "confirmar",
                           ["Confirmar", "Corregir", "Cancelar"])
    assert not puerta.escribir(str(primero), f"mant:{primero}:1", "otra vez", "confirmar", ["Confirmar"])
    puerta.confirmar_trabajos([str(primero)])
    with psycopg.connect(DSN) as cn:
        assert cn.execute("SELECT archivo FROM fila.registro_mantenimiento WHERE id = %s",
                          (primero,)).fetchone() == (None,)  # el audio se borra de la DMZ

    [aviso] = [a for a in bot.tomar_avisos_personal() if a["telefono"] == TECNICO]
    assert aviso["opciones"] == ["Confirmar", "Corregir", "Cancelar"] and aviso["tipo"] == "mantenimiento"
    pregunta = bot.pregunta_mantenimiento(TECNICO)
    assert pregunta["id"] == primero and pregunta["pregunta"] == "confirmar"

    assert bot.pedir_correccion_mantenimiento(primero, TECNICO)
    assert bot.pregunta_mantenimiento(TECNICO)["pregunta"] == "correccion"
    bot.registrar_trabajo(TECNICO, "texto", "fueron 50 minutos", None, None, primero)
    assert bot.pregunta_mantenimiento(TECNICO) is None
    [respuesta] = [t for t in puerta.tomar_trabajos() if t.telefono == TECNICO]
    assert respuesta.responde_a == str(primero) and respuesta.texto == "fueron 50 minutos"
    with pytest.raises(ValueError, match="no es de este celular"):
        with psycopg.connect(DSN, autocommit=True) as cn:
            cn.execute("SELECT consulta.marcar_mantenimiento_personal(%s, true, NULL, 'prueba')", (OTRO,))
        bot.registrar_trabajo(OTRO, "texto", "x", None, None, primero)


def test_aviso_semanal_uno_por_semana_con_plantilla():
    with psycopg.connect(DSN, autocommit=True) as cn:
        cn.execute("SELECT consulta.marcar_mantenimiento_personal(%s, true, NULL, 'prueba')", (TECNICO,))
    puerta = PuertaDMZ(_como("gestion_tablero"))
    assert next(p for p in puerta.personal_mantenimiento() if p["telefono"] == TECNICO)["bodega"] is None
    assert puerta.encolar_semanal(TECNICO, "2026-W49", "Hola, Prueba…", ["Prueba", "1 vencido"])
    assert not puerta.encolar_semanal(TECNICO, "2026-W49", "Hola, Prueba…", ["Prueba", "1 vencido"])
    with pytest.raises(ValueError, match="personal de Mantenimiento"):
        puerta.encolar_semanal(OTRO, "2026-W49", "Hola", ["x", "y"])
    [aviso] = [a for a in RepositorioBot(_como("consulta_bot")).tomar_avisos_personal() if a["telefono"] == TECNICO]
    assert aviso["plantilla"] == "mantenimiento_semanal" and aviso["parametros"] == ["Prueba", "1 vencido"]


def test_pregunta_del_bot_sobre_para_que_es_el_mensaje():
    with psycopg.connect(DSN, autocommit=True) as cn:
        cn.execute("INSERT INTO consulta.bot_entrada (wamid, telefono, tipo, texto) VALUES ('wamid.dudoso.1', %s,"
                   " 'text', 'la bomba pierde, le cambié la junta')", (TECNICO,))
        entrada = cn.execute("SELECT id FROM consulta.bot_entrada WHERE wamid = 'wamid.dudoso.1'").fetchone()[0]
    bot = RepositorioBot(_como("consulta_bot"))
    bot.guardar_pregunta_intencion(TECNICO, entrada)
    original = bot.tomar_pregunta_intencion(TECNICO)
    assert original.id == entrada and original.texto == "la bomba pierde, le cambié la junta"
    assert bot.tomar_pregunta_intencion(TECNICO) is None  # se toma una sola vez
