"""HTTP de cambios de turno, banco de horas y permisos excepcionales."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, fields, is_dataclass
from datetime import date, time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from suite_juviar.plataforma.identidad.api.dependencias import (
    SesionActual,
    exigir_alguno,
    exigir_permiso,
)

from ..application.novedades import GestionarNovedades
from ..domain.novedades import DatosPersona, EstadoCambioTurno, FormaDevolucion
from ..infrastructure.excel import permisos_xlsx, saldos_xlsx
from .alcance import SectorSimulado, sector_de_sesion

LEER = "turnos.cronograma.leer"
PEDIR = "turnos.cambios.pedir"
APROBAR = "turnos.cambios.aprobar"
EXCEPCION = "turnos.cambios.excepcion"
BANCO = "turnos.banco.gestionar"
PERMISOS = "turnos.permisos.gestionar"
# Resolver un día ya pasado (regularización tardía) es de RRHH, como las imputaciones.
TARDIO = "turnos.imputacion.aprobar"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def alcance_sector(sesion, cabecera: str | None) -> str | None:
    """RRHH ve a todo el personal; cualquier otro perfil, sólo a su sector (o nada, si no se sabe)."""
    es_rrhh = any(sesion.puede(p) for p in (TARDIO, BANCO, PERMISOS))
    return None if es_rrhh else sector_de_sesion(sesion, cabecera)


class PedidoCambioEntrada(BaseModel):
    legajo: str = Field(min_length=1)
    fecha: date
    desde_original: time | None = None
    hasta_original: time | None = None
    desde_nuevo: time
    hasta_nuevo: time
    companero: str | None = None
    motivo: str = Field(min_length=1)
    excepcion_motivo: str | None = None


class ResolucionCambioEntrada(BaseModel):
    aprobar: bool
    motivo: str | None = None
    excepcion_motivo: str | None = None


class MotivoEntrada(BaseModel):
    motivo: str = Field(min_length=1)


class CreditoEntrada(BaseModel):
    legajo: str = Field(min_length=1)
    fecha: date
    horas: float = Field(gt=0)
    origen: str = Field(min_length=1)
    detalle: str = ""
    autorizado_por: str = Field(min_length=1)


class DebitoEntrada(BaseModel):
    legajo: str = Field(min_length=1)
    fecha: date
    horas: float = Field(gt=0)
    forma: FormaDevolucion
    detalle: str = ""
    autorizado_por: str = Field(min_length=1)


class PermisoEntrada(BaseModel):
    legajo: str = Field(min_length=1)
    fecha: date
    desde: time
    hasta: time
    horas: float | None = Field(default=None, gt=0)
    motivo: str = Field(min_length=1)
    detalle: str = ""
    autorizado_por: str = Field(min_length=1)
    con_goce: bool | None = None


class ParametrosEntrada(BaseModel):
    tope_cambios_mes: int = Field(ge=0, le=31)
    vencimiento_horas_dias: int | None = Field(default=None, ge=1, le=3650)
    motivos_permiso: list[str]
    origenes_credito: list[str]
    permiso_con_goce_por_defecto: bool


def plano(objeto: Any) -> dict:
    """La persona va en columnas sueltas (legajo, nombre, sector, empresa) para las tablas."""
    salida: dict[str, Any] = {}
    for campo in fields(objeto):
        valor = getattr(objeto, campo.name)
        if isinstance(valor, DatosPersona):
            prefijo = "" if campo.name == "persona" else f"{campo.name}_"
            salida.update({f"{prefijo}{k}": v for k, v in asdict(valor).items()})
        elif campo.name == "companero":
            salida.update({"companero_legajo": None, "companero_nombre": None, "companero_sector": None,
                           "companero_empresa": None})
        elif is_dataclass(valor):
            salida[campo.name] = asdict(valor)
        else:
            salida[campo.name] = valor
    return salida


def crear_router_novedades(servicio: GestionarNovedades) -> APIRouter:
    app = APIRouter()

    def hacer[T](accion: Callable[[], T]) -> T:
        try:
            return accion()
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    def rango(desde: date | None, hasta: date | None) -> tuple[date, date]:
        # Fechas nunca vacías: del 1.º del mes a hoy.
        hoy = servicio.hoy()
        return desde or hoy.replace(day=1), hasta or hoy

    alguno = exigir_alguno(LEER, BANCO, PERMISOS)

    # --- Parámetros y padrón ------------------------------------------------------------
    @app.get("/parametros-novedades", dependencies=[Depends(alguno)])
    def ver_parametros():
        return asdict(servicio.parametros())

    @app.put("/parametros-novedades", dependencies=[Depends(exigir_permiso("parametros.gestionar"))])
    def guardar_parametros(entrada: ParametrosEntrada, sesion: SesionActual):
        return asdict(hacer(lambda: servicio.guardar_parametros(
            entrada.tope_cambios_mes, entrada.vencimiento_horas_dias, entrada.motivos_permiso,
            entrada.origenes_credito, entrada.permiso_con_goce_por_defecto, sesion.actor)))

    # Para elegir el sector de cada usuario en Usuarios: la misma lista que los legajos.
    @app.get("/sectores", dependencies=[Depends(exigir_alguno(LEER, BANCO, PERMISOS, "identidad.usuarios.gestionar"))])
    def sectores():
        return servicio.sectores()

    @app.get("/personas/{legajo}", dependencies=[Depends(alguno)])
    def persona(legajo: str, sesion: SesionActual, sector_propio: SectorSimulado = None,
                fecha: date | None = None):
        datos = asdict(hacer(lambda: servicio.persona_en_alcance(legajo, alcance_sector(sesion, sector_propio))))
        plan = servicio.turnos.cronograma_del_dia(datos["legajo"], fecha) if fecha else None
        cambios = servicio.cambios_del_mes(datos["legajo"], fecha) if fecha else 0
        return {**datos, "turno_desde": plan.desde if plan else None, "turno_hasta": plan.hasta if plan else None,
                "cambios_del_mes": cambios, "tope_cambios_mes": servicio.parametros().tope_cambios_mes}

    # --- Cambios de turno ---------------------------------------------------------------
    @app.get("/cambios-turno", dependencies=[Depends(exigir_permiso(LEER))])
    def listar_cambios(sesion: SesionActual, sector_propio: SectorSimulado = None, desde: date | None = None,
                       hasta: date | None = None, sector: str | None = None, empresa: str | None = None,
                       estado: EstadoCambioTurno | None = None, legajo: str | None = None):
        propio = alcance_sector(sesion, sector_propio)
        if propio:
            if sector and sector.casefold() != propio.casefold():
                raise HTTPException(403, "El supervisor sólo puede ver su sector.")
            sector = propio
        inicio, fin = (desde, hasta) if desde or hasta else (None, None)
        return [plano(c) for c in servicio.listar_cambios(
            desde=inicio, hasta=fin, sector=sector, empresa=empresa, estado=estado, legajo=legajo)]

    @app.post("/cambios-turno", dependencies=[Depends(exigir_permiso(PEDIR))])
    def pedir_cambio(entrada: PedidoCambioEntrada, sesion: SesionActual, sector_propio: SectorSimulado = None):
        return plano(hacer(lambda: servicio.pedir_cambio(
            entrada.legajo, entrada.fecha, entrada.desde_nuevo, entrada.hasta_nuevo, entrada.motivo, sesion.actor,
            desde_original=entrada.desde_original, hasta_original=entrada.hasta_original,
            companero=entrada.companero, excepcion_motivo=entrada.excepcion_motivo,
            puede_exceptuar=sesion.puede(EXCEPCION), sector=alcance_sector(sesion, sector_propio))))

    @app.post("/cambios-turno/{cambio_id}/resolver", dependencies=[Depends(exigir_permiso(APROBAR))])
    def resolver_cambio(cambio_id: str, entrada: ResolucionCambioEntrada, sesion: SesionActual,
                        sector_propio: SectorSimulado = None):
        return plano(hacer(lambda: servicio.resolver_cambio(
            cambio_id, entrada.aprobar, sesion.actor, entrada.motivo, excepcion_motivo=entrada.excepcion_motivo,
            puede_exceptuar=sesion.puede(EXCEPCION), puede_tardio=sesion.puede(TARDIO),
            sector=alcance_sector(sesion, sector_propio))))

    @app.post("/cambios-turno/{cambio_id}/anular", dependencies=[Depends(exigir_alguno(PEDIR, APROBAR))])
    def anular_cambio(cambio_id: str, entrada: MotivoEntrada, sesion: SesionActual,
                      sector_propio: SectorSimulado = None):
        return plano(hacer(lambda: servicio.anular_cambio(
            cambio_id, sesion.actor, entrada.motivo, puede_tardio=sesion.puede(TARDIO),
            sector=alcance_sector(sesion, sector_propio))))

    # --- Banco de horas -----------------------------------------------------------------
    banco = [Depends(exigir_permiso(BANCO))]

    @app.get("/banco-horas/saldos", dependencies=banco)
    def saldos(sector: str | None = None, empresa: str | None = None):
        return [plano(s) for s in servicio.saldos(sector=sector, empresa=empresa)]

    @app.get("/banco-horas/saldos/excel", dependencies=banco)
    def saldos_excel(sesion: SesionActual, sector: str | None = None, empresa: str | None = None):
        return Response(saldos_xlsx(servicio.saldos(sector=sector, empresa=empresa), sesion.actor), media_type=XLSX,
                        headers={"Content-Disposition": f'attachment; filename="banco-de-horas-{servicio.hoy()}.xlsx"'})

    @app.get("/banco-horas/{legajo}", dependencies=banco)
    def historial(legajo: str):
        datos = hacer(lambda: servicio.historial_banco(legajo))
        return {"saldo": plano(datos["saldo"]), "movimientos": [plano(m) for m in datos["movimientos"]]}

    @app.post("/banco-horas/creditos", dependencies=banco)
    def acreditar(entrada: CreditoEntrada, sesion: SesionActual):
        return plano(hacer(lambda: servicio.acreditar(
            entrada.legajo, entrada.fecha, entrada.horas, entrada.origen, entrada.detalle,
            entrada.autorizado_por, sesion.actor)))

    @app.post("/banco-horas/devoluciones", dependencies=banco)
    def devolver(entrada: DebitoEntrada, sesion: SesionActual):
        return plano(hacer(lambda: servicio.devolver(
            entrada.legajo, entrada.fecha, entrada.horas, entrada.forma, entrada.detalle,
            entrada.autorizado_por, sesion.actor)))

    @app.post("/banco-horas/movimientos/{movimiento_id}/anular", dependencies=banco)
    def anular_movimiento(movimiento_id: str, entrada: MotivoEntrada, sesion: SesionActual):
        return plano(hacer(lambda: servicio.anular_movimiento(movimiento_id, sesion.actor, entrada.motivo)))

    # --- Permisos excepcionales ---------------------------------------------------------
    permisos = [Depends(exigir_permiso(PERMISOS))]

    @app.get("/permisos", dependencies=permisos)
    def listar_permisos(desde: date | None = None, hasta: date | None = None, sector: str | None = None,
                        empresa: str | None = None, motivo: str | None = None, legajo: str | None = None):
        inicio, fin = rango(desde, hasta)
        filas = hacer(lambda: servicio.listar_permisos(inicio, fin, sector=sector, empresa=empresa,
                                                       motivo=motivo, legajo=legajo))
        return [plano(p) for p in filas]

    @app.get("/permisos/excel", dependencies=permisos)
    def permisos_excel(sesion: SesionActual, desde: date | None = None, hasta: date | None = None,
                       sector: str | None = None, empresa: str | None = None, motivo: str | None = None):
        inicio, fin = rango(desde, hasta)
        filas = hacer(lambda: servicio.listar_permisos(inicio, fin, sector=sector, empresa=empresa, motivo=motivo))
        return Response(permisos_xlsx(filas, inicio, fin, sesion.actor), media_type=XLSX,
                        headers={"Content-Disposition": f'attachment; filename="permisos-{inicio}-{fin}.xlsx"'})

    @app.post("/permisos", dependencies=permisos)
    def registrar_permiso(entrada: PermisoEntrada, sesion: SesionActual):
        return plano(hacer(lambda: servicio.registrar_permiso(
            entrada.legajo, entrada.fecha, entrada.desde, entrada.hasta, entrada.motivo, entrada.detalle,
            entrada.autorizado_por, sesion.actor, horas=entrada.horas, con_goce=entrada.con_goce)))

    @app.post("/permisos/{permiso_id}/anular", dependencies=permisos)
    def anular_permiso(permiso_id: str, entrada: MotivoEntrada, sesion: SesionActual):
        return plano(hacer(lambda: servicio.anular_permiso(permiso_id, sesion.actor, entrada.motivo)))

    return app
