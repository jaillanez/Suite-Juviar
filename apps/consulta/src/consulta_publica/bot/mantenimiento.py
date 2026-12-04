"""Trabajo hecho por el personal de Mantenimiento, por WhatsApp (infra/047).

Quien está marcado como «Mantenimiento» en «Personal en el bot» cuenta lo que hizo con un texto,
un audio o una foto de la etiqueta del equipo. El bot lo deja en la DMZ; Gestión lo interpreta y
le devuelve un resumen con botones («Confirmar», «Corregir», «Cancelar») o una pregunta (qué
equipo, qué tarea). Lo que la persona contesta vuelve a la DMZ enganchado a ese mensaje.

El bot no interpreta: sólo decide a dónde va cada mensaje.
  * Certificado o EPP (palabras de RRHH): sigue yendo a RRHH, como siempre.
  * Con una pregunta de Gestión abierta: es la respuesta.
  * Salida a taller o remito («Bomba 3 sale a taller Pérez para cambio de sello»): también queda
    para Gestión, que reconoce el equipo, la bodega, el taller y el motivo, se lo muestra a la
    persona para que lo confirme y recién ahí arma el remito (o lo deja en la bandeja del
    Encargado, según Parámetros).
  * Aviso de falla sin salida: el mensaje para el Encargado (infra/041), como siempre.
  * Trabajo hecho (palabras como «hice», «cambié», «todo bien», «40 minutos», o un audio): se
    registra para que Gestión lo interprete.
  * Si no está claro, pregunta con botones y retoma el mensaje con la respuesta.
  * Foto sin texto y, dentro de los 5 minutos, un audio o un texto: van juntos a Gestión como un
    solo pedido (la foto sirve para leer la etiqueta y, si es una salida a taller, va al remito).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from . import transporte
from .chattigo import ErrorChattigo

log = logging.getLogger("bot.mantenimiento")

MAXIMO_AUDIO = 5_000_000  # unos 5 minutos de nota de voz; más largo, que lo mande por partes
MINIMO_AUDIO = 200
MAXIMO_FOTO, MINIMO_FOTO = 3_000_000, 1000

CONFIRMAR, CORREGIR, CANCELAR = "Confirmar", "Corregir", "Cancelar"
TRABAJO, FALLA, RRHH = "Trabajo hecho", "Falla o salida", "Certificado o EPP"
INTENCIONES = [TRABAJO, FALLA, RRHH]

AYUDA_TRABAJO = ("Trabajo hecho: contá qué hiciste, con texto o con un audio, por ejemplo "
                 "«BOM-1 revisión semanal, todo bien, 40 minutos». Si no sabés el código, mandá una foto "
                 "de la etiqueta del equipo.")
PREGUNTA_INTENCION = "¿Qué querés hacer con este mensaje?"
PREGUNTA_FOTO = ("¿Qué es esta foto? Tocá una opción, o mandá un audio o un texto contando qué es (por ejemplo "
                 "«la bomba 3 sale al taller Pérez para cambio de sello»).")
MINUTOS_FOTO = 5  # la foto sin texto espera este tiempo el audio o el texto que la explica
RECIBIDO_CON_FOTO = ("Recibido, junto con la foto. En un momento te mandamos lo que entendimos para que lo "
                     "confirmes.")
RECIBIDO_TRABAJO = "Recibido. En un momento te mandamos lo que entendimos para que lo confirmes."
RECIBIDO_AUDIO = "Recibimos tu audio. En un momento te mandamos lo que entendimos para que lo confirmes."
RECIBIDA_RESPUESTA = "Recibido, lo estamos viendo. En un momento te escribimos."
GUARDANDO = "Recibido. En un momento te confirmamos que quedó guardado."
CANCELADO = "Listo, no se guardó nada."
PEDIR_CORRECCION_TRABAJO = ("Mandá de nuevo el mensaje corregido, o decinos qué hay que cambiar "
                            "(con texto o con un audio).")
REPETIR_MENSAJE = "No encontramos el mensaje anterior: mandalo de nuevo, por favor."
AUDIO_NO_ADMITIDO = "El audio no se pudo recibir (formato o tamaño). Mandalo de nuevo o escribilo."
ARCHIVO_NO_ADMITIDO = "Para el trabajo hecho mandá texto, un audio o una foto de la etiqueta del equipo."

_CERTIFICADO_O_EPP = re.compile(
    r"\b(certificados?|m[eé]dic[oa]s?|reposo|licencias?|epp|guantes?|botin(es)?|botín|calzado|cascos?|"
    r"ropa|anteojos?|protector(es)?)\b", re.IGNORECASE)
_SALIDA = re.compile(r"\b(salida|sale|salen|taller|remito)\b", re.IGNORECASE)
_FALLA = re.compile(
    r"\b(falla|fallando|rot[oa]s?|romp\w*|no anda|no funciona|no arranca|pierde|p[eé]rdida|se par[oó]|"
    r"se trab[oó]|aver[ií]a\w*|quemad[oa]|urgente)\b", re.IGNORECASE)
_TRABAJO = re.compile(
    r"\b(hice|hicimos|hecho|hecha|revis[eé]|revisamos|revisi[oó]n|cambi[eé]|cambiamos|engras\w*|lubric\w*|"
    r"limpi[eé]|limpiamos|limpieza|ajust[eé]|ajustamos|calibr\w*|termin[eé]|terminamos|listo|"
    r"preventivo|service|sin novedad|todo (?:bien|ok|en orden)|\d+\s*(?:min|mins|minutos|hs|horas)|"
    # La lectura del contador de uso (horómetro, ciclos o km), sola o con el trabajo.
    r"hor[oó]metro|contador|cuentakil[oó]metros|kilometraje|\d+\s*(?:ciclos|km))\b",
    re.IGNORECASE)
_SALUDO = re.compile(r"^\W*(hola|buen[oa]s?(?: d[ií]as?| tardes| noches)?|qu[eé] tal|menu|men[uú]|ayuda)\W*$",
                     re.IGNORECASE)


@dataclass
class Contestacion:
    """Lo que el bot le contesta a la persona: texto, botones (opcional) y si quedó algo registrado."""

    texto: str
    registro: bool = False
    opciones: list[str] = field(default_factory=list)
    registro_id: int | None = None  # el mensaje que quedó en la DMZ, para engancharle otro


def es_audio(pendiente) -> bool:
    return getattr(pendiente, "tipo", "") == "audio" or str(getattr(pendiente, "media_tipo", "") or "").startswith(
        "audio/")


def tipo_audio(contenido: bytes) -> str | None:
    """Tipo del audio por sus primeros bytes, no por lo que dice el mensaje."""
    if contenido.startswith(b"OggS"):
        return "audio/ogg"
    if contenido.startswith(b"#!AMR"):
        return "audio/amr"
    if contenido[4:8] == b"ftyp":
        return "audio/mp4"
    if contenido.startswith(b"ID3"):
        return "audio/mpeg"
    if len(contenido) > 1 and contenido[0] == 0xFF and (contenido[1] & 0xF6) == 0xF0:
        return "audio/aac"  # ADTS
    if len(contenido) > 1 and contenido[0] == 0xFF and (contenido[1] & 0xE0) == 0xE0:
        return "audio/mpeg"
    return None


def tipo_foto(contenido: bytes) -> str | None:
    if contenido.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if contenido[:4] == b"RIFF" and contenido[8:12] == b"WEBP":
        return "image/webp"
    return None


def clasificar(pendiente) -> str:
    """trabajo, salida (a taller o remito: se confirma con Gestión), falla (al Encargado, como
    siempre), saludo o dudoso."""
    texto = (pendiente.texto or "").strip()
    if es_audio(pendiente):
        return "trabajo"  # si era una falla, Gestión lo detecta y pregunta
    salida, falla, trabajo = bool(_SALIDA.search(texto)), bool(_FALLA.search(texto)), bool(_TRABAJO.search(texto))
    if salida and not trabajo:
        return "salida"
    if falla and not trabajo:
        return "falla"
    if trabajo and not (salida or falla):
        return "trabajo"
    if not texto and not getattr(pendiente, "media_id", None):
        return "saludo"
    if _SALUDO.match(texto) and not getattr(pendiente, "media_id", None):
        return "saludo"
    return "dudoso"


def opcion_elegida(texto: str | None, opciones: list[str] | None) -> str | None:
    """La opción que tocó o escribió la persona: el id del botón (``op:<opción>``), el número o el
    texto de la opción."""
    texto = (texto or "").strip()
    opciones = list(opciones or [])
    texto = texto.removeprefix("op:")
    if texto.isdigit() and opciones and 1 <= int(texto) <= len(opciones):
        return opciones[int(texto) - 1]
    for opcion in opciones:
        if texto.casefold() == opcion.casefold():
            return opcion
    return None


def _bajar(salida, pendiente, maximo: int) -> bytes | None:
    try:
        contenido, _ = salida.descargar_media(pendiente.media_id, maximo=maximo)
    except (ErrorChattigo, transporte.ErrorTransporte, AttributeError, OSError) as exc:
        log.warning("no se pudo bajar el archivo de %s: %s", pendiente.id, exc)
        return None
    return contenido


def registrar(bot, salida, pendiente, responde_a: int | None = None) -> Contestacion:
    """Deja el mensaje (texto, audio o foto) para que Gestión lo interprete."""
    texto = (pendiente.texto or "").strip()
    tipo, archivo, archivo_tipo = "texto", None, None
    if es_audio(pendiente):
        contenido = _bajar(salida, pendiente, MAXIMO_AUDIO) if getattr(pendiente, "media_id", None) else None
        archivo_tipo = tipo_audio(contenido) if contenido else None
        if contenido is None or archivo_tipo is None or not MINIMO_AUDIO <= len(contenido) <= MAXIMO_AUDIO:
            return Contestacion(AUDIO_NO_ADMITIDO)
        tipo, archivo = "audio", contenido
    elif getattr(pendiente, "tipo", "") == "image" and getattr(pendiente, "media_id", None):
        contenido = _bajar(salida, pendiente, MAXIMO_FOTO)
        archivo_tipo = tipo_foto(contenido) if contenido else None
        if contenido is None or archivo_tipo is None or not MINIMO_FOTO <= len(contenido) <= MAXIMO_FOTO:
            if not texto:
                return Contestacion("La foto no se pudo recibir (formato o tamaño): mandala de nuevo.")
            archivo_tipo = None  # sigue con el texto solo
        else:
            tipo, archivo = "foto", contenido
    elif getattr(pendiente, "media_id", None):
        return Contestacion(ARCHIVO_NO_ADMITIDO)
    if tipo == "texto" and not texto:
        return Contestacion(AYUDA_TRABAJO)
    try:
        registro_id = bot.registrar_trabajo(pendiente.telefono, tipo, texto, archivo, archivo_tipo, responde_a)
    except ValueError as exc:
        return Contestacion(f"No se pudo registrar: {exc}.")
    if responde_a is not None:
        return Contestacion(RECIBIDA_RESPUESTA, True, registro_id=registro_id)
    return Contestacion(RECIBIDO_AUDIO if tipo == "audio" else RECIBIDO_TRABAJO, True, registro_id=registro_id)


def _juntar_con_foto(bot, salida, foto, pendiente) -> Contestacion:
    """La foto sin texto y el audio o texto que la explica van a Gestión como un solo pedido: el
    mensaje queda enganchado a la foto."""
    bot.tomar_pregunta_intencion(pendiente.telefono)
    con_foto = registrar(bot, salida, foto)
    if con_foto.registro_id is None:  # la foto ya no se pudo bajar: sigue el mensaje solo
        return registrar(bot, salida, pendiente)
    respuesta = registrar(bot, salida, pendiente, responde_a=con_foto.registro_id)
    if respuesta.registro:
        respuesta.texto = RECIBIDO_CON_FOTO
    return respuesta


def responder_pregunta(bot, salida, pendiente, pregunta: dict) -> Contestacion:
    """La persona contesta lo que le preguntó Gestión (el resumen o qué equipo, qué tarea…)."""
    opciones = list(pregunta.get("opciones") or [])
    eleccion = opcion_elegida(pendiente.texto, opciones) if not getattr(pendiente, "media_id", None) else None
    if pregunta.get("pregunta") == "confirmar" and eleccion == CORREGIR:
        bot.pedir_correccion_mantenimiento(pregunta["id"], pendiente.telefono)
        return Contestacion(PEDIR_CORRECCION_TRABAJO, True)
    if eleccion is not None:
        try:
            bot.registrar_trabajo(pendiente.telefono, "texto", eleccion, None, None, pregunta["id"])
        except ValueError as exc:
            return Contestacion(f"No se pudo registrar: {exc}.")
        texto = {CONFIRMAR: GUARDANDO, CANCELAR: CANCELADO}.get(eleccion, RECIBIDA_RESPUESTA)
        return Contestacion(texto, True)
    # Otra cosa (un texto, un audio, una foto): es la corrección o el dato que se le pidió.
    return registrar(bot, salida, pendiente, responde_a=pregunta["id"])


Derivar = Callable[[str, object], tuple[str, bool]]


def atender(bot, salida, pendiente, derivar: Derivar) -> Contestacion | None:
    """Mensaje de una persona de Mantenimiento. None: sigue el camino de siempre (RRHH, el
    mensaje para el Encargado o el saludo). ``derivar(destino, pendiente)`` manda un mensaje a
    esos caminos (destino: certificado, epp o mantenimiento)."""
    texto = (pendiente.texto or "").strip()
    con_archivo = bool(getattr(pendiente, "media_id", None))
    intencion = None if con_archivo else opcion_elegida(texto, INTENCIONES)
    if intencion is not None and not texto.isdigit():
        # Tocó un botón de «¿Qué querés hacer con este mensaje?» (o escribió la opción).
        return _retomar(bot, salida, pendiente, intencion, derivar) or Contestacion(REPETIR_MENSAJE)
    if _CERTIFICADO_O_EPP.search(texto):
        return None
    explica = es_audio(pendiente) or (not con_archivo and texto and not _SALUDO.match(texto))
    if intencion is None and explica:
        foto = bot.foto_esperando(pendiente.telefono, MINUTOS_FOTO)
        if foto is not None:
            return _juntar_con_foto(bot, salida, foto, pendiente)
    pregunta = bot.pregunta_mantenimiento(pendiente.telefono)
    if pregunta:
        return responder_pregunta(bot, salida, pendiente, pregunta)
    if intencion is not None:  # contestó con el número (simulador o Chattigo)
        retomado = _retomar(bot, salida, pendiente, intencion, derivar)
        if retomado is not None:
            return retomado
    clase = clasificar(pendiente)
    if clase == "trabajo":
        return registrar(bot, salida, pendiente)
    if clase == "salida":  # Gestión arma la salida a taller y la persona la confirma antes del remito
        return registrar(bot, salida, pendiente)
    if clase == "falla":  # aviso de falla: el mensaje para el Encargado, como siempre
        return Contestacion(*derivar("mantenimiento", pendiente))
    if clase == "dudoso":
        bot.guardar_pregunta_intencion(pendiente.telefono, pendiente.id)
        foto_sola = getattr(pendiente, "tipo", "") == "image" and not texto
        return Contestacion(PREGUNTA_FOTO if foto_sola else PREGUNTA_INTENCION, False, list(INTENCIONES))
    return None  # saludo: lo de siempre


def _retomar(bot, salida, pendiente, intencion: str, derivar: Derivar) -> Contestacion | None:
    """Sigue con el mensaje por el que se preguntó, por el camino que eligió la persona."""
    original = bot.tomar_pregunta_intencion(pendiente.telefono)
    if original is None:
        return None
    if intencion == TRABAJO:
        return registrar(bot, salida, original)
    if intencion == FALLA:
        if _SALIDA.search(original.texto or "") and not es_audio(original):
            return registrar(bot, salida, original)  # salida a taller: se confirma antes del remito
        return Contestacion(*derivar("mantenimiento", original))
    con_archivo = getattr(original, "tipo", "") in {"image", "document"} and not es_audio(original)
    return Contestacion(*derivar("certificado" if con_archivo else "epp", original))
