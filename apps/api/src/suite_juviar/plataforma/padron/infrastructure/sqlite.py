"""Padrón guardado en el mismo SQLite de los módulos (colecciones persistentes)."""

from __future__ import annotations

from pathlib import Path

from suite_juviar.plataforma.persistencia.sqlite_colecciones import (
    BaseColeccionesSQLite,
    ListaSQLite,
    MapaSQLite,
)


class PadronSQLite:
    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.padron = MapaSQLite(base, "padron.personas")
        self.vistas_previas = MapaSQLite(base, "padron.vistas_previas")
        self.parametros = MapaSQLite(base, "padron.parametros")
        self._cargas: ListaSQLite[dict[str, object]] = ListaSQLite(base, "padron.cargas")

    def registrar_carga(self, registro: dict[str, object]) -> None:
        self._cargas.append(registro)

    def cargas(self) -> list[dict[str, object]]:
        return list(self._cargas)


class PadronMemoria:
    """Para las pruebas."""

    def __init__(self) -> None:
        self.padron: dict[str, dict[str, dict[str, object]]] = {}
        self.vistas_previas: dict[str, dict[str, object]] = {}
        self.parametros: dict[str, object] = {}
        self._cargas: list[dict[str, object]] = []

    def registrar_carga(self, registro: dict[str, object]) -> None:
        self._cargas.append(registro)

    def cargas(self) -> list[dict[str, object]]:
        return list(self._cargas)
