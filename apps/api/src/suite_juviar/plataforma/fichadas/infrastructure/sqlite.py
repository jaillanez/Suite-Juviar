"""Parámetros e historial de cargas del reloj, en el mismo SQLite de los módulos.

Las fichadas en sí no se guardan acá: van al almacén de Turnos (lo conecta la composición).
"""

from __future__ import annotations

from pathlib import Path

from suite_juviar.plataforma.persistencia.sqlite_colecciones import (
    BaseColeccionesSQLite,
    ListaSQLite,
    MapaSQLite,
)


class FichadasSQLite:
    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.parametros = MapaSQLite(base, "fichadas.parametros")
        self._importaciones: ListaSQLite[dict[str, object]] = ListaSQLite(base, "fichadas.importaciones")

    def registrar_importacion(self, registro: dict[str, object]) -> None:
        self._importaciones.append(registro)

    def importaciones(self) -> list[dict[str, object]]:
        return list(self._importaciones)


class FichadasMemoria:
    """Para las pruebas."""

    def __init__(self) -> None:
        self.parametros: dict[str, object] = {}
        self._importaciones: list[dict[str, object]] = []

    def registrar_importacion(self, registro: dict[str, object]) -> None:
        self._importaciones.append(registro)

    def importaciones(self) -> list[dict[str, object]]:
        return list(self._importaciones)
