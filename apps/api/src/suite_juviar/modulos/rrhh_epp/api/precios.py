"""Gestión → EPP → «Precios»: carga a mano o por archivo e historial; Parámetros → «Precios de EPP»."""

from __future__ import annotations

import binascii
from base64 import b64decode
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from suite_juviar.plataforma.identidad.api.dependencias import (
    SesionActual,
    exigir_alguno,
    exigir_permiso,
)

from ..application.precios import GestionarPrecios, hoy_local
from ..domain.precios import TOPES_PARAMETROS
from ..infrastructure.precios import leer_planilla

PERMISO_GESTIONAR = "rrhh_epp.precios.gestionar"
# Ven los precios quienes los cargan, quienes ven la analítica y quienes ven el catálogo de EPP.
PERMISOS_VER = (PERMISO_GESTIONAR, "epp.analitica.leer", "epp.catalogo.leer")
# El archivo viaja en base64 (un tercio más grande): tope duro antes de decodificar.
TOPE_BASE64 = (TOPES_PARAMETROS["tamano_maximo_mb"][1] * 1024 * 1024 * 4) // 3 + 8


class PrecioEntrada(BaseModel):
    codigo: str = Field(min_length=1, max_length=80)
    precio: Decimal | str = Field(...)
    desde: date


class ArchivoEntrada(BaseModel):
    nombre_archivo: str = Field(min_length=1, max_length=200)
    contenido_base64: str = Field(min_length=1, max_length=TOPE_BASE64)
    desde: date | None = None
    columnas: dict[str, int | None] | None = None


class ConfirmarEntrada(BaseModel):
    codigo: str = Field(min_length=1, max_length=64)


class ParametrosEntrada(BaseModel):
    tamano_maximo_mb: int
    filas_maximas: int
    dias_futuro: int


def crear_router(servicio: GestionarPrecios) -> APIRouter:
    app = APIRouter()
    gestionar = exigir_permiso(PERMISO_GESTIONAR)
    ver = exigir_alguno(*PERMISOS_VER)

    @app.get("", dependencies=[Depends(ver)])
    def listado(sesion: SesionActual, fecha: date | None = None):
        return {**servicio.listado(fecha), "puede_gestionar": sesion.puede(PERMISO_GESTIONAR)}

    @app.get("/articulos/{codigo}", dependencies=[Depends(ver)])
    def historial(codigo: str):
        try:
            return servicio.historial(codigo)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("", status_code=201, dependencies=[Depends(gestionar)])
    def cargar(entrada: PrecioEntrada, sesion: SesionActual):
        try:
            return servicio.cargar(entrada.codigo, entrada.precio, entrada.desde, sesion.actor)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/{registro_id}/anular", dependencies=[Depends(gestionar)])
    def anular(registro_id: str, sesion: SesionActual):
        try:
            return servicio.anular(registro_id, sesion.actor)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/vista-previa", dependencies=[Depends(gestionar)])
    def vista_previa(entrada: ArchivoEntrada, sesion: SesionActual):
        try:
            contenido = b64decode(entrada.contenido_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(400, "El archivo llegó dañado. Probá subirlo de nuevo.") from exc
        try:
            filas = leer_planilla(entrada.nombre_archivo, contenido, servicio.tamano_maximo())
            return servicio.vista_previa(entrada.nombre_archivo, filas, entrada.desde or hoy_local(), sesion.actor,
                                         entrada.columnas)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/confirmar", dependencies=[Depends(gestionar)])
    def confirmar(entrada: ConfirmarEntrada, sesion: SesionActual):
        try:
            return servicio.confirmar(entrada.codigo, sesion.actor)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/parametros", dependencies=[Depends(exigir_alguno(PERMISO_GESTIONAR, "parametros.gestionar"))])
    def ver_parametros():
        return servicio.parametros()

    @app.put("/parametros", dependencies=[Depends(exigir_permiso("parametros.gestionar"))])
    def guardar_parametros(entrada: ParametrosEntrada, sesion: SesionActual):
        try:
            return servicio.cambiar_parametros(entrada.model_dump(), sesion.actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    return app
