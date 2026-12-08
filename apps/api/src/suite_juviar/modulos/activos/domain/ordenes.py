"""Órdenes de trabajo internas (OT): lo que pide cualquiera de Mantenimiento y aprueba y cierra el jefe.

Circuito: pedida → aprobada → en curso → cerrada; una pedida (o aprobada) se puede rechazar con motivo.
Al cerrarla se cargan las horas y los repuestos, igual que un trabajo hecho en planta: eso queda en el
historial de gastos del equipo. Lo que sale del pañol va por vale (ver panol.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from .modelos import estado_guardado, leer_estado_guardado

_OT_ESCRITA = re.compile(r"^OT[\s\-_.]*0*(\d{1,6})$")
ORIGENES_OT = ("gestion", "celular")


def texto_ot(numero: int | None) -> str:
    """12 → «OT-0012»; sin número, vacío."""
    return f"OT-{numero:04d}" if numero else ""


def numero_ot(texto: str) -> int | None:
    """«ot 12», «OT12» u «OT-0012» → 12; si no es una OT, None."""
    hallado = _OT_ESCRITA.match((texto or "").strip().upper())
    return int(hallado.group(1)) if hallado and int(hallado.group(1)) > 0 else None


class EstadoOT(StrEnum):
    PEDIDA = "pedida"
    APROBADA = "aprobada"
    EN_CURSO = "en_curso"
    CERRADA = "cerrada"
    RECHAZADA = "rechazada"


ESTADOS_OT_TEXTO = {EstadoOT.PEDIDA: "Pedida", EstadoOT.APROBADA: "Aprobada", EstadoOT.EN_CURSO: "En curso",
                    EstadoOT.CERRADA: "Cerrada", EstadoOT.RECHAZADA: "Rechazada"}
ABIERTAS = frozenset({EstadoOT.PEDIDA, EstadoOT.APROBADA, EstadoOT.EN_CURSO})


@dataclass(frozen=True, slots=True)
class OrdenTrabajo:
    id: str
    numero: int
    codigo: str  # equipo
    pedido: str  # qué hay que hacer o qué le pasa al equipo
    pedida_por: str
    pedida_en: datetime
    origen: str = "gestion"  # gestion | celular
    estado: EstadoOT = EstadoOT.PEDIDA
    aprobada_por: str = ""
    aprobada_en: datetime | None = None
    asignada_a: str = ""  # quién la va a hacer (opcional)
    iniciada_por: str = ""
    iniciada_en: datetime | None = None
    rechazo_motivo: str = ""
    rechazada_por: str = ""
    rechazada_en: datetime | None = None
    cerrada_por: str = ""
    cerrada_en: datetime | None = None
    fecha_trabajo: date | None = None
    trabajo_realizado: str = ""
    hecho_id: str = ""  # el trabajo hecho en planta que suma a los gastos del equipo
    aviso: str = ""  # cómo salió el aviso al jefe
    # Al final: pedida sin señal desde el celular, `pedida_en` es la hora real del pedido y esta la de llegada.
    recibida_en: datetime | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        if not self.pedido or not self.pedido.strip():
            raise ValueError("Contá qué hay que hacer.")
        if self.origen not in ORIGENES_OT:
            raise ValueError("Origen desconocido.")
        if self.estado is EstadoOT.RECHAZADA and not self.rechazo_motivo.strip():
            raise ValueError("Indicá el motivo del rechazo.")

    @property
    def ot(self) -> str:
        return texto_ot(self.numero)

    @property
    def abierta(self) -> bool:
        return self.estado in ABIERTAS


CANALES_AVISO_OT = ("mail", "whatsapp", "ninguno")


@dataclass(frozen=True, slots=True)
class ParametrosOrdenes:
    """Por dónde le llega al jefe el aviso de una OT nueva. Sin nadie elegido para el mail, les llega a
    los usuarios con perfil de Encargado de Mantenimiento."""

    canal: str = "mail"  # mail | whatsapp | ninguno
    destinatarios: tuple[str, ...] = ()  # ids de usuarios de la suite (mail)
    telefonos: tuple[str, ...] = ()  # celulares del personal de Mantenimiento (WhatsApp)
    actualizado_por: str = ""
    actualizado_en: datetime | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        if self.canal not in CANALES_AVISO_OT:
            raise ValueError("El aviso tiene que ir por mail, por WhatsApp o por ninguno.")
