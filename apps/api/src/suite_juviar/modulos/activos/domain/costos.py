"""Lo invertido en cada equipo y el aviso de «¿reparar o comprar uno nuevo?».

Reglas:
* Lo invertido es lo que cobraron los talleres externos, los repuestos con costo (los que cambió el
  taller aparte de su factura y los de los mantenimientos hechos en planta) y, si en Parámetros se
  cargó el costo de la hora de mantenimiento, el tiempo de trabajo propio. Sin ese costo el tiempo se
  muestra en horas y minutos: nunca se inventa un importe.
* Cuando lo invertido llega al porcentaje del valor del equipo elegido en Parámetros (60 % si no se
  cambia), la ficha avisa que conviene evaluar si se sigue reparando o se compra uno nuevo.
* Orden de Compra de una OTT: si lo que cobró el taller (en el regreso o en la factura) se aleja de la
  OC más que el porcentaje de Parámetros (10 % si no se cambia), la OTT avisa.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .modelos import Reparacion, estado_guardado, leer_estado_guardado

PORCENTAJE_REEMPLAZO = 60
PORCENTAJE_DIFERENCIA_OC = 10


@dataclass(frozen=True, slots=True)
class ParametrosCostos:
    costo_hora: float | None = None  # costo de una hora de trabajo del personal de mantenimiento
    aviso_reemplazo: bool = True
    porcentaje_reemplazo: int = PORCENTAJE_REEMPLAZO
    actualizado_por: str = ""
    actualizado_en: datetime | None = None
    # Al final: lo guardado antes toma el 10 %.
    porcentaje_diferencia_oc: int = PORCENTAJE_DIFERENCIA_OC

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        if self.costo_hora is not None and not 0 < self.costo_hora < 1e9:
            raise ValueError("El costo de la hora tiene que ser más de cero (o dejalo vacío).")
        if not 1 <= self.porcentaje_reemplazo <= 1000:
            raise ValueError("El porcentaje para el aviso tiene que estar entre 1 y 1000.")
        if not 0 <= self.porcentaje_diferencia_oc <= 100:
            raise ValueError("La diferencia permitida con la orden de compra tiene que estar entre 0 y 100 %.")


def porcentaje_del_valor(invertido: float, valor: float | None) -> float | None:
    """Qué parte del valor del equipo ya se gastó; None si no tiene valor cargado."""
    if not valor:
        return None
    return round(100 * invertido / valor, 1)


def conviene_evaluar(porcentaje: float | None, parametros: ParametrosCostos) -> bool:
    return bool(parametros.aviso_reemplazo and porcentaje is not None
                and porcentaje >= parametros.porcentaje_reemplazo)


def control_oc(reparacion: Reparacion, porcentaje: int) -> dict[str, Any]:
    """Si la OTT tiene OC y cuánto se aleja de ella lo que cobró el taller (el costo del regreso y el
    importe de cada factura). Avisa cuando alguno se aleja más que `porcentaje`."""
    vacio: dict[str, Any] = {"tiene_oc": reparacion.tiene_oc, "oc_diferencias": [], "oc_aviso": False,
                             "oc_aviso_texto": ""}
    oc = reparacion.oc_importe
    if not reparacion.tiene_oc or not oc:
        return vacio
    comparar: list[tuple[str, float]] = []
    if reparacion.costo is not None:
        comparar.append(("el costo del regreso", reparacion.costo))
    for adjunto in reparacion.adjuntos:
        if adjunto.clase == "factura" and adjunto.monto is not None:
            comparar.append((f"la factura {adjunto.numero}".strip(), adjunto.monto))
    diferencias = [{"que": que, "monto": monto, "porcentaje": round(100 * (monto - oc) / oc, 1)}
                   for que, monto in comparar]
    fuera = [d for d in diferencias if abs(d["porcentaje"]) > porcentaje]
    texto = ""
    if fuera:
        peor = max(fuera, key=lambda d: abs(d["porcentaje"]))
        signo = "más" if peor["porcentaje"] > 0 else "menos"
        texto = (f"{str(peor['que']).capitalize()} es un {abs(peor['porcentaje']):g} % {signo} que la "
                 f"OC {reparacion.oc_numero} (se avisa desde el {porcentaje} %).")
    return {**vacio, "oc_diferencias": diferencias, "oc_aviso": bool(fuera), "oc_aviso_texto": texto}
