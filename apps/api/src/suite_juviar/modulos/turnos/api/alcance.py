"""De qué sector es quien opera en Turnos.

La identidad real todavía no guarda el sector del usuario. Con identidad simulada se usa la
cabecera de prueba `X-Sector-Simulado`; con identidad real esa cabecera la manda el navegador
y no vale como dato: quien está limitado a su sector queda sin acceso hasta que el sector se
guarde en el servidor.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Header, HTTPException

SectorSimulado = Annotated[str | None, Header(alias="X-Sector-Simulado")]
SECTOR_SIMULADO_POR_DEFECTO = "Bodega"
SIN_SECTOR = "Tu usuario no tiene sector asignado: pedile a RRHH que cargue el cambio."


def sector_de_sesion(sesion, cabecera: str | None) -> str:
    if not sesion.identidad_simulada:
        raise HTTPException(403, SIN_SECTOR)
    return (cabecera or "").strip() or SECTOR_SIMULADO_POR_DEFECTO
