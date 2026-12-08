from __future__ import annotations

import csv
import io
from dataclasses import asdict
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import Response

from suite_juviar.plataforma.identidad.api.dependencias import SesionActual, exigir_permiso
from suite_juviar.plataforma.presentacion import ocultar_marcas_prueba

from ..application.servicios import AnalizarEPP
from ..domain.modelos import (
    AGRUPACIONES,
    MARCA_SIMULADA,
    ComparacionInvalida,
    CostoAcumulado,
    ExportacionNoPermitida,
    FuenteSimuladaEnProduccion,
)
from ..domain.puertos import NombresEPP
from ..infrastructure.excel_informe import informe_xlsx
from ..infrastructure.simulados import NombresPorCodigo


def tabla_de_errores() -> list[tuple[type[BaseException], int]]:
    return [
        (ComparacionInvalida, 400),
        (ExportacionNoPermitida, 409),
        (FuenteSimuladaEnProduccion, 503),
    ]


def _pesos(valor: Decimal) -> float:
    return float(valor.quantize(Decimal("0.01")))


def _celda_csv(valor: object) -> object:
    """Un texto que empieza con = + - @ se abriría como fórmula en Excel: se lo marca como texto."""
    if not isinstance(valor, str):
        return valor
    limpio = valor.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    if limpio.lstrip(" \u00a0\ufeff")[:1] in ("=", "+", "-", "@"):
        return "'" + limpio
    return limpio


def _fila_costo(c: CostoAcumulado) -> dict[str, object]:
    return {"clave": c.clave, "nombre": c.nombre, "empresa": c.empresa, "entregas": c.entregas,
            "unidades": c.unidades, "costo": _pesos(c.costo), "unidades_sin_precio": c.unidades_sin_precio,
            "articulos_sin_precio": list(c.articulos_sin_precio), "completo": c.completo}


def crear_router(servicio: AnalizarEPP, entorno: str = "prueba", nombres: NombresEPP | None = None) -> APIRouter:
    nombres = nombres or NombresPorCodigo()
    if entorno.lower() == "produccion" and servicio.datos_simulados:
        raise FuenteSimuladaEnProduccion(
            "Analítica EPP no arranca en producción con fuentes simuladas."
        )
    app = APIRouter(dependencies=[Depends(exigir_permiso("epp.analitica.leer"))])

    @app.get("/")
    @app.get("/tablero")
    def pantalla(desde: date, hasta: date, sector: str | None = None, puesto: str | None = None,
                 elemento: str | None = None):
        metricas = servicio.metricas(desde, hasta)
        if elemento:
            metricas = [m for m in metricas if m.elemento_codigo == elemento]
        if sector:
            metricas = [m for m in metricas if m.sector == sector]
        if puesto:
            metricas = [m for m in metricas if m.puesto == puesto]
        costo = sum((m.costo for m in metricas), Decimal(0))
        sin_precio = sum(m.unidades_sin_precio for m in metricas)
        return {
            "metricas": [{**asdict(m), "costo": _pesos(m.costo)} for m in metricas],
            "fecha_corte": hasta.isoformat(),
            "desde": desde.isoformat(),
            "hasta": hasta.isoformat(),
            "datos_simulados": servicio.datos_simulados,
            "marca": None if ocultar_marcas_prueba() or not servicio.datos_simulados else MARCA_SIMULADA,
            "costo": _pesos(costo),
            "unidades_sin_precio": sin_precio,
            "articulos_sin_precio": sorted({m.item_codigo for m in metricas if m.unidades_sin_precio}),
            "costo_leyenda": (f"Sin contar {sin_precio} unidades sin precio" if sin_precio
                              else "Con el precio vigente el día de cada entrega"),
            "exportacion": {
                "habilitada": not servicio.datos_simulados,
                "motivo": "Hay entregas contra ítems SIM-*"
                if servicio.datos_simulados and not ocultar_marcas_prueba() else None,
            },
        }

    def _costos(desde: date, hasta: date, por: str, empresa: str | None) -> list[CostoAcumulado]:
        if hasta < desde:
            raise HTTPException(400, "La fecha hasta no puede ser anterior a la fecha desde.")
        try:
            return servicio.costos(desde, hasta, por, empresa or None)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/costos")
    def costos(desde: date, hasta: date, por: str = "persona", empresa: str | None = None):
        filas = _costos(desde, hasta, por, empresa)
        sin_precio = sorted({a for c in filas for a in c.articulos_sin_precio})
        return {
            "desde": desde.isoformat(), "hasta": hasta.isoformat(), "por": por, "empresa": empresa or None,
            "filas": [_fila_costo(c) for c in filas],
            "total": _pesos(sum((c.costo for c in filas), Decimal(0))),
            "unidades_sin_precio": sum(c.unidades_sin_precio for c in filas),
            "articulos_sin_precio": sin_precio,
            "datos_simulados": servicio.datos_simulados,
            "marca": None if ocultar_marcas_prueba() or not servicio.datos_simulados else MARCA_SIMULADA,
        }

    @app.get("/costos/exportar")
    def exportar_costos(desde: date, hasta: date, por: str = "persona", empresa: str | None = None) -> Response:
        filas = _costos(desde, hasta, por, empresa)
        salida = io.StringIO()
        escritor = csv.writer(salida, delimiter=";")
        titulo = AGRUPACIONES[por]
        escritor.writerow([titulo, "Código" if por != "centro_costos" else "", "Empresa", "Entregas", "Unidades",
                           "Costo ($)", "Unidades sin precio", "Artículos sin precio"])
        for c in filas:
            escritor.writerow([_celda_csv(v) for v in (
                c.nombre, c.clave if por != "centro_costos" else "", c.empresa, c.entregas, c.unidades,
                f"{c.costo:.2f}".replace(".", ","), c.unidades_sin_precio, ", ".join(c.articulos_sin_precio))])
        if servicio.datos_simulados and not ocultar_marcas_prueba():
            escritor.writerow([MARCA_SIMULADA])
        return Response(
            "\ufeff" + salida.getvalue(), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="costos-epp-{por}-{desde}-{hasta}.csv"'},
        )

    @app.get("/comparador")
    def comparador(item_a: str, item_b: str, desde: date, hasta: date):
        try:
            return servicio.comparar(item_a, item_b, desde, hasta)
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/exportar")
    def exportar(sesion: SesionActual, desde: date, hasta: date, elemento: str | None = None,
                 sector: str | None = None, puesto: str | None = None) -> Response:
        if hasta < desde:
            raise HTTPException(400, "La fecha hasta no puede ser anterior a la fecha desde.")
        try:
            datos = servicio.exportacion(desde, hasta, elemento or None, sector or None, puesto or None)
        except ExportacionNoPermitida as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return Response(
            informe_xlsx(datos, nombres, sesion.actor),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="epp-{desde}-{hasta}.xlsx"'},
        )

    return app


def crear_app(servicio: AnalizarEPP, entorno: str = "prueba", nombres: NombresEPP | None = None) -> FastAPI:
    app = FastAPI(title="Analítica EPP para Compras")
    app.include_router(crear_router(servicio, entorno, nombres))
    return app
