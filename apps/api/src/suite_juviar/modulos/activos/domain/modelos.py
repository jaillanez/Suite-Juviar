from __future__ import annotations

import re
from dataclasses import MISSING, dataclass, fields
from datetime import date, datetime
from enum import StrEnum

from suite_juviar.plataforma.empresas import EMPRESAS as EMPRESAS_DEL_GRUPO
from suite_juviar.plataforma.empresas import normalizar_empresa

_PREFIJO = re.compile(r"^[A-Z]{2,5}$")
_CODIGO_ESCRITO = re.compile(r"^([A-Z]{2,5})[\s\-_.]*0*(\d{1,6})$")


def normalizar_codigo(texto: str) -> str:
    """Código de equipo como lo guarda la suite: «bom-1», «BOM 1» o «BOM1» → «BOM-0001»."""
    limpio = (texto or "").strip().upper()
    hallado = _CODIGO_ESCRITO.match(limpio)
    return f"{hallado.group(1)}-{int(hallado.group(2)):04d}" if hallado else limpio

# El grupo es uno solo; lo que importa es en qué bodega está cada equipo.
BODEGAS = {"chimbas": "Chimbas", "media-agua": "Media Agua", "lavalle": "Lavalle"}
# A qué empresa del grupo se imputa la factura de una reparación.
EMPRESAS = EMPRESAS_DEL_GRUPO
# Qué tan grave es que el equipo se pare: ordena los avisos de mantenimiento.
IMPORTANCIAS = ("alta", "media", "baja")


def estado_guardado(self) -> list[object]:
    return [getattr(self, f.name) for f in fields(self)]


def leer_estado_guardado(self, estado: list[object] | tuple[object, ...]) -> None:
    """Se guarda con pickle. Lo guardado antes de agregar un campo trae menos valores: el
    __setstate__ que arma dataclasses con slots dejaría ese campo sin asignar (AttributeError
    al leerlo), así que los que faltan toman su valor por defecto."""
    campos = fields(self)
    if len(estado) > len(campos):
        raise ValueError(f"{type(self).__name__} guardado tiene más datos de los que se conocen.")
    for campo, valor in zip(campos, estado, strict=False):
        object.__setattr__(self, campo.name, valor)
    for campo in campos[len(estado):]:
        if campo.default is not MISSING:
            valor = campo.default
        elif campo.default_factory is not MISSING:
            valor = campo.default_factory()
        else:
            raise ValueError(f"A {type(self).__name__} guardado le falta «{campo.name}».")
        object.__setattr__(self, campo.name, valor)


def _obligatorio(nombre: str, valor: str | None) -> None:
    if not valor or not valor.strip():
        raise ValueError(f"{nombre} no puede estar vacío.")


@dataclass(frozen=True, slots=True)
class TipoActivo:
    """Clase de bien que se etiqueta: bombas, maquinarias, muebles…"""

    id: str
    nombre: str
    prefijo: str

    def __post_init__(self) -> None:
        _obligatorio("El nombre del tipo", self.nombre)
        if not _PREFIJO.match(self.prefijo):
            raise ValueError("El prefijo del código debe tener de 2 a 5 letras, sin números ni espacios.")


@dataclass(frozen=True, slots=True)
class Sector:
    id: str
    nombre: str
    bodega: str

    def __post_init__(self) -> None:
        _obligatorio("El nombre del sector", self.nombre)
        if self.bodega not in BODEGAS:
            raise ValueError("Elegí la bodega: Chimbas, Media Agua o Lavalle.")


class EstadoActivo(StrEnum):
    EN_PLANTA = "EN_PLANTA"
    EN_TALLER = "EN_TALLER"
    DE_BAJA = "DE_BAJA"


@dataclass(frozen=True, slots=True)
class Activo:
    codigo: str
    tipo_id: str
    descripcion: str
    sector_id: str
    marca: str = ""
    modelo: str = ""
    numero_serie: str = ""
    estado: EstadoActivo = EstadoActivo.EN_PLANTA
    alta_en: datetime | None = None
    alta_por: str = ""
    baja_motivo: str = ""
    baja_en: datetime | None = None
    baja_por: str = ""
    # Ficha ampliada: todo opcional, los equipos cargados antes quedan con estos valores.
    fecha_instalacion: date | None = None
    proveedor: str = ""
    garantia_hasta: date | None = None
    valor: float | None = None
    datos_tecnicos: str = ""
    importancia: str = ""  # alta | media | baja | "" (sin cargar)
    usa_horometro: bool = False
    horas_actuales: float | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        _obligatorio("El código", self.codigo)
        _obligatorio("La descripción", self.descripcion)
        _obligatorio("El sector", self.sector_id)
        if self.importancia and self.importancia not in IMPORTANCIAS:
            raise ValueError("La importancia tiene que ser alta, media o baja.")
        if self.valor is not None and not 0 <= self.valor < 1e12:
            raise ValueError("El valor del equipo no puede ser negativo.")
        if self.horas_actuales is not None and not 0 <= self.horas_actuales < 1e7:
            raise ValueError("Las horas del horómetro no pueden ser negativas.")


@dataclass(frozen=True, slots=True)
class LecturaHorometro:
    """Cada vez que se anotan las horas de uso de un equipo con horómetro."""

    codigo: str
    horas: float
    fecha: datetime
    actor: str
    origen: str = "ficha"  # ficha | mantenimiento

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado


@dataclass(frozen=True, slots=True)
class RepuestoCambiado:
    """Sólo registro de lo que se cambió (no hay stock de repuestos)."""

    descripcion: str
    cantidad: float = 1
    costo: float | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        _obligatorio("La descripción del repuesto", self.descripcion)
        if not 0 < self.cantidad < 1e6:
            raise ValueError("La cantidad del repuesto tiene que ser más de cero.")
        if self.costo is not None and not 0 <= self.costo < 1e10:
            raise ValueError("El costo del repuesto no puede ser negativo.")


class TipoMovimiento(StrEnum):
    ALTA = "ALTA"
    TRASLADO = "TRASLADO"
    SALIDA_TALLER = "SALIDA_TALLER"
    REGRESO_TALLER = "REGRESO_TALLER"
    BAJA = "BAJA"


@dataclass(frozen=True, slots=True)
class Movimiento:
    codigo: str
    tipo: TipoMovimiento
    fecha: datetime
    actor: str
    desde_sector_id: str | None = None
    hacia_sector_id: str | None = None
    detalle: str = ""


@dataclass(frozen=True, slots=True)
class Reparacion:
    """Una salida a taller externo; queda abierta hasta que el equipo vuelve."""

    id: str
    codigo: str
    taller: str
    motivo: str
    salida_en: datetime
    salida_por: str
    regreso_en: datetime | None = None
    regreso_por: str | None = None
    costo: float | None = None
    trabajo_realizado: str = ""
    empresa: str | None = None  # a quién va la factura; se carga al volver del taller
    repuestos: tuple[RepuestoCambiado, ...] = ()  # lo que cambió el taller, sólo registro

    __getstate__ = estado_guardado

    def __setstate__(self, estado: list[object] | tuple[object, ...]) -> None:
        leer_estado_guardado(self, estado)
        # Las guardadas antes de corregir el nombre traen el código viejo de la empresa.
        object.__setattr__(self, "empresa", normalizar_empresa(self.empresa))

    def __post_init__(self) -> None:
        object.__setattr__(self, "empresa", normalizar_empresa(self.empresa))
        _obligatorio("El taller", self.taller)
        if self.empresa is not None and self.empresa not in EMPRESAS:
            raise ValueError("Elegí a qué empresa va la factura: ENAV o Juviar.")
        _obligatorio("El motivo", self.motivo)
        if self.costo is not None and self.costo < 0:
            raise ValueError("El costo no puede ser negativo.")

    @property
    def abierta(self) -> bool:
        return self.regreso_en is None
