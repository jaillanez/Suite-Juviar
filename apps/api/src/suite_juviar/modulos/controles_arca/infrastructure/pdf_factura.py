"""La factura en PDF (la que llegó por mail): primeras páginas como imágenes y su texto.

Con las imágenes se busca el QR de ARCA igual que en una foto; el texto sale directo del PDF
(las facturas electrónicas lo traen), así que no hace falta OCR ni mandar nada afuera.
Los módulos no se conocen entre sí: este lector es propio, con los mismos topes que el de Selección.
"""

from __future__ import annotations

import io
import math
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

PAGINAS = 2  # el QR y los datos de una factura están en la primera hoja; la segunda, por las dudas
ESCALA = 2.5  # ~180 ppp: el QR impreso chico se lee bien
TAMANO_MAXIMO = 15 * 1024 * 1024
MAXIMO_PIXELES = 12_000_000  # una página dibujada nunca pasa de esto (≈ A4 a 300 ppp)
ESCALA_MINIMA = 0.25  # una página que habría que achicar más que esto es absurda: se saltea


def _escala_segura(ancho: float, alto: float, maxima: float) -> float | None:
    if ancho <= 0 or alto <= 0:
        return None
    escala = min(maxima, math.sqrt(MAXIMO_PIXELES / (ancho * alto)))
    return escala if escala >= ESCALA_MINIMA else None


@contextmanager
def _abrir_pdf(contenido: bytes) -> Iterator[Any | None]:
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


class PaginasPDFLocal:
    def imagenes(self, contenido: bytes) -> list[bytes]:
        paginas: list[bytes] = []
        with _abrir_pdf(contenido) as documento:
            if documento is None:
                return paginas
            for indice in range(min(len(documento), PAGINAS)):
                try:
                    pagina = documento[indice]
                    ancho, alto = pagina.get_size()
                    medida = _escala_segura(ancho, alto, ESCALA)
                    if medida is None:
                        continue
                    salida = io.BytesIO()
                    pagina.render(scale=medida).to_pil().save(salida, format="PNG")
                    paginas.append(salida.getvalue())
                except Exception:  # noqa: BLE001, S112 - una página que no se dibuja no frena el resto
                    continue
        return paginas

    def texto(self, contenido: bytes) -> str:
        partes: list[str] = []
        with _abrir_pdf(contenido) as documento:
            if documento is None:
                return ""
            for indice in range(min(len(documento), PAGINAS)):
                try:
                    pagina = documento[indice].get_textpage()
                    partes.append(pagina.get_text_range())
                except Exception:  # noqa: BLE001, S112 - una página sin texto no frena el resto
                    continue
        return "\n".join(partes).replace("\r", "")
