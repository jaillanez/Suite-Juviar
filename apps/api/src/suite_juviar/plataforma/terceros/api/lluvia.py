"""Día de lluvia y respuestas de los productores (infra/051).

«Día de lluvia» (perfil Bodega, como el resto de los turnos de cosecha): los turnos de un día
pasan a los días siguientes sin pasarse de la capacidad de ninguno. Gestión arma el reparto
(``domain/lluvia.py``, con pruebas), lo muestra antes de confirmar y la base lo comprueba al
guardarlo. Se puede deshacer la última reprogramación mientras no haya llegado ningún camión.

Cada productor afectado recibe un WhatsApp con «Confirmo» / «No puedo» (también al cerrar la
cosecha orgánica). Los que no pueden y los turnos que no entraron en ningún día quedan en
«Para reasignar» hasta que la bodega los resuelve.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..domain.lluvia import (
    DIAS_DEFECTO,
    DIAS_MAXIMOS,
    ESTRATEGIA_DEFECTO,
    TurnoLluvia,
    dias_siguientes,
    reubicar,
)
from .ofertas_uva import NOMBRES, dia_largo, hoy
from .tablero_fila import GestionaTurnos, _escribir, _leer, _sede_valida, sedes

router = APIRouter(prefix="/turnos-bodega", tags=["turnos de cosecha"])

ESTRATEGIA_EN_PALABRAS = {
    "repartir": "Repartir en los próximos días con cupo",
    "siguiente_dia": "Correr todo al día siguiente hábil con cupo",
}


# --- Parámetros -----------------------------------------------------------------------------


def _parametro(sede: str) -> dict[str, Any]:
    filas = _leer("SELECT * FROM fila.parametro_lluvia WHERE sede = %(sede)s", {"sede": sede})
    if filas:
        return filas[0]
    return {"sede": sede, "estrategia": ESTRATEGIA_DEFECTO, "dias_maximos": DIAS_DEFECTO,
            "actualizado_por": None, "actualizado_en": None}


@router.get("/lluvia/parametros")
def parametros(_: GestionaTurnos):
    lista = sedes()
    guardados = {p["sede"]: p for p in _leer(
        "SELECT * FROM fila.parametro_lluvia WHERE sede = ANY(%(sedes)s)", {"sedes": lista})}
    return {"estrategias": ESTRATEGIA_EN_PALABRAS, "sedes": [{
        "sede": s, "nombre": NOMBRES.get(s, s),
        **(guardados.get(s) or {"estrategia": ESTRATEGIA_DEFECTO, "dias_maximos": DIAS_DEFECTO,
                                "actualizado_por": None, "actualizado_en": None}),
    } for s in lista]}


class ParametroEntrada(BaseModel):
    estrategia: Literal["repartir", "siguiente_dia"]
    dias_maximos: int = Field(ge=1, le=DIAS_MAXIMOS)


@router.put("/lluvia/parametros/{sede}")
def guardar_parametros(sede: str, entrada: ParametroEntrada, sesion: GestionaTurnos):
    _sede_valida(sede)
    return _escribir(
        "SELECT * FROM fila.fijar_parametro_lluvia(%(sede)s, %(e)s, %(d)s, %(actor)s)",
        {"sede": sede, "e": entrada.estrategia, "d": entrada.dias_maximos, "actor": sesion.actor})


# --- Reparto --------------------------------------------------------------------------------


class LluviaEntrada(BaseModel):
    sede: str
    fecha: date


def _capacidades(sede: str, dias: list[date]) -> dict[date, int | None]:
    filas = _leer("SELECT fecha, kg_dia FROM fila.capacidad WHERE sede = %(sede)s", {"sede": sede})
    defecto = next((int(c["kg_dia"]) for c in filas if c["fecha"] is None), None)
    propias = {c["fecha"]: int(c["kg_dia"]) for c in filas if c["fecha"] is not None}
    return {d: propias.get(d, defecto) for d in dias}


def _reservado(sede: str, dias: list[date]) -> dict[date, int]:
    filas = _leer(
        """SELECT fecha, sum(camiones::bigint * kg_por_camion) AS kg FROM fila.turno
            WHERE sede = %(sede)s AND estado = 'activo' AND fecha = ANY(%(dias)s) GROUP BY fecha""",
        {"sede": sede, "dias": dias})
    return {f["fecha"]: int(f["kg"]) for f in filas}


def armar_plan(turnos: list[dict[str, Any]], capacidad: dict[date, int | None], reservado: dict[date, int],
               fecha: date, estrategia: str, dias_maximos: int) -> dict[str, Any]:
    """Lo que muestra la vista previa (sin base: se prueba suelto). ``turnos`` son los del día de
    lluvia en el orden en que se anotaron; los que ya tienen camiones descargados no se mueven."""
    dias = dias_siguientes(fecha, dias_maximos)
    movibles = [t for t in turnos if t["camiones_usados"] == 0]
    libre = {d: (None if capacidad.get(d) is None else capacidad[d] - reservado.get(d, 0)) for d in dias}
    movimientos = reubicar(
        [TurnoLluvia(t["id"], t["clientecuit"], t["productor"], t["camiones"] * t["kg_por_camion"],
                     t["organica"]) for t in movibles],
        libre, fecha, estrategia, dias_maximos)
    datos = {t["id"]: t for t in movibles}
    filas = [{
        "turno_id": m.turno.id, "cuit": m.turno.clientecuit, "productor": m.turno.productor,
        "camiones": datos[m.turno.id]["camiones"], "kg": m.turno.kg, "organica": m.turno.organica,
        "fecha_nueva": m.fecha, "dia_nuevo": dia_largo(m.fecha) if m.fecha else None,
    } for m in movimientos]
    por_dia = []
    for d in dias:
        movidos = sum(f["kg"] for f in filas if f["fecha_nueva"] == d)
        por_dia.append({"fecha": d, "dia": dia_largo(d), "capacidad_kg": capacidad.get(d),
                        "reservado_kg": reservado.get(d, 0), "movidos_kg": movidos,
                        "libre_despues_kg": None if libre[d] is None else libre[d] - movidos})
    return {
        "fecha": fecha, "dia": dia_largo(fecha), "estrategia": estrategia, "dias_maximos": dias_maximos,
        "turnos": filas, "dias": por_dia,
        "sin_lugar": sum(f["fecha_nueva"] is None for f in filas),
        "quedan": [{"turno_id": t["id"], "productor": t["productor"], "camiones": t["camiones"],
                    "camiones_usados": t["camiones_usados"]} for t in turnos if t["camiones_usados"] > 0],
    }


def _plan(entrada: LluviaEntrada) -> dict[str, Any]:
    _sede_valida(entrada.sede)
    if entrada.fecha < hoy():
        raise HTTPException(422, "El día de lluvia tiene que ser de hoy en adelante.")
    p = _parametro(entrada.sede)
    turnos = _leer(
        """SELECT t.id, t.clientecuit, COALESCE(p.razonsocial, t.clientecuit) AS productor, t.camiones,
                  t.camiones_usados, t.kg_por_camion, t.declara_organica AS organica
             FROM fila.turno t LEFT JOIN fila.productor p ON p.clientecuit = t.clientecuit
            WHERE t.sede = %(sede)s AND t.fecha = %(fecha)s AND t.estado = 'activo'
            ORDER BY t.creado_en, t.id""",
        {"sede": entrada.sede, "fecha": entrada.fecha})
    dias = dias_siguientes(entrada.fecha, p["dias_maximos"])
    capacidad = _capacidades(entrada.sede, dias)
    if all(v is None for v in capacidad.values()):
        raise HTTPException(409, "La bodega todavía no definió la capacidad diaria (Calendario → «Cambiar»).")
    return armar_plan(turnos, capacidad, _reservado(entrada.sede, dias), entrada.fecha,
                      p["estrategia"], p["dias_maximos"])


@router.post("/lluvia/vista-previa")
def vista_previa(entrada: LluviaEntrada, _: GestionaTurnos):
    return _plan(entrada)


@router.post("/lluvia")
def reprogramar(entrada: LluviaEntrada, sesion: GestionaTurnos):
    plan = _plan(entrada)
    if not plan["turnos"]:
        raise HTTPException(409, "Ese día no tiene turnos para mover.")
    fila = _escribir(
        """SELECT id FROM fila.reprogramar_lluvia(%(sede)s, %(fecha)s, %(turnos)s::bigint[],
               %(fechas)s::date[], %(actor)s)""",
        {"sede": entrada.sede, "fecha": entrada.fecha, "turnos": [t["turno_id"] for t in plan["turnos"]],
         "fechas": [t["fecha_nueva"] for t in plan["turnos"]], "actor": sesion.actor})
    return {"id": fila.get("id"), "movidos": len(plan["turnos"]) - plan["sin_lugar"], "sin_lugar": plan["sin_lugar"]}


@router.get("/lluvia/historial")
def historial(_: GestionaTurnos, sede: str):
    _sede_valida(sede)
    filas = _leer(
        """SELECT r.id, r.fecha, r.estrategia, r.creada_por, r.creada_en, r.deshecha_por, r.deshecha_en,
                  count(rt.turno_id) AS turnos,
                  count(rt.turno_id) FILTER (WHERE rt.fecha_nueva IS NULL) AS sin_lugar,
                  COALESCE(bool_or(t.camiones_usados > 0) FILTER (WHERE rt.fecha_nueva IS NOT NULL), false)
                      AS llegaron_camiones
             FROM fila.reprogramacion r
             LEFT JOIN fila.reprogramacion_turno rt ON rt.reprogramacion_id = r.id
             LEFT JOIN fila.turno t ON t.id = rt.turno_id
            WHERE r.sede = %(sede)s
            GROUP BY r.id ORDER BY r.id DESC LIMIT 10""",
        {"sede": sede})
    ultima = next((f["id"] for f in filas if f["deshecha_en"] is None), None)
    for f in filas:
        motivo = None
        if f["deshecha_en"] is not None:
            motivo = "Ya se deshizo."
        elif f["id"] != ultima:
            motivo = "Sólo se puede deshacer la última."
        elif f["fecha"] < hoy():
            motivo = "El día de lluvia ya pasó."
        elif f["llegaron_camiones"]:
            motivo = "Ya llegaron camiones de un turno movido."
        f["se_puede_deshacer"], f["por_que_no"] = motivo is None, motivo
        f["dia"] = dia_largo(f["fecha"])
    return filas


@router.post("/lluvia/{reprogramacion_id}/deshacer")
def deshacer(reprogramacion_id: int, sesion: GestionaTurnos, sede: str):
    _sede_valida(sede)
    if not _leer("SELECT 1 FROM fila.reprogramacion WHERE id = %(id)s AND sede = %(sede)s",
                 {"id": reprogramacion_id, "sede": sede}):
        raise HTTPException(404, "Esa reprogramación no es de esta bodega.")
    return _escribir("SELECT id, deshecha_en FROM fila.deshacer_lluvia(%(id)s, %(actor)s)",
                     {"id": reprogramacion_id, "actor": sesion.actor})


# --- Respuestas de los productores ----------------------------------------------------------

ESTADOS_CONFIRMACION = {
    "pendiente": "Sin respuesta", "confirmado": "Confirmó", "no_puede": "No puede",
    "sin_lugar": "Sin lugar", "anulada": "Anulada",
}
MOTIVOS = {"lluvia": "Lluvia", "cierre_organica": "Cierre de la orgánica"}


@router.get("/confirmaciones")
def confirmaciones(_: GestionaTurnos, sede: str, vista: Literal["reasignar", "todas"] = "reasignar",
                   desde: date | None = None):
    """«Para reasignar»: los que no pueden y los turnos sin lugar que la bodega todavía no
    resolvió. «Todas»: las de los últimos días (desde la fecha elegida; por defecto, 14 días)."""
    _sede_valida(sede)
    filtro = ("c.estado IN ('no_puede', 'sin_lugar') AND c.resuelta_en IS NULL" if vista == "reasignar"
              else "c.creado_en >= %(desde)s")
    filas = _leer(
        f"""SELECT c.id, c.clientecuit, COALESCE(p.razonsocial, c.clientecuit) AS productor, c.motivo,
                   c.detalle, c.estado, c.respondido_por, c.respondido_en, c.resuelta_por, c.resuelta_en,
                   c.creado_en, c.turnos,
                   (SELECT count(*) FROM fila.aviso_productor a WHERE a.confirmacion_id = c.id
                      AND a.enviado_en IS NOT NULL) AS avisos_enviados,
                   (SELECT count(*) FROM fila.aviso_productor a WHERE a.confirmacion_id = c.id) AS avisos,
                   (SELECT json_agg(json_build_object('id', t.id, 'fecha', t.fecha, 'camiones', t.camiones,
                                                      'estado', t.estado) ORDER BY t.fecha)
                      FROM fila.turno t WHERE t.id = ANY(c.turnos)) AS detalle_turnos
              FROM fila.confirmacion c LEFT JOIN fila.productor p ON p.clientecuit = c.clientecuit
             WHERE c.sede = %(sede)s AND {filtro}
             ORDER BY c.creado_en DESC, c.id DESC LIMIT 200""",
        {"sede": sede, "desde": desde or (hoy() - timedelta(days=14))})
    for f in filas:
        f["estado_texto"] = ESTADOS_CONFIRMACION.get(f["estado"], f["estado"])
        f["motivo_texto"] = MOTIVOS.get(f["motivo"], f["motivo"])
        f["turnos"] = f.pop("detalle_turnos") or []
    resumen = _leer(
        """SELECT estado, count(*) AS n FROM fila.confirmacion
            WHERE sede = %(sede)s AND creado_en >= %(desde)s GROUP BY estado""",
        {"sede": sede, "desde": desde or (hoy() - timedelta(days=14))})
    return {"confirmaciones": filas, "resumen": {r["estado"]: r["n"] for r in resumen}}


@router.post("/confirmaciones/{confirmacion_id}/resuelta")
def resuelta(confirmacion_id: int, sesion: GestionaTurnos, sede: str):
    _sede_valida(sede)
    if not _leer("SELECT 1 FROM fila.confirmacion WHERE id = %(id)s AND sede = %(sede)s",
                 {"id": confirmacion_id, "sede": sede}):
        raise HTTPException(404, "Esa respuesta no es de esta bodega.")
    return _escribir("SELECT id, resuelta_en FROM fila.resolver_confirmacion(%(id)s, %(actor)s)",
                     {"id": confirmacion_id, "actor": sesion.actor})
