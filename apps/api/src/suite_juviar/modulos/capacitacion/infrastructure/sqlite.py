from __future__ import annotations

from pathlib import Path

from suite_juviar.plataforma.persistencia.sqlite_colecciones import (
    BaseColeccionesSQLite,
    MapaSQLite,
)

from .memoria import CapacitacionEnMemoria


class CapacitacionSQLite(CapacitacionEnMemoria):
    """Mismo puerto del dominio, respaldado por SQLite en cada operación."""

    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.temas = MapaSQLite(base, "capacitacion.temas")
        self.dictados = MapaSQLite(base, "capacitacion.dictados")
        self.asistencias = MapaSQLite(base, "capacitacion.asistencias")
        self.anulaciones = MapaSQLite(base, "capacitacion.anulaciones")
        self.planillas = MapaSQLite(base, "capacitacion.planillas")
        self.archivos_planillas = MapaSQLite(base, "capacitacion.planillas_archivos")
        self.invitaciones = MapaSQLite(base, "capacitacion.invitaciones")
        self.qr_codigos = MapaSQLite(base, "capacitacion.qr_codigos")
        self.qr_por_dictado = MapaSQLite(base, "capacitacion.qr_por_dictado")
        self.parametros = MapaSQLite(base, "capacitacion.parametros")
