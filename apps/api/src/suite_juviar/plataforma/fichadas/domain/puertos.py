from __future__ import annotations

from collections.abc import Iterable, Mapping, MutableMapping, Sequence
from typing import Protocol

from .lectura import FichadaIdentificada


class RepositorioFichadas(Protocol):
    """Parámetros del Excel del reloj y el historial de cargas."""

    parametros: MutableMapping[str, object]

    def registrar_importacion(self, registro: dict[str, object]) -> None: ...

    def importaciones(self) -> list[dict[str, object]]: ...


class DestinoFichadas(Protocol):
    """Dónde quedan las fichadas: el mismo almacén que lee la conciliación de Turnos (lo conecta la
    composición). Devuelve, para cada una, si era nueva (False: ya estaba)."""

    def guardar_lote(self, empresa: str, fichadas: Sequence[FichadaIdentificada]) -> list[bool]: ...


class PersonasDeEmpresa(Protocol):
    """Personal de una empresa (padrón del Excel de Nexus): diccionarios con legajo, dni y cuil."""

    def __call__(self, empresa: str) -> Iterable[Mapping[str, object]]: ...
