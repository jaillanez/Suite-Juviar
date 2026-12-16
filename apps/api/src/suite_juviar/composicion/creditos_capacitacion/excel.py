"""Propuestas de horas a favor en Excel (Gestión → Turnos y permisos → Banco de horas)."""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from suite_juviar.plataforma.hoja_calculo import escribir

ZONA = ZoneInfo("America/Argentina/San_Juan")
COLUMNAS = ("Fecha", "Origen", "Legajo", "Apellido y nombre", "Empresa", "Sector", "Capacitación", "Horario",
            "Turno", "Fichadas", "Minutos fuera del turno", "Minutos redondeados", "Multiplicador", "Horas",
            "Estado", "Resolvió", "Motivo del rechazo", "Aviso")
ANCHOS = (12, 24, 9, 30, 10, 18, 30, 14, 14, 36, 12, 12, 10, 8, 12, 26, 30, 40)


def propuestas_xlsx(filas: list[dict], desde: date, hasta: date, generado_por: str) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Propuestas de horas"
    escribir(hoja, 1, 1, "Propuestas de horas a favor").font = Font(bold=True, size=14)
    escribir(hoja, 2, 1, f"Del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}")
    escribir(hoja, 3, 1, f"Generado el {datetime.now(ZONA):%d/%m/%Y %H:%M} por {generado_por}")
    encabezado = 5
    for columna, texto in enumerate(COLUMNAS, start=1):
        celda = escribir(hoja, encabezado, columna, texto)
        celda.font = Font(bold=True)
        celda.fill = PatternFill("solid", fgColor="E3ECE8")
    for numero, f in enumerate(filas, start=encabezado + 1):
        estado = str(f["estado_texto"]) + (" (anulada en el banco)" if f.get("anulada_en_banco") else "")
        valores = (date.fromisoformat(str(f["fecha"])), f["origen_texto"], f["legajo"], f["nombre"], f["empresa"],
                   f["sector"], f["tema"], f["horario"], f["turno"], f["fichadas"], f["minutos_detectados"],
                   f["minutos"], f["multiplicador"], f["horas"], estado, f.get("resuelta_por") or "",
                   f.get("motivo_rechazo") or "", f.get("aviso") or "")
        for columna, valor in enumerate(valores, start=1):
            celda = escribir(hoja, numero, columna, valor)
            if isinstance(valor, date):
                celda.number_format = "DD/MM/YYYY"
    for columna, ancho in enumerate(ANCHOS, start=1):
        hoja.column_dimensions[get_column_letter(columna)].width = ancho
    hoja.freeze_panes = hoja.cell(encabezado + 1, 1)
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()
