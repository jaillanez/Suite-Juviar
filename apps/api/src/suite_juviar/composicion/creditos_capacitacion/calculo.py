"""Cuentas de las horas a favor: Python puro, sin base de datos ni HTTP.

Capacitación fuera del turno:
1. Se toma el horario del dictado y se le saca el turno de la persona ese día (cronograma).
   Lo que queda es el tiempo del dictado fuera del turno (antes, después o todo, si era franco).
2. De ese tiempo sólo cuenta el que el reloj la muestra en planta. Cada tramo en planta se estira
   la tolerancia del cruce (Parámetros → Reloj y fichadas) para perdonar llegar unos minutos
   tarde o irse unos minutos antes.
3. Se redondea (por defecto, hacia abajo a 15 minutos); si no llega al mínimo, no se propone.
4. Se multiplica (por defecto ×1) y se respeta el tope de horas por día, si hay uno.

Feriado trabajado en cosecha: todo el tiempo en planta ese día, con el mismo redondeo, mínimo y
tope, y su propio multiplicador.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta

Intervalo = tuple[datetime, datetime]

ABAJO = "abajo"
CERCANO = "cercano"
MODOS_REDONDEO = {ABAJO: "Hacia abajo", CERCANO: "Al más cercano"}
PASOS_REDONDEO = (1, 5, 10, 15, 30, 60)
MINIMO_MAXIMO = 480
MULTIPLICADOR_MINIMO = 0.5
MULTIPLICADOR_MAXIMO = 3.0
TOPE_MAXIMO = 24.0
FERIADOS_MAXIMOS = 60


def _mes_dia(texto: str) -> tuple[int, int]:
    """«01-15» → (1, 15). Error claro si no es un día del año."""
    try:
        mes, dia = (int(x) for x in texto.strip().split("-"))
        date(2024, mes, dia)  # año bisiesto: acepta el 29 de febrero
    except (ValueError, TypeError) as exc:
        raise ValueError("Las fechas de la cosecha van como mes-día, por ejemplo 01-15.") from exc
    return mes, dia


@dataclass(frozen=True, slots=True)
class ParametrosCreditos:
    # Capacitación fuera del turno: por defecto, todas las capacitaciones.
    activo: bool = True
    temas_excluidos: tuple[str, ...] = ()
    redondeo_minutos: int = 15
    redondeo_modo: str = ABAJO
    minimo_minutos: int = 30
    multiplicador: float = 1.0
    # None: sin tope de horas por día.
    tope_horas_dia: float | None = None
    # Día sin turno en el cronograma, con turnos cargados esa semana: se toma como franco.
    dia_sin_turno_es_franco: bool = True
    # Feriados trabajados en cosecha: apagado hasta que RRHH cargue los feriados.
    feriados_activo: bool = False
    feriados: tuple[date, ...] = ()
    cosecha_desde: str = "01-15"
    cosecha_hasta: str = "04-30"
    multiplicador_feriado: float = 1.0
    actualizado_por: str | None = None
    actualizado_en: datetime | None = None

    def validar(self) -> ParametrosCreditos:
        if self.redondeo_minutos not in PASOS_REDONDEO:
            raise ValueError("El redondeo va de a 1, 5, 10, 15, 30 o 60 minutos.")
        if self.redondeo_modo not in MODOS_REDONDEO:
            raise ValueError("Elegí cómo se redondea: hacia abajo o al más cercano.")
        if not 0 <= self.minimo_minutos <= MINIMO_MAXIMO:
            raise ValueError(f"El mínimo para acreditar va de 0 a {MINIMO_MAXIMO} minutos.")
        for valor, que in ((self.multiplicador, "El multiplicador"),
                           (self.multiplicador_feriado, "El multiplicador de feriados")):
            if not MULTIPLICADOR_MINIMO <= valor <= MULTIPLICADOR_MAXIMO:
                raise ValueError(f"{que} va de {MULTIPLICADOR_MINIMO:g} a {MULTIPLICADOR_MAXIMO:g}.".replace(".", ","))
        if self.tope_horas_dia is not None and not 0.25 <= self.tope_horas_dia <= TOPE_MAXIMO:
            raise ValueError("El tope por día va de 0,25 a 24 horas, o dejalo vacío para que no haya tope.")
        if len(self.feriados) > FERIADOS_MAXIMOS:
            raise ValueError(f"Se pueden cargar hasta {FERIADOS_MAXIMOS} feriados.")
        _mes_dia(self.cosecha_desde)
        _mes_dia(self.cosecha_hasta)
        return replace(self, temas_excluidos=tuple(dict.fromkeys(t.strip() for t in self.temas_excluidos if t.strip())),
                       feriados=tuple(sorted(set(self.feriados))))


# --- Intervalos ------------------------------------------------------------------------------


def unir(tramos: Iterable[Intervalo]) -> list[Intervalo]:
    """Junta los tramos que se pisan o se tocan (para no contar dos veces el mismo minuto)."""
    salida: list[Intervalo] = []
    for inicio, fin in sorted(t for t in tramos if t[1] > t[0]):
        if salida and inicio <= salida[-1][1]:
            salida[-1] = (salida[-1][0], max(salida[-1][1], fin))
        else:
            salida.append((inicio, fin))
    return salida


def restar(base: Intervalo, quitar: Intervalo | None) -> list[Intervalo]:
    """Lo que queda de `base` sin `quitar` (cero, uno o dos tramos)."""
    inicio, fin = base
    if quitar is None or quitar[1] <= inicio or quitar[0] >= fin:
        return [base] if fin > inicio else []
    partes = [(inicio, min(quitar[0], fin)), (max(quitar[1], inicio), fin)]
    return [p for p in partes if p[1] > p[0]]


def ampliar(tramos: Iterable[Intervalo], minutos: int) -> list[Intervalo]:
    margen = timedelta(minutes=max(minutos, 0))
    return unir((inicio - margen, fin + margen) for inicio, fin in tramos)


def minutos_en_comun(segmentos: Iterable[Intervalo], tramos: Iterable[Intervalo]) -> int:
    """Minutos enteros en que los segmentos y los tramos coinciden."""
    unidos = unir(tramos)
    segundos = 0.0
    for s_inicio, s_fin in unir(segmentos):
        for t_inicio, t_fin in unidos:
            desde, hasta = max(s_inicio, t_inicio), min(s_fin, t_fin)
            if hasta > desde:
                segundos += (hasta - desde).total_seconds()
    return int(segundos // 60)


def minutos_fuera_de_turno(ventana: Intervalo, turno: Intervalo | None,
                           en_planta: Sequence[Intervalo], tolerancia: int) -> int:
    """Minutos del dictado fuera del turno en que el reloj muestra a la persona en planta.

    `turno` None: no tenía turno ese día (franco), cuenta todo el dictado."""
    fuera = restar(ventana, turno)
    return minutos_en_comun(fuera, ampliar(en_planta, tolerancia)) if fuera else 0


def minutos_en_el_dia(dia: date, en_planta: Sequence[Intervalo]) -> int:
    """Minutos en planta dentro del día (de 0 a 24 h), para el feriado trabajado."""
    inicio = datetime.combine(dia, time(0))
    return minutos_en_comun([(inicio, inicio + timedelta(days=1))], en_planta)


# --- Reglas de Parámetros ----------------------------------------------------------------------


def redondear(minutos: int, paso: int, modo: str = ABAJO) -> int:
    if paso <= 1 or minutos <= 0:
        return max(minutos, 0)
    if modo == CERCANO:
        return int((minutos + paso / 2) // paso) * paso
    return (minutos // paso) * paso


def a_acreditar(minutos: int, parametros: ParametrosCreditos, multiplicador: float) -> tuple[int, float] | None:
    """(minutos redondeados, horas a acreditar) o None si no llega al mínimo."""
    redondeados = redondear(minutos, parametros.redondeo_minutos, parametros.redondeo_modo)
    if redondeados <= 0 or redondeados < parametros.minimo_minutos:
        return None
    return redondeados, round(redondeados * multiplicador / 60, 2)


def repartir_tope(pedidas: Sequence[float], ya_acreditadas: float, tope: float | None) -> list[float]:
    """Horas de cada propuesta del mismo día y persona (en orden) sin pasar el tope del día.

    `ya_acreditadas`: lo aprobado antes ese día por esta vía (cuenta para el tope)."""
    if tope is None:
        return list(pedidas)
    disponible = max(tope - ya_acreditadas, 0.0)
    salida: list[float] = []
    for horas in pedidas:
        dadas = round(min(horas, disponible), 2)
        salida.append(dadas)
        disponible = max(disponible - dadas, 0.0)
    return salida


def en_cosecha(dia: date, desde: str, hasta: str) -> bool:
    """¿El día cae en la temporada de cosecha? (mes-día; si «desde» es mayor, cruza fin de año)."""
    inicio, fin, actual = _mes_dia(desde), _mes_dia(hasta), (dia.month, dia.day)
    if inicio <= fin:
        return inicio <= actual <= fin
    return actual >= inicio or actual <= fin


def semana_de(dia: date) -> tuple[date, date]:
    lunes = dia - timedelta(days=dia.weekday())
    return lunes, lunes + timedelta(days=6)
