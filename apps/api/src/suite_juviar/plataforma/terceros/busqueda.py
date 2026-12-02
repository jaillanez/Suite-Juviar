"""Normalización conservadora para buscar productores."""
from __future__ import annotations

import re
import unicodedata

LARGO_MINIMO = 2
MAXIMO_RESULTADOS = 20


def normalizar(texto: str | None) -> str:
    sin_tildes = unicodedata.normalize("NFKD", (texto or "").upper())
    sin_tildes = "".join(c for c in sin_tildes if not unicodedata.combining(c))
    return re.sub(r"[^A-Z0-9 ]+", " ", sin_tildes).strip()


def terminos(consulta: str | None) -> list[str]:
    palabras = [p for p in normalizar(consulta).split() if len(p) >= LARGO_MINIMO]
    return palabras[:5]


# Palabras que no distinguen a un productor de otro: forma societaria, «sucesión», artículos.
_SIN_PESO = {"SRL", "SA", "SAS", "SACIF", "SAIC", "SC", "SH", "SOC", "SOCIEDAD", "ANON", "ANONIMA", "AGRIC",
             "INDUS", "COMER", "INMOB", "SUC", "SUCESION", "E", "Y", "DE", "DEL", "LA", "EL", "LOS", "LAS"}


def clave_nombre(texto: str | None) -> str:
    """El nombre para comparar: sin tildes, puntos, forma societaria ni orden de las palabras.
    «GOMEZ ANA MARIA.» y «Gómez Ana María» dan lo mismo; «ACME S.R.L» y «ACME SRL» también."""
    t = unicodedata.normalize("NFKD", (texto or "").upper())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"\bS\s*\.?\s*R\s*\.?\s*L\b\.?", " SRL ", t)
    t = re.sub(r"\bS\s*\.\s*A\s*\.\s*S\b\.?", " SAS ", t)
    t = re.sub(r"\bS\s*\.\s*A\b\.?", " SA ", t)
    return " ".join(sorted(p for p in re.findall(r"[A-Z0-9]+", t) if p not in _SIN_PESO))
