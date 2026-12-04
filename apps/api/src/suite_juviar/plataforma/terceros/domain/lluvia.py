"""Día de lluvia: a qué día pasa cada turno, sin base ni red (infra/051).

Reglas:
* Los turnos se mueven a días posteriores al de lluvia, salteando los domingos, dentro de los
  días hábiles que fija la bodega en sus parámetros.
* Ningún día se pasa de su capacidad (lo libre de cada día ya descuenta lo reservado).
* El orden es el de prioridad: primero la orgánica y, dentro de cada grupo, el orden en que se
  anotaron. Un turno que no entra en ningún día queda «sin lugar» para que la bodega lo reasigne.

Estrategias (parámetro por bodega):
* ``repartir``: cada turno va al primer día que tiene cupo para él.
* ``siguiente_dia``: todos juntos al primer día hábil con cupo para todos; si ninguno alcanza, se
  llena cada día en orden y lo que no entra sigue al día siguiente, sin volver atrás.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

ESTRATEGIAS = ("repartir", "siguiente_dia")
ESTRATEGIA_DEFECTO = "repartir"
DIAS_DEFECTO = 6
DIAS_MAXIMOS = 30


@dataclass(frozen=True)
class TurnoLluvia:
    id: int
    clientecuit: str
    productor: str
    kg: int
    organica: bool


@dataclass(frozen=True)
class Movimiento:
    turno: TurnoLluvia
    fecha: date | None  # None: sin lugar


def dias_siguientes(fecha: date, cantidad: int) -> list[date]:
    """Los ``cantidad`` días hábiles (sin domingos) que siguen al de lluvia."""
    if not 1 <= cantidad <= DIAS_MAXIMOS:
        raise ValueError(f"Los días para reubicar tienen que ir de 1 a {DIAS_MAXIMOS}.")
    dias, dia = [], fecha
    while len(dias) < cantidad:
        dia += timedelta(days=1)
        if dia.weekday() != 6:
            dias.append(dia)
    return dias


def en_orden(turnos: list[TurnoLluvia]) -> list[TurnoLluvia]:
    """Primero la orgánica; dentro de cada grupo, el orden en que llegaron (estable)."""
    return sorted(turnos, key=lambda t: not t.organica)


def reubicar(turnos: list[TurnoLluvia], libre: dict[date, int | None], fecha: date,
             estrategia: str = ESTRATEGIA_DEFECTO, dias_maximos: int = DIAS_DEFECTO) -> list[Movimiento]:
    """A qué día va cada turno. ``turnos`` viene en el orden en que se anotaron y ``libre`` trae
    los kilos libres de cada día (None: el día no tiene capacidad definida y no se usa)."""
    if estrategia not in ESTRATEGIAS:
        raise ValueError("Estrategia de lluvia desconocida.")
    dias = dias_siguientes(fecha, dias_maximos)
    queda = {d: libre.get(d) for d in dias}
    ordenados = en_orden(turnos)
    if estrategia == "siguiente_dia":
        total = sum(t.kg for t in ordenados)
        juntos = next((d for d in dias if queda[d] is not None and queda[d] >= total), None)
        if juntos is not None:
            return [Movimiento(t, juntos) for t in ordenados]
        movimientos, i = [], 0
        for t in ordenados:
            while i < len(dias) and (queda[dias[i]] is None or queda[dias[i]] < t.kg):
                i += 1
            if i == len(dias):
                movimientos.append(Movimiento(t, None))
                continue
            queda[dias[i]] -= t.kg
            movimientos.append(Movimiento(t, dias[i]))
        return movimientos
    movimientos = []
    for t in ordenados:
        destino = next((d for d in dias if queda[d] is not None and queda[d] >= t.kg), None)
        if destino is not None:
            queda[destino] -= t.kg
        movimientos.append(Movimiento(t, destino))
    return movimientos
