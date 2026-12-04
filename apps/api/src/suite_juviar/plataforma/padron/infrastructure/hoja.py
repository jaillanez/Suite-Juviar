"""Lee las filas de la primera hoja con datos de un Excel (.xlsx) o de un CSV."""

from __future__ import annotations

import csv
import io
import zipfile

TOPE_ARCHIVO = 10 * 1024 * 1024


def leer_filas(nombre: str, contenido: bytes) -> list[list[object]]:
    if not contenido:
        raise ValueError("El archivo está vacío.")
    if len(contenido) > TOPE_ARCHIVO:
        raise ValueError("El archivo pesa más de 10 MB. Revisá que sea el Excel de personal.")
    nombre = (nombre or "").lower()
    if contenido.startswith(b"PK"):
        return _xlsx(contenido)
    if contenido.startswith(b"\xd0\xcf\x11\xe0") or nombre.endswith(".xls"):
        return _xls(contenido)
    if nombre.endswith((".csv", ".txt")):
        return _csv(contenido)
    raise ValueError("El archivo tiene que ser un Excel (.xlsx o .xls) o un CSV.")


def _xlsx(contenido: bytes) -> list[list[object]]:
    from openpyxl import load_workbook

    try:
        libro = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, OSError, ValueError) as exc:
        raise ValueError("No se pudo abrir el Excel. Abrilo y guardalo de nuevo como .xlsx.") from exc
    try:
        for hoja in libro.worksheets:
            filas = [list(fila) for fila in hoja.iter_rows(values_only=True)]
            if any(any(c not in (None, "") for c in fila) for fila in filas):
                return filas
        return []
    finally:
        libro.close()


def _xls(contenido: bytes) -> list[list[object]]:
    try:
        import xlrd  # type: ignore[import-untyped]
    except ImportError as exc:
        raise ValueError("Este servidor no lee el formato viejo .xls. Abrí el archivo en Excel y guardalo "
                         "como .xlsx.") from exc
    try:
        libro = xlrd.open_workbook(file_contents=contenido)
    except Exception as exc:  # xlrd lanza errores propios
        raise ValueError("No se pudo abrir el Excel. Abrilo y guardalo de nuevo como .xlsx.") from exc
    for hoja in libro.sheets():
        filas: list[list[object]] = []
        for i in range(hoja.nrows):
            fila: list[object] = []
            for celda in hoja.row(i):
                if celda.ctype == xlrd.XL_CELL_DATE:
                    fila.append(xlrd.xldate.xldate_as_datetime(celda.value, libro.datemode))
                else:
                    fila.append(celda.value)
            filas.append(fila)
        if any(any(c not in (None, "") for c in fila) for fila in filas):
            return filas
    return []


def _csv(contenido: bytes) -> list[list[object]]:
    for codificacion in ("utf-8-sig", "latin-1"):
        try:
            texto = contenido.decode(codificacion)
            break
        except UnicodeDecodeError:
            continue
    primera = texto.splitlines()[0] if texto.splitlines() else ""
    separador = ";" if primera.count(";") >= primera.count(",") else ","
    return [list(fila) for fila in csv.reader(io.StringIO(texto), delimiter=separador)]
