from __future__ import annotations

from datetime import date
from typing import Protocol

from .entidades import Fichada, Imputacion


class FuenteFichadas(Protocol):
    @property
    def simulada(self) -> bool: ...

    def listar(self, desde: date, hasta: date) -> list[Fichada]: ...


class ExportadorNovedades(Protocol):
    @property
    def simulada(self) -> bool: ...

    def exportar(self, imputaciones: list[Imputacion]) -> str: ...


class PersonaDelPadron(Protocol):
    legajo: str
    nombre_completo: str
    empresa: str
    sector: str


class PadronPersonal(Protocol):
    """Legajos activos según la fuente maestra (la conecta la composición)."""

    def obtener(self, legajo: str) -> PersonaDelPadron | None: ...

    def buscar(self) -> list[PersonaDelPadron]: ...
