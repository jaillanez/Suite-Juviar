"""Código de empresa en los modelos de entrada de la API (aparte: el dominio no usa pydantic)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BeforeValidator

from .empresas import normalizar_empresa

# Acepta el código viejo (un navegador con la versión anterior) y lo convierte.
CodigoEmpresa = Annotated[Literal["ENAV", "JUVIAR"], BeforeValidator(normalizar_empresa)]
