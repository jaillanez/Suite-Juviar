"""Reglas puras del proceso de selección después del CV.

Etapas por búsqueda y postulante, preguntas filtro de la postulación pública, evaluación del
entrevistador, lista de ingreso y métricas. Sin base de datos ni HTTP.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum


class Etapa(StrEnum):
    NUEVO = "NUEVO"
    PRESELECCIONADO = "PRESELECCIONADO"
    ENTREVISTA = "ENTREVISTA"
    OFERTA = "OFERTA"
    CONTRATADO = "CONTRATADO"
    DESCARTADO = "DESCARTADO"


ETAPAS = tuple(Etapa)
NOMBRE_ETAPA = {
    Etapa.NUEVO: "Nuevo", Etapa.PRESELECCIONADO: "Preseleccionado", Etapa.ENTREVISTA: "Entrevista",
    Etapa.OFERTA: "Oferta", Etapa.CONTRATADO: "Contratado", Etapa.DESCARTADO: "Descartado",
}
# Con «no volver a convocar» (global, motivo laboral) no se lo puede citar, ofrecer ni contratar.
BLOQUEADAS_SI_NO_CONVOCAR = frozenset({Etapa.ENTREVISTA, Etapa.OFERTA, Etapa.CONTRATADO})
MINIMO_MOTIVO_DESCARTE = 5


class ErrorProceso(ValueError):
    """Un pedido que no respeta las reglas del proceso. El mensaje se puede mostrar."""


def validar_movimiento(destino: str, motivo: str, estado_global: str) -> Etapa:
    try:
        etapa = Etapa(str(destino).upper())
    except ValueError as exc:
        raise ErrorProceso("Etapa inexistente.") from exc
    if etapa == Etapa.DESCARTADO and len(motivo.strip()) < MINIMO_MOTIVO_DESCARTE:
        raise ErrorProceso("Para descartar escribí el motivo (al menos 5 letras).")
    if etapa in BLOQUEADAS_SI_NO_CONVOCAR and estado_global == "NO_CONVOCAR":
        raise ErrorProceso("Está marcado «No volver a convocar»: primero hay que volverlo a disponible.")
    return etapa


# --- Origen del CV -------------------------------------------------------------------------

ORIGENES = {"CORREO": "Mail", "WHATSAPP": "WhatsApp", "LINK": "Link", "LOTE": "Carga en lote",
            "CARPETA_CHIMBAS": "Carpeta"}


def origen_de(origen: str, referencia_fuente: str) -> str:
    """Mail, WhatsApp, link o lote. Lo cargado a mano se guarda con origen CORREO y referencia
    «carga-manual:…» desde antes de este cambio: se reconoce por la referencia."""
    if referencia_fuente.startswith("carga-manual:"):
        return "LOTE"
    return origen if origen in ORIGENES else "CORREO"


# --- Preguntas filtro ----------------------------------------------------------------------

TIPOS_PREGUNTA = ("SI_NO", "OPCION", "TEXTO")
MAXIMO_PREGUNTAS = 10
MAXIMO_TEXTO_RESPUESTA = 300


@dataclass(frozen=True, slots=True)
class Pregunta:
    id: str
    texto: str
    tipo: str
    opciones: tuple[str, ...] = ()
    obligatoria: bool = True
    # Para el ranking: la respuesta que suma (SI/NO o las opciones que valen). Vacío: no pondera.
    esperadas: tuple[str, ...] = ()
    peso: int = 1
    excluyente: bool = False

    def a_dict(self) -> dict[str, object]:
        return {"id": self.id, "texto": self.texto, "tipo": self.tipo, "opciones": list(self.opciones),
                "obligatoria": self.obligatoria, "esperadas": list(self.esperadas), "peso": self.peso,
                "excluyente": self.excluyente}


def _limpio(texto: object, largo: int) -> str:
    return " ".join(str(texto or "").split())[:largo]


def armar_preguntas(crudas: Iterable[Mapping[str, object]]) -> list[Pregunta]:
    preguntas: list[Pregunta] = []
    for numero, cruda in enumerate(list(crudas)[: MAXIMO_PREGUNTAS + 1], start=1):
        if numero > MAXIMO_PREGUNTAS:
            raise ErrorProceso(f"Hasta {MAXIMO_PREGUNTAS} preguntas por búsqueda.")
        texto = _limpio(cruda.get("texto"), 200)
        tipo = str(cruda.get("tipo") or "").upper()
        if len(texto) < 3:
            raise ErrorProceso(f"La pregunta {numero} no tiene texto.")
        if tipo not in TIPOS_PREGUNTA:
            raise ErrorProceso(f"La pregunta {numero} tiene un tipo inválido.")
        opciones: tuple[str, ...] = ()
        if tipo == "OPCION":
            opciones = tuple(dict.fromkeys(o for o in (_limpio(x, 80) for x in cruda.get("opciones") or []) if o))
            if not 2 <= len(opciones) <= 10:
                raise ErrorProceso(f"La pregunta {numero} necesita entre 2 y 10 opciones.")
        elif tipo == "SI_NO":
            opciones = ("SI", "NO")
        esperadas = tuple(dict.fromkeys(_limpio(x, 80) for x in cruda.get("esperadas") or [] if _limpio(x, 80)))
        if tipo == "TEXTO":
            esperadas = ()
        if any(e not in opciones for e in esperadas):
            raise ErrorProceso(f"La respuesta esperada de la pregunta {numero} no es una de sus opciones.")
        try:
            peso = int(cruda.get("peso") or 1)
        except (TypeError, ValueError) as exc:
            raise ErrorProceso(f"El peso de la pregunta {numero} tiene que ser un número.") from exc
        if not 1 <= peso <= 5:
            raise ErrorProceso(f"El peso de la pregunta {numero} va de 1 a 5.")
        identificador = re.sub(r"[^a-z0-9]", "", str(cruda.get("id") or "").lower())[:12] or f"p{numero}"
        if any(p.id == identificador for p in preguntas):
            identificador = f"p{numero}"
        preguntas.append(Pregunta(identificador, texto, tipo, opciones, bool(cruda.get("obligatoria", True)),
                                  esperadas, peso, bool(cruda.get("excluyente")) and bool(esperadas)))
    return preguntas


def preguntas_desde(guardadas: Iterable[Mapping[str, object]]) -> list[Pregunta]:
    return [Pregunta(str(p["id"]), str(p["texto"]), str(p["tipo"]), tuple(p.get("opciones") or ()),
                     bool(p.get("obligatoria", True)), tuple(p.get("esperadas") or ()), int(p.get("peso") or 1),
                     bool(p.get("excluyente"))) for p in guardadas]


def validar_respuestas(preguntas: list[Pregunta], crudas: Mapping[str, object]) -> dict[str, str]:
    """Las respuestas de la postulación, limpias. Nunca guarda lo que no se preguntó."""
    respuestas: dict[str, str] = {}
    for pregunta in preguntas:
        valor = _limpio(crudas.get(pregunta.id), MAXIMO_TEXTO_RESPUESTA)
        if not valor:
            if pregunta.obligatoria:
                raise ErrorProceso(f"Falta responder: «{pregunta.texto}».")
            continue
        if pregunta.tipo == "SI_NO":
            valor = {"si": "SI", "sí": "SI", "no": "NO"}.get(valor.casefold(), "")
        if pregunta.opciones and valor not in pregunta.opciones:
            raise ErrorProceso(f"La respuesta a «{pregunta.texto}» no es una de las opciones.")
        respuestas[pregunta.id] = valor
    return respuestas


def texto_respuesta(valor: str) -> str:
    return {"SI": "Sí", "NO": "No"}.get(valor, valor)


def evaluar_respuestas(preguntas: list[Pregunta], respuestas: Mapping[str, str]) -> tuple[bool, int, list[str]]:
    """(sigue cumpliendo, puntos sumados, razones). Sólo las preguntas con respuesta esperada
    ponderan; cada razón dice qué se preguntó y qué contestó."""
    cumple, puntos, razones = True, 0, []
    for pregunta in preguntas:
        if not pregunta.esperadas:
            continue
        valor = respuestas.get(pregunta.id)
        if not valor:
            razones.append(f"REVISAR: no respondió «{pregunta.texto}»")
            continue
        if valor in pregunta.esperadas:
            puntos += pregunta.peso
            razones.append(f"DENTRO: respondió «{texto_respuesta(valor)}» a «{pregunta.texto}» (suma {pregunta.peso})")
        elif pregunta.excluyente:
            cumple = False
            razones.append(f"FUERA: respondió «{texto_respuesta(valor)}» a «{pregunta.texto}» (excluyente)")
        else:
            razones.append(f"FUERA: respondió «{texto_respuesta(valor)}» a «{pregunta.texto}» (no suma)")
    return cumple, puntos, razones


# --- Evaluación del entrevistador ------------------------------------------------------------

def validar_evaluacion(criterios: list[str], puntajes: Mapping[str, object], comentario: str,
                       recomienda: object) -> tuple[dict[str, int], str, bool]:
    limpios: dict[str, int] = {}
    for criterio in criterios:
        valor = puntajes.get(criterio)
        if isinstance(valor, bool) or not isinstance(valor, int) or not 1 <= valor <= 5:
            raise ErrorProceso(f"Poné un puntaje de 1 a 5 en «{criterio}».")
        limpios[criterio] = valor
    if not isinstance(recomienda, bool):
        raise ErrorProceso("Indicá si lo recomendás o no.")
    return limpios, str(comentario or "").strip()[:2000], recomienda


def promedio(puntajes: Mapping[str, int]) -> float | None:
    return round(sum(puntajes.values()) / len(puntajes), 1) if puntajes else None


# --- Ingreso -------------------------------------------------------------------------------

def clave_item(texto: str) -> str:
    plano = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plano).strip("-")[:40] or "item"


def enlace_item(texto: str) -> str | None:
    """La pantalla de Gestión donde se hace ese paso (sólo navegación; nada cruza módulos)."""
    clave = clave_item(texto)
    for palabra, ruta in (("nexus", "/personal"), ("preocupacional", "/examenes"), ("examen", "/examenes"),
                          ("epp", "/epp"), ("induccion", "/capacitaciones"), ("capacitacion", "/capacitaciones")):
        if palabra in clave:
            return ruta
    return None


def items_ingreso(textos: Iterable[str]) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for texto in textos:
        clave = clave_item(texto)
        if any(i["clave"] == clave for i in items):
            continue
        items.append({"clave": clave, "texto": texto, "enlace": enlace_item(texto), "hecho": False,
                      "por": None, "en": None, "nota": ""})
    return items


# --- Métricas ------------------------------------------------------------------------------

def dias_entre(desde: datetime, hasta: datetime) -> int:
    return max(0, (hasta.date() - desde.date()).days)


def resumen_dias(dias: list[int]) -> dict[str, float | int | None]:
    if not dias:
        return {"promedio": None, "minimo": None, "maximo": None}
    return {"promedio": round(sum(dias) / len(dias), 1), "minimo": min(dias), "maximo": max(dias)}


def fecha_recordatorio(fecha_entrevista: date) -> date:
    """El recordatorio sale el día anterior a la entrevista."""
    return date.fromordinal(fecha_entrevista.toordinal() - 1)


def completar_texto(plantilla: str, datos: Mapping[str, str]) -> str:
    """Reemplaza sólo los datos conocidos ({nombre}, {busqueda}…); lo demás queda como está."""
    texto = plantilla
    for clave, valor in datos.items():
        texto = texto.replace("{" + clave + "}", valor)
    return texto.strip()
