"""Lo invertido en cada equipo y el aviso de «¿reparar o comprar uno nuevo?».

Reglas:
* Lo invertido es lo que cobraron los talleres externos, los repuestos con costo (los que cambió el
  taller aparte de su factura y los de los mantenimientos hechos en planta) y, si en Parámetros se
  cargó el costo de la hora de mantenimiento, el tiempo de trabajo propio. Sin ese costo el tiempo se
  muestra en horas y minutos: nunca se inventa un importe.
* Cuando lo invertido llega al porcentaje del valor del equipo elegido en Parámetros (60 % si no se
  cambia), la ficha avisa que conviene evaluar si se sigue reparando o se compra uno nuevo.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .modelos import estado_guardado, leer_estado_guardado

PORCENTAJE_REEMPLAZO = 60


@dataclass(frozen=True, slots=True)
class ParametrosCostos:
    costo_hora: float | None = None  # costo de una hora de trabajo del personal de mantenimiento
    aviso_reemplazo: bool = True
    porcentaje_reemplazo: int = PORCENTAJE_REEMPLAZO
    actualizado_por: str = ""
    actualizado_en: datetime | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        if self.costo_hora is not None and not 0 < self.costo_hora < 1e9:
            raise ValueError("El costo de la hora tiene que ser más de cero (o dejalo vacío).")
        if not 1 <= self.porcentaje_reemplazo <= 1000:
            raise ValueError("El porcentaje para el aviso tiene que estar entre 1 y 1000.")


def porcentaje_del_valor(invertido: float, valor: float | None) -> float | None:
    """Qué parte del valor del equipo ya se gastó; None si no tiene valor cargado."""
    if not valor:
        return None
    return round(100 * invertido / valor, 1)


def conviene_evaluar(porcentaje: float | None, parametros: ParametrosCostos) -> bool:
    return bool(parametros.aviso_reemplazo and porcentaje is not None
                and porcentaje >= parametros.porcentaje_reemplazo)
