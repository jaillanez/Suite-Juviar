from __future__ import annotations

from pathlib import Path

from suite_juviar.plataforma.persistencia.sqlite_colecciones import (
    BaseColeccionesSQLite,
    ListaSQLite,
    MapaSQLite,
)

from ..domain.modelos import LecturaHorometro, Movimiento


class ActivosSQLite:
    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.tipos = MapaSQLite(base, "activos.tipos")
        self.sectores = MapaSQLite(base, "activos.sectores")
        self.activos = MapaSQLite(base, "activos.activos")
        self.reparaciones = MapaSQLite(base, "activos.reparaciones")
        self.impresora = MapaSQLite(base, "activos.impresora")
        self._movimientos = ListaSQLite(base, "activos.movimientos")
        self._lecturas = ListaSQLite(base, "activos.lecturas_horometro")

    def registrar_movimiento(self, movimiento: Movimiento) -> None:
        self._movimientos.append(movimiento)

    def movimientos(self) -> list[Movimiento]:
        return list(self._movimientos)

    def registrar_lectura(self, lectura: LecturaHorometro) -> None:
        self._lecturas.append(lectura)

    def lecturas(self) -> list[LecturaHorometro]:
        return list(self._lecturas)


class PreventivoSQLite:
    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.tareas = MapaSQLite(base, "activos.preventivo_tareas")
        self.ajustes = MapaSQLite(base, "activos.preventivo_ajustes")
        self.hechos = MapaSQLite(base, "activos.preventivo_hechos")
        self.parametros = MapaSQLite(base, "activos.preventivo_parametros")
        self.envios = MapaSQLite(base, "activos.preventivo_envios")


class RemitosSQLite:
    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.remitos = MapaSQLite(base, "activos.remitos")
        self.mensajes = MapaSQLite(base, "activos.mensajes_whatsapp")
        self.parametros = MapaSQLite(base, "activos.parametros_remitos")
