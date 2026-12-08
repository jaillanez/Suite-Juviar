from __future__ import annotations

from collections.abc import MutableMapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from .costos import ParametrosCostos
from .modelos import (
    Activo,
    CentroCosto,
    LecturaHorometro,
    Movimiento,
    Reparacion,
    Sector,
    TipoActivo,
)
from .ordenes import OrdenTrabajo, ParametrosOrdenes
from .panol import AvisoPanol, Insumo, KitTarea, MovimientoPanol, ParametrosPanol, Vale
from .preventivo import (
    AjusteTarea,
    EnvioAviso,
    MantenimientoHecho,
    ParametrosPreventivo,
    TareaPreventiva,
)
from .remitos import MensajeWhatsapp, ParametrosRemitos, Remito


class RepositorioActivos(Protocol):
    tipos: MutableMapping[str, TipoActivo]
    sectores: MutableMapping[str, Sector]
    activos: MutableMapping[str, Activo]
    reparaciones: MutableMapping[str, Reparacion]
    archivos: MutableMapping[str, bytes]  # papeles de las reparaciones, por id del adjunto
    centros: MutableMapping[str, CentroCosto]

    def registrar_movimiento(self, movimiento: Movimiento) -> None: ...

    def movimientos(self) -> list[Movimiento]: ...

    def registrar_lectura(self, lectura: LecturaHorometro) -> None: ...

    def lecturas(self) -> list[LecturaHorometro]: ...


class RepositorioPreventivo(Protocol):
    tareas: MutableMapping[str, TareaPreventiva]
    ajustes: MutableMapping[str, AjusteTarea]  # clave: AjusteTarea.clave(codigo, tarea_id)
    hechos: MutableMapping[str, MantenimientoHecho]
    parametros: MutableMapping[str, ParametrosPreventivo]
    envios: MutableMapping[str, EnvioAviso]
    fotos: MutableMapping[str, bytes]  # fotos de los trabajos hechos, por id de la foto


class RepositorioCostos(Protocol):
    parametros: MutableMapping[str, ParametrosCostos]


class RepositorioOrdenes(Protocol):
    ordenes: MutableMapping[str, OrdenTrabajo]
    parametros: MutableMapping[str, ParametrosOrdenes]


class RepositorioPanol(Protocol):
    insumos: MutableMapping[str, Insumo]
    movimientos: MutableMapping[str, MovimientoPanol]
    vales: MutableMapping[str, Vale]
    kits: MutableMapping[str, KitTarea]  # por id de la tarea del preventivo
    parametros: MutableMapping[str, ParametrosPanol]
    avisos: MutableMapping[str, AvisoPanol]
    ciclos: MutableMapping[str, str]  # ciclos del preventivo cuyo kit ya se pidió o avisó → id del vale o «aviso»


class Impresora(Protocol):
    def enviar(self, zpl: str) -> None: ...


class RepositorioRemitos(Protocol):
    remitos: MutableMapping[str, Remito]
    mensajes: MutableMapping[str, MensajeWhatsapp]
    parametros: MutableMapping[str, ParametrosRemitos]


@dataclass(frozen=True, slots=True)
class Salida:
    salio_en: datetime
    salio_por: str


@dataclass(frozen=True, slots=True)
class MensajeEntrante:
    id: str
    telefono: str
    nombre: str
    texto: str
    recibido_en: datetime
    foto: bytes | None = None
    foto_tipo: str = ""


class PuertaGuardia(Protocol):
    """Lo que la guardia de cada bodega ve y marca en su consola (base de la fila)."""

    def publicar(self, remito: Remito) -> None: ...

    def anular(self, remito_id: str, actor: str) -> None: ...

    def salidas(self, remito_ids: list[str]) -> dict[str, Salida]: ...

    def tomar_mensajes(self) -> list[MensajeEntrante]: ...

    def confirmar_mensajes(self, ids: list[str]) -> None: ...


# --- Trabajo hecho por WhatsApp (infra/047) ------------------------------------------------
@dataclass(frozen=True, slots=True)
class TrabajoEntrante:
    """Lo que mandó una persona de Mantenimiento: el trabajo hecho o la respuesta a una pregunta."""

    id: str
    telefono: str
    nombre: str
    bodega: str | None
    tipo: str  # texto | audio | foto
    texto: str
    recibido_en: datetime
    archivo: bytes | None = None
    archivo_tipo: str = ""
    responde_a: str | None = None  # el mensaje (de esta misma persona) que le hizo la pregunta


class PuertaTrabajos(Protocol):
    """Lo que el bot deja en la base de la fila y lo que Gestión le contesta al empleado."""

    def tomar_trabajos(self) -> list[TrabajoEntrante]: ...

    def confirmar_trabajos(self, ids: list[str]) -> None:
        """Ya se procesaron: dejan de estar pendientes y el audio o la foto se borran de la DMZ."""
        ...

    def escribir(self, registro_id: str, clave: str, texto: str, pregunta: str | None,
                 opciones: list[str] | None) -> bool:
        """Mensaje al empleado (con botones si hay opciones). Con pregunta, espera su respuesta."""
        ...

    def personal_mantenimiento(self) -> list[dict[str, Any]]:
        """Celulares activos de Mantenimiento: telefono, nombre, bodega."""
        ...

    def encolar_semanal(self, telefono: str, semana: str, texto: str, parametros: list[str]) -> bool: ...

    def encolar_aviso_ot(self, telefono: str, numero: int, texto: str, parametros: list[str]) -> bool:
        """Aviso al jefe de una orden de trabajo nueva (infra/054). False si ya estaba encolado."""
        ...


class RepositorioTrabajos(Protocol):
    conversaciones: MutableMapping[str, dict[str, Any]]

    def auditar(self, asiento: dict[str, Any]) -> None: ...

    def auditoria(self) -> list[dict[str, Any]]: ...
