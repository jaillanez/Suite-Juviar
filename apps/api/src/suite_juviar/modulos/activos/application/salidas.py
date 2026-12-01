"""Lo que se reconoce en un mensaje de salida a taller: qué equipos, de qué bodega, a dónde y para qué.

Lo usan el WhatsApp del personal de Mantenimiento (antes de armar el remito se le pide que lo
confirme) y Gestión, cuando el Encargado toca «Armar remito» sobre un mensaje.

Los equipos se reconocen:
* Por el código, escrito de cualquier forma: «BOM-0003», «BOM-3», «bom 3», «bom3».
* Por el tipo y el número: «bomba 3», «la bomba n.º 3», «compresor 2», «motores eléctricos 1».
  El tipo se busca por su nombre (singular o plural, sin importar tildes ni mayúsculas) y el
  número se convierte en el código con el prefijo del tipo («Bombas», prefijo BOM → BOM-0003).
  Si sólo coincide la primera palabra del tipo («bomba 3» con «Bomba centrífuga» y «Bomba de
  remontaje») puede haber varios candidatos: entonces se pregunta.
Sólo cuentan los equipos que existen y no están dados de baja.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from ..domain.modelos import BODEGAS, Activo, EstadoActivo, normalizar_codigo

_CODIGO = re.compile(r"\b([A-Za-z]{2,5})[\s\-_.]?0*(\d{1,6})\b")
_PALABRA = re.compile(r"[a-z]+|\d+")
# Lo que puede ir entre el tipo y el número: «bomba n.º 3», «bomba nro 3», «bomba número 3».
_RELLENO = {"n", "o", "no", "nro", "nr", "num", "numero"}
_CONECTORES = {"de", "del", "la", "las", "el", "los", "y", "e"}

# Que el mensaje es una salida a taller (las mismas palabras que usa el bot).
_SALIDA = re.compile(r"\b(salida|sale|salen|taller|remito)\b", re.IGNORECASE)
_VERBO = (r"(?:sale|salen|va|van|vamos|lleva\w*|llev[oaáé]\w*|mand\w*|sac[oaáé]\w*|envi\w*|"
          r"despach\w*|retir\w*)")
_PARA_HACER = r"(?:cambiar|reparar|arreglar|revisar|rebobinar|bobinar|hacer|que|soldar|tornear|rectificar)"
# Dónde termina el nombre del lugar: «para…», «por…», un signo o el final.
_FIN = (r"(?=\s+(?:para|por|porque|asi|así|hasta|el\s+(?:lunes|martes|miercoles|miércoles|jueves|viernes)|hoy|"
        r"mañana|manana|a\s+" + _PARA_HACER + r")\b|\s*[,.;:!?()\n]|\s+-\s|$)")
_A_TALLER = re.compile(r"\b(?:a|al|para\s+el|hacia\s+el|hacia|hasta\s+el)\s+(?:el\s+)?(taller\b.*?)" + _FIN,
                       re.IGNORECASE)
_A_LUGAR = re.compile(r"\b" + _VERBO + r"\b(?:[^,.;:\n]{0,60}?\s)??\s*(?:a|al|hacia|para)\s+(?!" + _PARA_HACER
                      + r"\b)(.+?)" + _FIN, re.IGNORECASE)
_MOTIVO = re.compile(r"\b(?:para|porque|por)\s+(?!el\s+taller\b|la\s+guardia\b)(?:que\s+(?:le\s+|lo\s+|la\s+)?)?"
                     r"(.+?)\s*(?:[.\n]|$)", re.IGNORECASE)
_MOTIVO_VERBO = re.compile(r"\ba\s+(" + _PARA_HACER + r"\b.+?)\s*(?:[.\n]|$)", re.IGNORECASE)
_ANTES_DEL_VERBO = re.compile(r"^(.*?)\s*\b(?:" + _VERBO + r"|a\s+taller|al\s+taller)\b", re.IGNORECASE)
_DESPUES_DEL_VERBO = re.compile(r"^\W*(?:se\s+|le\s+|lo\s+)?" + _VERBO + r"\s+(.+?)\s+(?:a|al|hacia|para)\s", re.IGNORECASE)


def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes y con un solo espacio entre palabras."""
    sin_tildes = unicodedata.normalize("NFKD", (texto or "").casefold())
    return " ".join("".join(c for c in sin_tildes if not unicodedata.combining(c)).split())


def codigos_en_texto(texto: str) -> list[str]:
    """Códigos de equipo escritos en el texto («bom 1», «BOM-0001»), como los guarda la suite."""
    return list(dict.fromkeys(f"{m.group(1).upper()}-{int(m.group(2)):04d}" for m in _CODIGO.finditer(texto or "")))


def es_salida(texto: str) -> bool:
    return bool(_SALIDA.search(texto or ""))


def _singular(palabra: str) -> str:
    """«bombas» → «bomba», «motores» → «motor», «electricos» → «electrico». Sólo para comparar."""
    if len(palabra) > 4 and palabra.endswith("es") and palabra[-3] in "lrndzj":
        return palabra[:-2]
    if len(palabra) > 3 and palabra.endswith("s"):
        return palabra[:-1]
    return palabra


def _palabras(texto: str) -> list[str]:
    return [_singular(p) for p in _PALABRA.findall(normalizar(texto))]


_VACIAS = {"hoy", "manana", "ahora", "ya", "se", "le", "lo", "la", "el", "tambien", "despues"}


def menciones_de_equipos(texto: str, tipos: Mapping[str, Any], activos: Mapping[str, Activo]) -> list[list[Activo]]:
    """Cada equipo nombrado en el texto, con sus candidatos (uno si no hay dudas)."""
    vigentes = {c: a for c, a in activos.items() if a.estado is not EstadoActivo.DE_BAJA}
    crudas = _PALABRA.findall(normalizar(texto))
    palabras = [_singular(p) for p in crudas]
    nombres = []
    for tipo in tipos.values():
        completo = [p for p in _palabras(tipo.nombre) if p]
        if completo:
            nombres.append((completo, tipo.prefijo))
    menciones: list[list[Activo]] = []
    for i, palabra in enumerate(palabras):
        if not palabra.isdigit():
            continue
        antes = i - 1
        while antes >= 0 and i - antes <= 2 and palabras[antes] in _RELLENO:  # «n.º» queda «n», «o»
            antes -= 1
        if antes < 0:
            continue
        numero = int(palabra)
        # 1) El código escrito: «bom 3», «BOM-0003».
        escrito = normalizar_codigo(f"{crudas[antes]}-{numero}") if crudas[antes].isalpha() else ""
        if escrito in vigentes:
            menciones.append([vigentes[escrito]])
            continue
        # 2) El nombre completo del tipo: «motor eléctrico 1»; 3) su primera palabra: «bomba 3».
        completos, primeros = [], []
        for nombre, prefijo in nombres:
            codigo = normalizar_codigo(f"{prefijo}-{numero}")
            if codigo not in vigentes:
                continue
            if antes + 1 >= len(nombre) and palabras[antes + 1 - len(nombre):antes + 1] == nombre:
                completos.append(vigentes[codigo])
            elif len(nombre[0]) >= 4 and palabras[antes] == nombre[0]:
                primeros.append(vigentes[codigo])
        candidatos = completos or primeros
        if candidatos:
            menciones.append(sorted({a.codigo: a for a in candidatos}.values(), key=lambda a: a.codigo))
    # El mismo equipo nombrado dos veces cuenta una sola.
    unicas: list[list[Activo]] = []
    for mencion in menciones:
        if not any({a.codigo for a in mencion} == {a.codigo for a in otra} for otra in unicas):
            unicas.append(mencion)
    return unicas


def _lugar(texto: str) -> str:
    """«taller perez» → «Taller Perez»; «la metalúrgica Gómez» → «Metalúrgica Gómez»."""
    texto = " ".join(texto.split()).strip(" -")
    texto = re.sub(r"^(?:el|la|los|las|lo\s+de)\s+", "", texto, flags=re.IGNORECASE)
    palabras = []
    for n, palabra in enumerate(texto.split(" ")):
        if n and palabra.lower() in _CONECTORES:
            palabras.append(palabra.lower())
        else:
            palabras.append(palabra[:1].upper() + palabra[1:])
    return " ".join(palabras)[:120]


def formatear_destino(texto: str) -> str:
    """Lo que contestó a «¿A qué taller o lugar va?»: sin «a»/«al» adelante y con mayúscula."""
    texto = re.sub(r"^\s*(?:va\s+|van\s+)?(?:a|al|hacia|para)\s+", "", texto or "", flags=re.IGNORECASE)
    return _lugar(texto.rstrip(" .;,"))


def destino_de(texto: str) -> str:
    """El taller o lugar al que va: «a taller Pérez», «al taller de Gómez», «a Metalúrgica X para…»."""
    for patron in (_A_TALLER, _A_LUGAR):
        for hallado in patron.finditer(texto or ""):
            lugar = _lugar(hallado.group(1))
            plano = normalizar(lugar)
            if plano and plano not in {"taller", "un taller", "otro taller"} and plano not in {
                    normalizar(n) for n in BODEGAS.values()}:
                return lugar
    return ""


def motivo_de(texto: str) -> str:
    """Para qué sale: lo que sigue a «para», «por» o «a cambiar…». Vacío si no lo dice."""
    texto = texto or ""
    lugar = _A_TALLER.search(texto) or _A_LUGAR.search(texto)
    resto = texto[lugar.end():] if lugar else texto
    for patron in (_MOTIVO, _MOTIVO_VERBO):
        hallado = patron.search(resto) or (patron.search(texto) if lugar else None)
        if hallado and hallado.group(1).strip():
            return " ".join(hallado.group(1).split()).rstrip(" .;,")[:300]
    return ""


def _limpiar_objeto(objeto: str) -> str:
    palabras = objeto.strip(" ,.;:-").split()
    while palabras and normalizar(palabras[0]) in _VACIAS | {"los", "las", "un", "una"}:
        palabras.pop(0)
    objeto = " ".join(palabras)
    if len(objeto) < 3 or normalizar(objeto) in _VACIAS:
        return ""
    return (objeto[:1].upper() + objeto[1:])[:200]


def objeto_de(texto: str) -> str:
    """Lo que sale, como lo nombró: «Amoladora Bosch sale a taller…» → «Amoladora Bosch»."""
    hallado = _ANTES_DEL_VERBO.search(texto or "")
    objeto = _limpiar_objeto(hallado.group(1)) if hallado else ""
    if not objeto and (despues := _DESPUES_DEL_VERBO.search(texto or "")):
        objeto = _limpiar_objeto(despues.group(1))  # «Llevo la amoladora a…»
    return objeto


def bodega_en_texto(texto: str) -> str:
    plano = normalizar(texto)
    return next((clave for clave, nombre in BODEGAS.items() if normalizar(nombre) in plano), "")
