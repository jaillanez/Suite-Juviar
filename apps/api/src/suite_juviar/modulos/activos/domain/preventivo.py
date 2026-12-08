"""Mantenimiento preventivo: plan por tipo de equipo, ajustes por equipo y lo que se hizo.

Reglas:
* El plan se arma por tipo de equipo (todas las bombas, todas las prensas…). Cada tarea tiene
  una frecuencia: cada N días, cada N horas, ciclos o km de uso (sólo equipos con ese contador)
  o una vez por año antes de la vendimia (fecha en Parámetros, 15 de enero si no se cambia).
* Las tareas por uso se avisan al llegar al porcentaje del ciclo que se elige en Parámetros
  (90 % si no se cambia), para tener a tiempo el kit de repuestos.
* Un equipo puede no usar una tarea de su tipo o usarla con otra frecuencia.
* Próximo vencimiento = última vez que se hizo + frecuencia. Si nunca se hizo, se cuenta
  desde la fecha de instalación o, si no está, desde el alta.
"""

from __future__ import annotations

import calendar
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

from .modelos import (
    MEDIDORES,
    RepuestoCambiado,
    estado_guardado,
    leer_estado_guardado,
    texto_numero,
)

# Hecho hasta tantos días después de la fecha de vendimia, cuenta para esa vendimia (atrasado).
# Después ya se toma como preparación para la vendimia del año siguiente.
GRACIA_VENDIMIA = 90
# Una tarea por uso (horas, ciclos o km) se avisa al llegar a este porcentaje del ciclo, salvo
# que en Parámetros se elija otro.
AVISO_USO_POR_DEFECTO = 90
FOTOS_POR_TRABAJO = 12
DIAS_SEMANA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
         "octubre", "noviembre", "diciembre")


def _obligatorio(nombre: str, valor: str | None) -> None:
    if not valor or not valor.strip():
        raise ValueError(f"{nombre} no puede estar vacío.")


class Frecuencia(StrEnum):
    DIAS = "dias"
    HORAS = "horas"
    VENDIMIA = "vendimia"  # una vez por año, antes de la fecha de vendimia
    CICLOS = "ciclos"
    KM = "km"

    @property
    def por_uso(self) -> bool:
        return self.value in MEDIDORES

    @property
    def medidor(self) -> str | None:
        """El contador que tiene que tener el equipo para esta frecuencia (None: va por fecha)."""
        return self.value if self.por_uso else None


USO_MAXIMO = 1_000_000_000
_USO_TEXTO = {"horas": "horas de uso", "ciclos": "ciclos", "km": "km"}


class EstadoVencimiento(StrEnum):
    VENCIDA = "VENCIDA"
    ESTE_MES = "ESTE_MES"
    AL_DIA = "AL_DIA"
    SIN_HORAS = "SIN_HORAS"  # usa horómetro pero todavía no se cargaron las horas


def validar_frecuencia(frecuencia: Frecuencia, cada: int | None) -> None:
    if frecuencia is Frecuencia.VENDIMIA:
        if cada is not None:
            raise ValueError("«Antes de vendimia» no lleva cantidad: es una vez por año.")
    elif frecuencia is Frecuencia.DIAS:
        if cada is None or not 1 <= cada <= 3650:
            raise ValueError("Indicá cada cuántos días (de 1 a 3650).")
    elif cada is None or not 1 <= cada <= USO_MAXIMO:
        raise ValueError(f"Indicá cada cuántos {_USO_TEXTO[frecuencia.value]} (de 1 a {texto_numero(USO_MAXIMO)}).")


def texto_frecuencia(frecuencia: Frecuencia, cada: int | None) -> str:
    if frecuencia is Frecuencia.VENDIMIA:
        return "Antes de vendimia"
    if frecuencia is Frecuencia.DIAS:
        return "Todos los días" if cada == 1 else f"Cada {cada} días"
    return f"Cada {texto_numero(cada or 0)} {_USO_TEXTO[frecuencia.value]}"


@dataclass(frozen=True, slots=True)
class TareaPreventiva:
    id: str
    tipo_id: str
    nombre: str
    frecuencia: Frecuencia
    cada: int | None = None
    pasos: tuple[str, ...] = ()
    ejemplo: bool = False  # cargada con «Cargar plan de ejemplo» y todavía sin revisar
    actualizado_por: str = ""
    actualizado_en: datetime | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        _obligatorio("El nombre de la tarea", self.nombre)
        validar_frecuencia(self.frecuencia, self.cada)
        if len(self.pasos) > 40:
            raise ValueError("Una tarea puede tener hasta 40 pasos.")
        if any(not p.strip() for p in self.pasos):
            raise ValueError("Hay un paso vacío.")


@dataclass(frozen=True, slots=True)
class AjusteTarea:
    """Cómo se aparta un equipo del plan de su tipo para una tarea."""

    codigo: str
    tarea_id: str
    activa: bool = True
    frecuencia: Frecuencia | None = None  # None = la del tipo
    cada: int | None = None
    actualizado_por: str = ""
    actualizado_en: datetime | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        if self.frecuencia is not None:
            validar_frecuencia(self.frecuencia, self.cada)
        elif self.cada is not None:
            raise ValueError("Elegí la frecuencia propia del equipo.")

    @staticmethod
    def clave(codigo: str, tarea_id: str) -> str:
        return f"{codigo}|{tarea_id}"


RESULTADOS_PASO = {"ok": "Bien", "problema": "Con problema", "no_hecho": "No se hizo"}


@dataclass(frozen=True, slots=True)
class PasoResultado:
    """Cómo terminó cada paso de la tarea: bien, con problema o sin hacer (con nota si no fue bien)."""

    paso: str
    resultado: str = "ok"
    nota: str = ""

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        _obligatorio("El paso", self.paso)
        if self.resultado not in RESULTADOS_PASO:
            raise ValueError("Cada paso va como «Bien», «Con problema» o «No se hizo».")
        if self.resultado == "problema" and not self.nota.strip():
            raise ValueError(f"Contá qué problema hubo en «{self.paso}».")


@dataclass(frozen=True, slots=True)
class FotoTrabajo:
    """Foto del trabajo hecho. El archivo se guarda aparte (por su id) para no cargarlo en cada consulta."""

    id: str
    tipo: str  # image/jpeg | image/png | image/webp
    paso: str = ""  # el paso de la tarea al que corresponde; vacío = de todo el trabajo
    origen: str = "gestion"  # gestion | celular | whatsapp
    cargada_en: datetime | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado


@dataclass(frozen=True, slots=True)
class MantenimientoHecho:
    id: str
    codigo: str
    tarea_id: str | None  # None = «otro» trabajo fuera del plan
    tarea_nombre: str
    fecha: date
    hecho_por: str
    minutos: int | None = None
    observaciones: str = ""
    pasos_hechos: tuple[str, ...] = ()
    horas: float | None = None  # lectura del contador de uso al hacerlo (horas, ciclos o km)
    repuestos: tuple[RepuestoCambiado, ...] = ()
    cargado_por: str = ""
    cargado_en: datetime | None = None
    # Al final para que los registros ya guardados sigan cargando (sin resultado por paso).
    pasos_resultado: tuple[PasoResultado, ...] = ()
    fotos: tuple[FotoTrabajo, ...] = ()  # al final: los guardados antes no tienen fotos
    # Al final: cargado sin señal en el celular, `cargado_en` es la hora real de carga y esta la de llegada.
    recibido_en: datetime | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        _obligatorio("Qué se hizo", self.tarea_nombre)
        _obligatorio("Quién lo hizo", self.hecho_por)
        if self.minutos is not None and not 0 < self.minutos <= 10_000:
            raise ValueError("El tiempo tiene que estar entre 1 minuto y 10.000 minutos.")
        if self.horas is not None and not 0 <= self.horas < 1e10:
            raise ValueError("Lo que marca el contador no puede ser negativo.")
        if len(self.fotos) > FOTOS_POR_TRABAJO:
            raise ValueError(f"Un trabajo puede tener hasta {FOTOS_POR_TRABAJO} fotos.")

    @property
    def costo_repuestos(self) -> float:
        return sum(r.costo or 0 for r in self.repuestos)

    @property
    def cumplimiento(self) -> int | None:
        """Porcentaje de pasos que salieron bien; None si la tarea no tenía pasos."""
        if not self.pasos_resultado:
            return None
        return round(100 * sum(p.resultado == "ok" for p in self.pasos_resultado) / len(self.pasos_resultado))

    @property
    def con_problemas(self) -> bool:
        return any(p.resultado != "ok" for p in self.pasos_resultado)


@dataclass(frozen=True, slots=True)
class ParametrosPreventivo:
    vendimia_mes: int = 1
    vendimia_dia: int = 15
    destinatarios: tuple[str, ...] = ()  # id de usuarios de la suite
    dia_resumen: int = 1  # día del mes en que sale el resumen mensual
    aviso_semanal: bool = False
    dia_semanal: int = 0  # 0 = lunes
    dias_anticipacion: int = 7  # el aviso semanal muestra lo que vence en estos días
    hora_envio: int = 7  # a partir de esta hora (de San Juan) salen los mails
    actualizado_por: str = ""
    actualizado_en: datetime | None = None
    # Aviso de los lunes por WhatsApp al personal de Mantenimiento (al final: lo guardado antes carga igual).
    aviso_whatsapp: bool = False
    hora_whatsapp: int = 7
    # Fase 2 (al final): aviso de las tareas por uso y recordatorio de cargar las lecturas.
    aviso_uso: int = AVISO_USO_POR_DEFECTO  # avisar al llegar a este % del ciclo
    recordar_lecturas: bool = True
    dias_lecturas: int = 7  # pedir la lectura de los equipos con contador cada tantos días

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        if not 50 <= self.aviso_uso <= 99:
            raise ValueError("El aviso de las tareas por uso tiene que estar entre el 50 % y el 99 % del ciclo.")
        if not 1 <= self.dias_lecturas <= 90:
            raise ValueError("Pedir las lecturas cada 1 a 90 días.")
        if not 0 <= self.hora_whatsapp <= 23:
            raise ValueError("La hora del aviso por WhatsApp tiene que estar entre 0 y 23.")
        if not 1 <= self.vendimia_mes <= 12:
            raise ValueError("El mes de la vendimia tiene que estar entre 1 y 12.")
        if not 1 <= self.vendimia_dia <= calendar.monthrange(2024, self.vendimia_mes)[1]:
            raise ValueError("Ese día no existe en el mes elegido para la vendimia.")
        if not 1 <= self.dia_resumen <= 28:
            raise ValueError("El día del resumen mensual tiene que estar entre 1 y 28.")
        if not 0 <= self.dia_semanal <= 6:
            raise ValueError("Elegí el día de la semana del aviso.")
        if not 1 <= self.dias_anticipacion <= 60:
            raise ValueError("Los días de anticipación tienen que estar entre 1 y 60.")
        if not 0 <= self.hora_envio <= 23:
            raise ValueError("La hora de envío tiene que estar entre 0 y 23.")
        if len(self.destinatarios) > 50:
            raise ValueError("Elegí hasta 50 personas para los avisos.")


@dataclass(frozen=True, slots=True)
class EnvioAviso:
    """Un resumen ya mandado: con la clave no se manda dos veces el del mismo mes o semana."""

    clave: str  # mensual:2026-11 | semanal:2026-W48 | prueba:<id>
    tipo: str  # mensual | semanal
    enviado_en: datetime
    destinatarios: tuple[str, ...]
    asunto: str
    prueba: bool = False
    actor: str = ""

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado


# --- Cálculo de vencimientos (funciones puras) -------------------------------
def fecha_vendimia(anio: int, mes: int, dia: int) -> date:
    return date(anio, mes, min(dia, calendar.monthrange(anio, mes)[1]))


def siguiente_vendimia(desde: date, mes: int, dia: int) -> date:
    """La primera fecha de vendimia que cae el día `desde` o después."""
    esta = fecha_vendimia(desde.year, mes, dia)
    return esta if esta >= desde else fecha_vendimia(desde.year + 1, mes, dia)


def proximo_por_vendimia(ultima: date | None, base: date, mes: int, dia: int) -> date:
    if ultima is None:
        return siguiente_vendimia(base, mes, dia)
    # Lo hecho poco después de la fecha (atrasado) cuenta para esa vendimia; lo demás, para la próxima.
    cubierta = siguiente_vendimia(ultima - timedelta(days=GRACIA_VENDIMIA), mes, dia)
    return fecha_vendimia(cubierta.year + 1, mes, dia)


def proximo_por_dias(ultima: date | None, base: date, cada: int) -> date:
    return (ultima or base) + timedelta(days=cada)


def estado_por_fecha(proximo: date, hoy: date) -> EstadoVencimiento:
    if proximo < hoy:
        return EstadoVencimiento.VENCIDA
    if (proximo.year, proximo.month) == (hoy.year, hoy.month):
        return EstadoVencimiento.ESTE_MES
    return EstadoVencimiento.AL_DIA


def ritmo_horas(lecturas: list[tuple[date, float]]) -> float | None:
    """Horas de uso por día según las lecturas cargadas; None si no alcanza para calcular."""
    if len(lecturas) < 2:
        return None
    ordenadas = sorted(lecturas)
    (d0, h0), (d1, h1) = ordenadas[0], ordenadas[-1]
    dias = (d1 - d0).days
    if dias < 1 or h1 <= h0:
        return None
    return (h1 - h0) / dias


@dataclass(frozen=True, slots=True)
class Vencimiento:
    estado: EstadoVencimiento
    proximo: date | None  # fecha (por uso, la estimada según el ritmo; None si no se puede estimar)
    proximas_horas: float | None = None  # por uso: la lectura a la que toca (horas, ciclos o km)
    horas_restantes: float | None = None
    usado: int | None = None  # por uso: qué porcentaje del ciclo ya se usó
    preparar: bool = False  # por uso: llegó al porcentaje de aviso y todavía no venció


def calcular_por_horas(base_horas: float | None, horas_actuales: float | None, cada: int,
                       ritmo: float | None, hoy: date, aviso: int = AVISO_USO_POR_DEFECTO) -> Vencimiento:
    """Tarea por uso (horas, ciclos o km). Vence al pasar la lectura; se avisa («vence este mes») al
    llegar al `aviso` % del ciclo o si, al ritmo de uso, la fecha estimada cae este mes."""
    if base_horas is None or horas_actuales is None:
        return Vencimiento(EstadoVencimiento.SIN_HORAS, None)
    proximas = base_horas + cada
    restantes = proximas - horas_actuales
    usado = max(0, math.floor(100 * (horas_actuales - base_horas) / cada)) if cada else 100
    if restantes <= 0:
        return Vencimiento(EstadoVencimiento.VENCIDA, hoy, proximas, restantes, usado)
    llego = usado >= aviso
    estimada = hoy + timedelta(days=math.ceil(restantes / ritmo)) if ritmo else None
    if llego or (estimada and estado_por_fecha(estimada, hoy) is EstadoVencimiento.ESTE_MES):
        estado = EstadoVencimiento.ESTE_MES
    else:
        estado = EstadoVencimiento.AL_DIA
    return Vencimiento(estado, estimada, proximas, restantes, usado, llego)
