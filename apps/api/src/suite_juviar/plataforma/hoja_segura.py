"""Control de un .xlsx subido antes de abrirlo con openpyxl.

Un .xlsx es un zip: un archivo chico puede ocupar gigas abierto («bomba zip»). Se mide lo que
ocupa abierto leyéndolo de a pedazos (no se confía en el tamaño que declara el propio archivo)
y se corta apenas pasa el límite. Lo usan la fila de uva y las fichadas del reloj.
"""

from __future__ import annotations

import io
import zipfile

DESCOMPRIMIDO_MAXIMO = 60 * 1024 * 1024
PARTES_MAXIMAS = 512


class ExcelDemasiadoGrande(ValueError):
    """Abierto ocupa más de lo permitido (o trae demasiadas partes)."""


class ExcelIlegible(ValueError):
    """No es un zip válido: no es un .xlsx o está dañado."""


def controlar_xlsx(contenido: bytes, maximo: int = DESCOMPRIMIDO_MAXIMO) -> None:
    demasiado = ExcelDemasiadoGrande("El Excel es demasiado grande. Subí sólo la hoja con los datos.")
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
                        if total > maximo:
                            raise demasiado
    except ExcelDemasiadoGrande:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError, EOFError, RuntimeError) as exc:
        raise ExcelIlegible("No se pudo abrir el Excel. Guardalo como .xlsx y probá de nuevo.") from exc
