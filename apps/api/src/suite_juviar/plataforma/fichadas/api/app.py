"""Gestión → Turnos y permisos → «Fichadas del reloj» y Parámetros → «Reloj y fichadas»."""

from __future__ import annotations

import binascii
from base64 import b64decode

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from suite_juviar.plataforma.exportar_csv import armar_csv
from suite_juviar.plataforma.hoja_segura import ExcelDemasiadoGrande
from suite_juviar.plataforma.identidad.api.dependencias import SesionActual, exigir_permiso

from ..application.importar import ImportarFichadas
from ..infrastructure.hoja import TOPE_ARCHIVO, leer_filas

PERMISO_IMPORTAR = "turnos.fichadas.importar"


class ArchivoEntrada(BaseModel):
    empresa: str = Field(min_length=1, max_length=20)
    nombre_archivo: str = Field(min_length=1, max_length=200)
    contenido_base64: str = Field(min_length=1, max_length=TOPE_ARCHIVO * 4 // 3 + 16)


class ParametrosEntrada(BaseModel):
    columnas: dict[str, list[str]]
    palabras_entrada: list[str] = Field(default_factory=list, max_length=30)
    palabras_salida: list[str] = Field(default_factory=list, max_length=30)
    sin_tipo: str = Field(default="alternar", max_length=30)
    orden_fecha: str = Field(default="dia_mes", max_length=30)


def crear_router(servicio: ImportarFichadas) -> APIRouter:
    app = APIRouter()
    importar = exigir_permiso(PERMISO_IMPORTAR)

    @app.get("/estado", dependencies=[Depends(importar)])
    def estado():
        return servicio.estado()

    @app.get("/importaciones", dependencies=[Depends(importar)])
    def importaciones(empresa: str | None = None):
        return servicio.historial(empresa or None)

    @app.get("/importaciones/{identificador}", dependencies=[Depends(importar)])
    def detalle(identificador: str):
        try:
            return servicio.detalle(identificador)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/importaciones/{identificador}/problemas.csv", dependencies=[Depends(importar)])
    def problemas_csv(identificador: str):
        """Las filas que no entraron (sin identificar o con errores), para revisarlas en Excel."""
        try:
            registro = servicio.detalle(identificador)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        filas = [(f["fila"], "No se encontró la persona en el padrón", f.get("legajo", ""), f.get("dni", ""),
                  f.get("cuil", ""), f.get("nombre", ""), f.get("momento", ""))
                 for f in registro.get("detalle_sin_identificar", [])]  # type: ignore[union-attr]
        filas += [(f["fila"], f["motivo"], "", "", "", "", "")
                  for f in registro.get("detalle_invalidas", [])]  # type: ignore[union-attr]
        contenido = armar_csv(("Fila del Excel", "Problema", "Legajo", "DNI", "CUIL", "Nombre", "Fecha y hora"),
                              sorted(filas, key=lambda f: int(f[0])))
        return Response(contenido, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="fichadas-con-problemas-'
                                                        f'{registro["empresa"]}.csv"'})

    @app.post("/importar", dependencies=[Depends(importar)])
    def subir(entrada: ArchivoEntrada, sesion: SesionActual):
        try:
            contenido = b64decode(entrada.contenido_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(400, "El archivo llegó dañado. Probá subirlo de nuevo.") from exc
        try:
            filas = leer_filas(entrada.nombre_archivo, contenido)
        except ExcelDemasiadoGrande as exc:
            raise HTTPException(413, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        try:
            return servicio.importar(entrada.empresa, entrada.nombre_archivo, filas, sesion.actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/parametros", dependencies=[Depends(importar)])
    def ver_parametros():
        return servicio.parametros()

    @app.put("/parametros", dependencies=[Depends(exigir_permiso("parametros.gestionar"))])
    def guardar_parametros(entrada: ParametrosEntrada, sesion: SesionActual):
        try:
            return servicio.cambiar_parametros(entrada.model_dump(), sesion.actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    return app
