"""Cruce de la asistencia a un dictado con las fichadas del reloj.

Quien figura presente (planilla, QR o tablet) debería estar en planta durante el horario del dictado.
Semáforo por persona:
- EN_PLANTA: el reloj la muestra adentro todo el horario del dictado (informativo).
- FUERA_DE_HORARIO: fichó ese día, pero no estaba adentro durante el dictado (alerta).
- SIN_FICHADA: ese día no tiene ninguna fichada (alerta).
- SIN_DATOS: todavía no se subió el Excel del reloj de ese día; no se puede decir nada.

La tolerancia (Parámetros) perdona llegar unos minutos tarde o irse unos minutos antes.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from .modelos import Dictado

EN_PLANTA = "EN_PLANTA"
FUERA_DE_HORARIO = "FUERA_DE_HORARIO"
SIN_FICHADA = "SIN_FICHADA"
SIN_DATOS = "SIN_DATOS"
ESTADOS = {
    EN_PLANTA: "Estaba en planta",
    FUERA_DE_HORARIO: "Fichó, pero no estaba en planta en el horario",
    SIN_FICHADA: "Sin fichada ese día",
    SIN_DATOS: "Falta subir el reloj de ese día",
}
ALERTAS = {FUERA_DE_HORARIO, SIN_FICHADA}
TOLERANCIA_MINUTOS = 15
TOLERANCIA_MAXIMA = 240

ENTRADA = "ENTRADA"
SALIDA = "SALIDA"
JORNADA_MAXIMA = timedelta(hours=16)


@dataclass(frozen=True, slots=True)
class Marca:
    momento: datetime
    tipo: str


def _sin_zona(momento: datetime) -> datetime:
    return momento.replace(tzinfo=None)


def intervalos_en_planta(marcas: Sequence[Marca]) -> list[tuple[datetime, datetime]]:
    """Tramos adentro: cada entrada con la salida siguiente. Una entrada sin salida (el Excel se
    cortó o todavía no se subió) cuenta hasta el final de ese día. Si no hay ni una entrada o salida
    clara, se toma de la primera a la última fichada del día."""
    ordenadas = sorted(marcas, key=lambda m: _sin_zona(m.momento))
    tramos: list[tuple[datetime, datetime]] = []
    abierta: datetime | None = None
    def fin_del_dia(momento: datetime) -> datetime:
        return datetime.combine(momento.date(), time(23, 59, 59))

    for marca in ordenadas:
        momento = _sin_zona(marca.momento)
        if abierta is not None and momento - abierta > JORNADA_MAXIMA:
            # Entrada sin salida de hace más de una jornada: no se estira hasta hoy.
            tramos.append((abierta, fin_del_dia(abierta)))
            abierta = None
        if marca.tipo == ENTRADA:
            abierta = abierta or momento
        elif marca.tipo == SALIDA and abierta is not None:
            tramos.append((abierta, momento))
            abierta = None
    if abierta is not None:
        tramos.append((abierta, fin_del_dia(abierta)))
    if not tramos and ordenadas and not any(m.tipo in {ENTRADA, SALIDA} for m in ordenadas):
        tramos.append((_sin_zona(ordenadas[0].momento), _sin_zona(ordenadas[-1].momento)))
    return tramos


def ventana_a_cubrir(dictado: Dictado, tolerancia: int) -> tuple[datetime, datetime] | None:
    """Horario del dictado achicado por la tolerancia. None si el dictado no tiene horario."""
    if dictado.hora_desde is None or dictado.hora_hasta is None:
        return None
    desde = datetime.combine(dictado.fecha, dictado.hora_desde) + timedelta(minutes=tolerancia)
    hasta = datetime.combine(dictado.fecha, dictado.hora_hasta) - timedelta(minutes=tolerancia)
    if desde > hasta:  # tolerancia más larga que medio dictado: alcanza con estar a la mitad
        medio = datetime.combine(dictado.fecha, dictado.hora_desde) + (
            datetime.combine(dictado.fecha, dictado.hora_hasta) - datetime.combine(dictado.fecha, dictado.hora_desde)) / 2
        return medio, medio
    return desde, hasta


def evaluar(dictado: Dictado, marcas: Sequence[Marca], hay_datos_del_dia: bool, tolerancia: int) -> str:
    """`marcas`: las fichadas de la persona del día anterior al siguiente (por los turnos noche)."""
    del_dia = [m for m in marcas if _sin_zona(m.momento).date() == dictado.fecha]
    if not hay_datos_del_dia and not del_dia:
        return SIN_DATOS
    ventana = ventana_a_cubrir(dictado, tolerancia)
    tramos = intervalos_en_planta(marcas)
    if ventana is None:
        return EN_PLANTA if del_dia else SIN_FICHADA
    desde, hasta = ventana
    if any(inicio <= desde and fin >= hasta for inicio, fin in tramos):
        return EN_PLANTA
    return FUERA_DE_HORARIO if del_dia else SIN_FICHADA


def resumen_marcas(marcas: Sequence[Marca], dia: date) -> str:
    """«07:58 entrada · 16:02 salida» con las fichadas de ese día."""
    nombres = {ENTRADA: "entrada", SALIDA: "salida"}
    del_dia = sorted((m for m in marcas if _sin_zona(m.momento).date() == dia), key=lambda m: _sin_zona(m.momento))
    return " · ".join(f"{_sin_zona(m.momento):%H:%M} {nombres.get(m.tipo, 'fichada')}" for m in del_dia)
