"""Datos laborales del art. 208 LCT leídos del padrón de personal (Excel de Nexus que sube RRHH).

La antigüedad sale de la fecha de ingreso del Excel. Las cargas de familia no vienen en ese
Excel: si la columna no está se toma 0 y el cálculo queda preliminar (no se imprime ni exporta)
hasta verificarlo en Nexus.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date


class FuenteLaboralDesdePadron:
    simulada = False
    preliminar = True
    leyenda_preliminar = (
        "Preliminar: antigüedad según la fecha de ingreso del Excel de Nexus; las cargas de familia "
        "no vienen en el Excel y hay que verificarlas en Nexus"
    )

    def __init__(self, por_legajo: Callable[[], Mapping[str, Mapping[str, object]]],
                 hoy: Callable[[], date] = date.today) -> None:
        self._por_legajo = por_legajo
        self._hoy = hoy

    def obtener(self, legajo: str) -> tuple[int, int] | None:
        datos = self._por_legajo().get(legajo)
        if not datos or not datos.get("fecha_ingreso"):
            return None
        try:
            ingreso = date.fromisoformat(str(datos["fecha_ingreso"]))
        except ValueError:
            return None
        try:
            cargas = max(0, int(str(datos.get("cargas_familia") or 0)))
        except ValueError:
            cargas = 0
        return max(0, (self._hoy() - ingreso).days), cargas
