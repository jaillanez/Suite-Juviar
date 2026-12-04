"""De qué sector es quien opera en Turnos.

Con identidad real, el sector es el que el administrador le asignó al usuario en Usuarios y
viaja en la sesión: lo que mande el navegador no cuenta. Sólo con identidad simulada (pruebas)
se toma la cabecera `X-Sector-Simulado`.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Header, HTTPException

SectorSimulado = Annotated[str | None, Header(alias="X-Sector-Simulado")]
SECTOR_SIMULADO_POR_DEFECTO = "Bodega"
SIN_SECTOR = "Tu usuario no tiene sector asignado: pedile al administrador que te lo asigne en Usuarios."


def sector_de_sesion(sesion, cabecera: str | None) -> str:
    if sesion.identidad_simulada:
        return (cabecera or "").strip() or SECTOR_SIMULADO_POR_DEFECTO
    if not (sesion.sector or "").strip():
        raise HTTPException(403, SIN_SECTOR)
    return sesion.sector.strip()
