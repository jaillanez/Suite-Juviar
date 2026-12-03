from __future__ import annotations

from typing import Protocol

from .modelos import Adjunto, PersonaLegajo


class FuenteLegajos(Protocol):
    @property
    def simulada(self) -> bool: ...

    def obtener(self, legajo: str) -> PersonaLegajo | None: ...

    def buscar(
        self, *, apellido: str | None = None, legajo: str | None = None,
        sector: str | None = None, empresa: str | None = None,
        texto: str | None = None, dni: str | None = None,
    ) -> list[PersonaLegajo]: ...


class RepositorioAdjuntos(Protocol):
    def guardar(self, adjunto: Adjunto) -> None: ...

    def obtener(self, adjunto_id: str) -> Adjunto | None: ...

    def listar(self, legajo: str, incluir_bajas: bool = True) -> list[Adjunto]: ...

    def reemplazar(self, adjunto: Adjunto) -> None: ...


class RepositorioCorreos(Protocol):
    """Correo de contacto de cada persona, cargado por RRHH (Nexus no lo trae)."""

    def get(self, legajo: str, default: str | None = None) -> str | None: ...

    def __setitem__(self, legajo: str, correo: str) -> None: ...

    def pop(self, legajo: str, default: str | None = None) -> str | None: ...
