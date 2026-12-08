"""Pañol de Mantenimiento: insumos y repuestos críticos con stock por bodega.

Reglas:
* El catálogo no viene cargado: cada insumo lo da de alta quien gestiona el pañol. La baja es lógica:
  el insumo deja de ofrecerse pero sus movimientos y su stock se siguen viendo.
* El stock se lleva por bodega (Chimbas, Media Agua y Lavalle: las mismas de los equipos) y sale de
  sumar los movimientos: ingreso (con remito u OC opcional), egreso por vale de consumo, ajuste por
  inventario (con motivo) y devolución. Todo movimiento guarda quién y cuándo.
* El stock nunca queda negativo, salvo que en Parámetros se permita.
* Un vale de consumo lo pide alguien de Mantenimiento para una OT o para un equipo y lo entrega el
  pañolero. Lo entregado cuesta el último precio de ingreso del insumo y suma a los gastos del equipo
  (y a su centro de costos); lo devuelto se descuenta al mismo precio.
* El mínimo del catálogo se controla en cada bodega donde el insumo tuvo movimientos: al llegar al
  mínimo (o quedar por debajo) se avisa a Compras y aparece en «Para reponer».
* Cada tarea del preventivo puede llevar un kit de insumos. Cuando el equipo llega al porcentaje del
  ciclo configurado, se arma solo el pedido del kit (o sólo se avisa, según Parámetros).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from .modelos import BODEGAS, estado_guardado, leer_estado_guardado

CANTIDAD_MAXIMA = 1e7
PRECIO_MAXIMO = 1e10
ITEMS_POR_VALE = 30
_CODIGO_INSUMO = re.compile(r"^[A-Z0-9][A-Z0-9\-_.]{0,29}$")
_VALE_ESCRITO = re.compile(r"^VC[\s\-_.]*0*(\d{1,6})$")


def _obligatorio(nombre: str, valor: str | None) -> None:
    if not valor or not valor.strip():
        raise ValueError(f"{nombre} no puede estar vacío.")


def validar_bodega(bodega: str) -> None:
    if bodega not in BODEGAS:
        raise ValueError("Elegí la bodega del pañol: Chimbas, Media Agua o Lavalle.")


def validar_cantidad(cantidad: float, nombre: str = "La cantidad") -> None:
    if not 0 < cantidad < CANTIDAD_MAXIMA:
        raise ValueError(f"{nombre} tiene que ser más de cero.")


def texto_vale(numero: int | None) -> str:
    """7 → «VC-0007»; sin número, vacío."""
    return f"VC-{numero:04d}" if numero else ""


def numero_vale(texto: str) -> int | None:
    hallado = _VALE_ESCRITO.match((texto or "").strip().upper())
    return int(hallado.group(1)) if hallado and int(hallado.group(1)) > 0 else None


def normalizar_codigo_insumo(texto: str) -> str:
    return re.sub(r"\s+", "-", (texto or "").strip().upper())


@dataclass(frozen=True, slots=True)
class Insumo:
    """Insumo o repuesto crítico del pañol."""

    id: str
    codigo: str
    nombre: str
    unidad: str  # unidad, litro, metro, kg… (texto libre corto)
    stock_minimo: float = 0  # 0: sin mínimo (no avisa)
    ubicacion: str = ""  # estante, cajón… (opcional)
    activo: bool = True
    actualizado_por: str = ""
    actualizado_en: datetime | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        if not _CODIGO_INSUMO.match(self.codigo):
            raise ValueError("El código del insumo va con letras, números o guiones, hasta 30 caracteres.")
        _obligatorio("El nombre del insumo", self.nombre)
        _obligatorio("La unidad", self.unidad)
        if not 0 <= self.stock_minimo < CANTIDAD_MAXIMA:
            raise ValueError("El stock mínimo no puede ser negativo.")

    @property
    def texto(self) -> str:
        return f"{self.codigo} · {self.nombre}"


class TipoMovimientoPanol(StrEnum):
    INGRESO = "ingreso"
    EGRESO = "egreso"  # entrega de un vale de consumo
    AJUSTE = "ajuste"  # por inventario, con motivo
    DEVOLUCION = "devolucion"


TIPOS_MOVIMIENTO_TEXTO = {TipoMovimientoPanol.INGRESO: "Ingreso", TipoMovimientoPanol.EGRESO: "Egreso (vale)",
                          TipoMovimientoPanol.AJUSTE: "Ajuste por inventario",
                          TipoMovimientoPanol.DEVOLUCION: "Devolución"}


@dataclass(frozen=True, slots=True)
class MovimientoPanol:
    """Un renglón del libro del pañol. `cantidad` lleva el signo: suma (ingreso, devolución, ajuste
    hacia arriba) o resta (egreso, ajuste hacia abajo)."""

    id: str
    numero: int
    tipo: TipoMovimientoPanol
    insumo_id: str
    bodega: str
    cantidad: float
    stock_resultante: float
    fecha: datetime
    actor: str
    precio_unitario: float | None = None  # ingreso: lo que costó; egreso/devolución: el costo imputado
    remito: str = ""
    orden_compra: str = ""
    motivo: str = ""
    vale_id: str = ""
    codigo: str = ""  # equipo al que se imputa (egreso y devolución de un vale)
    ot: str = ""  # «OT-0001» si el vale era para una orden de trabajo

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        validar_bodega(self.bodega)
        if not self.cantidad or abs(self.cantidad) >= CANTIDAD_MAXIMA:
            raise ValueError("La cantidad del movimiento no puede ser cero.")
        if self.precio_unitario is not None and not 0 <= self.precio_unitario < PRECIO_MAXIMO:
            raise ValueError("El precio no puede ser negativo.")
        if self.tipo is TipoMovimientoPanol.AJUSTE and not self.motivo.strip():
            raise ValueError("Indicá el motivo del ajuste.")

    @property
    def importe(self) -> float | None:
        return None if self.precio_unitario is None else round(abs(self.cantidad) * self.precio_unitario, 2)


class EstadoVale(StrEnum):
    PENDIENTE = "pendiente"
    ENTREGADO = "entregado"
    ANULADO = "anulado"


ESTADOS_VALE_TEXTO = {EstadoVale.PENDIENTE: "Pendiente de entrega", EstadoVale.ENTREGADO: "Entregado",
                      EstadoVale.ANULADO: "Anulado"}
ORIGENES_VALE = ("gestion", "celular", "ot", "preventivo")


@dataclass(frozen=True, slots=True)
class ItemVale:
    insumo_id: str
    cantidad: float  # lo pedido
    entregada: float | None = None  # lo que se entregó (None: todavía no)
    devuelta: float = 0
    precio_unitario: float | None = None  # costo imputado al entregar (último precio de ingreso)
    sin_stock: bool = False  # al pedirlo no alcanzaba el stock de la bodega

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        validar_cantidad(self.cantidad)
        if self.entregada is not None and not 0 <= self.entregada < CANTIDAD_MAXIMA:
            raise ValueError("La cantidad entregada no puede ser negativa.")
        if not 0 <= self.devuelta <= (self.entregada or 0):
            raise ValueError("No se puede devolver más de lo que se entregó.")

    @property
    def consumida(self) -> float:
        return (self.entregada or 0) - self.devuelta

    @property
    def costo(self) -> float | None:
        if self.precio_unitario is None:
            return None
        return round(self.consumida * self.precio_unitario, 2)


@dataclass(frozen=True, slots=True)
class Vale:
    """Vale de consumo: lo que alguien de Mantenimiento le pide al pañol para una OT o un equipo."""

    id: str
    numero: int
    bodega: str
    codigo: str  # equipo
    items: tuple[ItemVale, ...]
    pedido_por: str
    pedido_en: datetime
    origen: str = "gestion"  # gestion | celular | ot | preventivo
    orden_id: str = ""
    ot: str = ""  # «OT-0001»
    nota: str = ""
    estado: EstadoVale = EstadoVale.PENDIENTE
    entregado_por: str = ""
    entregado_en: datetime | None = None
    anulado_por: str = ""
    anulado_en: datetime | None = None
    anulado_motivo: str = ""
    tarea_id: str = ""  # kit del preventivo: la tarea y el ciclo que lo armó
    ciclo: str = ""

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        validar_bodega(self.bodega)
        _obligatorio("El equipo", self.codigo)
        if not self.items:
            raise ValueError("Agregá al menos un insumo al vale.")
        if len(self.items) > ITEMS_POR_VALE:
            raise ValueError(f"Un vale puede tener hasta {ITEMS_POR_VALE} insumos.")
        if len({i.insumo_id for i in self.items}) != len(self.items):
            raise ValueError("Hay un insumo repetido en el vale: sumá las cantidades en un solo renglón.")
        if self.origen not in ORIGENES_VALE:
            raise ValueError("Origen del vale desconocido.")
        if self.estado is EstadoVale.ANULADO and not self.anulado_motivo.strip():
            raise ValueError("Indicá el motivo de la anulación.")

    @property
    def vale(self) -> str:
        return texto_vale(self.numero)

    @property
    def sin_stock(self) -> bool:
        return any(i.sin_stock for i in self.items)

    @property
    def costo(self) -> float:
        return round(sum(i.costo or 0 for i in self.items), 2)


@dataclass(frozen=True, slots=True)
class ItemKit:
    insumo_id: str
    cantidad: float

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        validar_cantidad(self.cantidad)


@dataclass(frozen=True, slots=True)
class KitTarea:
    """Los insumos del pañol que lleva una tarea del preventivo."""

    tarea_id: str
    items: tuple[ItemKit, ...] = ()
    actualizado_por: str = ""
    actualizado_en: datetime | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        if len(self.items) > ITEMS_POR_VALE:
            raise ValueError(f"Un kit puede tener hasta {ITEMS_POR_VALE} insumos.")
        if len({i.insumo_id for i in self.items}) != len(self.items):
            raise ValueError("Hay un insumo repetido en el kit.")


CANALES_REPOSICION = ("mail", "ninguno")
MODOS_KIT = ("pedido", "aviso")


@dataclass(frozen=True, slots=True)
class ParametrosPanol:
    """Sin nadie elegido, el aviso para reponer les llega a los usuarios con perfil de Compras."""

    permitir_negativo: bool = False
    canal_reposicion: str = "mail"  # mail | ninguno (queda sólo la lista «Para reponer»)
    destinatarios: tuple[str, ...] = ()  # ids de usuarios de la suite
    kit_modo: str = "pedido"  # pedido: arma el vale del kit | aviso: sólo avisa
    actualizado_por: str = ""
    actualizado_en: datetime | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        if self.canal_reposicion not in CANALES_REPOSICION:
            raise ValueError("El aviso para reponer va por mail o no se manda.")
        if self.kit_modo not in MODOS_KIT:
            raise ValueError("El kit del preventivo arma el pedido o sólo avisa.")
        if len(self.destinatarios) > 50:
            raise ValueError("Elegí hasta 50 personas para el aviso.")


@dataclass(frozen=True, slots=True)
class AvisoPanol:
    """Un aviso por mail del pañol (insumo en el mínimo o kit sin stock). Queda guardado hasta que sale:
    si el correo falla, se reintenta en la próxima vuelta."""

    id: str
    clase: str  # minimo | kit_sin_stock | kit
    asunto: str
    cuerpo: str
    creado_en: datetime
    enviado_en: datetime | None = None
    intentos: int = 0
    error: str = ""
    destinos: tuple[str, ...] = field(default_factory=tuple)

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    @property
    def pendiente(self) -> bool:
        return self.enviado_en is None


def en_el_minimo(stock: float, minimo: float) -> bool:
    """Llegó al mínimo o quedó por debajo (sin mínimo cargado nunca avisa)."""
    return minimo > 0 and stock <= minimo
