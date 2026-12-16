"""Conecta las propuestas de horas a favor con Capacitación, Turnos y las fichadas del reloj."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from suite_juviar.modulos.capacitacion.application.cruce_reloj import CruceConReloj
from suite_juviar.modulos.capacitacion.infrastructure.sqlite import CapacitacionSQLite
from suite_juviar.modulos.turnos.application.novedades import GestionarNovedades
from suite_juviar.modulos.turnos.application.servicios import ConciliarTurnos
from suite_juviar.modulos.turnos.infrastructure.sqlite import FuenteFichadasSQLite
from suite_juviar.plataforma.persistencia.sqlite_colecciones import (
    BaseColeccionesSQLite,
    MapaSQLite,
)

from .servicio import CreditosCapacitacion


def construir_creditos(ruta: str | Path, novedades: GestionarNovedades, turnos: ConciliarTurnos,
                       fichadas: FuenteFichadasSQLite, personal, correo_de: Callable[[str], str | None]
                       ) -> CreditosCapacitacion:
    """Mismo archivo SQLite de módulos: las colecciones nuevas se crean solas (sin migración)."""
    repo = CapacitacionSQLite(ruta)
    # La tolerancia es la del cruce de Capacitaciones (Parámetros → Reloj y fichadas).
    cruce = CruceConReloj(repo, list, None, repo.parametros)
    base = BaseColeccionesSQLite(ruta)

    def presentes():
        for asistencia in repo.todas_las_asistencias():
            if asistencia.presente:
                yield asistencia.dictado_id, asistencia.participante.legajo

    return CreditosCapacitacion(
        novedades=novedades,
        dictados=lambda: list(repo.dictados.values()),
        tema=repo.obtener_tema,
        temas=lambda: list(repo.temas.values()),
        presentes=presentes,
        personas=lambda: personal.buscar(),
        cronogramas=lambda desde, hasta: turnos.listar_cronogramas(desde=desde, hasta=hasta),
        fichadas=fichadas.listar,
        tolerancia=cruce.tolerancia,
        correo_de=correo_de,
        propuestas=MapaSQLite(base, "turnos.creditos_capacitacion.propuestas"),
        parametros=MapaSQLite(base, "turnos.creditos_capacitacion.parametros"),
    )
