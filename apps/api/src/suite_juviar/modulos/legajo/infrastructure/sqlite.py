from __future__ import annotations

from pathlib import Path

from suite_juviar.plataforma.persistencia.sqlite_colecciones import (
    BaseColeccionesSQLite,
    MapaSQLite,
)

from .simulados import AdjuntosCifradosMemoria


class AdjuntosCifradosSQLite(AdjuntosCifradosMemoria):
    def __init__(self, clave: bytes, ruta: str | Path) -> None:
        super().__init__(clave)
        self._filas = MapaSQLite(BaseColeccionesSQLite(ruta), "legajo.adjuntos")


def correos_sqlite(ruta: str | Path) -> MapaSQLite[str, str]:
    """Correo de contacto por legajo (lo carga RRHH en la ficha)."""
    return MapaSQLite(BaseColeccionesSQLite(ruta), "legajo.correos")
