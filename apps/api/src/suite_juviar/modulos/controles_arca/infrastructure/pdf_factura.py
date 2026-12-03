"""La factura en PDF (la que llegó por mail): primeras páginas como imágenes y su texto.

Con las imágenes se busca el QR de ARCA igual que en una foto; el texto sale directo del PDF
(las facturas electrónicas lo traen), así que no hace falta OCR ni mandar nada afuera.
"""

from __future__ import annotations

from suite_juviar.plataforma import pdf

PAGINAS = 2  # el QR y los datos de una factura están en la primera hoja; la segunda, por las dudas
ESCALA = 2.5  # ~180 ppp: el QR impreso chico se lee bien


class PaginasPDFLocal:
    def imagenes(self, contenido: bytes) -> list[bytes]:
        return pdf.paginas_png(contenido, PAGINAS, ESCALA)

    def texto(self, contenido: bytes) -> str:
        return pdf.texto_paginas(contenido, PAGINAS)
