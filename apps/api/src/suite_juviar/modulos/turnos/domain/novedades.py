"""Cambios de turno, banco de horas y permisos excepcionales del personal.

Son novedades que RRHH o el supervisor registran a mano: nada se acredita ni se
descuenta solo. Los valores que el cliente puede querer cambiar (tope de cambios por
mes, vencimiento de horas, motivos de permiso, goce por defecto) viven en
`ParametrosNovedades`, que se editan desde Parámetros.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from enum import StrEnum
from uuid import uuid4

MOTIVOS_PERMISO_INICIALES = ("Trámite personal", "Médico", "Familiar", "Estudio", "Otro")
ORIGENES_CREDITO_INICIALES = ("Capacitación fuera de horario", "Feriado trabajado en cosecha", "Otro")


def _ahora() -> datetime:
    return datetime.now(UTC)


def _id() -> str:
    return str(uuid4())


def es_otro(texto: str) -> bool:
    return texto.strip().casefold() == "otro"


@dataclass(frozen=True, slots=True)
class ParametrosNovedades:
    tope_cambios_mes: int = 1
    # None: las horas del banco no vencen.
    vencimiento_horas_dias: int | None = None
    motivos_permiso: tuple[str, ...] = MOTIVOS_PERMISO_INICIALES
    origenes_credito: tuple[str, ...] = ORIGENES_CREDITO_INICIALES
    permiso_con_goce_por_defecto: bool = True
    actualizado_por: str | None = None
    actualizado_en: datetime | None = None


@dataclass(frozen=True, slots=True)
class DatosPersona:
    """Foto del legajo al momento de cargar la novedad (nombre, sector y empresa)."""

    legajo: str
    nombre: str
    sector: str
    empresa: str


# --- Cambios de turno ---------------------------------------------------------------


class EstadoCambioTurno(StrEnum):
    PEDIDO = "PEDIDO"
    APROBADO = "APROBADO"
    RECHAZADO = "RECHAZADO"
    ANULADO = "ANULADO"


@dataclass(slots=True)
class PedidoCambioTurno:
    persona: DatosPersona
    fecha: date
    desde_original: time
    hasta_original: time
    desde_nuevo: time
    hasta_nuevo: time
    motivo: str
    pedido_por: str
    companero: DatosPersona | None = None
    excepcion_motivo: str | None = None
    excepcion_por: str | None = None
    estado: EstadoCambioTurno = EstadoCambioTurno.PEDIDO
    resuelto_por: str | None = None
    resuelto_en: datetime | None = None
    motivo_resolucion: str | None = None
    # Qué pasó en el cronograma semanal al aprobar (o al anular uno aprobado).
    reflejo: str | None = None
    id: str = field(default_factory=_id)
    pedido_en: datetime = field(default_factory=_ahora)


# --- Banco de horas -------------------------------------------------------------------


class TipoMovimiento(StrEnum):
    CREDITO = "CREDITO"
    DEBITO = "DEBITO"


class FormaDevolucion(StrEnum):
    DIA_FRANCO = "DIA_FRANCO"
    HORAS = "HORAS"


@dataclass(slots=True)
class MovimientoBanco:
    persona: DatosPersona
    tipo: TipoMovimiento
    fecha: date
    horas: float
    autorizado_por: str
    registrado_por: str
    # Crédito: origen del catálogo (+ detalle si es «Otro»). Débito: forma de devolución.
    origen: str | None = None
    forma: FormaDevolucion | None = None
    detalle: str = ""
    vence_el: date | None = None
    anulado: bool = False
    anulado_por: str | None = None
    motivo_anulacion: str | None = None
    id: str = field(default_factory=_id)
    registrado_en: datetime = field(default_factory=_ahora)


@dataclass(frozen=True, slots=True)
class SaldoBanco:
    persona: DatosPersona
    acreditadas: float
    devueltas: float
    vencidas: float
    saldo: float
    proximo_vencimiento: date | None


# --- Permisos excepcionales -----------------------------------------------------------


@dataclass(slots=True)
class PermisoExcepcional:
    persona: DatosPersona
    fecha: date
    desde: time
    hasta: time
    horas: float
    motivo: str
    detalle: str
    autorizado_por: str
    con_goce: bool
    registrado_por: str
    anulado: bool = False
    anulado_por: str | None = None
    motivo_anulacion: str | None = None
    id: str = field(default_factory=_id)
    registrado_en: datetime = field(default_factory=_ahora)


def horas_entre(desde: time, hasta: time) -> float:
    minutos = (hasta.hour * 60 + hasta.minute) - (desde.hour * 60 + desde.minute)
    return round(minutos / 60, 2)
