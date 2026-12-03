"""Lo invertido en cada equipo (talleres, repuestos y tiempo propio) y los que conviene evaluar reemplazar."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, replace
from datetime import UTC, datetime
from typing import Any

from ..domain.costos import ParametrosCostos, conviene_evaluar, porcentaje_del_valor
from ..domain.modelos import Activo, EstadoActivo, Reparacion
from ..domain.preventivo import MantenimientoHecho
from ..domain.puertos import RepositorioCostos
from .preventivo import GestionarPreventivo
from .servicios import fecha_local


def _ahora() -> datetime:
    return datetime.now(UTC)


class CostosDeEquipos:
    def __init__(self, repo: RepositorioCostos, preventivo: GestionarPreventivo,
                 reloj: Callable[[], datetime] = _ahora) -> None:
        self.repo = repo
        self.preventivo = preventivo
        self.activos = preventivo.activos
        self._reloj = reloj

    # --- Parámetros ------------------------------------------------------
    def parametros(self) -> ParametrosCostos:
        return self.repo.parametros.get("costos") or ParametrosCostos()

    def guardar_parametros(self, costo_hora: float | None, aviso_reemplazo: bool, porcentaje_reemplazo: int,
                           actor: str) -> ParametrosCostos:
        nuevos = replace(self.parametros(), costo_hora=costo_hora or None, aviso_reemplazo=aviso_reemplazo,
                         porcentaje_reemplazo=porcentaje_reemplazo, actualizado_por=actor,
                         actualizado_en=self._reloj())
        self.repo.parametros["costos"] = nuevos
        return nuevos

    def vista_parametros(self) -> dict[str, Any]:
        return asdict(self.parametros())

    # --- Cálculo ---------------------------------------------------------
    def _calcular(self, activo: Activo, reparaciones: Iterable[Reparacion], hechos: Iterable[MantenimientoHecho],
                  parametros: ParametrosCostos, detalle: bool) -> dict[str, Any]:
        reparaciones, hechos = list(reparaciones), list(hechos)
        taller = sum(r.costo or 0 for r in reparaciones)
        repuestos_taller = sum(x.costo or 0 for r in reparaciones for x in r.repuestos)
        repuestos_propios = sum(h.costo_repuestos for h in hechos)
        minutos = sum(h.minutos or 0 for h in hechos)
        costo_hora = parametros.costo_hora
        mano_de_obra = round(minutos / 60 * costo_hora, 2) if costo_hora else None
        total = round(taller + repuestos_taller + repuestos_propios + (mano_de_obra or 0), 2)
        porcentaje = porcentaje_del_valor(total, activo.valor)
        evaluar = conviene_evaluar(porcentaje, parametros)
        fila: dict[str, Any] = {
            "codigo": activo.codigo, "descripcion": activo.descripcion, "estado": activo.estado.value,
            "valor": activo.valor, "taller": taller, "reparaciones": len(reparaciones),
            "repuestos_taller": repuestos_taller, "repuestos_propios": repuestos_propios,
            "mantenimientos": len(hechos), "minutos": minutos,
            "sin_tiempo": sum(1 for h in hechos if h.minutos is None),
            "costo_hora": costo_hora, "mano_de_obra": mano_de_obra, "total": total,
            "porcentaje": porcentaje, "evaluar_reemplazo": evaluar,
            "aviso_activo": parametros.aviso_reemplazo, "porcentaje_aviso": parametros.porcentaje_reemplazo,
        }
        if detalle:
            fila["movimientos"], fila["por_anio"] = self._detalle(reparaciones, hechos, costo_hora)
        return fila

    @staticmethod
    def _detalle(reparaciones: list[Reparacion], hechos: list[MantenimientoHecho],
                 costo_hora: float | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Cada gasto con su fecha (talleres y mantenimientos) y el total de cada año."""
        lineas: list[dict[str, Any]] = []
        for r in reparaciones:
            repuestos = sum(x.costo or 0 for x in r.repuestos)
            lineas.append({
                "fecha": fecha_local(r.regreso_en or r.salida_en), "origen": "taller", "ott": r.ott,
                "que": f"Taller externo: {r.taller}", "detalle": r.trabajo_realizado or r.motivo,
                "minutos": None, "taller": r.costo, "repuestos": repuestos, "mano_de_obra": None,
                "total": (r.costo or 0) + repuestos, "en_taller": r.abierta,
            })
        for h in hechos:
            mano = round(h.minutos / 60 * costo_hora, 2) if costo_hora and h.minutos else None
            lineas.append({
                "fecha": h.fecha, "origen": "mantenimiento", "ott": "", "que": h.tarea_nombre,
                "detalle": h.hecho_por, "minutos": h.minutos, "taller": None, "repuestos": h.costo_repuestos,
                "mano_de_obra": mano, "total": h.costo_repuestos + (mano or 0), "en_taller": False,
            })
        lineas.sort(key=lambda x: x["fecha"], reverse=True)
        anios: dict[int, dict[str, Any]] = defaultdict(lambda: {"total": 0.0, "minutos": 0})
        for x in lineas:
            anios[x["fecha"].year]["total"] += x["total"]
            anios[x["fecha"].year]["minutos"] += x["minutos"] or 0
        por_anio = [{"anio": a, "total": round(v["total"], 2), "minutos": v["minutos"]}
                    for a, v in sorted(anios.items(), reverse=True)]
        return lineas, por_anio

    def de_equipo(self, codigo: str) -> dict[str, Any]:
        activo = self.activos.obtener(codigo)
        reparaciones = [r for r in self.activos.repo.reparaciones.values() if r.codigo == activo.codigo]
        hechos = [h for h in self.preventivo.repo.hechos.values() if h.codigo == activo.codigo]
        return self._calcular(activo, reparaciones, hechos, self.parametros(), detalle=True)

    def para_reemplazo(self) -> dict[str, Any]:
        """Los equipos en uso cuyo gasto ya pasó el porcentaje de su valor, y los que gastan sin valor cargado."""
        parametros = self.parametros()
        reparaciones: dict[str, list[Reparacion]] = defaultdict(list)
        for r in self.activos.repo.reparaciones.values():
            reparaciones[r.codigo].append(r)
        hechos: dict[str, list[MantenimientoHecho]] = defaultdict(list)
        for h in self.preventivo.repo.hechos.values():
            hechos[h.codigo].append(h)
        evaluar, sin_valor = [], []
        for activo in self.activos.repo.activos.values():
            if activo.estado is EstadoActivo.DE_BAJA:
                continue
            fila = self._calcular(activo, reparaciones[activo.codigo], hechos[activo.codigo], parametros, False)
            if fila["evaluar_reemplazo"]:
                evaluar.append(fila)
            elif fila["valor"] is None and fila["total"] > 0:
                sin_valor.append(fila)
        return {
            "aviso_activo": parametros.aviso_reemplazo, "porcentaje_aviso": parametros.porcentaje_reemplazo,
            "costo_hora": parametros.costo_hora,
            "equipos": sorted(evaluar, key=lambda f: -f["porcentaje"]),
            "sin_valor": sorted(sin_valor, key=lambda f: -f["total"]),
        }
