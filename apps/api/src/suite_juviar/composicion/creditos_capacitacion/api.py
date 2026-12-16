"""HTTP de las propuestas de horas a favor.

Gestión → Turnos y permisos → Banco de horas → «Propuestas de capacitación» (RRHH) y
Parámetros → «Horas por capacitación».
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from suite_juviar.plataforma.identidad.api.dependencias import (
    SesionActual,
    exigir_alguno,
    exigir_permiso,
)

from .excel import propuestas_xlsx
from .servicio import LOTE_MAXIMO, CreditosCapacitacion

BANCO = "turnos.banco.gestionar"
PARAMETROS = "parametros.gestionar"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ParametrosEntrada(BaseModel):
    activo: bool | None = None
    temas_excluidos: list[str] | None = Field(default=None, max_length=500)
    redondeo_minutos: int | None = None
    redondeo_modo: str | None = Field(default=None, max_length=20)
    minimo_minutos: int | None = None
    multiplicador: float | None = None
    tope_horas_dia: float | None = None
    dia_sin_turno_es_franco: bool | None = None
    feriados_activo: bool | None = None
    feriados: list[date] | None = Field(default=None, max_length=60)
    cosecha_desde: str | None = Field(default=None, max_length=5)
    cosecha_hasta: str | None = Field(default=None, max_length=5)
    multiplicador_feriado: float | None = None


class IdsEntrada(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=LOTE_MAXIMO)


class RechazoEntrada(IdsEntrada):
    motivo: str = Field(min_length=1, max_length=300)


def crear_router(servicio: CreditosCapacitacion) -> APIRouter:
    app = APIRouter()
    banco = [Depends(exigir_permiso(BANCO))]

    def hacer[T](accion: Callable[[], T]) -> T:
        try:
            return accion()
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    def rango(desde: date | None, hasta: date | None) -> tuple[date, date]:
        # Fechas nunca vacías: del 1.º del mes a hoy.
        hoy = servicio.hoy()
        return desde or hoy.replace(day=1), hasta or hoy

    @app.get("/parametros", dependencies=[Depends(exigir_alguno(BANCO, PARAMETROS))])
    def ver_parametros():
        return servicio.vista_parametros()

    @app.put("/parametros", dependencies=[Depends(exigir_permiso(PARAMETROS))])
    def guardar_parametros(entrada: ParametrosEntrada, sesion: SesionActual):
        cambios = {k: v for k, v in entrada.model_dump(exclude_unset=True).items()
                   if v is not None or k == "tope_horas_dia"}
        return hacer(lambda: servicio.guardar_parametros(cambios, sesion.actor))

    @app.post("/recalcular", dependencies=banco)
    def recalcular(desde: date | None = None, hasta: date | None = None):
        """Busca en el reloj las horas a favor del período (no duplica: actualiza las pendientes)."""
        inicio, fin = rango(desde, hasta)
        return hacer(lambda: servicio.recalcular(inicio, fin))

    @app.get("/propuestas", dependencies=banco)
    def propuestas(desde: date | None = None, hasta: date | None = None, empresa: str | None = None,
                   estado: str | None = None, origen: str | None = None):
        inicio, fin = rango(desde, hasta)
        return hacer(lambda: servicio.listar(inicio, fin, empresa=empresa or None, estado=estado or None,
                                             origen=origen or None))

    @app.get("/propuestas/excel", dependencies=banco)
    def propuestas_excel(sesion: SesionActual, desde: date | None = None, hasta: date | None = None,
                         empresa: str | None = None, estado: str | None = None, origen: str | None = None):
        inicio, fin = rango(desde, hasta)
        filas = hacer(lambda: servicio.listar(inicio, fin, empresa=empresa or None, estado=estado or None,
                                              origen=origen or None))
        return Response(propuestas_xlsx(filas, inicio, fin, sesion.actor), media_type=XLSX,
                        headers={"Content-Disposition":
                                 f'attachment; filename="propuestas-horas-{inicio}-{fin}.xlsx"'})

    @app.post("/propuestas/aprobar", dependencies=banco)
    def aprobar(entrada: IdsEntrada, sesion: SesionActual):
        return hacer(lambda: servicio.aprobar(entrada.ids, sesion.actor))

    @app.post("/propuestas/rechazar", dependencies=banco)
    def rechazar(entrada: RechazoEntrada, sesion: SesionActual):
        return hacer(lambda: servicio.rechazar(entrada.ids, entrada.motivo, sesion.actor))

    @app.post("/propuestas/{propuesta_id}/reabrir", dependencies=banco)
    def reabrir(propuesta_id: str, sesion: SesionActual):
        return hacer(lambda: servicio.reabrir(propuesta_id, sesion.actor))

    return app
