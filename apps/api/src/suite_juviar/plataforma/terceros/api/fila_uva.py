"""Fase 3 de la fila de uva (infra/052): parámetros, censo de viñedos y órdenes de compra.

* Parámetros de la fila (Gestión → Parámetros → Fila de uva): tolerancia del INV, ventana del
  número de orden, palabras que marcan una orden de compra como orgánica, CUIT de las fincas
  propias y, por planta, si recibe orgánica, el cupo de kilos orgánicos y los lagares.
* Censo de viñedos (Turnos de cosecha → Censo y órdenes de compra): la bodega sube el Excel que
  baja de Oracle, revisa el mapeo de columnas y la vista previa, y reemplaza el censo de la
  temporada.
* Órdenes de compra: las que llegan de Oracle (worker de integración) o de un Excel. Las que
  dicen «orgánica» dejan al productor como orgánico de la temporada.

Leer y escribir pasa por la base DMZ con el rol gestion_tablero; la base valida todo de nuevo.
"""

from __future__ import annotations

import base64
import binascii
import csv
import io
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from suite_juviar.plataforma.hoja_segura import ExcelDemasiadoGrande, ExcelIlegible, controlar_xlsx
from suite_juviar.plataforma.terceros.domain.fila_uva import (
    CAMPOS_CENSO,
    CAMPOS_OC,
    Lectura,
    es_organica,
    leer_censo,
    leer_ordenes_compra,
)

from .tablero_fila import NOMBRES, ZONA, GestionaTurnos, _escribir, _leer, _sede_valida, sedes

router = APIRouter(tags=["fila de uva"])

TAMANO_MAXIMO = 10 * 1024 * 1024
FILAS_MAXIMAS = 50_000
DESCOMPRIMIDO_MAXIMO = 60 * 1024 * 1024  # un .xlsx es un zip: se controla lo que ocupa abierto
MUESTRA = 30


def temporada_actual() -> int:
    """Igual que la base (fila._temporada_oferta): de junio en adelante, la cosecha que viene."""
    hoy = datetime.now(ZONA).date()
    return hoy.year + 1 if hoy.month >= 6 else hoy.year


# --- Parámetros ------------------------------------------------------------------------------

LAGARES_POR_DEFECTO = [
    {"numero": 1, "origen": "propia", "destino": "vino"},
    {"numero": 2, "origen": "propia", "destino": "mosto"},
    {"numero": 3, "origen": "terceros", "destino": "ambos"},
    {"numero": 4, "origen": "terceros", "destino": "ambos"},
    {"numero": 5, "origen": "terceros", "destino": "ambos"},
]
PARAMETROS_POR_DEFECTO = {"tolerancia_inv": 0, "ventana_orden_horas": 24, "ventana_orden_modo": "horas",
                          "palabras_organica": ["orgánica", "organica"], "cuits_finca_propia": [],
                          "actualizado_por": None, "actualizado_en": None}


def parametros_fila() -> dict[str, Any]:
    filas = _leer("""SELECT tolerancia_inv, ventana_orden_horas, ventana_orden_modo, palabras_organica,
                            cuits_finca_propia, actualizado_por, actualizado_en
                       FROM fila.parametro_fila WHERE id = 1""", {})
    return filas[0] if filas else dict(PARAMETROS_POR_DEFECTO)


@router.get("/fila-parametros")
def leer_parametros(_: GestionaTurnos):
    lista = sedes()
    plantas = {p["sede"]: p for p in _leer(
        "SELECT sede, cupo_organica_kg, lagares, actualizado_por, actualizado_en FROM fila.parametro_planta "
        "WHERE sede = ANY(%(sedes)s)", {"sedes": lista})}
    organica = {o["sede"]: o["recibe_organica"] for o in _leer(
        "SELECT sede, recibe_organica FROM fila.parametro_organica WHERE sede = ANY(%(sedes)s)", {"sedes": lista})}
    return {
        "general": parametros_fila(),
        "plantas": [{
            "sede": s, "nombre": NOMBRES.get(s, s.replace("-", " ").title()),
            "recibe_organica": bool(organica.get(s, False)),
            "cupo_organica_kg": (plantas.get(s) or {}).get("cupo_organica_kg"),
            "lagares": (plantas.get(s) or {}).get("lagares") or LAGARES_POR_DEFECTO,
            "lagares_por_defecto": s not in plantas,
            "actualizado_por": (plantas.get(s) or {}).get("actualizado_por"),
            "actualizado_en": (plantas.get(s) or {}).get("actualizado_en"),
        } for s in lista],
    }


class ParametrosGenerales(BaseModel):
    tolerancia_inv: int = Field(ge=0, le=100)
    ventana_orden_horas: int = Field(ge=1, le=168)
    ventana_orden_modo: Literal["horas", "dia"]
    palabras_organica: list[str] = Field(min_length=1, max_length=20)
    cuits_finca_propia: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("palabras_organica")
    @classmethod
    def _palabras(cls, valor: list[str]) -> list[str]:
        limpias = [p.strip().lower() for p in valor if p.strip()]
        if not limpias or any(not 3 <= len(p) <= 40 for p in limpias):
            raise ValueError("cada palabra tiene que tener entre 3 y 40 letras")
        return limpias

    @field_validator("cuits_finca_propia")
    @classmethod
    def _cuits(cls, valor: list[str]) -> list[str]:
        limpios = ["".join(c for c in v if c.isdigit()) for v in valor if v.strip()]
        if any(len(c) != 11 for c in limpios):
            raise ValueError("cada CUIT de finca propia tiene que tener 11 números")
        return limpios


@router.put("/fila-parametros")
def guardar_parametros(entrada: ParametrosGenerales, sesion: GestionaTurnos):
    return _escribir(
        """SELECT tolerancia_inv, ventana_orden_horas, ventana_orden_modo, palabras_organica, cuits_finca_propia,
                  actualizado_por, actualizado_en
             FROM fila.fijar_parametro_fila(%(t)s, %(h)s, %(m)s, %(p)s::text[], %(c)s::text[], %(actor)s)""",
        {"t": entrada.tolerancia_inv, "h": entrada.ventana_orden_horas, "m": entrada.ventana_orden_modo,
         "p": entrada.palabras_organica, "c": entrada.cuits_finca_propia, "actor": sesion.actor},
    )


class Lagar(BaseModel):
    numero: int = Field(ge=1, le=99)
    origen: Literal["propia", "terceros"]
    destino: Literal["vino", "mosto", "ambos"]


class ParametrosPlanta(BaseModel):
    recibe_organica: bool
    cupo_organica_kg: int | None = Field(default=None, ge=1, le=10_000_000_000)
    lagares: list[Lagar] = Field(min_length=1, max_length=30)

    @field_validator("lagares")
    @classmethod
    def _sin_repetir(cls, valor: list[Lagar]) -> list[Lagar]:
        if len({lagar.numero for lagar in valor}) != len(valor):
            raise ValueError("hay lagares con el mismo número")
        return sorted(valor, key=lambda lagar: lagar.numero)


@router.put("/fila-parametros/plantas/{sede}")
def guardar_planta(sede: str, entrada: ParametrosPlanta, sesion: GestionaTurnos):
    _sede_valida(sede)
    return _escribir(
        """SELECT sede, cupo_organica_kg, lagares, actualizado_por, actualizado_en
             FROM fila.fijar_parametro_planta(%(sede)s, %(org)s, %(cupo)s, %(lagares)s, %(actor)s)""",
        {"sede": sede, "org": entrada.recibe_organica, "cupo": entrada.cupo_organica_kg,
         "lagares": Jsonb([lagar.model_dump() for lagar in entrada.lagares]), "actor": sesion.actor},
    )


# --- Lectura de la patente con la cámara del portón (infra/060) --------------------------------

LECTOR_POR_DEFECTO = {"activo": True, "confianza_minima": 70, "candidatos": 3}


@router.get("/fila-parametros/lector-patente")
def leer_lector_patente(_: GestionaTurnos):
    """Por planta: si la guardia puede leer la patente con la cámara, qué tan segura tiene que
    ser la lectura para proponer un camión y cuántos parecidos se muestran."""
    lista = sedes()
    guardados = {p["sede"]: p for p in _leer(
        "SELECT sede, activo, confianza_minima, candidatos, actualizado_por, actualizado_en "
        "FROM fila.parametro_lector_patente WHERE sede = ANY(%(sedes)s)", {"sedes": lista})}
    return [{
        "sede": s, "nombre": NOMBRES.get(s, s.replace("-", " ").title()),
        **LECTOR_POR_DEFECTO, "actualizado_por": None, "actualizado_en": None,
        **{k: v for k, v in (guardados.get(s) or {}).items() if k != "sede"},
        "por_defecto": s not in guardados,
    } for s in lista]


class ParametrosLectorPatente(BaseModel):
    activo: bool
    confianza_minima: int = Field(ge=0, le=100)
    candidatos: int = Field(ge=1, le=10)


@router.put("/fila-parametros/plantas/{sede}/lector-patente")
def guardar_lector_patente(sede: str, entrada: ParametrosLectorPatente, sesion: GestionaTurnos):
    _sede_valida(sede)
    return _escribir(
        """SELECT sede, activo, confianza_minima, candidatos, actualizado_por, actualizado_en
             FROM fila.fijar_parametro_lector_patente(%(sede)s, %(a)s, %(c)s, %(n)s, %(actor)s)""",
        {"sede": sede, "a": entrada.activo, "c": entrada.confianza_minima, "n": entrada.candidatos,
         "actor": sesion.actor},
    )


# --- Planillas -------------------------------------------------------------------------------


def _controlar_xlsx(contenido: bytes) -> None:
    """Control contra la «bomba zip»: vive en plataforma (también lo usan las fichadas del reloj)."""
    try:
        controlar_xlsx(contenido, DESCOMPRIMIDO_MAXIMO)
    except ExcelDemasiadoGrande as exc:
        raise HTTPException(413, str(exc)) from exc
    except ExcelIlegible as exc:
        raise HTTPException(422, str(exc)) from exc


def leer_planilla(nombre: str, contenido: bytes) -> list[list[Any]]:
    """Filas de un .xlsx (la primera hoja) o de un .csv (con «;» o «,»)."""
    extension = nombre.lower().rsplit(".", 1)[-1] if "." in nombre else ""
    if extension in {"xlsx", "xlsm"}:
        from openpyxl import load_workbook

        _controlar_xlsx(contenido)
        try:
            libro = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
        except Exception as exc:  # el archivo no es un Excel que openpyxl entienda
            raise HTTPException(422, "No se pudo abrir el Excel. Guardalo como .xlsx y probá de nuevo.") from exc
        try:
            hoja = libro.worksheets[0]
            filas = []
            for fila in hoja.iter_rows(values_only=True):
                filas.append(list(fila))
                if len(filas) > FILAS_MAXIMAS + 20:
                    raise HTTPException(422, f"La planilla tiene más de {FILAS_MAXIMAS:,} filas.".replace(",", "."))
            return filas
        finally:
            libro.close()
    if extension in {"csv", "txt"}:
        for codificacion in ("utf-8-sig", "latin-1"):
            try:
                texto = contenido.decode(codificacion)
                break
            except UnicodeDecodeError:
                continue
        muestra = texto[:4096]
        separador = ";" if muestra.count(";") >= muestra.count(",") else ","
        filas = [list(f) for f in csv.reader(io.StringIO(texto), delimiter=separador)]
        if len(filas) > FILAS_MAXIMAS + 20:
            raise HTTPException(422, f"La planilla tiene más de {FILAS_MAXIMAS:,} filas.".replace(",", "."))
        return filas
    if extension == "xls":
        raise HTTPException(422, "Ese Excel es del formato viejo (.xls). Abrilo y guardalo como .xlsx.")
    raise HTTPException(422, "Subí la planilla en Excel (.xlsx) o en .csv.")


class Planilla(BaseModel):
    nombre: str = Field(min_length=1, max_length=200)
    contenido_base64: str = Field(min_length=1)
    # Columna elegida a mano para cada campo (índice desde 0). Sin mapeo se reconoce sola.
    mapeo: dict[str, int] | None = None
    temporada: int | None = Field(default=None, ge=2000, le=2100)

    def bytes(self) -> bytes:
        try:
            contenido = base64.b64decode(self.contenido_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(422, "El archivo llegó dañado. Probá de nuevo.") from exc
        if len(contenido) > TAMANO_MAXIMO:
            raise HTTPException(413, "La planilla es demasiado grande (más de 10 MB).")
        return contenido


def _resumen_lectura(lectura: Lectura, campos: dict[str, tuple[str, ...]]) -> dict[str, Any]:
    return {
        "encabezados": lectura.encabezados,
        "campos": list(campos),
        "mapeo": lectura.mapeo,
        "faltan": lectura.faltan,
        "total": len(lectura.filas),
        "muestra": lectura.filas[:MUESTRA],
        "errores": lectura.errores[:100],
        "cantidad_errores": len(lectura.errores),
        "avisos": lectura.avisos[:50],
    }


def _validar_mapeo(mapeo: dict[str, int] | None, campos: dict[str, tuple[str, ...]]) -> dict[str, int] | None:
    if mapeo is None:
        return None
    limpio = {k: v for k, v in mapeo.items() if k in campos and isinstance(v, int) and 0 <= v < 200}
    if len(set(limpio.values())) != len(limpio):
        raise HTTPException(422, "Elegiste la misma columna para dos datos distintos.")
    return limpio


def _sin_faltantes(lectura: Lectura) -> None:
    if lectura.faltan:
        raise HTTPException(422, "Falta elegir la columna de: " + ", ".join(NOMBRES_CAMPO.get(c, c) for c in lectura.faltan) + ".")
    if not lectura.filas:
        raise HTTPException(422, "La planilla no tiene ninguna fila válida.")


NOMBRES_CAMPO = {"cuit": "CUIT", "razonsocial": "razón social", "vinedo": "número de viñedo",
                 "kg_maximo": "kilos máximos", "numero": "número de orden de compra",
                 "descripcion": "descripción del producto"}


# --- Censo de viñedos ------------------------------------------------------------------------


@router.get("/turnos-bodega/censo")
def censo(_: GestionaTurnos, temporada: int | None = Query(default=None, ge=2000, le=2100), q: str = ""):
    t = temporada or temporada_actual()
    resumen = _leer(
        """SELECT count(*) AS vinedos, count(DISTINCT clientecuit) AS productores, COALESCE(sum(kg_maximo), 0) AS kg,
                  max(cargado_en) AS cargado_en, max(cargado_por) AS cargado_por, max(archivo) AS archivo
             FROM fila.censo_vinedo WHERE temporada = %(t)s""", {"t": t})[0]
    texto = q.strip()
    filas: list[dict[str, Any]] = []
    if len(texto) >= 2:
        digitos = "".join(c for c in texto if c.isdigit())
        filas = _leer(
            """SELECT c.clientecuit AS cuit, COALESCE(p.razonsocial, c.razonsocial) AS productor, c.vinedo, c.kg_maximo
                 FROM fila.censo_vinedo c LEFT JOIN fila.productor p USING (clientecuit)
                WHERE c.temporada = %(t)s
                  AND (COALESCE(p.razonsocial, c.razonsocial) ILIKE %(nombre)s
                       OR (%(cuit)s <> '' AND c.clientecuit LIKE %(cuit)s) OR c.vinedo = fila._vinedo_normal(%(texto)s))
                ORDER BY 2, c.vinedo LIMIT 100""",
            {"t": t, "nombre": f"%{texto}%", "cuit": f"{digitos}%" if len(digitos) >= 3 else "", "texto": texto})
    return {"temporada": t, "resumen": resumen, "filas": filas}


@router.get("/turnos-bodega/censo/excesos")
def excesos_inv(_: GestionaTurnos, temporada: int | None = Query(default=None, ge=2000, le=2100)):
    """Viñedos que se pasan del censo (ofrecido más ingresado, en todas las plantas) contra los
    kilos del censo más la tolerancia. Es sólo un aviso: la bodega decide (infra/052)."""
    from .ofertas_uva import _control_inv

    t = temporada or temporada_actual()
    filas = _leer(
        """SELECT DISTINCT o.clientecuit, p.razonsocial FROM fila.oferta o
             JOIN fila.productor p USING (clientecuit)
            WHERE o.temporada = %(t)s AND o.estado <> 'desestimada' AND o.vinedo IS NOT NULL""", {"t": t})
    nombres = {f["clientecuit"]: f["razonsocial"] for f in filas}
    control = _control_inv(t, list(nombres))
    excesos = [{**c, "cuit": cuit, "productor": nombres.get(cuit)} for (cuit, _v), c in control.items()
               if c["exceso_kg"]]
    sin_censo = [{**c, "cuit": cuit, "productor": nombres.get(cuit)} for (cuit, _v), c in control.items()
                 if c["censo_kg"] is None]
    return {"temporada": t, "tolerancia": parametros_fila()["tolerancia_inv"],
            "excesos": sorted(excesos, key=lambda x: -x["exceso_kg"]),
            "sin_censo": sorted(sin_censo, key=lambda x: (x["productor"] or "", x["vinedo"]))[:200]}


@router.post("/turnos-bodega/censo/vista-previa")
def vista_previa_censo(entrada: Planilla, _: GestionaTurnos):
    lectura = leer_censo(leer_planilla(entrada.nombre, entrada.bytes()), _validar_mapeo(entrada.mapeo, CAMPOS_CENSO))
    kg = sum(f["kg_maximo"] for f in lectura.filas)
    return {**_resumen_lectura(lectura, CAMPOS_CENSO), "temporada": entrada.temporada or temporada_actual(),
            "productores": len({f["cuit"] for f in lectura.filas}), "kg": kg}


@router.post("/turnos-bodega/censo")
def reemplazar_censo(entrada: Planilla, sesion: GestionaTurnos):
    lectura = leer_censo(leer_planilla(entrada.nombre, entrada.bytes()), _validar_mapeo(entrada.mapeo, CAMPOS_CENSO))
    _sin_faltantes(lectura)
    t = entrada.temporada or temporada_actual()
    resultado = _escribir(
        "SELECT * FROM fila.reemplazar_censo(%(t)s, %(filas)s, %(archivo)s, %(actor)s)",
        {"t": t, "filas": Jsonb(lectura.filas), "archivo": entrada.nombre, "actor": sesion.actor})
    return {**resultado, "temporada": t, "salteadas": len(lectura.errores)}


# --- Órdenes de compra -----------------------------------------------------------------------


@router.get("/turnos-bodega/ordenes-compra")
def ordenes_compra(_: GestionaTurnos, temporada: int | None = Query(default=None, ge=2000, le=2100),
                   solo_organicas: bool = True):
    t = temporada or temporada_actual()
    resumen = _leer(
        """SELECT count(*) AS ordenes, count(*) FILTER (WHERE organica) AS organicas,
                  count(DISTINCT clientecuit) FILTER (WHERE organica) AS productores_organicos,
                  max(cargada_en) AS cargada_en
             FROM fila.orden_compra WHERE temporada = %(t)s""", {"t": t})[0]
    filas = _leer(
        """SELECT o.clientecuit AS cuit, p.razonsocial AS productor, o.numero, o.descripcion, o.organica, o.origen,
                  o.cargada_en
             FROM fila.orden_compra o LEFT JOIN fila.productor p USING (clientecuit)
            WHERE o.temporada = %(t)s AND (o.organica OR NOT %(solo)s)
            ORDER BY o.organica DESC, p.razonsocial NULLS LAST, o.numero LIMIT 200""",
        {"t": t, "solo": solo_organicas})
    return {"temporada": t, "resumen": resumen, "filas": filas}


@router.post("/turnos-bodega/ordenes-compra/vista-previa")
def vista_previa_ordenes(entrada: Planilla, _: GestionaTurnos):
    lectura = leer_ordenes_compra(leer_planilla(entrada.nombre, entrada.bytes()),
                                  _validar_mapeo(entrada.mapeo, CAMPOS_OC))
    palabras = parametros_fila()["palabras_organica"]
    for fila in lectura.filas:
        fila["organica"] = es_organica(fila["descripcion"], palabras)
    organicas = [f for f in lectura.filas if f["organica"]]
    resumen = _resumen_lectura(lectura, CAMPOS_OC)
    # En la muestra van primero las orgánicas: son las que importan.
    resumen["muestra"] = (organicas + [f for f in lectura.filas if not f["organica"]])[:MUESTRA]
    return {**resumen, "temporada": entrada.temporada or temporada_actual(), "organicas": len(organicas),
            "productores_organicos": len({f["cuit"] for f in organicas}), "palabras": palabras}


@router.post("/turnos-bodega/ordenes-compra")
def cargar_ordenes(entrada: Planilla, sesion: GestionaTurnos):
    lectura = leer_ordenes_compra(leer_planilla(entrada.nombre, entrada.bytes()),
                                  _validar_mapeo(entrada.mapeo, CAMPOS_OC))
    _sin_faltantes(lectura)
    t = entrada.temporada or temporada_actual()
    resultado = _escribir(
        "SELECT * FROM fila.cargar_ordenes_compra(%(t)s, %(filas)s, 'excel', %(actor)s)",
        {"t": t, "filas": Jsonb(lectura.filas), "actor": sesion.actor})
    return {**resultado, "temporada": t, "salteadas": len(lectura.errores)}


class OrdenManual(BaseModel):
    cuit: str = Field(pattern=r"^\d{11}$")
    numero: str = Field(min_length=1, max_length=40)
    descripcion: str = Field(min_length=1, max_length=500)
    temporada: int | None = Field(default=None, ge=2000, le=2100)


@router.post("/turnos-bodega/ordenes-compra/manual")
def cargar_orden_manual(entrada: OrdenManual, sesion: GestionaTurnos):
    """Una orden de compra a mano, mientras no se lea de Oracle."""
    t = entrada.temporada or temporada_actual()
    return {**_escribir(
        "SELECT * FROM fila.cargar_ordenes_compra(%(t)s, %(filas)s, 'manual', %(actor)s)",
        {"t": t, "filas": Jsonb([{"cuit": entrada.cuit, "numero": entrada.numero.strip(),
                                  "descripcion": entrada.descripcion.strip()}]), "actor": sesion.actor}),
        "temporada": t}
