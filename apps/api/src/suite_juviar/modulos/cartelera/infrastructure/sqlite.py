"""Avisos de la cartelera en la base local de Gestión (diccionarios simples, como el padrón)."""

from __future__ import annotations

from pathlib import Path

from suite_juviar.plataforma.persistencia.sqlite_colecciones import (
    BaseColeccionesSQLite,
    MapaSQLite,
)


class CarteleraSQLite:
    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.avisos = MapaSQLite(base, "cartelera.avisos")
        self.adjuntos = MapaSQLite(base, "cartelera.adjuntos")
        self.destinatarios = MapaSQLite(base, "cartelera.destinatarios")
        self.parametros = MapaSQLite(base, "cartelera.parametros")


class CarteleraMemoria:
    """Para las pruebas."""

    def __init__(self) -> None:
        self.avisos: dict = {}
        self.adjuntos: dict = {}
        self.destinatarios: dict = {}
        self.parametros: dict = {}
