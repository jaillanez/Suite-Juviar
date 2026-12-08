"""Precios de EPP guardados en el SQLite de los módulos, y lectura del Excel o CSV que se sube."""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path

from suite_juviar.plataforma.persistencia.sqlite_colecciones import (
    BaseColeccionesSQLite,
    MapaSQLite,
)

# Un .xlsx es un zip: lo que ocupa abierto puede ser mucho más que el archivo.
FACTOR_DESCOMPRIMIDO = 12
PARTES_MAXIMAS = 512


class PreciosSQLite:
    """Historial de precios (nunca se borra: se anula), vistas previas y parámetros."""

    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.precios = MapaSQLite(base, "rrhh_epp.precios")
        self.vistas_previas = MapaSQLite(base, "rrhh_epp.precios_vistas_previas")
        self.parametros = MapaSQLite(base, "rrhh_epp.precios_parametros")


class PreciosMemoria:
    """Para las pruebas."""

    def __init__(self) -> None:
        self.precios: dict[str, dict] = {}
        self.vistas_previas: dict[str, dict] = {}
        self.parametros: dict[str, object] = {}


def leer_planilla(nombre: str, contenido: bytes, tamano_maximo: int) -> list[list[object]]:
    """Filas de la primera hoja con datos de un .xlsx, o de un CSV con «;» o «,»."""
    if not contenido:
        raise ValueError("El archivo está vacío.")
    megas = tamano_maximo // (1024 * 1024)
    if len(contenido) > tamano_maximo:
        raise ValueError(f"El archivo pesa más de {megas} MB. Subí sólo la lista de precios.")
    nombre = (nombre or "").lower()
    if contenido.startswith(b"PK") and nombre.endswith((".xlsx", ".xlsm")):
        return _xlsx(contenido, tamano_maximo * FACTOR_DESCOMPRIMIDO)
    if nombre.endswith((".csv", ".txt")) and not contenido.startswith(b"PK"):
        return _csv(contenido)
    raise ValueError("El archivo tiene que ser un Excel (.xlsx) o un CSV.")


def _controlar_zip(contenido: bytes, tope: int) -> None:
    """Se mide lo descomprimido leyendo de a pedazos (no se confía en lo que declara el archivo)."""
    demasiado = ValueError("El Excel es demasiado grande abierto. Subí sólo la hoja con los precios.")
    try:
        with zipfile.ZipFile(io.BytesIO(contenido)) as comprimido:
            partes = comprimido.infolist()
            if len(partes) > PARTES_MAXIMAS:
                raise demasiado
            total = 0
            for parte in partes:
                with comprimido.open(parte) as abierto:
                    while bloque := abierto.read(1024 * 1024):
                        total += len(bloque)
                        if total > tope:
                            raise demasiado
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, RuntimeError) as exc:
        raise ValueError("No se pudo abrir el Excel. Guardalo como .xlsx y probá de nuevo.") from exc


def _xlsx(contenido: bytes, tope_descomprimido: int) -> list[list[object]]:
    from openpyxl import load_workbook

    _controlar_zip(contenido, tope_descomprimido)
    try:
        libro = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl lanza errores variados con archivos dañados
        raise ValueError("No se pudo abrir el Excel. Guardalo como .xlsx y probá de nuevo.") from exc
    try:
        for hoja in libro.worksheets:
            filas = [list(fila) for fila in hoja.iter_rows(values_only=True)]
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
    if "\x00" in texto:
        raise ValueError("El CSV no es un archivo de texto.")
    lineas = texto.splitlines()
    primera = lineas[0] if lineas else ""
    separador = ";" if primera.count(";") >= primera.count(",") else ","
    return [list(fila) for fila in csv.reader(io.StringIO(texto), delimiter=separador)]
