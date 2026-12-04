from __future__ import annotations

from collections.abc import MutableMapping
from typing import Protocol


class RepositorioPadron(Protocol):
    """Dónde se guarda el padrón de cada empresa, las cargas y la configuración de columnas."""

    # Empresa → {legajo → persona}.
    padron: MutableMapping[str, dict[str, dict[str, object]]]
    # Vista previa pendiente de confirmar, por su código.
    vistas_previas: MutableMapping[str, dict[str, object]]
    # «mapeo» → columnas y palabras de Parámetros.
    parametros: MutableMapping[str, object]

    def registrar_carga(self, registro: dict[str, object]) -> None: ...

    def cargas(self) -> list[dict[str, object]]: ...
