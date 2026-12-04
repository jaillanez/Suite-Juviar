"""Lagares de una planta: qué camión puede ir a cada uno. Sin base ni red.

Cada lagar recibe uva de finca propia o de terceros, para vino, para mosto o para las dos
(«ambos»). Se configuran por planta en Gestión → Parámetros → Fila de uva.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Protocol


class ParaLagar(Protocol):
    origen_uva: str | None
    destino: str | None


def compatible(lagar: dict[str, Any], origen_uva: str | None, destino: str | None) -> bool:
    """Un camión sin origen se toma como de terceros; sin destino sirve a cualquier lagar de su origen."""
    if (origen_uva or "terceros") != lagar.get("origen"):
        return False
    return destino is None or lagar.get("destino") in ("ambos", destino)


def buscar(lagares: Iterable[dict[str, Any]], numero: int) -> dict[str, Any] | None:
    return next((lagar for lagar in lagares if int(lagar.get("numero", 0)) == numero), None)


def para_lagar(fila: list[Any], lagar: dict[str, Any]) -> list[Any]:
    """Los camiones de la fila que pueden ir a ese lagar."""
    return [e for e in fila if compatible(lagar, e.origen_uva, e.destino)]


def lagares_compatibles(lagares: Iterable[dict[str, Any]], origen_uva: str | None,
                        destino: str | None) -> list[int]:
    return [int(lagar["numero"]) for lagar in lagares if compatible(lagar, origen_uva, destino)]
