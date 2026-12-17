"""QR del link de postulación y Excel de las métricas de una búsqueda."""

from __future__ import annotations

import io

import segno
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill


def qr_svg(texto: str) -> str:
    return segno.make(texto, error="m").svg_inline(scale=1, border=2, omitsize=True, dark="#000", light="#fff")


def _hoja(libro: Workbook, titulo: str, encabezado: list[str], filas: list[list[object]], primera: bool = False):
    hoja = libro.active if primera else libro.create_sheet()
    hoja.title = titulo[:31]
    hoja.append(encabezado)
    for celda in hoja[1]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="174F3B")
    for fila in filas:
        hoja.append([_seguro(v) for v in fila])
    for columna in hoja.columns:
        ancho = max(len(str(c.value or "")) for c in columna)
        hoja.column_dimensions[columna[0].column_letter].width = min(60, max(12, ancho + 2))
    return hoja


def _seguro(valor: object) -> object:
    """Un texto que empieza con = + - @ no se toma como fórmula al abrirlo."""
    if isinstance(valor, str) and valor[:1] in {"=", "+", "-", "@"}:
        return "'" + valor
    return valor


def excel_metricas(metricas: dict, postulantes: list[dict]) -> bytes:
    libro = Workbook()
    resumen = [["Búsqueda", metricas["busqueda"]], ["Postulantes", metricas["postulantes"]],
               ["Contratados", metricas["contratados"]],
               ["Días hasta contratar (promedio)", metricas["dias_hasta_contratar"]["promedio"]],
               ["Días hasta contratar (mínimo)", metricas["dias_hasta_contratar"]["minimo"]],
               ["Días hasta contratar (máximo)", metricas["dias_hasta_contratar"]["maximo"]]]
    _hoja(libro, "Resumen", ["Dato", "Valor"], resumen, primera=True)
    _hoja(libro, "Por origen", ["Origen", "Postulantes"], [[o["nombre"], o["cantidad"]] for o in metricas["por_origen"]])
    _hoja(libro, "Por etapa", ["Etapa", "Postulantes"], [[e["nombre"], e["cantidad"]] for e in metricas["por_etapa"]])
    _hoja(libro, "Postulantes", ["Postulante", "Origen", "Etapa", "Desde", "Ingresó al proceso", "Días en el proceso"],
          [[p["nombre"], p["origen_nombre"], p["etapa_nombre"], p["etapa_desde"][:10], p["ingreso_en"][:10],
            p["dias"]] for p in postulantes])
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()
