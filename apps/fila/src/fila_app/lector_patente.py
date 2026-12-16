"""Leer la patente del camión en la foto que saca el guardia (botón «Leer patente»).

La foto se manda a DeepSeek, el mismo proveedor y la misma clave que ya usan la Suite para leer
certificados médicos y CV (``SJ_IA_DEEPSEEK_API_KEY``; modelo ``SJ_IA_DEEPSEEK_MODELO``). Sin la
clave en fila.env el botón no aparece. La foto no se guarda ni se anota en ningún registro: se
lee en memoria y se descarta (si el guardia quiere dejarla en el viaje usa «Foto patente», que
sigue la regla de siempre). Lo que sí queda en fila.evento es la lectura en texto, para saber
qué se mandó afuera y cuándo.

La lectura se compara con los camiones de hoy de la bodega (``modulos.fila.patente``) y la
consola propone uno sólo si la lectura es segura y no hay otro casi igual. El guardia siempre
confirma: nunca se deja entrar a un camión solo con la lectura.
"""
from __future__ import annotations

import base64
import json
import logging
import math
import os
import re
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from modulos.fila.patente import (
    Conocida,
    buscar,
    corregir,
    es_valida,
    lecturas_posibles,
    limpiar,
    proponer,
)

log = logging.getLogger("fila.lector_patente")

URL = "https://api.deepseek.com/chat/completions"
SEGUNDOS_ESPERA = 25
MAX_ALTERNATIVAS = 3

# Valores por defecto de Gestión → Parámetros → Fila de uva → Lectura de patente (infra/060).
PARAMETROS_POR_DEFECTO: dict[str, Any] = {"activo": True, "confianza_minima": 70, "candidatos": 3}

INSTRUCCIONES = """Leé la patente (chapa) del vehículo que se ve en la foto. Es de Argentina: formato
viejo de 3 letras y 3 números (ejemplo ABC123) o Mercosur de 2 letras, 3 números y 2 letras
(ejemplo AB123CD). No inventes caracteres que no se ven.
Respondé solamente JSON válido con estas claves:
  "patente": el texto de la patente sin espacios ni guiones, o null si no se ve ninguna;
  "confianza": de 0 a 1, qué tan seguro estás de cada carácter;
  "alternativas": hasta 3 lecturas posibles más si algún carácter es dudoso (lista, puede ir vacía).
Si hay más de una patente, la del camión que está más cerca y más centrado."""


class LecturaFallida(RuntimeError):
    pass


@dataclass(frozen=True)
class Lectura:
    patente: str | None
    confianza: float
    alternativas: list[str] = field(default_factory=list)


def _clave() -> str:
    return os.getenv("SJ_IA_DEEPSEEK_API_KEY", "").strip()


def disponible() -> bool:
    return bool(_clave())


def _llamar(cuerpo: dict[str, Any], clave: str) -> dict[str, Any]:
    solicitud = urllib.request.Request(
        URL, data=json.dumps(cuerpo).encode(),
        headers={"Authorization": f"Bearer {clave}", "Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(solicitud, timeout=SEGUNDOS_ESPERA) as respuesta:
        return json.loads(respuesta.read())


def interpretar(texto: str) -> Lectura:
    """La respuesta del modelo, desconfiando de todo: sólo letras y números, confianza entre 0
    y 1 y pocas alternativas."""
    texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", (texto or "").strip(), flags=re.IGNORECASE)
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError as exc:
        raise LecturaFallida("respuesta ilegible") from exc
    if not isinstance(datos, dict):
        raise LecturaFallida("respuesta ilegible")
    patente = limpiar(datos.get("patente") if isinstance(datos.get("patente"), str) else None) or None
    try:
        confianza = float(datos.get("confianza") or 0)
    except (TypeError, ValueError):
        confianza = 0.0
    confianza = max(0.0, min(1.0, confianza)) if math.isfinite(confianza) else 0.0
    crudas = datos.get("alternativas") if isinstance(datos.get("alternativas"), list) else []
    alternativas: list[str] = []
    for alternativa in crudas:
        limpia = limpiar(alternativa) if isinstance(alternativa, str) else ""
        if limpia and limpia != patente and limpia not in alternativas:
            alternativas.append(limpia)
        if len(alternativas) >= MAX_ALTERNATIVAS:
            break
    if patente is None:
        confianza = 0.0
    return Lectura(patente, confianza, alternativas)


def leer(contenido: bytes, tipo: str) -> Lectura:
    """Manda la foto a DeepSeek. La foto no se escribe en ningún lado, tampoco en el log."""
    clave = _clave()
    if not clave:
        raise LecturaFallida("sin clave")
    cuerpo = {
        "model": os.getenv("SJ_IA_DEEPSEEK_MODELO") or "deepseek-flash",
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": INSTRUCCIONES},
            {"type": "image_url", "image_url": {
                "url": f"data:{tipo};base64,{base64.b64encode(contenido).decode()}", "detail": "original"}},
        ]}],
        "thinking": {"type": "disabled"},
        "reasoning_effort": "none",
        "temperature": 0,
        "max_tokens": 200,
    }
    try:
        salida = _llamar(cuerpo, clave)
        texto = salida["choices"][0]["message"]["content"]
    except (urllib.error.URLError, TimeoutError, OSError, KeyError, IndexError, TypeError,
            ValueError) as exc:
        # Sólo el tipo de error: ni la foto ni la respuesta van al log.
        log.warning("no se pudo leer la patente: %s", type(exc).__name__)
        raise LecturaFallida("sin respuesta") from exc
    return interpretar(texto if isinstance(texto, str) else "")


def resultado(lectura: Lectura, conocidas: Iterable[Conocida],
              parametros: Mapping[str, Any]) -> dict[str, Any]:
    """Lo que ve el guardia: la patente leída, la propuesta (si es segura) y las candidatas."""
    corregida = corregir(lectura.patente) if lectura.patente else None
    leida = corregida or lectura.patente
    lecturas = lecturas_posibles(lectura.patente, lectura.alternativas)
    candidatas = buscar(lecturas, conocidas, int(parametros["candidatos"]))
    propuesta = proponer(candidatas, lectura.confianza, int(parametros["confianza_minima"]) / 100)
    return {
        "leida": leida,
        "valida": bool(leida and es_valida(leida)),
        "confianza": round(lectura.confianza, 2),
        "propuesta": propuesta.como_dict() if propuesta else None,
        "candidatos": [c.como_dict() for c in candidatas],
        "exacta": bool(leida and any(c.patente == leida for c in candidatas)),
    }
