"""Gestión → Legajos → «Subir Excel de Nexus» y Parámetros → «Excel de Nexus»."""

from __future__ import annotations

import binascii
from base64 import b64decode

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from suite_juviar.plataforma.identidad.api.dependencias import SesionActual, exigir_permiso

from ..application.servicio import GestionarPadron
from ..infrastructure.hoja import leer_filas

PERMISO_IMPORTAR = "personal.padron.importar"


class ArchivoEntrada(BaseModel):
    empresa: str = Field(min_length=1, max_length=20)
    nombre_archivo: str = Field(min_length=1, max_length=200)
    contenido_base64: str = Field(min_length=1)


class ConfirmarEntrada(BaseModel):
    codigo: str = Field(min_length=1, max_length=64)


class MapeoEntrada(BaseModel):
    columnas: dict[str, list[str]]
    palabras_temporario: list[str] = Field(default_factory=list)


def crear_router(servicio: GestionarPadron, entorno: str = "prueba") -> APIRouter:
    app = APIRouter()
    importar = exigir_permiso(PERMISO_IMPORTAR)
    produccion = entorno.lower() == "produccion"

    @app.get("/avisos", dependencies=[Depends(exigir_permiso("suite.acceder"))])
    def avisos():
        """En producción la empresa sin Excel queda sin personal (no hay simulados): Gestión lo avisa.
        En desarrollo y prueba esa empresa sigue con el personal simulado y no se avisa."""
        faltan = servicio.empresas_sin_excel() if produccion else []
        return {"faltan": faltan, "mensajes": [f"Falta subir el Excel de Nexus de {e}." for e in faltan]}

    @app.get("/estado", dependencies=[Depends(importar)])
    def estado():
        return servicio.estado()

    @app.get("/cargas", dependencies=[Depends(importar)])
    def cargas(empresa: str | None = None):
        return servicio.cargas(empresa or None)

    @app.get("/personas", dependencies=[Depends(importar)])
    def personas(empresa: str, incluir_bajas: bool = False):
        return servicio.listado(empresa, incluir_bajas)

    @app.post("/vista-previa", dependencies=[Depends(importar)])
    def vista_previa(entrada: ArchivoEntrada, sesion: SesionActual):
        try:
            contenido = b64decode(entrada.contenido_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(400, "El archivo llegó dañado. Probá subirlo de nuevo.") from exc
        try:
            filas = leer_filas(entrada.nombre_archivo, contenido)
            return servicio.vista_previa(entrada.empresa, entrada.nombre_archivo, filas, sesion.actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/confirmar", dependencies=[Depends(importar)])
    def confirmar(entrada: ConfirmarEntrada, sesion: SesionActual):
        try:
            return servicio.confirmar(entrada.codigo, sesion.actor)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/mapeo", dependencies=[Depends(importar)])
    def ver_mapeo():
        return servicio.mapeo()

    @app.put("/mapeo", dependencies=[Depends(exigir_permiso("parametros.gestionar"))])
    def guardar_mapeo(entrada: MapeoEntrada, sesion: SesionActual):
        try:
            return servicio.cambiar_mapeo(entrada.columnas, entrada.palabras_temporario, sesion.actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    return app
