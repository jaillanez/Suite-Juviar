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


# --- Lluvia por zona (infra/059) -------------------------------------------------------------


def _clave_zona(zona: str | None) -> str:
    return " ".join((zona or "").split()).casefold()


def filtrar_por_zona(turnos: list[dict], zona_de: dict[str, str], zonas: list[str]) -> tuple[list[dict], list[dict]]:
    """Los turnos de los productores de esas zonas (sin importar mayúsculas ni espacios) y, aparte,
    los de productores «Sin zona» de ese día, para que la bodega los complete antes de confirmar.
    ``zona_de`` es la zona de cada CUIT; sin zonas elegidas, son todos (día entero)."""
    if not zonas:
        return list(turnos), []
    elegidas = {_clave_zona(z) for z in zonas}
    dentro = [t for t in turnos if _clave_zona(zona_de.get(t["clientecuit"])) in elegidas]
    sin_zona = [t for t in turnos if not zona_de.get(t["clientecuit"])]
    return dentro, sin_zona


def zonas_limpias(zonas: list[str]) -> list[str]:
    """Sin espacios de más ni repetidas (sin importar mayúsculas), en el orden en que vienen. Igual
    que fila.fijar_parametro_lluvia_general."""
    vistas, salida = set(), []
    for z in zonas:
        limpia = " ".join(z.split())
        if limpia and _clave_zona(limpia) not in vistas:
            vistas.add(_clave_zona(limpia))
            salida.append(limpia)
    return salida


# --- Pedido del productor por el bot (infra/059) -----------------------------------------------
# La base hace el movimiento (fila.bot_correr_por_lluvia, en una sola transacción); esto es la
# misma regla sin base, para las pruebas y para que Gestión muestre los días con lugar.

ZONAS_DEFECTO = (
    "Sarmiento", "Albardón", "Pocito", "25 de Mayo", "Caucete", "San Martín", "Angaco", "9 de Julio",
    "Rawson", "Chimbas", "Santa Lucía", "Rivadavia", "Ullum", "Zonda", "Calingasta", "Jáchal", "Iglesia",
    "Valle Fértil",
)
PEDIDO_DIAS_DEFECTO = 6
PEDIDO_HORA_LIMITE_DEFECTO = 10
PEDIDOS_POR_TEMPORADA_DEFECTO = 3


@dataclass(frozen=True)
class LimitesPedido:
    habilitado: bool = True
    dias_busqueda: int = PEDIDO_DIAS_DEFECTO
    permite_hoy: bool = True
    hora_limite_hoy: int = PEDIDO_HORA_LIMITE_DEFECTO   # el de hoy, antes de esa hora
    pedidos_por_temporada: int = PEDIDOS_POR_TEMPORADA_DEFECTO


def se_puede_correr(fecha: date, hoy: date, hora: int, limites: LimitesPedido) -> bool:
    """Un turno sin camiones descargados se puede correr si es de mañana en adelante, o de hoy
    antes de la hora límite (si los parámetros lo dejan)."""
    if not limites.habilitado or fecha < hoy:
        return False
    return fecha > hoy or (limites.permite_hoy and hora < limites.hora_limite_hoy)


def quedan_pedidos(usados: int, limites: LimitesPedido) -> int:
    return max(0, limites.pedidos_por_temporada - usados)


def primer_dia_con_lugar(desde: date, kg: int, libre: dict[date, int | None], dias: int) -> date | None:
    """El primer día hábil después de ``desde`` (sin domingos, hasta ``dias`` días hábiles) que tiene
    lugar para ``kg``. Un día sin capacidad definida (None) no se usa."""
    for d in dias_siguientes(desde, dias):
        if libre.get(d) is not None and libre[d] >= kg:
            return d
    return None


def correr_pedido(turnos: list[TurnoLluvia], fecha_de: dict[int, date], libre: dict[date, int | None],
                  dias: int) -> list[Movimiento]:
    """Lo que hace la base con el pedido del productor, de una sola planta: cada turno al primer día
    hábil siguiente al suyo con lugar, primero la orgánica y después en el orden en que se anotaron
    (``turnos`` viene en ese orden). Cada turno que entra descuenta su lugar para los siguientes."""
    queda = dict(libre)
    movimientos = []
    for t in sorted(en_orden(turnos), key=lambda x: fecha_de[x.id]):
        destino = primer_dia_con_lugar(fecha_de[t.id], t.kg, queda, dias)
        if destino is not None:
            queda[destino] = (queda[destino] or 0) - t.kg
        movimientos.append(Movimiento(t, destino))
    return movimientos
