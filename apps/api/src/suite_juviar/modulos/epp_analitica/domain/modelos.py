from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

MARCA_SIMULADA = "DATOS SIMULADOS — SIN VALIDEZ"


@dataclass(frozen=True, slots=True)
class MovimientoEPP:
    entrega_id: str
    fecha: date
    legajo: str
    sector: str
    puesto: str
    elemento_codigo: str
    item_codigo: str
    cantidad: int
    reclamo_calidad: str | None = None
    motivo_entrega: str = "DESGASTE"
    # Para el costo acumulado por persona, sector y centro de costos (padrón de Nexus).
    empresa: str = ""
    persona: str = ""
    sector_nombre: str = ""
    centro_costos: str = ""


@dataclass(frozen=True, slots=True)
class MetricasItem:
    item_codigo: str
    sector: str
    puesto: str
    consumo: int
    reclamos: dict[str, int]
    reclamos_total: int
    reclamos_proporcion: float
    muestra_entregas: int
    muestra_duracion: int
    duracion_promedio_dias: float | None
    estado_duracion: str
    elemento_codigo: str = ""
    # Costo con el precio vigente el día de cada entrega; lo que no tiene precio no suma (se cuenta aparte).
    costo: Decimal = Decimal(0)
    unidades_sin_precio: int = 0


@dataclass(frozen=True, slots=True)
class CostoPersona:
    legajo: str
    costo: Decimal | None
    faltante: str | None


AGRUPACIONES = {"persona": "Persona", "sector": "Sector", "centro_costos": "Centro de costos"}
SIN_CENTRO = "Sin centro de costos"


@dataclass(frozen=True, slots=True)
class CostoAcumulado:
    clave: str
    nombre: str
    empresa: str
    entregas: int
    unidades: int
    costo: Decimal
    unidades_sin_precio: int
    articulos_sin_precio: tuple[str, ...]

    @property
    def completo(self) -> bool:
        return self.unidades_sin_precio == 0


class ExportacionNoPermitida(Exception):
    pass


class ComparacionInvalida(Exception):
    pass


class FuenteSimuladaEnProduccion(Exception):
    pass
