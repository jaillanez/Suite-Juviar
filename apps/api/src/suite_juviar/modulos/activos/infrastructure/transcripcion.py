"""Audio a texto con un servicio externo compatible con OpenAI (OpenAI Whisper o Groq).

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
import os
import urllib.error
import urllib.request
from uuid import uuid4

MAXIMO_AUDIO = 5_000_000
AGENTE = "SuiteJuviar/1.0 (mantenimiento por WhatsApp)"
EXTENSIONES = {"audio/ogg": "ogg", "audio/mpeg": "mp3", "audio/mp4": "m4a", "audio/aac": "aac",
               "audio/amr": "amr"}


def clave() -> str:
    return (os.getenv("SJ_IA_TRANSCRIPCION_API_KEY") or "").strip()


def disponible() -> bool:
    return bool(clave())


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
    """El texto del audio. ValueError si el archivo no sirve; RuntimeError si el servicio falló."""
    if tipo not in EXTENSIONES or not 0 < len(contenido) <= MAXIMO_AUDIO:
        raise ValueError("Audio de tipo o tamaño no admitido.")
    if not clave():
        raise RuntimeError("Falta SJ_IA_TRANSCRIPCION_API_KEY.")
    cuerpo, cabecera = _formulario(
        {"model": (os.getenv("SJ_IA_TRANSCRIPCION_MODELO") or "whisper-1").strip(), "language": "es",
         "response_format": "json", "temperature": "0"},
        contenido, f"audio.{EXTENSIONES[tipo]}", tipo)
    solicitud = urllib.request.Request(
        _direccion(), data=cuerpo, method="POST",
        # Sin User-Agent propio, el firewall de Groq (Cloudflare) rechaza a «Python-urllib» con 403.
        headers={"Authorization": f"Bearer {clave()}", "Content-Type": cabecera, "User-Agent": AGENTE,
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(solicitud, timeout=120) as respuesta:
            datos = json.loads(respuesta.read(1_000_000))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"El servicio de transcripción respondió con error {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        # El mensaje de error del servicio nunca lleva la clave; igual no se copia entero.
        raise RuntimeError(f"El servicio de transcripción no respondió ({exc.__class__.__name__}).") from exc
    texto = datos.get("text") if isinstance(datos, dict) else None
    if not isinstance(texto, str):
        raise RuntimeError("El servicio de transcripción devolvió una respuesta inesperada.")  # noqa: TRY004
    return texto[:5000]
