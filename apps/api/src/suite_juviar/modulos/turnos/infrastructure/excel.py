"""Listados de Turnos en Excel (permisos excepcionales y saldos del banco de horas)."""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from suite_juviar.plataforma.hoja_calculo import escribir

from ..domain.novedades import PermisoExcepcional, SaldoBanco

ZONA = ZoneInfo("America/Argentina/San_Juan")


def _libro(titulo: str, subtitulo: str, columnas: tuple[str, ...], anchos: tuple[int, ...], filas: list[tuple],
           generado_por: str) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.title = titulo[:31]
    escribir(hoja, 1, 1, titulo).font = Font(bold=True, size=14)
    escribir(hoja, 2, 1, subtitulo)
    escribir(hoja, 3, 1, f"Generado el {datetime.now(ZONA):%d/%m/%Y %H:%M} por {generado_por}")
    encabezado = 5
    for columna, texto in enumerate(columnas, start=1):
        celda = escribir(hoja, encabezado, columna, texto)
        celda.font = Font(bold=True)
        celda.fill = PatternFill("solid", fgColor="E3ECE8")
    for numero, valores in enumerate(filas, start=encabezado + 1):
        for columna, valor in enumerate(valores, start=1):
            celda = escribir(hoja, numero, columna, valor)
            if isinstance(valor, date):
                celda.number_format = "DD/MM/YYYY"
    for columna, ancho in enumerate(anchos, start=1):
        hoja.column_dimensions[get_column_letter(columna)].width = ancho
    hoja.freeze_panes = hoja.cell(encabezado + 1, 1)
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()


def permisos_xlsx(permisos: list[PermisoExcepcional], desde: date, hasta: date, generado_por: str) -> bytes:
    columnas = ("Fecha", "Legajo", "Apellido y nombre", "Empresa", "Sector", "Desde", "Hasta", "Horas",
                "Motivo", "Detalle", "Autorizó", "Goce de haberes", "Cargó", "Estado")
    filas = [(p.fecha, p.persona.legajo, p.persona.nombre, p.persona.empresa, p.persona.sector,
              p.desde.strftime("%H:%M"), p.hasta.strftime("%H:%M"), p.horas, p.motivo, p.detalle,
              p.autorizado_por, "Con goce" if p.con_goce else "Sin goce", p.registrado_por,
              f"Anulado: {p.motivo_anulacion}" if p.anulado else "Vigente") for p in permisos]
    return _libro("Permisos excepcionales", f"Del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}", columnas,
                  (12, 9, 30, 10, 18, 8, 8, 8, 18, 36, 24, 14, 24, 24), filas, generado_por)


def saldos_xlsx(saldos: list[SaldoBanco], generado_por: str) -> bytes:
    columnas = ("Legajo", "Apellido y nombre", "Empresa", "Sector", "Horas acreditadas", "Horas devueltas",
                "Horas vencidas", "Saldo", "Próximo vencimiento")
    filas = [(s.persona.legajo, s.persona.nombre, s.persona.empresa, s.persona.sector, s.acreditadas,
              s.devueltas, s.vencidas, s.saldo, s.proximo_vencimiento or "") for s in saldos]
    return _libro("Banco de horas", "Saldos al día de hoy", columnas, (9, 30, 10, 18, 12, 12, 12, 10, 14),
                  filas, generado_por)
