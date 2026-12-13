"""Filas del Excel del reloj (.xlsx) o de un CSV, con los controles de tamaño de la suite.

El formato viejo .xls no se lee en el servidor (openpyxl no lo abre y xlrd no está instalado en
producción): se pide guardarlo como .xlsx o exportarlo como .csv.
"""

from __future__ import annotations

import csv
import io

from suite_juviar.plataforma.hoja_segura import controlar_xlsx

TOPE_ARCHIVO = 15 * 1024 * 1024
TOPE_FILAS = 200_000


def leer_filas(nombre: str, contenido: bytes) -> list[list[object]]:
    if not contenido:
        raise ValueError("El archivo está vacío.")
    if len(contenido) > TOPE_ARCHIVO:
        raise ValueError("El archivo pesa más de 15 MB. Exportá del reloj un período más corto.")
    nombre = (nombre or "").strip().lower()
    if contenido.startswith(b"\xd0\xcf\x11\xe0") or nombre.endswith(".xls"):
        raise ValueError("Ese Excel es del formato viejo (.xls). Abrilo y guardalo como .xlsx, o exportalo "
                         "del reloj como .csv.")
    if contenido.startswith(b"PK") or nombre.endswith((".xlsx", ".xlsm")):
        return _xlsx(contenido)
    if nombre.endswith((".csv", ".txt")):
        return _csv(contenido)
    raise ValueError("El archivo tiene que ser un Excel (.xlsx) o un .csv.")


def _xlsx(contenido: bytes) -> list[list[object]]:
    # Lanza ExcelDemasiadoGrande / ExcelIlegible (son ValueError) antes de abrirlo.
    controlar_xlsx(contenido)
    from openpyxl import load_workbook

    try:
        libro = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl lanza errores muy variados con un archivo dañado
        raise ValueError("No se pudo abrir el Excel. Abrilo y guardalo de nuevo como .xlsx.") from exc
    try:
        for hoja in libro.worksheets:
            filas: list[list[object]] = []
            for fila in hoja.iter_rows(values_only=True):
                filas.append(list(fila))
                if len(filas) > TOPE_FILAS + 20:
                    raise ValueError(f"El Excel tiene más de {TOPE_FILAS:,} filas. Exportá un período más "
                                     "corto.".replace(",", "."))
            if any(any(c not in (None, "") for c in fila) for fila in filas):
                return filas
        return []
    finally:
        libro.close()


def _csv(contenido: bytes) -> list[list[object]]:
    texto = ""
    for codificacion in ("utf-8-sig", "latin-1"):
        try:
            texto = contenido.decode(codificacion)
            break
        except UnicodeDecodeError:
            continue
    muestra = texto[:4096]
    separador = max((";", ",", "\t"), key=muestra.count)
    # Se corta apenas pasa el tope, sin armar antes la lista entera (igual que el .xlsx).
    filas: list[list[object]] = []
    for fila in csv.reader(io.StringIO(texto), delimiter=separador):
        filas.append(list(fila))
        if len(filas) > TOPE_FILAS + 20:
            raise ValueError(f"El archivo tiene más de {TOPE_FILAS:,} filas. Exportá un período más "
                             "corto.".replace(",", "."))
    return filas
