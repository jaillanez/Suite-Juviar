"""Tablero de la fila de camiones de todas las bodegas, en sólo lectura.

Lee la base DMZ con el rol `gestion_tablero` (infra/027): sólo SELECT sobre los viajes
y sobre la variedad, el neto y el azúcar que informó la báscula.
"""

from __future__ import annotations

import os
from datetime import date, datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from suite_juviar.plataforma.identidad.api.dependencias import exigir_permiso
from suite_juviar.plataforma.identidad.domain.sesion import Sesion

ZONA = ZoneInfo("America/Argentina/San_Juan")
ACTIVOS = ("pendiente", "en_espera", "llamado", "en_bascula")
NOMBRES = {"chimbas": "Chimbas", "lavalle": "Lavalle", "media-agua": "Media Agua"}

router = APIRouter(prefix="/fila-tablero", tags=["fila"])
_dsn = ""


def configurar(dsn: str) -> None:
    global _dsn
    _dsn = dsn


def sedes() -> list[str]:
    valor = os.getenv("SJ_FILA_SEDES", "chimbas,lavalle,media-agua")
    return [s.strip() for s in valor.split(",") if s.strip()]


Autorizado = Annotated[object, Depends(exigir_permiso("fila.tablero.leer"))]

CONSULTA = """
SELECT v.id, v.sede, v.numero_dia, v.patente, v.productor_texto, v.estado, v.declara_organica,
       v.variedad_declarada, v.registrado_en, v.confirmado_en, v.llamado_en,
       v.en_bascula_en, v.cerrado_en, v.recibida_como,
       v.numero_orden, v.destino, v.origen_uva, v.lagar, v.brix,
       EXISTS (SELECT 1 FROM fila.foto_patente f WHERE f.viaje_id = v.id) AS foto,
       d.variedad AS variedad_bascula, d.neto, d.azucar
  FROM fila.viaje v
  LEFT JOIN consulta.descarga_publica d ON d.id_suite = v.descarga_id
 WHERE v.sede = ANY(%(sedes)s)
   AND (v.estado = ANY(%(activos)s)
        OR (v.registrado_en AT TIME ZONE 'America/Argentina/San_Juan')::date = %(hoy)s)
 ORDER BY v.sede, v.numero_dia NULLS LAST, v.registrado_en
"""


def _cupo(fila: dict[str, Any] | None) -> dict[str, Any] | None:
    """Sólo si la planta tiene cupo orgánico cargado en Parámetros."""
    if not fila or fila.get("cupo_kg") is None:
        return None
    return {"cupo_kg": int(fila["cupo_kg"]), "ingresado_kg": int(fila["ingresado_kg"] or 0),
            "alcanzado": bool(fila["alcanzado"])}


def _del_dia(momento: datetime | None, hoy: date) -> bool:
    return momento is not None and momento.astimezone(ZONA).date() == hoy


ESTADO_ORGANICA = """
SELECT s.sede, e.recibe, e.abierta, e.origen, e.desde, e.hasta, e.abierta_por, e.abierta_desde,
       e.prioridad, e.quien_abre, e.modo_franjas, e.cosecha_cerrada, e.cosecha_cerrada_en
  FROM unnest(%(sedes)s::text[]) AS s(sede), fila.estado_organica(s.sede) e
"""

# Cupo de kilos orgánicos de cada planta (infra/052): al llegar, Báscula ve el aviso y puede
# cerrar la cosecha orgánica.
CUPO_ORGANICA = """
SELECT s.sede, c.cupo_kg, c.ingresado_kg, c.alcanzado
  FROM unnest(%(sedes)s::text[]) AS s(sede), fila.cupo_organica(s.sede) c
"""


def armar_tablero(filas: list[dict[str, Any]], hoy: date, lista_sedes: list[str],
                  organica: dict[str, dict[str, Any]] | None = None,
                  cupos: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Agrupa los viajes por bodega, con los números del día. Sin base: se prueba suelto."""
    por_sede: dict[str, list[dict[str, Any]]] = {s: [] for s in lista_sedes}
    for fila in filas:
        if fila["sede"] in por_sede:  # sólo las bodegas configuradas
            por_sede[fila["sede"]].append(fila)
    resultado = []
    for sede, viajes in por_sede.items():
        del_dia = [v for v in viajes if _del_dia(v["registrado_en"], hoy)]
        resultado.append({
            "sede": sede,
            "nombre": NOMBRES.get(sede, sede.replace("-", " ").title()),
            "anotados_hoy": sum(v["estado"] != "cancelado" for v in del_dia),
            "en_espera": sum(v["estado"] in ("pendiente", "en_espera") for v in viajes),
            "llamados": sum(v["estado"] == "llamado" for v in viajes),
            "en_bascula": sum(v["estado"] == "en_bascula" for v in viajes),
            "descargados_hoy": sum(v["estado"] == "descargado" for v in del_dia),
            "organica": (organica or {}).get(sede),
            "cupo_organica": _cupo((cupos or {}).get(sede)),
            "camiones": [
                {
                    "id": v.get("id"),
                    "foto": bool(v.get("foto")),
                    "recibida_como": v.get("recibida_como"),
                    "numero": v["numero_dia"],
                    "patente": v["patente"],
                    "productor": v["productor_texto"],
                    "estado": v["estado"],
                    "organico": v["declara_organica"],
                    "variedad_declarada": v["variedad_declarada"],
                    "variedad_bascula": v["variedad_bascula"],
                    "neto": v["neto"],
                    "azucar": float(v["azucar"]) if v["azucar"] is not None else None,
                    "registrado_en": v["registrado_en"],
                    "llamado_en": v["llamado_en"],
                    "numero_orden": v.get("numero_orden"),
                    "destino": v.get("destino"),
                    "origen_uva": v.get("origen_uva"),
                    "lagar": v.get("lagar"),
                    "brix": float(v["brix"]) if v.get("brix") is not None else None,
                }
                for v in viajes
                if v["estado"] != "cancelado"
            ],
        })
    return {"fecha": hoy.isoformat(), "sedes": resultado}


@router.get("")
def tablero(_: Autorizado):
    if not _dsn:
        raise HTTPException(503, "El tablero de la fila no está conectado.")
    hoy = datetime.now(ZONA).date()
    try:
        with psycopg.connect(_dsn, row_factory=dict_row, connect_timeout=5) as cn:
            filas = cn.execute(CONSULTA, {"activos": list(ACTIVOS), "hoy": hoy, "sedes": sedes()}).fetchall()
            organica = {e["sede"]: dict(e) for e in cn.execute(ESTADO_ORGANICA, {"sedes": sedes()}).fetchall()}
            cupos = {c["sede"]: dict(c) for c in cn.execute(CUPO_ORGANICA, {"sedes": sedes()}).fetchall()}
    except psycopg.Error as exc:
        raise HTTPException(503, "No se pudo leer la fila de camiones.") from exc
    return armar_tablero([dict(f) for f in filas], hoy, sedes(), organica, cupos)


@router.get("/fotos/{viaje_id}")
def foto_patente(viaje_id: int, _: Autorizado):
    """Foto de la patente que sacó el guardia; no se guarda en el navegador."""
    if not _dsn:
        raise HTTPException(503, "El tablero de la fila no está conectado.")
    try:
        with psycopg.connect(_dsn, row_factory=dict_row, connect_timeout=5) as cn:
            # Sólo las fotos de los camiones que muestra el tablero: activos o de hoy.
            fila = cn.execute(
                """SELECT f.contenido, f.tipo
                     FROM fila.foto_patente f JOIN fila.viaje v ON v.id = f.viaje_id
                    WHERE f.viaje_id = %(id)s AND v.sede = ANY(%(sedes)s)
                      AND (v.estado = ANY(%(activos)s)
                           OR (v.registrado_en AT TIME ZONE 'America/Argentina/San_Juan')::date = %(hoy)s)""",
                {"id": viaje_id, "sedes": sedes(), "activos": list(ACTIVOS),
                 "hoy": datetime.now(ZONA).date()},
            ).fetchone()
    except psycopg.Error as exc:
        raise HTTPException(503, "No se pudo leer la foto.") from exc
    if not fila:
        raise HTTPException(404, "Ese camión no tiene foto de patente.")
    return Response(content=bytes(fila["contenido"]), media_type=fila["tipo"],
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


def _celda_csv(valor: Any) -> Any:
    """Un texto que empieza con = + - @ se abriría como fórmula en Excel: se lo marca como texto."""
    if not isinstance(valor, str):
        return valor
    limpio = valor.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    if limpio.lstrip(" \u00a0\ufeff")[:1] in ("=", "+", "-", "@"):
        return "'" + limpio
    return limpio


COLUMNAS_REPORTE = (
    ("fecha", "Fecha"), ("bodega", "Bodega"), ("numero_dia", "N.º del día"), ("numero_orden", "N.º de orden"),
    ("patente", "Patente"), ("productor", "Productor"), ("vinedo", "Viñedo"), ("variedad", "Variedad"),
    ("neto", "Kilos"), ("azucar", "Azúcar"), ("brix", "°Brix"), ("destino", "Destino"), ("origen", "Origen"),
    ("lagar", "Lagar"), ("recibida_como", "Entró como"),
)


def _decimal(valor: Any) -> str:
    return str(valor).replace(".", ",") if valor is not None else ""


def filas_reporte(filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Una fila por camión descargado, con el °Brix de báscula (infra/052)."""
    return [{
        "fecha": f["fecha"].astimezone(ZONA).strftime("%d/%m/%Y %H:%M") if f.get("fecha") else "",
        "bodega": NOMBRES.get(f["sede"], f["sede"]), "numero_dia": f.get("numero_dia") or "",
        "numero_orden": f.get("numero_orden") or "", "patente": f.get("patente") or "",
        "productor": f.get("productor") or "", "vinedo": f.get("nroinscripto") or "",
        "variedad": f.get("variedad") or "", "neto": f.get("neto") or "",
        "azucar": _decimal(f.get("azucar")), "brix": _decimal(f.get("brix")),
        "destino": {"vino": "Vino", "mosto": "Mosto"}.get(f.get("destino") or "", ""),
        "origen": {"propia": "Finca propia", "terceros": "Terceros"}.get(f.get("origen_uva") or "", ""),
        "lagar": f.get("lagar") or "",
        "recibida_como": {"organica": "Orgánica", "convencional": "Convencional"}.get(f.get("recibida_como") or "", ""),
    } for f in filas]


@router.get("/reporte-descargas")
def reporte_descargas(_: Autorizado, desde: date, hasta: date, sede: str | None = None):
    """Camiones descargados en el período, con el °Brix que cargó Báscula. CSV para Excel."""
    import csv
    import io

    if hasta < desde or (hasta - desde).days > 400:
        raise HTTPException(422, "Elegí un período de hasta un año.")
    lista = [sede] if sede else sedes()
    if sede and sede not in sedes():
        raise HTTPException(404, "Bodega inexistente")
    filas = _leer(
        """SELECT d.fecha, v.sede, v.numero_dia, v.numero_orden, v.patente,
                  COALESCE(p.razonsocial, v.productor_texto) AS productor, d.nroinscripto, d.variedad, d.neto,
                  d.azucar, v.brix, v.destino, v.origen_uva, v.lagar, v.recibida_como
             FROM fila.viaje v JOIN consulta.descarga_publica d ON d.id_suite = v.descarga_id
             LEFT JOIN fila.productor p ON p.clientecuit = v.clientecuit
            WHERE v.sede = ANY(%(sedes)s) AND d.estado = 'descargado'
              AND (d.fecha AT TIME ZONE 'America/Argentina/San_Juan')::date BETWEEN %(desde)s AND %(hasta)s
            ORDER BY d.fecha, v.sede, v.numero_dia LIMIT 20000""",
        {"sedes": lista, "desde": desde, "hasta": hasta})
    salida = io.StringIO()
    escritor = csv.writer(salida, delimiter=";")
    escritor.writerow([titulo for _, titulo in COLUMNAS_REPORTE])
    for fila in filas_reporte(filas):
        escritor.writerow([_celda_csv(fila[clave]) for clave, _ in COLUMNAS_REPORTE])
    nombre = f"descargas_{desde:%Y%m%d}_{hasta:%Y%m%d}.csv"
    return Response(content="\ufeff" + salida.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"',
                             "Cache-Control": "private, no-store"})


# --- Datos reales para Recepción (misma base y mismo rol de sólo lectura) ------------------
recepcion = APIRouter(prefix="/recepcion-datos", tags=["recepción"])
PuedeRecibir = Annotated[object, Depends(exigir_permiso("recepcion.romaneo.crear"))]


def _leer(consulta: str, parametros: dict[str, Any]) -> list[dict[str, Any]]:
    if not _dsn:
        raise HTTPException(503, "Los datos de la fila no están conectados.")
    try:
        with psycopg.connect(_dsn, row_factory=dict_row, connect_timeout=5) as cn:
            return [dict(f) for f in cn.execute(consulta, parametros).fetchall()]
    except psycopg.Error as exc:
        raise HTTPException(503, "No se pudieron leer los datos de la fila.") from exc


@recepcion.get("/productores")
def buscar_productores(_: PuedeRecibir, q: str = ""):
    texto = q.strip()
    if len(texto) < 2:
        return []
    digitos = "".join(c for c in texto if c.isdigit())
    filas = _leer(
        """SELECT clientecuit, razonsocial, codigos, ultima_entrega FROM fila.productor
            WHERE razonsocial ILIKE %(nombre)s OR (%(cuit)s <> '' AND clientecuit LIKE %(cuit)s)
               OR %(texto)s = ANY(codigos)
            ORDER BY ultima_entrega DESC NULLS LAST, razonsocial LIMIT 15""",
        {"nombre": f"%{texto}%", "cuit": f"{digitos}%" if len(digitos) >= 3 else "", "texto": texto.upper()},
    )
    return [{"cuit": f["clientecuit"], "razon_social": f["razonsocial"], "codigos": f["codigos"],
             "ultima_entrega": f["ultima_entrega"]} for f in filas]


def _patente(texto: str) -> str:
    return "".join(c for c in texto.upper() if c.isalnum())


def _chofer_abreviado(nombre: str | None) -> str | None:
    partes = (nombre or "").split()
    return f"{partes[0]} {partes[1][0]}." if len(partes) > 1 else (partes[0] if partes else None)


@recepcion.get("/vehiculos")
def buscar_vehiculos(_: PuedeRecibir, q: str = ""):
    """Camiones que pasaron por la fila en el último año. La lista no trae el DNI del chofer."""
    patente = _patente(q)
    if len(patente) < 3:
        return []
    filas = _leer(
        """SELECT v.patente, v.patente_acoplado, v.ultimo_chofer_nombre, p.razonsocial
             FROM fila.vehiculo v LEFT JOIN fila.productor p ON p.clientecuit = v.ultimo_clientecuit
            WHERE upper(replace(v.patente, ' ', '')) LIKE %(patente)s
              AND v.actualizado_en > now() - interval '1 year'
            ORDER BY v.actualizado_en DESC LIMIT 8""",
        {"patente": f"{patente}%"},
    )
    return [{"patente": f["patente"], "patente_acoplado": f["patente_acoplado"],
             "chofer": _chofer_abreviado(f["ultimo_chofer_nombre"]), "productor": f["razonsocial"]}
            for f in filas]


@recepcion.get("/vehiculos/{patente}")
def datos_vehiculo(patente: str, _: PuedeRecibir):
    """Al elegir un camión: el acoplado, el último chofer y el productor para abrir el romaneo."""
    filas = _leer(
        """SELECT v.patente, v.patente_acoplado, v.ultimo_chofer_dni, v.ultimo_clientecuit, p.razonsocial
             FROM fila.vehiculo v LEFT JOIN fila.productor p ON p.clientecuit = v.ultimo_clientecuit
            WHERE upper(replace(v.patente, ' ', '')) = %(patente)s
              AND v.actualizado_en > now() - interval '1 year'""",
        {"patente": _patente(patente)},
    )
    if not filas:
        raise HTTPException(404, "No hay datos de ese camión.")
    f = filas[0]
    return {"patente": f["patente"], "patente_acoplado": f["patente_acoplado"], "chofer_dni": f["ultimo_chofer_dni"],
            "productor_cuit": f["ultimo_clientecuit"], "productor": f["razonsocial"]}


@recepcion.get("/variedades")
def variedades(_: PuedeRecibir):
    filas = _leer(
        """SELECT variedad, count(*) AS n FROM consulta.descarga_publica
            WHERE variedad IS NOT NULL AND btrim(variedad) <> ''
            GROUP BY variedad ORDER BY n DESC, variedad LIMIT 80""",
        {},
    )
    return [f["variedad"] for f in filas]


@recepcion.get("/camiones")
def camiones_en_fila(_: PuedeRecibir, sede: str = "chimbas"):
    if sede not in sedes():
        raise HTTPException(404, "Sede inexistente.")
    filas = _leer(
        """SELECT v.id, v.numero_dia, v.patente, v.patente_acoplado, v.clientecuit, v.chofer_dni,
                  v.chofer_nombre, v.productor_texto, v.variedad_declarada, v.estado,
                  v.numero_orden, v.destino, v.lagar, v.brix, p.razonsocial
             FROM fila.viaje v LEFT JOIN fila.productor p ON p.clientecuit = v.clientecuit
            WHERE v.sede = %(sede)s AND v.estado IN ('en_espera', 'llamado', 'en_bascula')
            ORDER BY v.estado = 'en_espera', v.numero_dia NULLS LAST""",
        {"sede": sede},
    )
    return [{**f, "productor": f["razonsocial"] or f["productor_texto"],
             "brix": float(f["brix"]) if f["brix"] is not None else None} for f in filas]


class BrixEntrada(BaseModel):
    brix: float = Field(ge=0, le=40)


@recepcion.put("/camiones/{viaje_id}/brix")
def cargar_brix(viaje_id: int, entrada: BrixEntrada, sesion: Annotated[Sesion, Depends(exigir_permiso("recepcion.romaneo.crear"))]):
    """°Brix medido en báscula al llegar el camión (infra/052). Sale en el comprobante de descarga."""
    fila = _escribir("SELECT id, brix, brix_por, brix_en FROM fila.cargar_brix(%(id)s, %(brix)s, %(actor)s)",
                     {"id": viaje_id, "brix": round(entrada.brix, 1), "actor": sesion.actor})
    return {**fila, "brix": float(fila["brix"]) if fila.get("brix") is not None else None}


# --- Calendario de turnos de la bodega -------------------------------------------------
# Lectura con consultas; escritura sólo con las funciones de infra/029, que aplican las
# reglas de cupo de la fila dentro de la base.
turnos = APIRouter(prefix="/turnos-bodega", tags=["turnos de cosecha"])
GestionaTurnos = Annotated[Sesion, Depends(exigir_permiso("fila.turnos.gestionar"))]


class CapacidadEntrada(BaseModel):
    sede: str
    fecha: date | None = None
    kg_dia: int = Field(ge=0, le=10_000_000)


class TurnoEntrada(BaseModel):
    sede: str
    fecha: date
    cuit: str = Field(pattern=r"^\d{11}$")
    codigo: str | None = Field(default=None, max_length=60)
    camiones: int = Field(ge=1, le=50)
    kg_por_camion: int = Field(ge=1000, le=40000)
    organica: bool = False
    destino: Literal["vino", "mosto"] | None = None


class DestinoEntrada(BaseModel):
    destino: Literal["vino", "mosto"] | None = None


def _escribir(consulta: str, parametros: dict[str, Any]) -> dict[str, Any]:
    if not _dsn:
        raise HTTPException(503, "Los datos de la fila no están conectados.")
    try:
        with psycopg.connect(_dsn, row_factory=dict_row, connect_timeout=5) as cn:
            fila = cn.execute(consulta, parametros).fetchone()
    except psycopg.errors.RaiseException as exc:
        raise HTTPException(409, exc.diag.message_primary or "No se pudo guardar.") from exc
    except psycopg.Error as exc:
        raise HTTPException(503, "No se pudo guardar en la fila.") from exc
    return dict(fila) if fila else {}


def _sede_valida(sede: str) -> str:
    if sede not in sedes():
        raise HTTPException(404, "Sede inexistente.")
    return sede


@turnos.get("/productores")
def productores_turnos(_: GestionaTurnos, q: str = ""):
    return buscar_productores(None, q)


@turnos.get("/mes")
def mes_turnos(_: GestionaTurnos, sede: str, mes: str = Query(pattern=r"^\d{4}-\d{2}$")):
    _sede_valida(sede)
    inicio = date.fromisoformat(f"{mes}-01")
    fin = date(inicio.year + (inicio.month == 12), inicio.month % 12 + 1, 1)
    capacidades = _leer("SELECT fecha, kg_dia FROM fila.capacidad WHERE sede = %(sede)s", {"sede": sede})
    por_defecto = next((c["kg_dia"] for c in capacidades if c["fecha"] is None), None)
    por_fecha = {c["fecha"]: c["kg_dia"] for c in capacidades if c["fecha"] is not None}
    filas = _leer(
        """SELECT t.id, t.fecha, t.clientecuit, t.clientecodigo, t.camiones, t.camiones_usados,
                  t.kg_por_camion, t.declara_organica, t.estado, t.pedido_por, t.canal, t.destino,
                  p.razonsocial, c.estado AS confirmacion, c.motivo AS confirmacion_motivo,
                  ARRAY(SELECT n.numero FROM fila.numero_orden n
                         WHERE n.turno_id = t.id AND n.estado IN ('vigente', 'usado') ORDER BY n.numero) AS numeros
             FROM fila.turno t LEFT JOIN fila.productor p ON p.clientecuit = t.clientecuit
             LEFT JOIN fila.confirmacion c ON c.id = t.confirmacion_id
            WHERE t.sede = %(sede)s AND t.fecha >= %(inicio)s AND t.fecha < %(fin)s
            ORDER BY t.fecha, t.creado_en""",
        {"sede": sede, "inicio": inicio, "fin": fin},
    )
    dias = []
    dia = inicio
    while dia < fin:
        del_dia = [f for f in filas if f["fecha"] == dia]
        dias.append({
            "fecha": dia.isoformat(),
            "capacidad_kg": por_fecha.get(dia, por_defecto),
            "capacidad_propia": dia in por_fecha,
            "reservado_kg": sum(f["camiones"] * f["kg_por_camion"] for f in del_dia if f["estado"] == "activo"),
            "turnos": [{
                "id": f["id"], "cuit": f["clientecuit"], "productor": f["razonsocial"] or f["clientecuit"],
                "codigo": f["clientecodigo"], "camiones": f["camiones"], "camiones_usados": f["camiones_usados"],
                "kg_por_camion": f["kg_por_camion"], "organica": f["declara_organica"], "estado": f["estado"],
                "pedido_por": f["pedido_por"], "canal": f["canal"],
                "confirmacion": f["confirmacion"], "confirmacion_motivo": f["confirmacion_motivo"],
                "destino": f["destino"], "numeros": list(f["numeros"] or []),
            } for f in del_dia],
        })
        dia = date.fromordinal(dia.toordinal() + 1)
    return {"sede": sede, "mes": mes, "capacidad_por_defecto_kg": por_defecto, "dias": dias}


@turnos.put("/capacidad")
def fijar_capacidad(entrada: CapacidadEntrada, sesion: GestionaTurnos):
    _sede_valida(entrada.sede)
    return _escribir(
        "SELECT * FROM fila.fijar_capacidad(%(sede)s, %(fecha)s, %(kg)s, %(actor)s)",
        {"sede": entrada.sede, "fecha": entrada.fecha, "kg": entrada.kg_dia, "actor": sesion.actor},
    )


def exigir_organica_abierta(sede: str) -> None:
    """Con la cosecha orgánica cerrada (infra/051) la base lo toma como convencional: se avisa antes."""
    filas = _leer("SELECT fila.cosecha_organica_cerrada(%(sede)s) AS cerrada", {"sede": sede})
    if filas and filas[0]["cerrada"]:
        raise HTTPException(409, "La cosecha orgánica de esta bodega está cerrada: anotalo como convencional.")


@turnos.post("", status_code=201)
def anotar_turno(entrada: TurnoEntrada, sesion: GestionaTurnos):
    _sede_valida(entrada.sede)
    if entrada.organica:
        exigir_organica_abierta(entrada.sede)
    turno = _escribir(
        """SELECT * FROM fila.reservar_turno_bodega(%(sede)s, %(fecha)s, %(cuit)s, %(codigo)s,
               %(camiones)s, %(kg)s, %(organica)s, %(actor)s)""",
        {"sede": entrada.sede, "fecha": entrada.fecha, "cuit": entrada.cuit, "codigo": entrada.codigo,
         "camiones": entrada.camiones, "kg": entrada.kg_por_camion, "organica": entrada.organica,
         "actor": sesion.actor},
    )
    if entrada.destino and turno.get("id"):
        turno = _escribir("SELECT * FROM fila.fijar_destino_turno(%(id)s, %(sede)s, %(destino)s, %(actor)s)",
                          {"id": turno["id"], "sede": entrada.sede, "destino": entrada.destino,
                           "actor": sesion.actor})
    return turno


@turnos.put("/{turno_id}/destino")
def destino_turno(turno_id: int, entrada: DestinoEntrada, sesion: GestionaTurnos, sede: str):
    """La bodega fija si la uva de ese turno va a vino o a mosto (infra/052); el productor no elige."""
    _sede_valida(sede)
    return _escribir("SELECT id, destino FROM fila.fijar_destino_turno(%(id)s, %(sede)s, %(destino)s, %(actor)s)",
                     {"id": turno_id, "sede": sede, "destino": entrada.destino, "actor": sesion.actor})


@turnos.post("/{turno_id}/cancelar")
def cancelar_turno(turno_id: int, sesion: GestionaTurnos, sede: str):
    _sede_valida(sede)
    return _escribir("SELECT * FROM fila.cancelar_turno(%(id)s, %(sede)s, %(actor)s)",
                     {"id": turno_id, "sede": sede, "actor": sesion.actor})
