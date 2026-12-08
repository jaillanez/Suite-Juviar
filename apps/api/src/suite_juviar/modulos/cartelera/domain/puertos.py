from __future__ import annotations

from collections.abc import MutableMapping
from datetime import date
from typing import Any, Protocol


class RepositorioCartelera(Protocol):
    """Dónde Gestión guarda los avisos, sus adjuntos, a quién le llegan y los Parámetros."""

    avisos: MutableMapping[str, dict[str, Any]]
    adjuntos: MutableMapping[str, bytes]
    # aviso → {«EMPRESA:legajo» → persona}
    destinatarios: MutableMapping[str, dict[str, dict[str, Any]]]
    parametros: MutableMapping[str, dict[str, Any]]


class PuertaDMZ(Protocol):
    """La base de la fila (DMZ), donde el enlace muestra el aviso y el bot lo manda (infra/056)."""

    def celulares(self) -> dict[str, str]:
        """«EMPRESA:legajo» → celular de quien está activo en «Personal en el bot»."""
        ...

    def publicar(self, ref: str, remitente: str, titulo: str, texto: str, adjunto: bytes | None,
                 adjunto_tipo: str | None, adjunto_nombre: str | None, desde: date, hasta: date,
                 pide_confirmacion: bool, actor: str) -> None: ...

    def retirar(self, ref: str, actor: str) -> None: ...

    def destinatario(self, ref: str, empresa: str, legajo: str, nombre: str, canal: str, telefono: str | None,
                     token_hash: str) -> int: ...

    def encolar(self, destinatario_id: int, texto: str, parametros: list[str]) -> int: ...

    def estado(self, refs: list[str]) -> list[dict[str, Any]]: ...
