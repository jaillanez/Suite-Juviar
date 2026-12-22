"""Constancia en PDF de un control automático: resultado, fecha y hora, y fuente consultada.

Para Reproweb (control 1) la constancia arranca con el «Resultado de la consulta» armado con los
mismos campos y en el mismo orden que la «Consulta Puntual» de la página de ARCA, para que se lea
igual que la constancia oficial. No usa el logo ni la marca de ARCA: dice que la generó Gestión.
"""

from __future__ import annotations

import io
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

_AZUL = colors.HexColor("#1f5f99")
_ANCHO = 174 * mm
_LOGO = Path(__file__).resolve().parent.parent / "data" / "logo-enav-juviar.png"


def _encabezado(estilos) -> list:
    """Logo de ENAV | JUVIAR a la izquierda y el nombre de la suite a la derecha."""
    texto = Paragraph("Suite Juviar · Controles fiscales de ARCA",
                      ParagraphStyle("suite", parent=estilos["Heading4"], alignment=TA_RIGHT))
    if not _LOGO.is_file():
        return [texto]
    logo = Image(str(_LOGO), width=24 * mm, height=24 * mm, kind="proportional")
    fila = Table([[logo, texto]], colWidths=[40 * mm, _ANCHO - 40 * mm])
    fila.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                              ("LEFTPADDING", (0, 0), (0, 0), 0), ("RIGHTPADDING", (-1, 0), (-1, 0), 0)]))
    return [fila]


def _barra(texto: str, estilo: ParagraphStyle, derecha: str = "") -> Table:
    celdas = [[Paragraph(texto, estilo), Paragraph(derecha, ParagraphStyle(
        "barra_der", parent=estilo, alignment=TA_RIGHT))]] if derecha else [[Paragraph(texto, estilo)]]
    anchos = [_ANCHO * 0.6, _ANCHO * 0.4] if derecha else [_ANCHO]
    barra = Table(celdas, colWidths=anchos)
    barra.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), _AZUL),
                               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    return barra


def _resultado_consulta(consulta: list[tuple[str, str]], momento: str, estilos) -> list:
    blanco = ParagraphStyle("blanco", parent=estilos["BodyText"], textColor=colors.white, fontSize=9,
                            fontName="Helvetica-Bold")
    centrado = ParagraphStyle("centrado", parent=blanco, alignment=1)
    etiqueta = ParagraphStyle("etiqueta", parent=estilos["BodyText"], alignment=TA_RIGHT, textColor=_AZUL,
                              fontName="Helvetica-Bold", fontSize=9.5)
    valor = ParagraphStyle("valor", parent=estilos["BodyText"], fontSize=9.5)
    tabla = Table([[Paragraph(f"{escape(k)} :", etiqueta), Paragraph(escape(v or "—"), valor)] for k, v in consulta],
                  colWidths=[58 * mm, 108 * mm])
    tabla.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#c9d6e3")),
                               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return [
        Paragraph("<font color='#1f5f99'><b>Archivo de información sobre proveedores</b></font>",
                  estilos["Heading3"]),
        Paragraph("&gt; Archivo de Proveedores &gt; Agentes de Retencion &gt; Consulta Puntual", estilos["BodyText"]),
        Spacer(1, 2 * mm),
        _barra("Consulta Puntual", centrado),
        Spacer(1, 3 * mm),
        Paragraph("<b>Resultado de la consulta</b>", estilos["Heading4"]),
        tabla,
        Spacer(1, 3 * mm),
        _barra(f"Fecha: {escape(momento)}" if momento else "", blanco, "Consulta al servicio web de ARCA"),
        Spacer(1, 7 * mm),
        Paragraph("Datos del control en la suite", estilos["Heading4"]),
    ]


class ConstanciaPDF:
    def constancia(self, titulo: str, filas: list[tuple[str, str]], alerta: bool, *,
                   consulta: list[tuple[str, str]] | None = None, momento: str = "") -> bytes:
        salida = io.BytesIO()
        doc = SimpleDocTemplate(salida, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                                topMargin=18 * mm, bottomMargin=18 * mm, title=titulo,
                                author="Suite Juviar", subject="Control fiscal de ARCA")
        estilos = getSampleStyleSheet()
        normal = estilos["BodyText"]
        tabla = Table([[Paragraph(f"<b>{escape(k)}</b>", normal), Paragraph(escape(v or "—"), normal)]
                       for k, v in filas], colWidths=[55 * mm, 119 * mm])
        estilo = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#bfc9c2")),
                  ("VALIGN", (0, 0), (-1, -1), "TOP"),
                  ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f2"))]
        if filas:
            estilo.append(("BACKGROUND", (1, 0), (1, 0),
                           colors.HexColor("#fde8ea") if alerta else colors.HexColor("#e3f1e9")))
        tabla.setStyle(TableStyle(estilo))
        contenido = [
            *_encabezado(estilos),
            Paragraph(escape(titulo), estilos["Heading2"]),
            Spacer(1, 4 * mm),
        ]
        if consulta:
            contenido += _resultado_consulta(consulta, momento, estilos)
        contenido += [
            tabla, Spacer(1, 6 * mm),
            Paragraph("Constancia generada por Gestión con la respuesta de ARCA del momento de la consulta.",
                      estilos["Italic"]),
        ]
        doc.build(contenido)
        return salida.getvalue()
