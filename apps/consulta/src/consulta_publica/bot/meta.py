"""Normalización defensiva del payload Meta reenviado por Chattigo."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime

_TELEFONO = re.compile(r"^\d{8,20}$")
_MEDIA = re.compile(r"^[A-Za-z0-9._-]{1,200}$")
_MAX_TEXTO = 1000
# Archivos que el bot acepta: los mismos que Selección lee de los CV del mail (PDF y fotos).
TIPOS_ARCHIVO = {"application/pdf", "image/jpeg", "image/png", "image/webp"}
# Audios: notas de voz de WhatsApp (ogg/opus) y archivos de audio comunes (infra/047). Sólo los
# usa el personal de Mantenimiento para contar el trabajo hecho.
TIPOS_AUDIO = {"audio/ogg", "audio/mpeg", "audio/mp4", "audio/aac", "audio/amr"}
_NOMBRE_INVALIDO = re.compile(r"[^\w .()-]", re.UNICODE)


@dataclass(frozen=True)
class MensajeEntrante:
    wamid: str
    telefono: str
    tipo: str
    texto: str | None
    enviado_en: datetime | None
    media_id: str | None = None  # foto o documento que mandó: se baja después con este identificador
    media_nombre: str | None = None  # nombre del documento, como lo mandó
    media_tipo: str | None = None  # tipo declarado (sólo los de TIPOS_ARCHIVO)


def _texto(mensaje: dict) -> str | None:
    tipo = mensaje.get("type")
    if tipo == "text":
        return (mensaje.get("text") or {}).get("body")
    if tipo == "button":
        # Botón de respuesta rápida de una plantilla. Los de «Confirmo» / «No puedo» (infra/051)
        # traen su dato ``cf:<confirmación>:si|no``, que dice a qué aviso responde.
        boton = mensaje.get("button") or {}
        dato = boton.get("payload")
        if isinstance(dato, str) and re.fullmatch(r"cf:\d{1,18}:(si|no)", dato):
            return dato
        # «Leído» de un aviso de la cartelera (infra/056): ``lc:<número del mensaje>``.
        if isinstance(dato, str) and re.fullmatch(r"lc:\d{1,18}", dato):
            return dato
        return boton.get("text")
    if tipo == "interactive":
        interactivo = mensaje.get("interactive") or {}
        respuesta = interactivo.get("button_reply") or interactivo.get("list_reply") or {}
        # Los botones y listas que manda el bot llevan un id estable (``op:<opción completa>`` o
        # ``pag:<desde>`` para «Ver más…»): vale más que el título, que puede venir recortado.
        identificador = respuesta.get("id")
        if isinstance(identificador, str) and identificador.startswith(("op:", "pag:")):
            return identificador
        return respuesta.get("title")
    if tipo in {"image", "document"}:
        return (mensaje.get(tipo) or {}).get("caption") or None
    return None


def _media(mensaje: dict) -> tuple[str | None, str | None, str | None]:
    """Identificador, nombre y tipo de la foto, el documento o el audio. Un tipo que no está en la
    lista no se baja: queda sólo el texto que lo acompaña."""
    tipo_mensaje = mensaje.get("type")
    if tipo_mensaje not in {"image", "document", "audio"}:
        return None, None, None
    datos = mensaje.get(tipo_mensaje) or {}
    valor = str(datos.get("id") or "")
    defecto = {"image": "image/jpeg", "audio": "audio/ogg"}.get(tipo_mensaje, "")
    mime = str(datos.get("mime_type") or defecto).split(";")[0]  # «audio/ogg; codecs=opus»
    mime = mime.strip().lower()
    admitidos = TIPOS_AUDIO if tipo_mensaje == "audio" else TIPOS_ARCHIVO
    if not _MEDIA.fullmatch(valor) or mime not in admitidos:
        return None, None, None
    nombre = None
    if tipo_mensaje == "document":
        limpio = _NOMBRE_INVALIDO.sub("", str(datos.get("filename") or "")).strip()[:120]
        nombre = limpio or None
    return valor, nombre, mime


def extraer_mensajes(payload: object, numero_id: str | None = None) -> list[MensajeEntrante]:
    """Con numero_id, sólo los mensajes que llegaron a ese número (una app de Meta puede
    tener varios números: los de otro sistema no entran al bot)."""
    if not isinstance(payload, dict):
        return []
    salida: list[MensajeEntrante] = []
    for entrada in payload.get("entry") or []:
        for cambio in (entrada or {}).get("changes") or []:
            valor = (cambio or {}).get("value") or {}
            if numero_id is not None and str(
                    (valor.get("metadata") or {}).get("phone_number_id") or "") != numero_id:
                continue
            for mensaje in valor.get("messages") or []:
                if not isinstance(mensaje, dict):
                    continue
                wamid = mensaje.get("id")
                telefono = str(mensaje.get("from") or "")
                if not wamid or not _TELEFONO.fullmatch(telefono):
                    continue
                texto = _texto(mensaje)
                media_id, media_nombre, media_tipo = _media(mensaje)
                marca = mensaje.get("timestamp")
                salida.append(
                    MensajeEntrante(
                        wamid=str(wamid)[:200],
                        telefono=telefono,
                        tipo=str(mensaje.get("type") or "desconocido")[:30],
                        texto=texto[:_MAX_TEXTO] if isinstance(texto, str) else None,
                        media_id=media_id,
                        media_nombre=media_nombre,
                        media_tipo=media_tipo,
                        enviado_en=(
                            datetime.fromtimestamp(int(marca), UTC)
                            if str(marca or "").isdigit()
                            else None
                        ),
                    )
                )
    return salida


@dataclass(frozen=True)
class EstadoEnvio:
    """Meta avisa qué pasó con un mensaje que mandó el bot: se usa sólo para «entregado»."""

    wamid: str
    momento: datetime | None


def extraer_entregas(payload: object, numero_id: str | None = None) -> list[EstadoEnvio]:
    """Los avisos de Meta de que un mensaje llegó al celular («delivered» o «read»)."""
    if not isinstance(payload, dict):
        return []
    salida: list[EstadoEnvio] = []
    for entrada in payload.get("entry") or []:
        for cambio in (entrada or {}).get("changes") or []:
            valor = (cambio or {}).get("value") or {}
            if numero_id is not None and str(
                    (valor.get("metadata") or {}).get("phone_number_id") or "") != numero_id:
                continue
            for estado in valor.get("statuses") or []:
                if not isinstance(estado, dict) or estado.get("status") not in {"delivered", "read"}:
                    continue
                wamid = str(estado.get("id") or "")
                if not _MEDIA.fullmatch(wamid):
                    continue
                marca = estado.get("timestamp")
                salida.append(EstadoEnvio(
                    wamid=wamid,
                    momento=datetime.fromtimestamp(int(marca), UTC) if str(marca or "").isdigit() else None,
                ))
    return salida
