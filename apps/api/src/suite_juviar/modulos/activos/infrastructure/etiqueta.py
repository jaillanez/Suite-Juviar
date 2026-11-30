"""Código del equipo en la foto de su etiqueta, leído en el servidor (la foto no sale de la empresa).

La etiqueta que imprime la suite (zebra.py) tiene el código en un código de barras (Code 128) y
escrito. Primero se buscan códigos de barras o QR con ZXing (``zxing-cpp``, el mismo que lee el QR
de las facturas) sobre algunas versiones de la foto; si no aparece ninguno, se lee el texto con
tesseract. Devuelve los textos encontrados; el que decide si es un código válido es Gestión.
"""

from __future__ import annotations

import io
import logging
import time

from PIL import Image, ImageOps

from suite_juviar.plataforma.ocr import leer_texto_imagen

try:
    import zxingcpp
except ImportError:  # pragma: no cover - la imagen de Gestión la instala
    zxingcpp = None

_registro = logging.getLogger(__name__)
MAXIMO_PIXELES = 25_000_000
LADO_TRABAJO = 2000
TIEMPO_MAXIMO = 3.0


def _abrir(contenido: bytes) -> Image.Image | None:
    try:
        imagen = Image.open(io.BytesIO(contenido))
        if imagen.width * imagen.height > MAXIMO_PIXELES:
            return None
        imagen.draft("RGB", (LADO_TRABAJO, LADO_TRABAJO))
        imagen = ImageOps.exif_transpose(imagen)
        imagen.load()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    imagen = imagen.convert("RGB")
    if max(imagen.size) > LADO_TRABAJO:
        imagen.thumbnail((LADO_TRABAJO, LADO_TRABAJO), Image.Resampling.LANCZOS)
    return imagen


def _variantes(imagen: Image.Image):
    gris = ImageOps.autocontrast(imagen.convert("L"), cutoff=1)
    yield imagen
    yield gris
    yield gris.rotate(90, expand=True)
    yield gris.point(lambda v: 0 if v < 128 else 255)


def leer(contenido: bytes) -> list[str]:
    imagen = _abrir(contenido)
    if imagen is None:
        return []
    encontrados: list[str] = []
    if zxingcpp is not None:
        limite = time.monotonic() + TIEMPO_MAXIMO
        for variante in _variantes(imagen):
            try:
                codigos = zxingcpp.read_barcodes(variante)
            except (ValueError, RuntimeError) as exc:
                _registro.debug("Pasada de lectura de etiqueta fallida: %s", exc)
                codigos = []
            for codigo in codigos:
                texto = (codigo.text or "").strip()[:200]
                if texto and texto not in encontrados:
                    encontrados.append(texto)
            if encontrados or time.monotonic() > limite:
                break
    if not encontrados:
        salida = io.BytesIO()
        imagen.convert("L").save(salida, "PNG")
        texto = leer_texto_imagen(salida.getvalue(), ".png", timeout=20)
        encontrados = [linea.strip()[:200] for linea in texto.splitlines() if linea.strip()][:40]
    return encontrados
