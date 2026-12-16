"""Día de lluvia, lluvia por zona, pedidos de los productores y sus respuestas (infra/051 y 059).

«Día de lluvia» (perfil Bodega, como el resto de los turnos de cosecha): los turnos de un día
pasan a los días siguientes sin pasarse de la capacidad de ninguno. Gestión arma el reparto
(``domain/lluvia.py``, con pruebas), lo muestra antes de confirmar y la base lo comprueba al
guardarlo. Se puede deshacer la última reprogramación mientras no haya llegado ningún camión.

Cada productor afectado recibe un WhatsApp con «Confirmo» / «No puedo» (también al cerrar la
cosecha orgánica). Los que no pueden y los turnos que no entraron en ningún día quedan en
«Para reasignar» hasta que la bodega los resuelve.

Lluvia por zona (infra/059): la bodega elige planta, día y zonas, y se mueven sólo los turnos de
los productores de esas zonas (la zona la pone la bodega a mano; la lista está en Parámetros).
El productor también puede pedir por el bot que le corran sus turnos: la base los pasa al primer
día con lugar y la bodega los ve en «Pedidos de productores», donde los puede volver a su día o
pasar a otro.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..domain.lluvia import (
    DIAS_DEFECTO,
    DIAS_MAXIMOS,
    ESTRATEGIA_DEFECTO,
    ZONAS_DEFECTO,
    TurnoLluvia,
    dias_siguientes,
    filtrar_por_zona,
    primer_dia_con_lugar,
    reubicar,
    zonas_limpias,
)
from .ofertas_uva import NOMBRES, dia_largo, hoy, temporada_de_oferta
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
    # Vacío: el día entero. Con zonas: sólo los productores de esas zonas (infra/059).
    zonas: list[Annotated[str, Field(min_length=2, max_length=40)]] = Field(default_factory=list, max_length=60)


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
               fecha: date, estrategia: str, dias_maximos: int, zonas: list[str] | None = None,
               zona_de: dict[str, str] | None = None) -> dict[str, Any]:
    """Lo que muestra la vista previa (sin base: se prueba suelto). ``turnos`` son los del día de
    lluvia en el orden en que se anotaron; los que ya tienen camiones descargados no se mueven.
    Con ``zonas``, sólo los de los productores de esas zonas (``zona_de``: la zona de cada CUIT)."""
    dias = dias_siguientes(fecha, dias_maximos)
    turnos, sin_zona = filtrar_por_zona(turnos, zona_de or {}, zonas or [])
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
        "zonas": list(zonas or []), "turnos": filas, "dias": por_dia,
        # Productores sin zona con turno ese día: con zonas elegidas no se mueven (hay que completarlos).
        "sin_zona": [{"cuit": c, "productor": p} for c, p in
                     dict.fromkeys((t["clientecuit"], t["productor"]) for t in sin_zona)],
        "sin_lugar": sum(f["fecha_nueva"] is None for f in filas),
        "quedan": [{"turno_id": t["id"], "productor": t["productor"], "camiones": t["camiones"],
                    "camiones_usados": t["camiones_usados"]} for t in turnos if t["camiones_usados"] > 0],
    }


def _zonas_elegidas(zonas: list[str]) -> list[str]:
    """Las zonas pedidas, escritas como en la lista de Parámetros (la base lo vuelve a comprobar)."""
    if not zonas:
        return []
    lista = {z.casefold(): z for z in _general()["zonas"]}
    elegidas = [lista.get(" ".join(z.split()).casefold()) for z in zonas_limpias(zonas)]
    if any(z is None for z in elegidas):
        raise HTTPException(422, "Hay una zona que no está en la lista de Parámetros.")
    return [z for z in elegidas if z]


def _plan(entrada: LluviaEntrada) -> dict[str, Any]:
    _sede_valida(entrada.sede)
    if entrada.fecha < hoy():
        raise HTTPException(422, "El día de lluvia tiene que ser de hoy en adelante.")
    zonas = _zonas_elegidas(entrada.zonas)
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
    zona_de = {z["clientecuit"]: z["zona"] for z in _leer(
        "SELECT clientecuit, zona FROM fila.zona_productor WHERE clientecuit = ANY(%(cuits)s)",
        {"cuits": list({t["clientecuit"] for t in turnos})})} if zonas else {}
    return armar_plan(turnos, capacidad, _reservado(entrada.sede, dias), entrada.fecha,
                      p["estrategia"], p["dias_maximos"], zonas, zona_de)


@router.post("/lluvia/vista-previa")
def vista_previa(entrada: LluviaEntrada, _: GestionaTurnos):
    return _plan(entrada)


@router.post("/lluvia")
def reprogramar(entrada: LluviaEntrada, sesion: GestionaTurnos):
    plan = _plan(entrada)
    if not plan["turnos"]:
        raise HTTPException(409, "Ese día no tiene turnos para mover" + (" en esas zonas." if plan["zonas"] else "."))
    datos = {"sede": entrada.sede, "fecha": entrada.fecha, "turnos": [t["turno_id"] for t in plan["turnos"]],
             "fechas": [t["fecha_nueva"] for t in plan["turnos"]], "actor": sesion.actor, "zonas": plan["zonas"]}
    if plan["zonas"]:
        fila = _escribir(
            """SELECT id FROM fila.reprogramar_lluvia_zona(%(sede)s, %(fecha)s, %(zonas)s::text[],
                   %(turnos)s::bigint[], %(fechas)s::date[], %(actor)s)""", datos)
    else:
        fila = _escribir(
            """SELECT id FROM fila.reprogramar_lluvia(%(sede)s, %(fecha)s, %(turnos)s::bigint[],
                   %(fechas)s::date[], %(actor)s)""", datos)
    return {"id": fila.get("id"), "movidos": len(plan["turnos"]) - plan["sin_lugar"], "sin_lugar": plan["sin_lugar"]}


@router.get("/lluvia/historial")
def historial(_: GestionaTurnos, sede: str):
    _sede_valida(sede)
    filas = _leer(
        """SELECT r.id, r.fecha, r.estrategia, r.origen, r.zonas, r.creada_por, r.creada_en, r.deshecha_por,
                  r.deshecha_en,
                  count(rt.turno_id) AS turnos,
                  count(rt.turno_id) FILTER (WHERE rt.fecha_nueva IS NULL) AS sin_lugar,
                  COALESCE(bool_or(t.camiones_usados > 0) FILTER (WHERE rt.fecha_nueva IS NOT NULL), false)
                      AS llegaron_camiones
             FROM fila.reprogramacion r
             LEFT JOIN fila.reprogramacion_turno rt ON rt.reprogramacion_id = r.id
             LEFT JOIN fila.turno t ON t.id = rt.turno_id
            WHERE r.sede = %(sede)s AND r.origen <> 'productor'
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
    if not _leer("SELECT 1 FROM fila.reprogramacion WHERE id = %(id)s AND sede = %(sede)s AND origen <> 'productor'",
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


# --- Zonas y parámetros del pedido del productor (infra/059) --------------------------------

GENERAL_DEFECTO: dict[str, Any] = {
    "zonas": list(ZONAS_DEFECTO), "pedido_habilitado": True, "dias_busqueda": 6, "permite_hoy": True,
    "hora_limite_hoy": 10, "pedidos_por_temporada": 3, "actualizado_por": None, "actualizado_en": None,
}


def _general() -> dict[str, Any]:
    filas = _leer("SELECT * FROM fila.parametro_lluvia_general WHERE id = 1", {})
    return {**GENERAL_DEFECTO, **filas[0]} if filas else dict(GENERAL_DEFECTO)


@router.get("/lluvia/general")
def parametros_generales(_: GestionaTurnos):
    g = _general()
    g.pop("id", None)
    return g


class GeneralEntrada(BaseModel):
    zonas: list[Annotated[str, Field(max_length=40)]] = Field(min_length=1, max_length=60)
    pedido_habilitado: bool
    dias_busqueda: int = Field(ge=1, le=30)
    permite_hoy: bool
    hora_limite_hoy: int = Field(ge=1, le=24)
    pedidos_por_temporada: int = Field(ge=0, le=50)


@router.put("/lluvia/general")
def guardar_parametros_generales(entrada: GeneralEntrada, sesion: GestionaTurnos):
    zonas = zonas_limpias(entrada.zonas)
    if not zonas or any(len(z) < 2 for z in zonas):
        raise HTTPException(422, "Cada zona tiene que tener al menos 2 letras.")
    fila = _escribir(
        """SELECT * FROM fila.fijar_parametro_lluvia_general(%(zonas)s::text[], %(hab)s, %(dias)s, %(hoy)s,
               %(hora)s, %(pedidos)s, %(actor)s)""",
        {"zonas": zonas, "hab": entrada.pedido_habilitado, "dias": entrada.dias_busqueda,
         "hoy": entrada.permite_hoy, "hora": entrada.hora_limite_hoy, "pedidos": entrada.pedidos_por_temporada,
         "actor": sesion.actor})
    fila.pop("id", None)
    return fila


_RELEVANTES = """
    WITH relevantes AS (
        SELECT clientecuit FROM fila.turno WHERE estado = 'activo' AND fecha >= %(hoy)s
        UNION SELECT clientecuit FROM fila.oferta WHERE temporada >= %(temporada)s AND estado <> 'desestimada'
        UNION SELECT clientecuit FROM fila.zona_productor)
"""


@router.get("/lluvia/zonas/productores")
def productores_por_zona(_: GestionaTurnos, filtro: Literal["sin_zona", "con_zona", "todos"] = "sin_zona",
                         zona: str | None = Query(default=None, max_length=40),
                         q: str = Query(default="", max_length=60)):
    """Los productores que importan para la lluvia: los que tienen turnos de hoy en adelante, una
    oferta de la temporada o ya tienen zona. «Sin zona» primero, para completarlos."""
    texto = q.strip()
    digitos = "".join(c for c in texto if c.isdigit())
    parametros = {"hoy": hoy(), "temporada": temporada_de_oferta(hoy())}
    filas = _leer(
        _RELEVANTES + """
           SELECT r.clientecuit, COALESCE(p.razonsocial, r.clientecuit) AS productor, z.zona,
                  z.actualizado_por, z.actualizado_en,
                  (SELECT min(t.fecha) FROM fila.turno t WHERE t.clientecuit = r.clientecuit
                     AND t.estado = 'activo' AND t.fecha >= %(hoy)s) AS proximo_turno
             FROM relevantes r
             LEFT JOIN fila.productor p ON p.clientecuit = r.clientecuit
             LEFT JOIN fila.zona_productor z ON z.clientecuit = r.clientecuit
            WHERE (%(filtro)s = 'todos' OR (%(filtro)s = 'sin_zona') = (z.zona IS NULL))
              AND (%(zona)s::text IS NULL OR lower(z.zona) = lower(%(zona)s::text))
              AND (%(texto)s = '' OR p.razonsocial ILIKE %(nombre)s
                   OR (%(cuit)s <> '' AND r.clientecuit LIKE %(cuit)s))
            ORDER BY z.zona IS NOT NULL, proximo_turno NULLS LAST, productor
            LIMIT 500""",
        {**parametros, "filtro": filtro, "zona": zona or None, "texto": texto, "nombre": f"%{texto}%",
         "cuit": f"{digitos}%" if len(digitos) >= 3 else ""})
    resumen = _leer(
        _RELEVANTES + """
           SELECT count(*) FILTER (WHERE z.zona IS NULL) AS sin_zona, count(*) AS total
             FROM relevantes r LEFT JOIN fila.zona_productor z ON z.clientecuit = r.clientecuit""",
        parametros)
    return {"productores": [{**f, "cuit": f.pop("clientecuit")} for f in filas],
            "resumen": resumen[0] if resumen else {"sin_zona": 0, "total": 0}}


class ZonaEntrada(BaseModel):
    cuits: list[Annotated[str, Field(pattern=r"^\d{11}$")]] = Field(min_length=1, max_length=2000)
    zona: str | None = Field(default=None, max_length=40)  # None: «Sin zona»


@router.put("/lluvia/zonas/productores")
def fijar_zona(entrada: ZonaEntrada, sesion: GestionaTurnos):
    zona = _zonas_elegidas([entrada.zona])[0] if entrada.zona and entrada.zona.strip() else None
    fila = _escribir("SELECT fila.fijar_zona_productores(%(cuits)s::text[], %(zona)s, %(actor)s) AS cambiados",
                     {"cuits": sorted(set(entrada.cuits)), "zona": zona, "actor": sesion.actor})
    return {"cambiados": fila.get("cambiados", 0), "zona": zona}


# --- Pedidos de los productores por el bot (infra/059) ----------------------------------------


def _pedido(pedido_id: int, sede: str) -> dict[str, Any]:
    filas = _leer("""SELECT id, deshecha_en FROM fila.reprogramacion
                      WHERE id = %(id)s AND sede = %(sede)s AND origen = 'productor'""",
                  {"id": pedido_id, "sede": sede})
    if not filas:
        raise HTTPException(404, "Ese pedido no es de esta bodega.")
    return filas[0]


def por_que_no_deshacer(pedido: dict[str, Any], dia: date) -> str | None:
    """Por qué no se puede volver a su día un pedido del productor (None: se puede). Sin base."""
    if pedido["deshecha_en"] is not None:
        return "Ya se deshizo."
    if pedido["fecha"] < dia:
        return "El día del turno ya pasó."
    if any(t["camiones_usados"] for t in pedido["turnos"]):
        return "Ya llegaron camiones."
    return None


@router.get("/lluvia/pedidos")
def pedidos_productores(_: GestionaTurnos, sede: str, vista: Literal["sin_revisar", "todos"] = "sin_revisar",
                        desde: date | None = None):
    """Turnos que corrió el productor por lluvia desde el bot. «Sin revisar»: los que la bodega
    todavía no vio. «Todos»: los de los últimos días (desde la fecha elegida; por defecto, 14 días)."""
    _sede_valida(sede)
    filtro = ("r.revisada_en IS NULL AND r.deshecha_en IS NULL" if vista == "sin_revisar"
              else "r.creada_en >= %(desde)s")
    filas = _leer(
        f"""SELECT r.id, r.fecha, r.clientecuit, COALESCE(p.razonsocial, r.clientecuit) AS productor,
                   r.creada_por, r.creada_en, r.revisada_por, r.revisada_en, r.deshecha_por, r.deshecha_en,
                   z.zona,
                   (SELECT json_agg(json_build_object(
                        'turno_id', rt.turno_id, 'fecha_original', rt.fecha_original, 'fecha_nueva', rt.fecha_nueva,
                        'fecha_actual', t.fecha, 'estado', t.estado, 'camiones', t.camiones,
                        'camiones_usados', t.camiones_usados, 'kg', t.camiones::bigint * t.kg_por_camion,
                        'cambiada_por', rt.cambiada_por, 'confirmacion', c.estado) ORDER BY rt.orden)
                      FROM fila.reprogramacion_turno rt JOIN fila.turno t ON t.id = rt.turno_id
                      LEFT JOIN fila.confirmacion c ON c.id = t.confirmacion_id
                     WHERE rt.reprogramacion_id = r.id) AS turnos
              FROM fila.reprogramacion r
              LEFT JOIN fila.productor p ON p.clientecuit = r.clientecuit
              LEFT JOIN fila.zona_productor z ON z.clientecuit = r.clientecuit
             WHERE r.sede = %(sede)s AND r.origen = 'productor' AND {filtro}
             ORDER BY r.creada_en DESC, r.id DESC LIMIT 200""",
        {"sede": sede, "desde": desde or (hoy() - timedelta(days=14))})
    for f in filas:
        f["dia"] = dia_largo(f["fecha"])
        f["turnos"] = f["turnos"] or []
        f["por_que_no"] = por_que_no_deshacer(f, hoy())
        f["se_puede_deshacer"] = f["por_que_no"] is None
    sin_revisar = _leer(
        """SELECT count(*) AS n FROM fila.reprogramacion
            WHERE sede = %(sede)s AND origen = 'productor' AND revisada_en IS NULL AND deshecha_en IS NULL""",
        {"sede": sede})
    return {"pedidos": filas, "sin_revisar": sin_revisar[0]["n"] if sin_revisar else 0}


@router.post("/lluvia/pedidos/{pedido_id}/visto")
def pedido_visto(pedido_id: int, sesion: GestionaTurnos, sede: str):
    _sede_valida(sede)
    _pedido(pedido_id, sede)
    return _escribir("SELECT id, revisada_en FROM fila.revisar_pedido_lluvia(%(id)s, %(actor)s)",
                     {"id": pedido_id, "actor": sesion.actor})


@router.post("/lluvia/pedidos/{pedido_id}/deshacer")
def deshacer_pedido(pedido_id: int, sesion: GestionaTurnos, sede: str):
    """Vuelve los turnos a su día (como estaban) y le avisa al productor."""
    _sede_valida(sede)
    _pedido(pedido_id, sede)
    return _escribir("SELECT id, deshecha_en FROM fila.deshacer_lluvia(%(id)s, %(actor)s)",
                     {"id": pedido_id, "actor": sesion.actor})


def dias_con_lugar(desde: date, kg: int, capacidad: dict[date, int | None], reservado: dict[date, int],
                   cantidad: int = 10) -> list[dict[str, Any]]:
    """Los próximos días hábiles con lugar para ``kg``, desde ``desde`` inclusive (sin base)."""
    libre = {d: None if c is None else c - reservado.get(d, 0) for d, c in capacidad.items()}
    salida, dia = [], desde - timedelta(days=1)
    while len(salida) < cantidad:
        d = primer_dia_con_lugar(dia, kg, libre, DIAS_MAXIMOS)
        if d is None:
            break
        salida.append({"fecha": d, "dia": dia_largo(d), "libre_kg": libre[d]})
        dia = d
    return salida


@router.get("/lluvia/pedidos/{pedido_id}/dias")
def dias_para_mover(pedido_id: int, _: GestionaTurnos, sede: str, turno_id: int):
    """Días con lugar para pasar ese turno, desde hoy (para «Pasar a otro día»)."""
    _sede_valida(sede)
    _pedido(pedido_id, sede)
    turno = _leer("""SELECT t.camiones::bigint * t.kg_por_camion AS kg FROM fila.turno t
                      JOIN fila.reprogramacion_turno rt ON rt.turno_id = t.id AND rt.reprogramacion_id = %(id)s
                     WHERE t.id = %(turno)s""", {"id": pedido_id, "turno": turno_id})
    if not turno:
        raise HTTPException(404, "Ese turno no es de este pedido.")
    dias = [hoy() + timedelta(days=i) for i in range(45)]
    return dias_con_lugar(hoy(), int(turno[0]["kg"]), _capacidades(sede, dias), _reservado(sede, dias))


class MoverEntrada(BaseModel):
    turno_id: int
    fecha: date


@router.post("/lluvia/pedidos/{pedido_id}/mover")
def mover_turno_pedido(pedido_id: int, entrada: MoverEntrada, sesion: GestionaTurnos, sede: str):
    """La bodega pasa a otro día un turno que corrió el productor; le llega «Confirmo» / «No puedo»."""
    _sede_valida(sede)
    _pedido(pedido_id, sede)
    if entrada.fecha < hoy() or entrada.fecha.weekday() == 6:
        raise HTTPException(422, "El día nuevo tiene que ser de hoy en adelante y no domingo.")
    return _escribir(
        "SELECT turno_id, fecha_nueva FROM fila.mover_turno_pedido_lluvia(%(id)s, %(turno)s, %(fecha)s, %(actor)s)",
        {"id": pedido_id, "turno": entrada.turno_id, "fecha": entrada.fecha, "actor": sesion.actor})
