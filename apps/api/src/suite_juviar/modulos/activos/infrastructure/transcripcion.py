"""Audio a texto con servicios externos: DeepSeek primero y, de respaldo, uno compatible con OpenAI.

DeepSeek (``POST https://api.deepseek.com/v1/tools/asr``) usa la misma clave que la interpretación
(SJ_IA_DEEPSEEK_API_KEY) y acepta Ogg Opus (las notas de voz de WhatsApp) de hasta 120 s y 8 MiB.
Si DeepSeek no está, no acepta el audio (otro formato, muy largo) o falla, se usa el de respaldo.

``POST {SJ_IA_TRANSCRIPCION_URL}/audio/transcriptions`` con el archivo, el modelo y el idioma
(«es»). Variables de entorno de Gestión:
  * SJ_IA_TRANSCRIPCION_API_KEY: la clave del servicio. Sin clave no se transcribe y el bot le
    pide a la persona que mande el trabajo por escrito.
  * SJ_IA_TRANSCRIPCION_URL: por defecto https://api.openai.com/v1 (Groq:
    https://api.groq.com/openai/v1).
  * SJ_IA_TRANSCRIPCION_MODELO: por defecto whisper-1 (Groq: whisper-large-v3-turbo).

El audio SALE de la empresa hacia ese servicio; no se guarda en ningún lado: sólo queda el texto.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from uuid import uuid4

MAXIMO_AUDIO = 5_000_000
AGENTE = "SuiteJuviar/1.0 (mantenimiento por WhatsApp)"
_registro = logging.getLogger(__name__)
TIEMPO_MAXIMO = 45  # segundos por pedido: un servicio lento no frena a los demás mensajes


class AudioRechazado(ValueError):
    """El servicio no acepta este audio: se le pide a la persona que lo escriba, sin reintentar."""
EXTENSIONES = {"audio/ogg": "ogg", "audio/mpeg": "mp3", "audio/mp4": "m4a", "audio/aac": "aac",
               "audio/amr": "amr"}


DEEPSEEK_ASR = "https://api.deepseek.com/v1/tools/asr"
_NO = {"0", "no", "false", "apagado"}


def clave() -> str:
    return (os.getenv("SJ_IA_TRANSCRIPCION_API_KEY") or "").strip()


def clave_deepseek() -> str:
    if os.getenv("SJ_MANTENIMIENTO_IA_EXTERNA", "si").strip().lower() in _NO:
        return ""
    return (os.getenv("SJ_IA_DEEPSEEK_API_KEY") or os.getenv("SJ_SALUD_IA_API_KEY") or "").strip()


def disponible() -> bool:
    return bool(clave() or clave_deepseek())


def _pedir(direccion: str, clave_servicio: str, cuerpo: bytes, cabecera: str, nombre: str) -> str:
    solicitud = urllib.request.Request(
        direccion, data=cuerpo, method="POST",
        # Sin User-Agent propio, el firewall de Groq (Cloudflare) rechaza a «Python-urllib» con 403.
        headers={"Authorization": f"Bearer {clave_servicio}", "Content-Type": cabecera, "User-Agent": AGENTE,
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(solicitud, timeout=TIEMPO_MAXIMO) as respuesta:
            datos = json.loads(respuesta.read(1_000_000))
    except urllib.error.HTTPError as exc:
        if 400 <= exc.code < 500 and exc.code not in (408, 429):
            # Rechazo del audio (formato, largo, tamaño): reintentar no cambia nada.
            raise AudioRechazado(f"{nombre} no aceptó el audio (error {exc.code}).") from exc
        raise RuntimeError(f"{nombre} respondió con error {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        # El mensaje de error del servicio nunca lleva la clave; igual no se copia entero.
        raise RuntimeError(f"{nombre} no respondió ({exc.__class__.__name__}).") from exc
    texto = datos.get("text") if isinstance(datos, dict) else None
    if not isinstance(texto, str):
        raise RuntimeError(f"{nombre} devolvió una respuesta inesperada.")  # noqa: TRY004
    return texto[:5000]


def _con_deepseek(contenido: bytes) -> str:
    cuerpo, cabecera = _formulario({}, contenido, "audio.ogg", "audio/ogg")
    return _pedir(DEEPSEEK_ASR, clave_deepseek(), cuerpo, cabecera, "DeepSeek")


def _con_respaldo(contenido: bytes, tipo: str) -> str:
    cuerpo, cabecera = _formulario(
        {"model": (os.getenv("SJ_IA_TRANSCRIPCION_MODELO") or "whisper-1").strip(), "language": "es",
         "response_format": "json", "temperature": "0"},
        contenido, f"audio.{EXTENSIONES[tipo]}", tipo)
    return _pedir(_direccion(), clave(), cuerpo, cabecera, "El servicio de transcripción")


def _direccion() -> str:
    base = (os.getenv("SJ_IA_TRANSCRIPCION_URL") or "https://api.openai.com/v1").strip().rstrip("/")
    if not base.startswith("https://"):
        raise RuntimeError("SJ_IA_TRANSCRIPCION_URL tiene que ser https.")
    return f"{base}/audio/transcriptions"


def _formulario(campos: dict[str, str], contenido: bytes, nombre: str, tipo: str) -> tuple[bytes, str]:
    limite = f"----suite{uuid4().hex}"
    partes = []
    for campo, valor in campos.items():
        partes.append(f'--{limite}\r\nContent-Disposition: form-data; name="{campo}"\r\n\r\n{valor}\r\n'.encode())
    partes.append(f'--{limite}\r\nContent-Disposition: form-data; name="file"; filename="{nombre}"\r\n'
                  f"Content-Type: {tipo}\r\n\r\n".encode() + contenido + b"\r\n")
    partes.append(f"--{limite}--\r\n".encode())
    return b"".join(partes), f"multipart/form-data; boundary={limite}"


def transcribir(contenido: bytes, tipo: str) -> str:
    """El texto del audio. ValueError si el archivo no sirve; RuntimeError si fallaron los servicios."""
    if tipo not in EXTENSIONES or not 0 < len(contenido) <= MAXIMO_AUDIO:
        raise ValueError("Audio de tipo o tamaño no admitido.")
    if not disponible():
        raise RuntimeError("No hay servicio de transcripción configurado.")
    fallas: list[str] = []
    pasajera = False  # alguna falla que se puede arreglar reintentando más tarde
    if clave_deepseek() and tipo == "audio/ogg":
        try:
            return _con_deepseek(contenido)
        except (RuntimeError, AudioRechazado) as exc:
            fallas.append(str(exc))
            pasajera = pasajera or not isinstance(exc, AudioRechazado)
            _registro.warning("DeepSeek no pudo transcribir el audio, se prueba el respaldo: %s", exc)
    if clave():
        try:
            return _con_respaldo(contenido, tipo)
        except (RuntimeError, AudioRechazado) as exc:
            fallas.append(str(exc))
            pasajera = pasajera or not isinstance(exc, AudioRechazado)
    motivo = " / ".join(fallas) or "Ningún servicio acepta este tipo de audio."
    if pasajera:
        raise RuntimeError(motivo)
    raise AudioRechazado(motivo)
