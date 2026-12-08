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
        self.archivos = MapaSQLite(base, "activos.reparaciones_archivos")
        self.impresora = MapaSQLite(base, "activos.impresora")
        self.centros = MapaSQLite(base, "activos.centros_costo")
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
        self.fotos = MapaSQLite(base, "activos.preventivo_fotos")  # fotos de los trabajos hechos, por id


class CostosSQLite:
    def __init__(self, ruta: str | Path) -> None:
        self.parametros = MapaSQLite(BaseColeccionesSQLite(ruta), "activos.parametros_costos")


class OrdenesSQLite:
    """Órdenes de trabajo internas (OT) y por dónde le llega el aviso al jefe."""

    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.ordenes = MapaSQLite(base, "activos.ordenes_trabajo")
        self.parametros = MapaSQLite(base, "activos.parametros_ordenes")


class PanolSQLite:
    """Pañol de Mantenimiento: catálogo, libro de movimientos, vales, kits del preventivo y avisos."""

    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.insumos = MapaSQLite(base, "activos.panol_insumos")
        self.movimientos = MapaSQLite(base, "activos.panol_movimientos")
        self.vales = MapaSQLite(base, "activos.panol_vales")
        self.kits = MapaSQLite(base, "activos.panol_kits")
        self.parametros = MapaSQLite(base, "activos.panol_parametros")
        self.avisos = MapaSQLite(base, "activos.panol_avisos")
        self.ciclos = MapaSQLite(base, "activos.panol_ciclos_kit")


class RemitosSQLite:
    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.remitos = MapaSQLite(base, "activos.remitos")
        self.mensajes = MapaSQLite(base, "activos.mensajes_whatsapp")
        self.parametros = MapaSQLite(base, "activos.parametros_remitos")


class TrabajosSQLite:
    """Conversaciones del trabajo hecho por WhatsApp (sin audios; la foto de una salida a taller sólo
    mientras se conversa) y la auditoría de lo que salió hacia servicios externos (IA y transcripción)."""

    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.conversaciones = MapaSQLite(base, "activos.whatsapp_conversaciones")
        self._auditoria = ListaSQLite(base, "activos.whatsapp_auditoria")

    def auditar(self, asiento: dict) -> None:
        self._auditoria.append(asiento)

    def auditoria(self) -> list[dict]:
        return list(self._auditoria)
