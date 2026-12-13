"""«Cruce con el reloj» en Excel y en CSV (lo mismo que se ve en pantalla)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from suite_juviar.plataforma.exportar_csv import armar_csv
from suite_juviar.plataforma.hoja_calculo import escribir

ZONA = ZoneInfo("America/Argentina/San_Juan")
COLUMNAS = ("Fecha", "Horario", "Tema", "Legajo", "Apellido y nombre", "Empresa", "Sector", "Semáforo",
            "Fichadas del día")
ANCHOS = (12, 14, 32, 9, 30, 10, 18, 40, 40)
AVISO_SIN_PERMISO = ("Sin acceso a legajos: no se muestran la empresa ni el sector de cada persona y esos "
                     "filtros no se aplicaron.")
COLORES = {"EN_PLANTA": "D9EAD3", "FUERA_DE_HORARIO": "FCE5CD", "SIN_FICHADA": "F4CCCC", "SIN_DATOS": "EEEEEE"}


def _filas(filas: Sequence[Mapping[str, object]]) -> list[tuple[object, ...]]:
    return [(date.fromisoformat(str(f["fecha"])), f.get("horario") or "Sin horario", f["tema"], f["legajo"],
             f["nombre_completo"], f.get("empresa") or "", f.get("sector") or "", f["estado_texto"],
             f.get("fichadas") or "") for f in filas]


def cruce_xlsx(datos: Mapping[str, object], generado_por: str) -> bytes:
    filas: Sequence[Mapping[str, object]] = datos["filas"]  # type: ignore[assignment]
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Cruce con el reloj"
    escribir(hoja, 1, 1, "Capacitaciones: asistencia y fichadas del reloj").font = Font(bold=True, size=14)
    desde, hasta = date.fromisoformat(str(datos["desde"])), date.fromisoformat(str(datos["hasta"]))
    escribir(hoja, 2, 1, f"Del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y} · tolerancia {datos['tolerancia_minutos']} minutos")
    escribir(hoja, 3, 1, f"Generado el {datetime.now(ZONA):%d/%m/%Y %H:%M} por {generado_por}")
    if datos.get("padron_sin_permiso"):
        escribir(hoja, 4, 1, AVISO_SIN_PERMISO).font = Font(italic=True)
    encabezado = 5
    for columna, texto in enumerate(COLUMNAS, start=1):
        celda = escribir(hoja, encabezado, columna, texto)
        celda.font = Font(bold=True)
        celda.fill = PatternFill("solid", fgColor="E3ECE8")
    for numero, (fila, original) in enumerate(zip(_filas(filas), filas, strict=True), start=encabezado + 1):
        for columna, valor in enumerate(fila, start=1):
            celda = escribir(hoja, numero, columna, valor)
            if isinstance(valor, date):
                celda.number_format = "DD/MM/YYYY"
        color = COLORES.get(str(original["estado"]))
        if color:
            hoja.cell(numero, 8).fill = PatternFill("solid", fgColor=color)
    for columna, ancho in enumerate(ANCHOS, start=1):
        hoja.column_dimensions[get_column_letter(columna)].width = ancho
    hoja.freeze_panes = hoja.cell(encabezado + 1, 1)
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()


def cruce_csv(datos: Mapping[str, object]) -> str:
    filas: Sequence[Mapping[str, object]] = datos["filas"]  # type: ignore[assignment]
    renglones: list[tuple[object, ...]] = [(f"{fila[0]:%d/%m/%Y}", *fila[1:]) for fila in _filas(filas)]
    if datos.get("padron_sin_permiso"):
        renglones.append((AVISO_SIN_PERMISO,))
    return armar_csv(COLUMNAS, renglones)
