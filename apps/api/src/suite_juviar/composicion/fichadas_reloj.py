"""Fichadas del reloj: el Excel que sube RRHH (plataforma/fichadas) alimenta el almacén de Turnos.

Ese mismo almacén lo leen la conciliación de Turnos (plan contra fichadas) y el cruce de
Capacitaciones (asistencia contra fichadas). Los módulos no se conocen: se conectan acá.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence

from suite_juviar.modulos.turnos.domain.entidades import Fichada
from suite_juviar.modulos.turnos.infrastructure.sqlite import FuenteFichadasSQLite
from suite_juviar.plataforma.empresas import normalizar_empresa
from suite_juviar.plataforma.fichadas.application.importar import ImportarFichadas
from suite_juviar.plataforma.fichadas.domain.lectura import FichadaIdentificada
from suite_juviar.plataforma.fichadas.infrastructure.sqlite import FichadasSQLite
from suite_juviar.plataforma.padron.application.servicio import GestionarPadron


class DestinoEnTurnos:
    """Guarda cada fichada en el almacén de Turnos (no duplica: ver FuenteFichadasSQLite)."""

    def __init__(self, almacen: FuenteFichadasSQLite) -> None:
        self._almacen = almacen

    def guardar_lote(self, empresa: str, fichadas: Sequence[FichadaIdentificada]) -> list[bool]:
        return self._almacen.guardar_lote([
            (Fichada(f.legajo, f.momento, f.tipo, simulada=False, empresa=empresa, reloj=f.reloj), f.inferido)
            for f in fichadas
        ])


def personas_para_identificar(padron: GestionarPadron, otras: Callable[[], Iterable[object]]
                              ) -> Callable[[str], list[Mapping[str, object]]]:
    """Personal de la empresa para reconocer cada fichada: el Excel de Nexus (con las bajas, porque
    las fichadas de alguien que se fue también valen). Sin Excel de esa empresa, el personal que
    usa Legajo."""

    def personas_de(empresa: str) -> list[Mapping[str, object]]:
        cargadas = padron.personas(empresa)
        if cargadas:
            return cargadas
        return [{"legajo": getattr(p, "legajo", ""), "dni": getattr(p, "dni", ""), "cuil": getattr(p, "cuil", "")}
                for p in otras()
                if normalizar_empresa(str(getattr(p, "empresa", "")).upper()) == empresa]

    return personas_de


def construir_fichadas(ruta_modulos: str, almacen: FuenteFichadasSQLite, padron: GestionarPadron,
                       otras: Callable[[], Iterable[object]]) -> ImportarFichadas:
    return ImportarFichadas(FichadasSQLite(ruta_modulos), DestinoEnTurnos(almacen),
                            personas_para_identificar(padron, otras))
