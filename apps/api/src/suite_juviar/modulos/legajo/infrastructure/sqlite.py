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


def fotos_sqlite(ruta: str | Path) -> MapaSQLite[str, str]:
    """Foto actual de cada legajo: el id del adjunto cifrado (la imagen va cifrada con el resto)."""
    return MapaSQLite(BaseColeccionesSQLite(ruta), "legajo.fotos")


def domicilios_sqlite(ruta: str | Path) -> MapaSQLite[str, tuple]:
    """Historial de declaraciones juradas de domicilio por legajo; el papel firmado va cifrado."""
    return MapaSQLite(BaseColeccionesSQLite(ruta), "legajo.ddjj_domicilio")


def parametros_sqlite(ruta: str | Path) -> MapaSQLite[str, object]:
    """Parámetros de Legajo que se cambian desde la pantalla Parámetros."""
    return MapaSQLite(BaseColeccionesSQLite(ruta), "legajo.parametros")
