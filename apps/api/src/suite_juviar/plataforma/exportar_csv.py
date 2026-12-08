"""CSV para abrir en Excel sin que un texto cargado por alguien se vuelva fórmula."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable, Sequence
from typing import Any

# Un número escrito (con signo, puntos de miles y coma decimal) no es una fórmula: queda como está.
_NUMERO = re.compile(r"^-?\d{1,3}(\.\d{3})*(,\d+)?$|^-?\d+(,\d+)?$")


def celda_csv(valor: Any) -> Any:
    """Un texto que empieza con = + - @ se abriría como fórmula en Excel: se lo marca como texto.
    Los saltos de línea y tabulaciones se cambian por espacios."""
    if not isinstance(valor, str):
        return valor
    limpio = valor.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    if _NUMERO.match(limpio):
        return limpio
    if limpio.lstrip(" \u00a0\ufeff")[:1] in ("=", "+", "-", "@"):
        return "'" + limpio
    return limpio


def armar_csv(encabezados: Sequence[str], filas: Iterable[Sequence[Any]]) -> str:
    """Separado por «;» (Excel en castellano) y con BOM para que respete los acentos."""
    salida = io.StringIO()
    escritor = csv.writer(salida, delimiter=";")
    escritor.writerow([celda_csv(t) for t in encabezados])
    for fila in filas:
        escritor.writerow([celda_csv(v) for v in fila])
    return "﻿" + salida.getvalue()
