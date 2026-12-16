"""Normalización de patentes argentinas y comparación de lecturas de la cámara.

Formatos: el viejo ``ABC123`` (3 letras y 3 números) y el Mercosur ``AB123CD``. La lectura de una
foto confunde a veces letras con números parecidos (0/O, 1/I, 8/B, 5/S): al comparar, esos
cambios casi no cuentan, y si la lectura tiene el largo de un formato se corrige por posición
(donde va una letra, el 0 pasa a O; donde va un número, la O pasa a 0).
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

_VIEJA = re.compile(r"^[A-Z]{3}\d{3}$")
_MERCOSUR = re.compile(r"^[A-Z]{2}\d{3}[A-Z]{2}$")
# L: letra, N: número.
FORMATOS = ("LLLNNN", "LLNNNLL")
# Número que se confunde con una letra, y al revés.
A_LETRA = {"0": "O", "1": "I", "8": "B", "5": "S"}
A_NUMERO = {letra: numero for numero, letra in A_LETRA.items()}
# Cambiar un carácter por su gemelo cuesta esto (cambiarlo por otro cualquiera cuesta 1).
COSTO_CONFUSION = 0.25
LARGO_MAXIMO_LECTURA = 12


class PatenteInvalida(ValueError):
    pass


def limpiar(texto: str | None) -> str:
    """Mayúsculas, sin espacios, guiones ni puntos."""
    return re.sub(r"[^A-Za-z0-9]", "", texto or "").upper()[:LARGO_MAXIMO_LECTURA]


def es_valida(patente: str) -> bool:
    return bool(_VIEJA.match(patente) or _MERCOSUR.match(patente))


def normalizar(texto: str | None) -> str:
    patente = re.sub(r"[^A-Za-z0-9]", "", texto or "").upper()
    if not es_valida(patente):
        raise PatenteInvalida("la patente tiene que ser AAA123 o AA123BB")
    return patente


def corregir(texto: str | None) -> str | None:
    """La lectura llevada al formato que le corresponde por el largo, cambiando sólo los
    caracteres que se confunden. None si ni así es una patente."""
    lectura = limpiar(texto)
    for forma in FORMATOS:
        if len(lectura) != len(forma):
            continue
        salida = []
        for caracter, tipo in zip(lectura, forma, strict=True):
            if tipo == "L":
                caracter = A_LETRA.get(caracter, caracter)
                if not caracter.isalpha():
                    break
            else:
                caracter = A_NUMERO.get(caracter, caracter)
                if not caracter.isdigit():
                    break
            salida.append(caracter)
        else:
            return "".join(salida)
    return None


def _gemelos(a: str, b: str) -> bool:
    return A_LETRA.get(a) == b or A_NUMERO.get(a) == b


def distancia(a: str, b: str) -> float:
    """Distancia de edición: agregar, sacar o cambiar un carácter cuesta 1; cambiarlo por su
    gemelo (0/O, 1/I, 8/B, 5/S) cuesta ``COSTO_CONFUSION``."""
    previa = [float(j) for j in range(len(b) + 1)]
    for i, ca in enumerate(a, 1):
        actual = [float(i)]
        for j, cb in enumerate(b, 1):
            cambio = 0.0 if ca == cb else COSTO_CONFUSION if _gemelos(ca, cb) else 1.0
            actual.append(min(previa[j] + 1, actual[j - 1] + 1, previa[j - 1] + cambio))
        previa = actual
    return previa[-1]


def parecido(lectura: str, patente: str) -> float:
    """1 si son iguales; baja con cada diferencia (poco si es una confusión típica)."""
    lectura, patente = limpiar(lectura), limpiar(patente)
    if not lectura or not patente:
        return 0.0
    return max(0.0, 1 - distancia(lectura, patente) / max(len(lectura), len(patente)))


# Qué conviene mostrar primero cuando dos camiones se parecen igual a la lectura. Un camión que ya
# está en la fila de hoy le gana a la misma patente como «esperado»: no se lo vuelve a cargar.
PRIORIDAD = {"pendiente": 0, "en_fila": 1, "esperado": 2, "conocido": 3}
PARECIDO_MINIMO = 0.7  # menos que esto (dos caracteres distintos de 7) no se muestra
MARGEN_UNICO = 0.05  # si el segundo se parece casi igual, no se propone ninguno


@dataclass(frozen=True)
class Conocida:
    """Una patente con la que se puede comparar la lectura.

    tipo: ``pendiente`` (se anotó con el QR y espera que la confirmen), ``en_fila`` (ya
    confirmado), ``esperado`` (su productor tiene turno hoy en esta bodega) o ``conocido`` (vino
    otras veces). ``datos``: lo que la consola necesita para seguir (viaje, productor)."""

    patente: str
    tipo: str
    datos: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Candidata:
    patente: str
    tipo: str
    parecido: float
    datos: Mapping[str, Any] = field(default_factory=dict)

    def como_dict(self) -> dict[str, Any]:
        return {"patente": self.patente, "tipo": self.tipo, "parecido": round(self.parecido, 2),
                **self.datos}


# La misma traducción la hace la base con translate(patente, 'OIBS', '0185') al filtrar.
_A_CANONICA = str.maketrans("OIBS", "0185")


def canonica(patente: str) -> str:
    """La patente con cada gemelo llevado a su número: ZZ9S9ZZ y ZZ959ZZ dan lo mismo."""
    return limpiar(patente).translate(_A_CANONICA)


def fragmentos(lecturas: Iterable[str]) -> dict[str, list[str]]:
    """Primeros 3, últimos 3 y del 3.º al 5.º carácter (en forma canónica) de cada lectura. La base
    sólo trae las patentes que comparten alguno: con hasta dos caracteres mal leídos casi
    siempre queda uno entero, y así no se compara contra todo el historial."""
    salida: dict[str, list[str]] = {"inicio": [], "fin": [], "medio": []}
    for lectura in lecturas:
        c = canonica(lectura)
        if len(c) < 5:
            continue
        for clave, trozo in (("inicio", c[:3]), ("fin", c[-3:]), ("medio", c[2:5])):
            if trozo not in salida[clave]:
                salida[clave].append(trozo)
    return salida


def lecturas_posibles(leida: str | None, alternativas: Iterable[str] = ()) -> list[str]:
    """La lectura, su corrección por formato y las alternativas, limpias y sin repetir."""
    salida: list[str] = []
    for texto in [leida, *alternativas]:
        for opcion in (limpiar(texto), corregir(texto)):
            if opcion and len(opcion) >= 5 and opcion not in salida:
                salida.append(opcion)
    return salida


def buscar(lecturas: Iterable[str], conocidas: Iterable[Conocida], maximo: int,
           minimo: float = PARECIDO_MINIMO) -> list[Candidata]:
    """Las patentes conocidas que más se parecen a alguna lectura, de mayor a menor parecido.
    Una misma patente aparece una sola vez (la de más prioridad: un camión por confirmar antes
    que uno que sólo vino otras veces)."""
    lecturas = [x for x in lecturas if x]
    mejores: dict[str, Candidata] = {}
    for conocida in conocidas:
        patente = limpiar(conocida.patente)
        if not patente or not lecturas:
            continue
        valor = max(parecido(x, patente) for x in lecturas)
        if valor < minimo:
            continue
        nueva = Candidata(patente, conocida.tipo, valor, conocida.datos)
        previa = mejores.get(patente)
        if previa is None or PRIORIDAD.get(nueva.tipo, 9) < PRIORIDAD.get(previa.tipo, 9):
            mejores[patente] = nueva
    ordenadas = sorted(mejores.values(),
                       key=lambda c: (-c.parecido, PRIORIDAD.get(c.tipo, 9), c.patente))
    return ordenadas[:max(0, maximo)]


def proponer(candidatas: list[Candidata], confianza_lectura: float,
             confianza_minima: float) -> Candidata | None:
    """La candidata que se le propone al guardia, o None si la lectura es dudosa: poca confianza
    o dos camiones casi igual de parecidos. El guardia siempre confirma."""
    if not candidatas:
        return None
    primera = candidatas[0]
    if primera.parecido * max(0.0, min(1.0, confianza_lectura)) < confianza_minima:
        return None
    if len(candidatas) > 1 and candidatas[1].parecido >= primera.parecido - MARGEN_UNICO:
        return None
    return primera
