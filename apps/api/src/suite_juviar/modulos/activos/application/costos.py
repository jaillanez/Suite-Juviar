"""Lo invertido en cada equipo (talleres, repuestos y tiempo propio) y los que conviene evaluar reemplazar."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, replace
from datetime import UTC, date, datetime
from typing import Any

from ..domain.costos import ParametrosCostos, conviene_evaluar, porcentaje_del_valor
from ..domain.modelos import Activo, EstadoActivo, Reparacion
from ..domain.preventivo import MantenimientoHecho
from ..domain.puertos import RepositorioCostos
from .preventivo import GestionarPreventivo
from .servicios import SIN_CENTRO, fecha_local


def _ahora() -> datetime:
    return datetime.now(UTC)


class CostosDeEquipos:
    def __init__(self, repo: RepositorioCostos, preventivo: GestionarPreventivo,
                 reloj: Callable[[], datetime] = _ahora,
                 consumos_panol: Callable[[], list[dict[str, Any]]] = list) -> None:
        self.repo = repo
        # Vales del pañol entregados (lo devuelto ya descontado): suman a los repuestos del equipo.
        self._consumos_panol = consumos_panol
        self.preventivo = preventivo
        self.activos = preventivo.activos
        self._reloj = reloj

    # --- Parámetros ------------------------------------------------------
    def parametros(self) -> ParametrosCostos:
        return self.repo.parametros.get("costos") or ParametrosCostos()

    def guardar_parametros(self, costo_hora: float | None, aviso_reemplazo: bool, porcentaje_reemplazo: int,
                           actor: str, porcentaje_diferencia_oc: int | None = None) -> ParametrosCostos:
        actuales = self.parametros()
        nuevos = replace(actuales, costo_hora=costo_hora or None, aviso_reemplazo=aviso_reemplazo,
                         porcentaje_reemplazo=porcentaje_reemplazo, actualizado_por=actor,
                         actualizado_en=self._reloj(),
                         porcentaje_diferencia_oc=actuales.porcentaje_diferencia_oc
                         if porcentaje_diferencia_oc is None else porcentaje_diferencia_oc)
        self.repo.parametros["costos"] = nuevos
        return nuevos

    def vista_parametros(self) -> dict[str, Any]:
        return asdict(self.parametros())

    # --- Cálculo ---------------------------------------------------------
    def _panol(self) -> dict[str, list[dict[str, Any]]]:
        por_equipo: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for linea in self._consumos_panol():
            por_equipo[linea["codigo"]].append(linea)
        return por_equipo

    def _calcular(self, activo: Activo, reparaciones: Iterable[Reparacion], hechos: Iterable[MantenimientoHecho],
                  parametros: ParametrosCostos, detalle: bool, panol: Iterable[dict[str, Any]] = ()
                  ) -> dict[str, Any]:
        reparaciones, hechos, panol = list(reparaciones), list(hechos), list(panol)
        taller = sum(r.costo or 0 for r in reparaciones)
        repuestos_taller = sum(x.costo or 0 for r in reparaciones for x in r.repuestos)
        repuestos_propios = sum(h.costo_repuestos for h in hechos)
        repuestos_panol = round(sum(x["total"] for x in panol), 2)
        minutos = sum(h.minutos or 0 for h in hechos)
        costo_hora = parametros.costo_hora
        mano_de_obra = round(minutos / 60 * costo_hora, 2) if costo_hora else None
        total = round(taller + repuestos_taller + repuestos_propios + repuestos_panol + (mano_de_obra or 0), 2)
        porcentaje = porcentaje_del_valor(total, activo.valor)
        evaluar = conviene_evaluar(porcentaje, parametros)
        fila: dict[str, Any] = {
            "codigo": activo.codigo, "descripcion": activo.descripcion, "estado": activo.estado.value,
            "valor": activo.valor, "taller": taller, "reparaciones": len(reparaciones),
            "repuestos_taller": repuestos_taller, "repuestos_propios": repuestos_propios,
            "repuestos_panol": repuestos_panol, "vales_panol": len(panol),
            "mantenimientos": len(hechos), "minutos": minutos,
            "sin_tiempo": sum(1 for h in hechos if h.minutos is None),
            "costo_hora": costo_hora, "mano_de_obra": mano_de_obra, "total": total,
            "porcentaje": porcentaje, "evaluar_reemplazo": evaluar,
            "aviso_activo": parametros.aviso_reemplazo, "porcentaje_aviso": parametros.porcentaje_reemplazo,
        }
        if detalle:
            fila["movimientos"], fila["por_anio"] = self._detalle(reparaciones, hechos, costo_hora, panol)
        return fila

    @staticmethod
    def _detalle(reparaciones: list[Reparacion], hechos: list[MantenimientoHecho],
                 costo_hora: float | None, panol: Iterable[dict[str, Any]] = ()
                 ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Cada gasto con su fecha (talleres, mantenimientos y vales del pañol) y el total de cada año."""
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
        for x in panol:
            lineas.append({
                "fecha": x["fecha"], "origen": "panol", "ott": "",
                "que": f"Pañol: {x['vale']}" + (f" ({x['ot']})" if x["ot"] else ""), "detalle": x["detalle"],
                "minutos": None, "taller": None, "repuestos": x["total"], "mano_de_obra": None, "total": x["total"],
                "en_taller": False,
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
        return self._calcular(activo, reparaciones, hechos, self.parametros(), detalle=True,
                              panol=self._panol().get(activo.codigo, []))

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
        panol = self._panol()
        for activo in self.activos.repo.activos.values():
            if activo.estado is EstadoActivo.DE_BAJA:
                continue
            fila = self._calcular(activo, reparaciones[activo.codigo], hechos[activo.codigo], parametros, False,
                                  panol.get(activo.codigo, []))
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

    # --- Gastos por centro de costos ---------------------------------------
    def por_centro(self, desde: date, hasta: date, centro_costo: str | None = None) -> dict[str, Any]:
        """Lo gastado entre esas fechas (talleres, repuestos y tiempo propio), por equipo y con el total de
        cada centro de costos. `centro_costo`: el id, o «sin» para los equipos sin centro."""
        if desde > hasta:
            raise ValueError("La fecha «desde» no puede ser posterior a «hasta».")
        parametros = self.parametros()
        centros = {c.id: c for c in self.activos.repo.centros.values()}
        reparaciones: dict[str, list[Reparacion]] = defaultdict(list)
        for r in self.activos.repo.reparaciones.values():
            reparaciones[r.codigo].append(r)
        hechos: dict[str, list[MantenimientoHecho]] = defaultdict(list)
        for h in self.preventivo.repo.hechos.values():
            hechos[h.codigo].append(h)
        equipos: list[dict[str, Any]] = []
        totales: dict[str, dict[str, Any]] = {}
        panol = self._panol()
        for activo in self.activos.repo.activos.values():
            centro_id = activo.centro_costo_id if activo.centro_costo_id in centros else ""
            if centro_costo and centro_id != ("" if centro_costo == SIN_CENTRO else centro_costo):
                continue
            lineas, _ = self._detalle(reparaciones[activo.codigo], hechos[activo.codigo], parametros.costo_hora,
                                      panol.get(activo.codigo, []))
            lineas = [x for x in lineas if desde <= x["fecha"] <= hasta]
            if not lineas:
                continue
            fila = {
                "codigo": activo.codigo, "descripcion": activo.descripcion, "estado": activo.estado.value,
                "centro_costo_id": centro_id, "centro_costo": centros[centro_id].texto if centro_id else "",
                "taller": round(sum(x["taller"] or 0 for x in lineas), 2),
                "repuestos": round(sum(x["repuestos"] or 0 for x in lineas), 2),
                "minutos": sum(x["minutos"] or 0 for x in lineas),
                "mano_de_obra": round(sum(x["mano_de_obra"] or 0 for x in lineas), 2),
                "total": round(sum(x["total"] for x in lineas), 2), "trabajos": len(lineas),
            }
            equipos.append(fila)
            total = totales.setdefault(centro_id, {
                "centro_costo_id": centro_id, "centro_costo": fila["centro_costo"] or "Sin centro de costos",
                "codigo": centros[centro_id].codigo if centro_id else "",
                "activo": centros[centro_id].activo if centro_id else True,
                "equipos": 0, "taller": 0.0, "repuestos": 0.0, "minutos": 0, "mano_de_obra": 0.0, "total": 0.0})
            total["equipos"] += 1
            for clave in ("taller", "repuestos", "minutos", "mano_de_obra", "total"):
                total[clave] = round(total[clave] + fila[clave], 2)
        return {
            "desde": desde, "hasta": hasta, "costo_hora": parametros.costo_hora,
            "centros": sorted(totales.values(), key=lambda t: (not t["codigo"], t["codigo"].casefold())),
            "equipos": sorted(equipos, key=lambda f: (f["centro_costo"] == "", f["centro_costo"].casefold(),
                                                      -f["total"])),
            "total": round(sum(t["total"] for t in totales.values()), 2),
        }
