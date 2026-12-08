"""Precios de los artículos de EPP: reglas puras, sin base ni framework.

Cada precio rige desde una fecha. El costo de una entrega usa el precio vigente el día de la entrega;
si el artículo todavía no tenía precio, la entrega queda «sin precio» (nunca suma como cero).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

PRECIO_MAXIMO = Decimal("999999999.99")
FECHA_MINIMA = date(2000, 1, 1)
# Parámetros (Gestión → Parámetros → Precios de EPP) y sus valores por defecto.
TAMANO_MAXIMO_MB_POR_DEFECTO = 5
FILAS_MAXIMAS_POR_DEFECTO = 5000
DIAS_FUTURO_POR_DEFECTO = 365
TOPES_PARAMETROS = {"tamano_maximo_mb": (1, 20), "filas_maximas": (10, 50000), "dias_futuro": (0, 730)}

CAMPOS = (("codigo", "Código"), ("nombre", "Artículo"), ("precio", "Precio"), ("desde", "Rige desde"))
# Encabezados que se reconocen solos. Si el archivo trae otros, se elige la columna a mano.
SINONIMOS: dict[str, tuple[str, ...]] = {
    "codigo": ("codigo", "cod", "codigo interno", "codigo articulo", "cod articulo", "codigo item", "item",
               "sku", "id articulo"),
    "nombre": ("articulo", "nombre", "descripcion", "producto", "detalle", "nombre articulo",
               "descripcion articulo"),
    "precio": ("precio", "precio unitario", "costo", "costo unitario", "importe", "valor", "precio neto",
               "precio sin iva", "precio final", "p unitario"),
    "desde": ("desde", "rige desde", "vigente desde", "vigencia", "fecha", "fecha desde", "fecha vigencia",
              "valido desde"),
}


def clave(texto: object) -> str:
    """Texto comparable: sin tildes, mayúsculas, signos ni espacios de más."""
    plano = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plano.casefold()).split())


def leer_precio(valor: object) -> Decimal:
    """Acepta 1234.5, «$ 1.234,50», «1,234.50» o un número de Excel. Siempre mayor que cero."""
    if isinstance(valor, bool) or valor is None or valor == "":
        raise ValueError("Falta el precio.")
    if isinstance(valor, int | float | Decimal):
        texto = str(valor)
    else:
        texto = re.sub(r"[\s$ ]|ARS|AR\$", "", str(valor), flags=re.IGNORECASE)
        if "," in texto and "." in texto:
            decimal = "," if texto.rfind(",") > texto.rfind(".") else "."
            miles = "." if decimal == "," else ","
            texto = texto.replace(miles, "").replace(decimal, ".")
        elif "," in texto:
            texto = texto.replace(".", "").replace(",", ".") if texto.count(",") == 1 else texto.replace(",", "")
        elif texto.count(".") > 1 or re.fullmatch(r"\d{1,3}(\.\d{3})+", texto):
            texto = texto.replace(".", "")
    try:
        precio = Decimal(texto)
    except InvalidOperation as exc:
        raise ValueError(f"«{valor}» no es un precio.") from exc
    if not precio.is_finite() or precio <= 0:
        raise ValueError("El precio tiene que ser mayor que cero.")
    if precio > PRECIO_MAXIMO:
        raise ValueError("El precio es demasiado alto. Revisalo.")
    return precio.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def leer_fecha(valor: object) -> date:
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    texto = str(valor or "").strip()
    if not texto:
        raise ValueError("Falta la fecha desde la que rige.")
    for formato in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y"):
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            continue
    raise ValueError(f"«{texto}» no es una fecha (usá dd/mm/aaaa).")


def validar_desde(desde: date, hoy: date, dias_futuro: int) -> None:
    if desde < FECHA_MINIMA:
        raise ValueError("Revisá la fecha desde la que rige.")
    if (desde - hoy).days > dias_futuro:
        raise ValueError(f"La fecha desde la que rige no puede pasar de {dias_futuro} días adelante.")


def precio_vigente(registros: Sequence[Mapping[str, object]], fecha: date) -> Mapping[str, object] | None:
    """El precio que regía ese día: el de fecha «desde» más reciente que no la pase. Si hay dos con la
    misma fecha, manda el último que se cargó (así se corrige un error de tipeo)."""
    candidatos = [r for r in registros if not r.get("anulado_en") and str(r["desde"]) <= fecha.isoformat()]
    if not candidatos:
        return None
    return max(candidatos, key=lambda r: (str(r["desde"]), str(r["cargado_en"])))


def detectar_columnas(filas: Sequence[Sequence[object]], buscar_en: int = 15) -> tuple[int, dict[str, int]]:
    """Fila de títulos y columna de cada campo. Se queda con la fila que reconoce más campos."""
    mejor: tuple[int, dict[str, int]] = (-1, {})
    for numero, fila in enumerate(filas[:buscar_en]):
        encabezados = [clave(c) for c in fila]
        encontradas: dict[str, int] = {}
        for campo, sinonimos in SINONIMOS.items():
            exacta = next((i for i, e in enumerate(encabezados) if e in sinonimos), None)
            parcial = next((i for i, e in enumerate(encabezados)
                            if e and any(re.search(rf"\b{re.escape(s)}\b", e) for s in sinonimos)), None)
            indice = exacta if exacta is not None else parcial
            if indice is not None and indice not in encontradas.values():
                encontradas[campo] = indice
        if len(encontradas) > len(mejor[1]):
            mejor = (numero, encontradas)
    return mejor


def nombres_de_articulo(producto: str, marca: str, modelo: str, talle: str) -> list[str]:
    """Formas de escribir el nombre de un artículo que se aceptan al subir el archivo."""
    talle = "" if clave(talle) in {"", "sin dato"} else talle
    variantes = [
        (producto, marca, modelo, talle), (producto, modelo, talle), (marca, modelo, talle),
        (producto, marca, modelo, "talle " + talle if talle else ""), (producto, modelo, "talle " + talle if talle else ""),
    ]
    # Sin el talle también: si el modelo tiene varios talles, el nombre queda ambiguo y se pide el código.
    variantes += [(producto, marca, modelo, ""), (producto, modelo, ""), (marca, modelo, "")]
    salida = []
    for partes in variantes:
        k = clave(" ".join(p for p in partes if p))
        if k and k not in salida:
            salida.append(k)
    return salida


def etiqueta_articulo(producto: str, marca: str, modelo: str, talle: str) -> str:
    talle = "" if clave(talle) in {"", "sin dato"} else talle
    return " · ".join(x for x in (producto, marca, modelo, f"talle {talle}" if talle else "") if x)


def indice_por_nombre(articulos: Iterable[tuple[str, list[str]]]) -> dict[str, set[str]]:
    indice: dict[str, set[str]] = {}
    for codigo, nombres in articulos:
        for nombre in nombres:
            indice.setdefault(nombre, set()).add(codigo)
    return indice
