"""Reglas puras de la Fase 3 de la fila de uva (infra/052), sin base ni red.

* Censo de viñedos y órdenes de compra: la planilla que baja la bodega de Oracle cambia de
  nombres de columna según quién la exporta. Las columnas se reconocen por sinónimos (sin
  importar mayúsculas, acentos ni signos) y la bodega puede corregir el mapeo a mano.
* Límite del INV: lo que se compromete de un viñedo en la temporada es lo que ya entró más lo
  que falta entregar de lo ofrecido (lo entregado de una oferta no se cuenta dos veces). Pasarse
  del censo más la tolerancia sólo se avisa.
* Orgánica: una orden de compra es orgánica si su descripción tiene alguna de las palabras de
  los parámetros.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any


def sin_acentos(texto: str | None) -> str:
    limpio = unicodedata.normalize("NFKD", str(texto or "")).lower()
    return "".join(c for c in limpio if not unicodedata.combining(c))


def _clave(texto: str | None) -> str:
    """«N.º de Viñedo» → «nodevinedo»: para comparar encabezados."""
    return re.sub(r"[^a-z0-9]", "", sin_acentos(texto))


def normalizar_vinedo(texto: Any) -> str | None:
    """Igual que fila._vinedo_normal: sin signos, en mayúsculas y sin ceros adelante."""
    if texto is None:
        return None
    if isinstance(texto, float) and texto.is_integer():
        texto = int(texto)
    limpio = re.sub(r"[^0-9A-Za-z]", "", str(texto)).upper()
    if not limpio:
        return None
    return limpio.lstrip("0") or "0"


def normalizar_cuit(texto: Any) -> str | None:
    if texto is None:
        return None
    if isinstance(texto, float) and texto.is_integer():
        texto = int(texto)
    digitos = re.sub(r"\D", "", str(texto))
    return digitos if len(digitos) == 11 else None


def kilos(texto: Any) -> int | None:
    """Kilos de una celda: 12000, 12000.0, «12.000», «12.000,5», «12,000 kg»."""
    if texto is None or texto == "":
        return None
    if isinstance(texto, bool):
        return None
    if isinstance(texto, (int, float, Decimal)):
        try:
            return round(Decimal(str(texto)))
        except InvalidOperation:
            return None
    limpio = re.sub(r"[^0-9.,]", "", str(texto))
    if not limpio:
        return None
    if "," in limpio and "." in limpio:
        # El separador que aparece último es el decimal.
        if limpio.rfind(",") > limpio.rfind("."):
            limpio = limpio.replace(".", "").replace(",", ".")
        else:
            limpio = limpio.replace(",", "")
    elif "," in limpio:
        partes = limpio.split(",")
        limpio = limpio.replace(",", "") if len(partes[-1]) == 3 else limpio.replace(",", ".")
    elif limpio.count(".") > 1 or (limpio.count(".") == 1 and len(limpio.split(".")[-1]) == 3):
        limpio = limpio.replace(".", "")
    try:
        return round(Decimal(limpio))
    except InvalidOperation:
        return None


# --- Columnas de las planillas ----------------------------------------------------------------

# Campo → palabras que, ya sin acentos ni signos, aparecen en el encabezado. El orden importa:
# se prueba primero el sinónimo más específico.
CAMPOS_CENSO: dict[str, tuple[str, ...]] = {
    "cuit": ("cuit", "cuil", "nrodocumento", "documento"),
    "razonsocial": ("razonsocial", "productor", "titular", "nombre", "cliente"),
    "vinedo": ("nrovinedo", "numerovinedo", "nrodevinedo", "vinedo", "inscripcion", "inscripto", "inv", "finca"),
    "kg_maximo": ("kgmaximo", "kilosmaximos", "kilosmaximo", "maximo", "censo", "cupo", "kilos", "kg", "quintales"),
}
OBLIGATORIOS_CENSO = ("cuit", "vinedo", "kg_maximo")

CAMPOS_OC: dict[str, tuple[str, ...]] = {
    "cuit": ("cuit", "cuil", "proveedorcuit", "documento"),
    "numero": ("nroorden", "numeroorden", "nrooc", "ordendecompra", "ordencompra", "oc", "numero", "nro"),
    "descripcion": ("descripcionproducto", "descripcion", "producto", "articulo", "detalle"),
}
OBLIGATORIOS_OC = ("cuit", "numero", "descripcion")


def detectar_columnas(encabezados: list[Any], campos: dict[str, tuple[str, ...]]) -> dict[str, int]:
    """Índice de la columna de cada campo. Cada columna se usa una sola vez; un campo sin
    columna reconocible no aparece (la bodega lo elige a mano)."""
    claves = [_clave(e) for e in encabezados]
    usadas: set[int] = set()
    mapeo: dict[str, int] = {}
    # Primero las coincidencias exactas, después las que contienen la palabra.
    for exacta in (True, False):
        for campo, sinonimos in campos.items():
            if campo in mapeo:
                continue
            for sinonimo in sinonimos:
                indice = next((i for i, c in enumerate(claves) if i not in usadas and c
                               and (c == sinonimo if exacta else sinonimo in c)), None)
                if indice is not None:
                    mapeo[campo] = indice
                    usadas.add(indice)
                    break
    return mapeo


def fila_de_encabezados(filas: list[list[Any]], campos: dict[str, tuple[str, ...]], buscar_en: int = 15) -> int:
    """La planilla de Oracle a veces trae un título arriba: el encabezado es la primera fila (de
    las primeras ``buscar_en``) donde se reconocen más columnas."""
    mejor, cantidad = 0, -1
    for i, fila in enumerate(filas[:buscar_en]):
        n = len(detectar_columnas(list(fila), campos))
        if n > cantidad:
            mejor, cantidad = i, n
    return mejor


@dataclass
class Lectura:
    """Resultado de leer una planilla: lo que entra, lo que no y por qué."""

    encabezados: list[str]
    mapeo: dict[str, int]
    filas: list[dict[str, Any]] = field(default_factory=list)
    errores: list[dict[str, Any]] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    faltan: list[str] = field(default_factory=list)


def _celda(fila: list[Any], indice: int | None) -> Any:
    if indice is None or indice >= len(fila):
        return None
    valor = fila[indice]
    return valor.strip() if isinstance(valor, str) else valor


def _vacia(fila: list[Any]) -> bool:
    return all(v is None or (isinstance(v, str) and not v.strip()) for v in fila)


def leer_censo(filas: list[list[Any]], mapeo: dict[str, int] | None = None) -> Lectura:
    """Filas de la planilla (la primera con datos es el encabezado) → filas del censo."""
    inicio = fila_de_encabezados(filas, CAMPOS_CENSO)
    encabezados = [str(e or "").strip() for e in (filas[inicio] if filas else [])]
    mapeo = dict(mapeo) if mapeo else detectar_columnas(encabezados, CAMPOS_CENSO)
    lectura = Lectura(encabezados, mapeo, faltan=[c for c in OBLIGATORIOS_CENSO if c not in mapeo])
    if lectura.faltan:
        return lectura
    vistos: dict[tuple[str, str], int] = {}
    for numero, fila in enumerate(filas[inicio + 1:], start=inicio + 2):
        if _vacia(fila):
            continue
        cuit = normalizar_cuit(_celda(fila, mapeo["cuit"]))
        vinedo = normalizar_vinedo(_celda(fila, mapeo["vinedo"]))
        kg = kilos(_celda(fila, mapeo["kg_maximo"]))
        problemas = []
        if not cuit:
            problemas.append("el CUIT no tiene 11 números")
        if not vinedo or len(vinedo) > 30:
            problemas.append("falta el número de viñedo")
        if kg is None or not 0 <= kg <= 100_000_000:
            problemas.append("los kilos no son un número válido")
        if problemas:
            lectura.errores.append({"fila": numero, "motivo": "; ".join(problemas)})
            continue
        assert cuit and vinedo and kg is not None
        razon = _celda(fila, mapeo.get("razonsocial"))
        clave = (cuit, vinedo)
        if clave in vistos:
            anterior = lectura.filas[vistos[clave]]
            anterior["kg_maximo"] += kg
            lectura.avisos.append(f"Fila {numero}: el viñedo {vinedo} de {cuit} está repetido; se suman los kilos.")
            continue
        vistos[clave] = len(lectura.filas)
        lectura.filas.append({"cuit": cuit, "razonsocial": str(razon)[:200] if razon else None,
                              "vinedo": vinedo, "kg_maximo": kg})
    return lectura


def leer_ordenes_compra(filas: list[list[Any]], mapeo: dict[str, int] | None = None) -> Lectura:
    inicio = fila_de_encabezados(filas, CAMPOS_OC)
    encabezados = [str(e or "").strip() for e in (filas[inicio] if filas else [])]
    mapeo = dict(mapeo) if mapeo else detectar_columnas(encabezados, CAMPOS_OC)
    lectura = Lectura(encabezados, mapeo, faltan=[c for c in OBLIGATORIOS_OC if c not in mapeo])
    if lectura.faltan:
        return lectura
    for numero, fila in enumerate(filas[inicio + 1:], start=inicio + 2):
        if _vacia(fila):
            continue
        cuit = normalizar_cuit(_celda(fila, mapeo["cuit"]))
        nro = _celda(fila, mapeo["numero"])
        if isinstance(nro, float) and nro.is_integer():
            nro = int(nro)
        nro = str(nro).strip() if nro is not None else ""
        descripcion = str(_celda(fila, mapeo["descripcion"]) or "").strip()
        problemas = []
        if not cuit:
            problemas.append("el CUIT no tiene 11 números")
        if not 1 <= len(nro) <= 40:
            problemas.append("falta el número de orden")
        if not descripcion:
            problemas.append("falta la descripción")
        if problemas:
            lectura.errores.append({"fila": numero, "motivo": "; ".join(problemas)})
            continue
        lectura.filas.append({"cuit": cuit, "numero": nro, "descripcion": descripcion[:500]})
    return lectura


def es_organica(descripcion: str | None, palabras: list[str]) -> bool:
    texto = sin_acentos(descripcion)
    return any(sin_acentos(p).strip() and sin_acentos(p).strip() in texto for p in palabras)


# --- Límite del INV ---------------------------------------------------------------------------


def comprometido(ofrecido_kg: int, ingresado_kg: int) -> int:
    """Lo que entró más lo que falta entregar de lo ofrecido."""
    return ingresado_kg + max(0, ofrecido_kg - ingresado_kg)


def exceso_inv(ofrecido_kg: int, ingresado_kg: int, censo_kg: int | None, tolerancia: int) -> int | None:
    """Kilos por encima del censo más la tolerancia (%). None si el viñedo no está en el censo."""
    if censo_kg is None:
        return None
    limite = censo_kg * (100 + tolerancia) // 100
    return max(0, comprometido(ofrecido_kg, ingresado_kg) - limite)


def control_inv(
    ofertas: list[dict[str, Any]],
    censo: dict[tuple[str, str], int],
    ingresado: dict[tuple[str, str], int],
    tolerancia: int,
) -> dict[tuple[str, str], dict[str, Any]]:
    """Por (CUIT, viñedo): censo, ofrecido, ingresado, comprometido y exceso.

    ``ofertas`` son las de la temporada que siguen en pie (de todas las plantas), con
    ``clientecuit``, ``vinedo`` y ``kg``.
    """
    ofrecido: dict[tuple[str, str], int] = {}
    for o in ofertas:
        vinedo = normalizar_vinedo(o.get("vinedo"))
        if vinedo:
            clave = (o["clientecuit"], vinedo)
            ofrecido[clave] = ofrecido.get(clave, 0) + int(o["kg"] or 0)
    resultado = {}
    for clave, kg in ofrecido.items():
        censo_kg = censo.get(clave)
        entro = ingresado.get(clave, 0)
        resultado[clave] = {
            "vinedo": clave[1], "censo_kg": censo_kg, "ofrecido_kg": kg, "ingresado_kg": entro,
            "comprometido_kg": comprometido(kg, entro),
            "limite_kg": None if censo_kg is None else censo_kg * (100 + tolerancia) // 100,
            "exceso_kg": exceso_inv(kg, entro, censo_kg, tolerancia),
        }
    return resultado
