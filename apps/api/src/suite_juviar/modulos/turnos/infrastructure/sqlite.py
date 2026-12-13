from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from threading import RLock

from suite_juviar.plataforma.persistencia.sqlite_colecciones import (
    BaseColeccionesSQLite,
    ListaSQLite,
    MapaSQLite,
)

from ..domain.entidades import Fichada, Imputacion


class EstadoTurnosSQLite:
    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.cronogramas = ListaSQLite(base, "turnos.cronogramas")
        self.cambios = ListaSQLite(base, "turnos.cambios")
        self.imputaciones = MapaSQLite(base, "turnos.imputaciones")
        self.bandeja = ListaSQLite(base, "turnos.bandeja")


class EstadoNovedadesSQLite:
    """Cambios de turno, banco de horas, permisos y sus parámetros (mismo archivo de módulos)."""

    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.cambios_turno = MapaSQLite(base, "turnos.cambios_turno")
        self.banco_horas = MapaSQLite(base, "turnos.banco_horas")
        self.permisos = MapaSQLite(base, "turnos.permisos")
        self.parametros = MapaSQLite(base, "turnos.parametros")


class FuenteFichadasSQLite:
    """Fichadas reales del reloj (las sube RRHH con el Excel del reloj; ver plataforma/fichadas).

    Se guardan por día: {fecha → {clave natural → fichada}}. Así listar un período lee sólo esos
    días y volver a subir el mismo Excel (o uno que se superpone) no duplica nada.
    """

    simulada = False

    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        # Lo guardado antes de la importación por Excel (se sigue leyendo).
        self._fichadas = ListaSQLite(base, "turnos.fichadas_importadas")
        self._por_dia = MapaSQLite(base, "turnos.fichadas_reloj")
        self._bloqueo = RLock()

    def guardar(self, fichada: Fichada) -> bool:
        return self.guardar_lote([(fichada, False)])[0]

    def guardar_lote(self, fichadas: list[tuple[Fichada, bool]]) -> list[bool]:
        """Guarda (fichada, tipo_inferido) y devuelve, para cada una, si era nueva.

        Repetida = misma persona, fecha y hora y tipo. Si el tipo se dedujo por el orden (el Excel
        no decía entrada o salida) alcanza con la misma persona, fecha y hora. Si el Excel ahora sí
        trae el tipo de una fichada que antes se dedujo, se corrige sin contarla como nueva."""
        resultado: list[bool] = []
        with self._bloqueo:
            dias: dict[str, dict[tuple[str, str, str, str], Fichada]] = {}
            for fichada, inferido in fichadas:
                dia = fichada.momento.date().isoformat()
                if dia not in dias:
                    dias[dia] = dict(self._por_dia.get(dia) or {})
                guardadas = dias[dia]
                clave = fichada.clave
                misma_hora = [k for k in guardadas if k[:3] == clave[:3]]
                if clave in guardadas or (inferido and misma_hora):
                    resultado.append(False)
                    continue
                if misma_hora and not inferido:
                    for k in misma_hora:
                        guardadas.pop(k)
                    guardadas[clave] = fichada
                    resultado.append(False)
                    continue
                guardadas[clave] = fichada
                resultado.append(True)
            for dia, guardadas in dias.items():
                self._por_dia[dia] = guardadas
        return resultado

    def listar(self, desde: date, hasta: date) -> list[Fichada]:
        anteriores = [f for f in self._fichadas if desde <= f.momento.date() <= hasta]
        nuevas: list[Fichada] = []
        dia = desde
        while dia <= hasta:
            nuevas.extend((self._por_dia.get(dia.isoformat()) or {}).values())
            dia += timedelta(days=1)
        return sorted([*anteriores, *nuevas], key=lambda f: (f.momento.replace(tzinfo=None), f.legajo))


class ExportadorArchivoLocal:
    simulada = False

    def __init__(self, directorio: Path):
        self._directorio = directorio

    def exportar(self, imputaciones: list[Imputacion]) -> str:
        self._directorio.mkdir(parents=True, exist_ok=True)
        ruta = self._directorio / "novedades_turnos.json"
        ruta.write_text(
            json.dumps(
                {"novedades": [asdict(i) for i in imputaciones]},
                default=str,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return str(ruta)
