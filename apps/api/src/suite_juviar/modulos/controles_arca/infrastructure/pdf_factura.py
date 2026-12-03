"""La factura en PDF (la que llegó por mail): primeras páginas como imágenes y su texto.

Con las imágenes se busca el QR de ARCA igual que en una foto; el texto sale directo del PDF
(las facturas electrónicas lo traen), así que no hace falta OCR ni mandar nada afuera.
"""

from __future__ import annotations

from suite_juviar.modulos.seleccion.infrastructure.extraccion_pdf import _abrir_pdf, paginas_png

PAGINAS = 2  # el QR y los datos de una factura están en la primera hoja; la segunda, por las dudas
ESCALA = 2.5  # ~180 ppp: el QR impreso chico se lee bien


class PaginasPDFLocal:
    def imagenes(self, contenido: bytes) -> list[bytes]:
        return paginas_png(contenido, PAGINAS, ESCALA)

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
