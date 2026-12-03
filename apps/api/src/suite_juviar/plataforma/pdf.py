"""Lectura segura de PDF dentro del servidor: primeras páginas como imágenes y su texto.

La usan los módulos que reciben papeles en PDF (certificados médicos, facturas de proveedores).
Nada sale del servidor. Un PDF roto, demasiado grande o con páginas absurdas no se lee.
"""

from __future__ import annotations

import io
import math
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

TAMANO_MAXIMO = 15 * 1024 * 1024
MAXIMO_PIXELES = 12_000_000  # una página dibujada nunca pasa de esto (≈ A4 a 300 ppp)
ESCALA_MINIMA = 0.25  # una página que habría que achicar más que esto es absurda: se saltea


def escala_segura(ancho: float, alto: float, maxima: float) -> float | None:
    if ancho <= 0 or alto <= 0:
        return None
    escala = min(maxima, math.sqrt(MAXIMO_PIXELES / (ancho * alto)))
    return escala if escala >= ESCALA_MINIMA else None


@contextmanager
def abrir_pdf(contenido: bytes) -> Iterator[Any | None]:
    """El PDF abierto con pypdfium2; None si pasa del tamaño máximo, está roto o falta el renderizador."""
    if len(contenido) > TAMANO_MAXIMO:
        yield None
        return
    try:
        import pypdfium2
        documento = pypdfium2.PdfDocument(contenido)
    except Exception:  # noqa: BLE001 - sin el renderizador o PDF roto: no hay páginas
        yield None
        return
    try:
        yield documento
    finally:
        documento.close()


def paginas_png(contenido: bytes, maximo: int, escala: float) -> list[bytes]:
    """Las primeras páginas dibujadas como PNG, con tamaño acotado."""
    paginas: list[bytes] = []
    with abrir_pdf(contenido) as documento:
        if documento is None:
            return paginas
        for indice in range(min(len(documento), maximo)):
            try:
                pagina = documento[indice]
                ancho, alto = pagina.get_size()
                medida = escala_segura(ancho, alto, escala)
                if medida is None:
                    continue
                salida = io.BytesIO()
                pagina.render(scale=medida).to_pil().save(salida, format="PNG")
                paginas.append(salida.getvalue())
            except Exception:  # noqa: BLE001, S112 - una página que no se dibuja no frena el resto
                continue
    return paginas


def texto_paginas(contenido: bytes, maximo: int) -> str:
    """El texto que traen escrito las primeras páginas (vacío si es escaneado o no se puede abrir)."""
    partes: list[str] = []
    with abrir_pdf(contenido) as documento:
        if documento is None:
            return ""
        for indice in range(min(len(documento), maximo)):
            try:
                partes.append(documento[indice].get_textpage().get_text_range())
            except Exception:  # noqa: BLE001, S112 - una página sin texto no frena el resto
                continue
    return "\n".join(partes).replace("\r", "")
