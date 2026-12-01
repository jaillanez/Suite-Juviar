"""Tablets de guardia: los usuarios de la consola del portón de cada bodega.

Gestión las administra en la base DMZ con las funciones de infra/035 y 048 (rol
gestion_tablero): alta, cambio de nombre, sede o celular, clave nueva, baja y reactivación.
Nunca se borra un usuario ni se leen los hashes de las claves.

La clave nueva sale de dos maneras:
  * provisoria: se muestra una sola vez y la tablet la cambia al entrar;
  * enlace por WhatsApp al celular cargado (infra/048): no hay clave provisoria a la vista (la
    que queda es al azar y nadie la conoce); la persona elige su clave en la página
    /guardia/clave de la fila. El enlace sirve una vez y vence a las 24 horas; del código sólo
    se guarda el SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, BeforeValidator, Field

from suite_juviar.plataforma.identidad.api.dependencias import SesionActual, exigir_permiso
from suite_juviar.plataforma.terceros.telefono import TelefonoInvalido
from suite_juviar.plataforma.terceros.telefono import normalizar as normalizar_telefono

from .tablero_fila import _escribir, _leer

router = APIRouter(prefix="/guardias", tags=["guardias"])
Autorizado = Annotated[object, Depends(exigir_permiso("fila.contactos.gestionar"))]
Usuario = Annotated[str, Path(pattern=r"^[a-z0-9._-]{3,30}$")]

PLANTILLA_WHATSAPP = "enlace_clave_guardia"
SEDES = {"chimbas": "Chimbas", "lavalle": "Lavalle", "media-agua": "Media Agua"}


class DatosGuardia(BaseModel):
    nombre: str = Field(min_length=3, max_length=120)
    sede: str = Field(pattern=r"^[a-z0-9_-]{2,30}$")
    celular: str | None = Field(default=None, max_length=40)  # si no viene, no se toca


def _usuario_minusculas(valor: object) -> object:
    """El usuario no distingue mayúsculas ni espacios de los costados (la clave sí)."""
    return valor.strip().lower() if isinstance(valor, str) else valor


class AltaGuardia(DatosGuardia):
    usuario: Annotated[str, BeforeValidator(_usuario_minusculas), Field(pattern=r"^[a-z0-9._-]{3,30}$")]
    enviar_whatsapp: bool = False


class PedidoClave(BaseModel):
    enviar_whatsapp: bool = False


def _hash(clave: str) -> str:
    sal = secrets.token_bytes(16)
    derivada = hashlib.pbkdf2_hmac("sha256", clave.encode(), sal, 600_000)
    return f"pbkdf2_sha256$600000${sal.hex()}${derivada.hex()}"


def _celular(texto: str | None) -> str | None:
    if not (texto or "").strip():
        return None
    try:
        return normalizar_telefono(texto)
    except TelefonoInvalido as exc:
        raise HTTPException(400, f"Celular inválido: {exc}.") from exc


def _url_fila() -> str:
    return (os.getenv("SJ_URL_PUBLICA_FILA", "").strip() or "https://bot.juviar-enav.com.ar").rstrip("/")


def _mensaje(usuario: str, sede: str, token: str) -> tuple[str, list[str]]:
    """Texto (si Meta todavía no aprobó la plantilla) y parámetros de enlace_clave_guardia.

    Por texto el código va después de «#» (no viaja al servidor); el botón de la plantilla
    lleva la dirección fija /guardia/clave?t= y el código como sufijo (último parámetro)."""
    acceso = f"la consola de guardia de {SEDES.get(sede, sede.replace('-', ' ').title())}"
    texto = (f"Hola. Te dieron acceso a {acceso} con el usuario {usuario}. "
             f"Abrí este enlace para elegir tu clave:\n{_url_fila()}/guardia/clave#{token}\n\n"
             "El enlace vence en 24 horas y sirve una sola vez.")
    return texto, [acceso, usuario, token]


def _enviar_enlace(usuario: str, sede: str, actor: str) -> str:
    """Clave al azar que nadie conoce + enlace nuevo (anula los anteriores) + WhatsApp en la
    cola del bot, todo en una sola operación de la base. Devuelve los últimos 4 números."""
    token = secrets.token_urlsafe(32)  # 256 bits
    texto, parametros = _mensaje(usuario, sede, token)
    fila = _escribir(
        """SELECT * FROM fila.enlace_clave_guardia(%(usuario)s, %(token_hash)s, %(hash)s, %(texto)s,
                                                   %(parametros)s::jsonb, %(actor)s)""",
        {"usuario": usuario, "token_hash": hashlib.sha256(token.encode()).hexdigest(),
         "hash": _hash(secrets.token_urlsafe(24)), "texto": texto, "parametros": json.dumps(parametros),
         "actor": actor},
    )
    return f"…{fila.get('ultimos', '')}"


@router.get("")
def listar(_: Autorizado):
    return _leer(
        """SELECT g.usuario, g.nombre, g.sede, g.activo, g.debe_cambiar_clave, g.creado_por, g.creado_en,
                  g.ultimo_ingreso, g.celular,
                  e.creado_en AS enlace_creado_en, e.usado_en AS enlace_usado_en,
                  s.estado AS envio_estado, s.momento AS envio_momento, s.detalle AS envio_detalle
             FROM fila.guardia g
             LEFT JOIN LATERAL (SELECT x.aviso_id, x.creado_en, x.usado_en FROM fila.guardia_enlace_clave x
                                 WHERE x.usuario = g.usuario ORDER BY x.creado_en DESC LIMIT 1) e ON true
             LEFT JOIN LATERAL fila.estado_envios_clave(ARRAY[e.aviso_id]) s ON true
            ORDER BY g.activo DESC, g.sede, g.nombre""",
        {},
    )


@router.get("/{usuario}/historial")
def historial(usuario: Usuario, _: Autorizado):
    return _leer(
        """SELECT tipo, actor, detalle, momento FROM fila.guardia_evento
            WHERE usuario = %(usuario)s ORDER BY momento DESC LIMIT 50""",
        {"usuario": usuario},
    )


@router.post("", status_code=201)
def crear(datos: AltaGuardia, sesion: SesionActual, _: Autorizado):
    celular = _celular(datos.celular)
    if datos.enviar_whatsapp and not celular:
        raise HTTPException(400, "Para mandar el enlace por WhatsApp cargá el celular.")
    clave = secrets.token_urlsafe(8)
    _escribir(
        "SELECT fila.crear_guardia(%(usuario)s, %(nombre)s, %(sede)s, %(hash)s, %(actor)s)",
        {"usuario": datos.usuario, "nombre": datos.nombre, "sede": datos.sede,
         "hash": _hash(clave), "actor": sesion.actor},
    )
    if celular:
        _escribir("SELECT fila.celular_guardia(%(usuario)s, %(celular)s, %(actor)s)",
                  {"usuario": datos.usuario, "celular": celular, "actor": sesion.actor})
    if not datos.enviar_whatsapp:
        return {"usuario": datos.usuario, "clave_temporal": clave}
    # La clave provisoria de recién no se muestra: el enlace la reemplaza por una al azar.
    try:
        destino = _enviar_enlace(datos.usuario, datos.sede, sesion.actor)
    except HTTPException as exc:
        return {"usuario": datos.usuario, "whatsapp": {
            "ok": False, "mensaje": f"La tablet quedó creada, pero no se pudo mandar el WhatsApp: {exc.detail} "
                                    "Probá de nuevo con «Clave nueva»."}}
    return {"usuario": datos.usuario, "whatsapp": {"ok": True, "destino": destino}}


@router.put("/{usuario}", status_code=204)
def modificar(usuario: Usuario, datos: DatosGuardia, sesion: SesionActual, _: Autorizado):
    _escribir(
        "SELECT fila.modificar_guardia(%(usuario)s, %(nombre)s, %(sede)s, %(actor)s)",
        {"usuario": usuario, "nombre": datos.nombre, "sede": datos.sede, "actor": sesion.actor},
    )
    if "celular" in datos.model_fields_set:
        _escribir("SELECT fila.celular_guardia(%(usuario)s, %(celular)s, %(actor)s)",
                  {"usuario": usuario, "celular": _celular(datos.celular), "actor": sesion.actor})


@router.post("/{usuario}/clave")
def nueva_clave(usuario: Usuario, sesion: SesionActual, _: Autorizado, pedido: PedidoClave | None = None):
    """Clave temporal nueva, o enlace por WhatsApp para elegirla. También reactiva una tablet
    deshabilitada."""
    if pedido is not None and pedido.enviar_whatsapp:
        filas = _leer("SELECT sede FROM fila.guardia WHERE usuario = %(usuario)s", {"usuario": usuario})
        if not filas:
            raise HTTPException(404, "Esa tablet no existe.")
        return {"usuario": usuario, "whatsapp": {
            "ok": True, "destino": _enviar_enlace(usuario, filas[0]["sede"], sesion.actor)}}
    clave = secrets.token_urlsafe(8)
    _escribir(
        "SELECT fila.nueva_clave_guardia(%(usuario)s, %(hash)s, %(actor)s)",
        {"usuario": usuario, "hash": _hash(clave), "actor": sesion.actor},
    )
    return {"usuario": usuario, "clave_temporal": clave}


@router.post("/{usuario}/baja", status_code=204)
def baja(usuario: Usuario, sesion: SesionActual, _: Autorizado):
    _escribir("SELECT fila.baja_guardia(%(usuario)s, %(actor)s)", {"usuario": usuario, "actor": sesion.actor})
