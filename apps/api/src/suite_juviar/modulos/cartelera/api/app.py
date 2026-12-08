"""Gestión → WhatsApp del personal → «Cartelera» y Parámetros → «Cartelera».

Permisos: ``rrhh.cartelera.publicar`` publica, reenvía y da de baja; ``rrhh.cartelera.ver`` ve los
avisos, cómo va cada persona y exporta. Los Parámetros piden ``parametros.gestionar``.
"""

from __future__ import annotations

import binascii
import logging
import threading
from base64 import b64decode
from datetime import date

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel, Field

from suite_juviar.plataforma.identidad.api.dependencias import (
    SesionActual,
    exigir_identidad_configurada,
    exigir_permiso,
)

from ..application.servicios import GestionarCartelera, iniciar

_registro = logging.getLogger(__name__)
PERMISO_PUBLICAR = "rrhh.cartelera.publicar"
PERMISO_VER = "rrhh.cartelera.ver"
# Base64 de un adjunto de 10 MB (lo más que acepta la DMZ); el tope de Parámetros se mira después.
MAXIMO_BASE64 = 14_000_000


class CriteriosEntrada(BaseModel):
    todos: bool = False
    empresas: list[str] = Field(default_factory=list, max_length=50)
    sectores: list[str] = Field(default_factory=list, max_length=200)
    puestos: list[str] = Field(default_factory=list, max_length=200)
    personas: list[str] = Field(default_factory=list, max_length=2000)


class AdjuntoEntrada(BaseModel):
    nombre: str = Field(min_length=1, max_length=200)
    contenido_base64: str = Field(min_length=1, max_length=MAXIMO_BASE64)


class AvisoEntrada(BaseModel):
    titulo: str = Field(min_length=3, max_length=120)
    texto: str = Field(min_length=1, max_length=4000)
    desde: date
    hasta: date
    pide_confirmacion: bool = True
    criterios: CriteriosEntrada
    adjunto: AdjuntoEntrada | None = None


class ParametrosEntrada(BaseModel):
    canal_preferido: str = Field(max_length=20)
    tope_whatsapp_hora: int
    tope_mail_hora: int
    adjunto_max_mb: int
    remitente: str = Field(max_length=60)
    dias_vigencia: int
    url_enlace: str = Field(max_length=200)


def crear_router(servicio: GestionarCartelera, entorno: str = "prueba", sincronizar_cada: int | None = None) -> APIRouter:
    exigir_identidad_configurada(entorno)
    if sincronizar_cada:
        iniciar(servicio, sincronizar_cada)
    app = APIRouter()
    publicar = [Depends(exigir_permiso(PERMISO_PUBLICAR))]
    ver = [Depends(exigir_permiso(PERMISO_VER))]

    def hacer(funcion):
        try:
            return funcion()
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc

    def despachar_aparte() -> None:
        """El envío (mails incluidos) sigue en segundo plano: la pantalla no espera."""
        def tarea() -> None:
            try:
                servicio.despachar()
            except Exception:  # noqa: BLE001 - lo retoma la sincronización
                _registro.exception("No se pudo mandar la cartelera.")
        threading.Thread(target=tarea, name="cartelera-envio", daemon=True).start()

    @app.get("/avisos", dependencies=ver)
    def listar(desde: date, hasta: date):
        return hacer(lambda: servicio.listar(desde, hasta))

    @app.get("/avisos/{aviso_id}", dependencies=ver)
    def detalle(aviso_id: str):
        return hacer(lambda: servicio.detalle(aviso_id))

    @app.get("/avisos/{aviso_id}/adjunto", dependencies=ver)
    def adjunto(aviso_id: str):
        contenido, tipo, _ = hacer(lambda: servicio.adjunto(aviso_id))
        return Response(contenido, media_type=tipo, headers={
            "Content-Disposition": "inline", "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox"})

    @app.get("/avisos/{aviso_id}/csv", dependencies=ver)
    def exportar(aviso_id: str):
        nombre, contenido = hacer(lambda: servicio.csv(aviso_id))
        return Response(contenido, media_type="text/csv; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="{nombre}"', "Cache-Control": "private, no-store"})

    @app.get("/opciones", dependencies=publicar)
    def opciones():
        return hacer(servicio.opciones)

    @app.get("/personas", dependencies=publicar)
    def personas(q: str = ""):
        return hacer(lambda: servicio.buscar_personas(q[:80]))

    @app.post("/vista-previa", dependencies=publicar)
    def vista_previa(entrada: CriteriosEntrada):
        return hacer(lambda: servicio.vista_previa(entrada.model_dump()))

    @app.post("/avisos", status_code=201, dependencies=publicar)
    def crear(entrada: AvisoEntrada, sesion: SesionActual):
        adjunto = None
        if entrada.adjunto is not None:
            try:
                adjunto = (entrada.adjunto.nombre, b64decode(entrada.adjunto.contenido_base64, validate=True))
            except (binascii.Error, ValueError) as exc:
                raise HTTPException(400, "El adjunto llegó dañado. Probá subirlo de nuevo.") from exc
        datos = entrada.model_dump(exclude={"adjunto"})
        aviso = hacer(lambda: servicio.publicar(datos, adjunto, sesion.actor))
        despachar_aparte()
        return aviso

    @app.post("/avisos/{aviso_id}/reenviar", dependencies=publicar)
    def reenviar(aviso_id: str, sesion: SesionActual):
        resultado = hacer(lambda: servicio.reenviar(aviso_id, sesion.actor))
        despachar_aparte()
        return resultado

    @app.post("/avisos/{aviso_id}/baja", dependencies=publicar)
    def dar_de_baja(aviso_id: str, sesion: SesionActual):
        try:
            return hacer(lambda: servicio.retirar(aviso_id, sesion.actor))
        except HTTPException:
            raise
        except Exception as exc:
            _registro.warning("No se pudo dar de baja el aviso.", exc_info=True)
            raise HTTPException(503, "No se pudo dar de baja en la base de la fila. Probá en un rato.") from exc

    @app.get("/parametros", dependencies=publicar)
    def ver_parametros():
        return servicio.parametros()

    @app.put("/parametros", dependencies=[Depends(exigir_permiso("parametros.gestionar"))])
    def guardar_parametros(entrada: ParametrosEntrada, sesion: SesionActual):
        return hacer(lambda: servicio.cambiar_parametros(entrada.model_dump(), sesion.actor))

    return app


def crear_app(servicio: GestionarCartelera, entorno: str = "prueba") -> FastAPI:
    app = FastAPI(title="Cartelera del personal")
    app.include_router(crear_router(servicio, entorno))
    return app
