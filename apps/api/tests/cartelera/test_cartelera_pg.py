"""infra/056 contra PostgreSQL: Gestión publica, el bot manda y anota «Leído», el webhook anota la
entrega y la página pública muestra el aviso con el enlace personal. Cada uno con su rol.

Requiere una base DMZ con las migraciones aplicadas hasta 056 y un usuario administrador:
CARTELERA_TEST_DSN_ADMIN=postgresql://postgres@127.0.0.1:55432/dmz
"""

import hashlib
import os
import secrets
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg
import pytest
from consulta_publica.bot.meta import EstadoEnvio
from consulta_publica.bot.repositorio import RepositorioBot, RepositorioWebhook
from psycopg.conninfo import make_conninfo

from suite_juviar.modulos.cartelera.infrastructure.dmz import PuertaDMZ

DSN = os.environ.get("CARTELERA_TEST_DSN_ADMIN")
pytestmark = pytest.mark.skipif(not DSN, reason="sin CARTELERA_TEST_DSN_ADMIN")
CELULAR = "5492649990001"
HOY = datetime.now(ZoneInfo("America/Argentina/San_Juan")).date()
PDF = b"%PDF-1.4 aviso de prueba " + b"0" * 500


def _como(rol: str) -> str:
    return make_conninfo(DSN, options=f"-c role={rol}")


def _admin(sql: str, *parametros):
    with psycopg.connect(DSN, autocommit=True) as cn:
        cursor = cn.execute(sql, parametros)
        return cursor.fetchall() if cursor.description else None


@pytest.fixture(autouse=True)
def base():
    _admin("SELECT consulta.guardar_personal(%s, '9101', 'PRUEBA, CARTELERA', 'ENAV', 'personal', 'prueba')", CELULAR)
    yield


def _publicar(puerta: PuertaDMZ, desde: date = HOY, hasta: date = HOY, adjunto: bytes | None = PDF,
              pide: bool = True) -> str:
    ref = uuid.uuid4().hex
    puerta.publicar(ref, "Recursos Humanos", "Aviso de prueba", "Texto del aviso", adjunto,
                    "application/pdf" if adjunto else None, "circular.pdf" if adjunto else None, desde, hasta,
                    pide, "rrhh-prueba")
    return ref


def _token() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode()).hexdigest()


def test_circuito_completo_por_whatsapp():
    puerta = PuertaDMZ(_como("gestion_tablero"))
    assert puerta.celulares()["ENAV:9101"] == CELULAR
    ref = _publicar(puerta)
    token, resumen = _token()
    numero = puerta.destinatario(ref, "ENAV", "9101", "PRUEBA, CARTELERA", "whatsapp", CELULAR, resumen)
    with pytest.raises(ValueError, match="parámetros"):
        puerta.encolar(numero, "texto", ["Recursos Humanos", "Aviso de prueba", _token()[0]])  # otro código
    aviso = puerta.encolar(numero, f"Aviso completo: https://x/cartelera?t={token}",
                           ["Recursos Humanos", "Aviso de prueba", token])
    assert puerta.encolar(numero, "otra vez", ["Recursos Humanos", "Aviso de prueba", token]) == aviso

    bot = RepositorioBot(_como("consulta_bot"))
    tomados = [a for a in bot.tomar_avisos_personal(50) if a["id"] == aviso]
    assert tomados and tomados[0]["tipo"] == "cartelera" and tomados[0]["plantilla"] == "aviso_cartelera"
    # Antes de salir no se puede confirmar con «Leído» suelto.
    assert bot.confirmar_lectura_cartelera(CELULAR, None) is None
    bot.marcar_aviso_personal(aviso, "wamid.cartelera.1", None)
    assert RepositorioWebhook(_como("consulta_webhook")).registrar_entrega(EstadoEnvio("wamid.cartelera.1", None))

    [fila] = puerta.estado([ref])
    assert fila["enviado_en"] and fila["entregado_en"] and not fila["fallo"] and fila["leido_en"] is None
    resultado = bot.confirmar_lectura_cartelera(CELULAR, aviso)
    assert resultado == {"estado": "leido", "titulo": "Aviso de prueba"}
    assert bot.confirmar_lectura_cartelera(CELULAR, aviso)["estado"] == "ya_leido"
    [fila] = puerta.estado([ref])
    assert fila["leido_por"] == "whatsapp"


def test_enlace_personal_reenvio_y_vencimiento():
    repositorio = pytest.importorskip("fila_app.repositorio")
    publico = repositorio.RepositorioPublico(_como("fila_publico"))
    puerta = PuertaDMZ(_como("gestion_tablero"))
    ref = _publicar(puerta)
    token, resumen = _token()
    puerta.destinatario(ref, "ENAV", "9102", "PRUEBA, MAIL", "mail", None, resumen)
    vista = publico.cartelera_ver(token)
    assert vista["titulo"] == "Aviso de prueba" and vista["leido_en"] is None and vista["adjunto_tipo"] == "application/pdf"
    assert bytes(publico.cartelera_adjunto(token)["contenido"]) == PDF
    assert publico.cartelera_confirmar(token) is not None
    # Reenvío: código nuevo; el anterior deja de servir.
    nuevo, resumen_nuevo = _token()
    puerta.destinatario(ref, "ENAV", "9102", "PRUEBA, MAIL", "mail", None, resumen_nuevo)
    assert publico.cartelera_ver(token) is None and publico.cartelera_ver(nuevo)["leido_en"] is not None
    # Dado de baja: el enlace ya no lo muestra.
    puerta.retirar(ref, "rrhh-prueba")
    assert publico.cartelera_ver(nuevo) is None and publico.cartelera_adjunto(nuevo) is None
    assert publico.cartelera_confirmar(nuevo) is None


def test_sin_confirmacion_abrirlo_cuenta_como_leido_y_lo_futuro_no_se_ve():
    repositorio = pytest.importorskip("fila_app.repositorio")
    publico = repositorio.RepositorioPublico(_como("fila_publico"))
    puerta = PuertaDMZ(_como("gestion_tablero"))
    ref = _publicar(puerta, adjunto=None, pide=False)
    token, resumen = _token()
    puerta.destinatario(ref, "ENAV", "9103", "PRUEBA, OTRA", "mail", None, resumen)
    assert publico.cartelera_ver(token)["leido_en"] is not None
    futuro = _publicar(puerta, desde=HOY + timedelta(days=3), hasta=HOY + timedelta(days=4))
    token, resumen = _token()
    puerta.destinatario(futuro, "ENAV", "9103", "PRUEBA, OTRA", "mail", None, resumen)
    assert publico.cartelera_ver(token) is None


def test_reglas_de_la_base():
    puerta = PuertaDMZ(_como("gestion_tablero"))
    with pytest.raises(ValueError, match="PDF o una imagen"):
        _publicar(puerta, adjunto=b"MZ" + b"0" * 500)
    with pytest.raises(ValueError, match="vencido"):
        _publicar(puerta, desde=HOY - timedelta(days=3), hasta=HOY - timedelta(days=1))
    ref = _publicar(puerta)
    with pytest.raises(ValueError, match="Personal en el bot"):
        puerta.destinatario(ref, "ENAV", "9999", "PRUEBA, X", "whatsapp", CELULAR, _token()[1])
    # Los roles no tocan las tablas directamente.
    with pytest.raises(psycopg.errors.InsufficientPrivilege), psycopg.connect(_como("gestion_tablero")) as cn:
        cn.execute("SELECT * FROM fila.cartelera_destinatario")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), psycopg.connect(_como("fila_publico")) as cn:
        cn.execute("SELECT fila.cartelera_estado(ARRAY['x'])")
