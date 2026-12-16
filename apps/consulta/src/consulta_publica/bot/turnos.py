"""Piezas puras de la oferta de uva y de "Mis turnos" por WhatsApp.

El productor ofrece los kilos de cada variedad para toda la temporada, de un viñedo del
censo. El bot no reserva días ni elige la planta: la oferta queda pendiente y la bodega le
fija la planta, el destino y los días desde Gestión (infra/038 y 052). Cuando ya tiene el
turno, pide por acá su número de orden: su lugar en la fila (infra/052). Las reglas de verdad
(rangos, certificado orgánico, permiso del teléfono, ventana del número) viven en la base;
acá sólo se arma la conversación.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Protocol
from uuid import uuid4
from zoneinfo import ZoneInfo

SEDES: tuple[tuple[str, str], ...] = (
    ("chimbas", "Chimbas"),
    ("lavalle", "Lavalle"),
    ("media-agua", "Media Agua"),
)
NOMBRE_SEDE = dict(SEDES)

KG_MIN_OFERTA, KG_MAX_OFERTA = 1_000, 50_000_000
VARIEDADES_MOSTRADAS = 8

ZONA = ZoneInfo("America/Argentina/San_Juan")
_DIAS_SEMANA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


@dataclass(frozen=True)
class Borrador:
    """Lo que el productor ya respondió en la oferta. Se guarda entre mensajes."""

    pedido: str = field(default_factory=lambda: str(uuid4()))
    sede: str | None = None
    lineas: tuple[tuple[str, int], ...] = ()   # (variedad, kilos) ya ofrecidas
    variedad: str | None = None                # la que se está cargando
    opciones: tuple[str, ...] = ()             # variedades mostradas, en orden
    organica: bool | None = None
    # Fase 3 (infra/052): el viñedo del censo y los viñedos mostrados, en orden.
    vinedo: str | None = None
    vinedos: tuple[str, ...] = ()

    def a_dict(self) -> dict:
        return {
            "pedido": self.pedido,
            "sede": self.sede,
            "lineas": [list(linea) for linea in self.lineas],
            "variedad": self.variedad,
            "opciones": list(self.opciones),
            "organica": self.organica,
            "vinedo": self.vinedo,
            "vinedos": list(self.vinedos),
        }

    @classmethod
    def desde_dict(cls, datos: dict | None) -> Borrador | None:
        # Un borrador del pedido de turno anterior (por día) no tiene "pedido": se descarta.
        if not datos or "pedido" not in datos:
            return None
        return cls(
            pedido=datos["pedido"],
            sede=datos.get("sede"),
            lineas=tuple((str(v), int(kg)) for v, kg in datos.get("lineas") or ()),
            variedad=datos.get("variedad"),
            opciones=tuple(datos.get("opciones") or ()),
            organica=datos.get("organica"),
            vinedo=datos.get("vinedo"),
            vinedos=tuple(datos.get("vinedos") or ()),
        )

    @property
    def total(self) -> int:
        return sum(kg for _, kg in self.lineas)


@dataclass(frozen=True)
class TurnoVigente:
    id: int
    sede: str
    fecha: date
    clientecuit: str
    codigo: str | None
    camiones: int
    camiones_usados: int
    kg_por_camion: int
    organica: bool


@dataclass(frozen=True)
class OfertaVigente:
    id: int
    sede: str | None               # None: la bodega todavía no eligió la planta
    clientecuit: str
    codigo: str | None
    variedad: str
    kg: int
    estado: str                    # pendiente | asignada | detenida | desestimada
    detenida_hasta: date | None = None


@dataclass(frozen=True)
class TurnoParaNumero:
    """Un turno para el que se puede pedir número de orden ahora (infra/052)."""

    turno_id: int
    sede: str
    fecha: date
    clientecuit: str
    libres: int                    # camiones del turno que todavía no tienen número
    vence_en: datetime | None = None


@dataclass(frozen=True)
class NumeroOrden:
    sede: str
    numero: int
    clientecuit: str
    fecha: date                    # día del turno
    vence_en: datetime


class OfertaRechazada(Exception):
    """La base no aceptó la oferta; el mensaje es el de la regla que no se cumplió."""


class Turnos(Protocol):
    def tiene_organico(self, clientecuit: str, fecha: date) -> bool: ...

    def variedades(self, clientecuit: str) -> list[str]:
        """Las que entregó en las últimas temporadas, la más entregada primero."""
        ...

    def ofrecer(
        self, pedido: str, clientecuit: str, codigo: str, sede: str | None, variedad: str, kg: int,
        organica: bool, vinedo: str | None = None,
    ) -> OfertaVigente: ...

    def ofertas(self, clientecuits: list[str]) -> list[OfertaVigente]:
        """Las de la temporada que viene, que no estén desestimadas."""
        ...

    def proximos(self, clientecuits: list[str], desde: date) -> list[TurnoVigente]: ...


class Fase3(Protocol):
    """Lo que suma la fase 3 (infra/052). Es opcional: el diálogo lo usa si el repositorio lo
    tiene (``hasattr``), así un repositorio de antes sigue andando igual."""

    def vinedos(self, clientecuit: str) -> list[tuple[str, int]]:
        """Los viñedos del productor en el censo de la temporada, con sus kilos máximos."""
        ...

    def turnos_para_numero(self, clientecuits: list[str]) -> list[TurnoParaNumero]: ...

    def pedir_numero(self, pedido: str, clientecuit: str, turno_id: int, camiones: int) -> list[NumeroOrden]: ...

    def numeros(self, clientecuits: list[str]) -> list[NumeroOrden]:
        """Los números de orden vigentes."""
        ...


def _normalizar(texto: str | None) -> str:
    limpio = unicodedata.normalize("NFKD", (texto or "").strip().lower())
    return "".join(c for c in limpio if not unicodedata.combining(c))


def miles(valor: int) -> str:
    return f"{valor:,}".replace(",", ".")


def toneladas(kg: int) -> str:
    if kg % 1000 == 0:
        return f"{kg // 1000} t"
    return f"{kg / 1000:.1f} t".replace(".", ",")


def dia_corto(dia: date, hoy: date) -> str:
    if dia == hoy:
        return f"Hoy {dia:%d/%m}"
    if dia == hoy + timedelta(days=1):
        return f"Mañana {dia:%d/%m}"
    return f"{_DIAS_SEMANA[dia.weekday()][:3].capitalize()} {dia:%d/%m}"


def dia_largo(dia: date) -> str:
    return f"{_DIAS_SEMANA[dia.weekday()]} {dia:%d/%m}"


def kilos_escritos(texto: str | None) -> int | None:
    """Kilos: "80000", "80.000", "80 000 kg", "80 t", "12,5 toneladas"."""
    t = _normalizar(texto)
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(t|tn|ton|tonelada|toneladas)", t)
    if m:
        return int(Decimal(m.group(1).replace(",", ".")) * 1000)
    m = re.fullmatch(r"(\d{1,3}(?:[.\s]\d{3})+|\d+)\s*(kg|kgs|kilo|kilos)?", t)
    if m:
        return int(re.sub(r"[.\s]", "", m.group(1)))
    return None


def motivo_en_palabras(motivo: str) -> str:
    """Pasa el mensaje de la regla de la base a algo que se lea bien en el chat."""
    texto = (motivo or "").strip() or "la bodega no aceptó el pedido"
    texto = re.sub(r"\d{4,}", lambda m: miles(int(m.group())), texto)
    texto = texto[0].upper() + texto[1:]
    return texto if texto.endswith(".") else texto + "."


def vinedo_escrito(texto: str | None) -> str | None:
    """Número de viñedo como lo compara la base (fila._vinedo_normal): sin espacios, puntos ni
    guiones, en mayúsculas y sin ceros adelante. Tiene que tener algún número."""
    limpio = re.sub(r"[^0-9A-Za-z]", "", texto or "").upper()
    if not limpio or len(limpio) > 30 or not any(c.isdigit() for c in limpio):
        return None
    return limpio.lstrip("0") or "0"


def hora_y_dia(momento: datetime, hoy: date) -> str:
    """«hoy a las 18:30», «mañana a las 08:00» o «el jueves 19/11 a las 08:00» (hora de San Juan)."""
    local = momento.astimezone(ZONA) if momento.tzinfo else momento
    dia = local.date()
    if dia == hoy:
        cuando = "hoy"
    elif dia == hoy + timedelta(days=1):
        cuando = "mañana"
    else:
        cuando = f"el {dia_largo(dia)}"
    return f"{cuando} a las {local:%H:%M}"


# --- Correr turnos por lluvia (infra/059) -------------------------------------------------------
# El productor pide correr uno o todos sus turnos que todavía no entraron. La base los pasa al
# primer día hábil con lugar de la misma planta (o los deja «Para reasignar» si no hay) y
# comprueba el celular, la cuenta y los límites de Parámetros; acá sólo se arma la conversación.


@dataclass(frozen=True)
class EstadoLluvia:
    habilitado: bool
    usados: int
    maximo: int
    permite_hoy: bool
    hora_limite: int
    dias_busqueda: int

    @property
    def quedan(self) -> int:
        return max(0, self.maximo - self.usados)


@dataclass(frozen=True)
class TurnoParaLluvia:
    turno_id: int
    sede: str
    fecha: date
    clientecuit: str
    camiones: int
    kg_por_camion: int
    organica: bool = False


@dataclass(frozen=True)
class TurnoCorrido:
    turno_id: int
    sede: str
    fecha_original: date
    fecha_nueva: date | None        # None: no hubo lugar, queda «Para reasignar»
    numeros_anulados: int = 0


class Lluvia(Protocol):
    """Lo que suma infra/059. Opcional, como ``Fase3``: el diálogo lo usa si el repositorio lo tiene."""

    def estado_lluvia(self, clientecuit: str) -> EstadoLluvia | None: ...

    def turnos_lluvia(self, clientecuits: list[str]) -> list[TurnoParaLluvia]: ...

    def correr_por_lluvia(self, pedido: str, clientecuit: str, turnos: list[int]) -> list[TurnoCorrido]: ...


def cuando_se_puede_correr(estado: EstadoLluvia) -> str:
    """«de mañana en adelante (el de hoy, hasta las 10:00)»."""
    if not estado.permite_hoy:
        return "de mañana en adelante (el de hoy, no)"
    return f"de mañana en adelante (el de hoy, hasta las {estado.hora_limite:02d}:00)"


def texto_corridos(corridos: list[TurnoCorrido], dias_busqueda: int) -> str:
    """Lo que se le contesta al productor después de correr sus turnos."""
    movidos = [c for c in corridos if c.fecha_nueva is not None]
    sin_lugar = [c for c in corridos if c.fecha_nueva is None]
    partes = []
    if len(movidos) == 1 and not sin_lugar:
        c = movidos[0]
        partes.append(f"Listo. Por la lluvia pasé tu turno de {NOMBRE_SEDE.get(c.sede, c.sede)} del "
                      f"{dia_largo(c.fecha_original)} al {dia_largo(c.fecha_nueva)}.")
    elif movidos:
        lineas = "\n".join(f"• {NOMBRE_SEDE.get(c.sede, c.sede)}: del {dia_largo(c.fecha_original)} al "
                           f"{dia_largo(c.fecha_nueva)}" for c in movidos)
        partes.append(f"Listo. Por la lluvia pasé tus turnos:\n{lineas}")
    if sin_lugar:
        dias = "día hábil" if dias_busqueda == 1 else f"{dias_busqueda} días hábiles"
        lineas = "\n".join(f"• {NOMBRE_SEDE.get(c.sede, c.sede)}, {dia_largo(c.fecha_original)}" for c in sin_lugar)
        partes.append(f"En los próximos {dias} no hay lugar para:\n{lineas}\n"
                      "Los suspendí y la bodega te va a contactar para darte un día nuevo.")
    if any(c.numeros_anulados for c in corridos):
        partes.append("El número de orden que tenías para ese día quedó sin efecto: pedí uno nuevo cuando "
                      "se acerque el día nuevo.")
    partes.append("La bodega ya está avisada. Lo ves en «Mis turnos».")
    return "\n\n".join(partes)
