"""Celulares del personal de Juviar-ENAV que el bot de WhatsApp reconoce.

Se elige a la persona del legajo (nombre y empresa salen de ahí, no del navegador) y se
marca a mano si es «Personal» o «Mando medio». Se guarda en la DMZ con las funciones de
infra/034, que impiden que un mismo celular sea de un productor y de un empleado.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field

from suite_juviar.plataforma.empresas import EMPRESAS as EMPRESAS_DEL_GRUPO
from suite_juviar.plataforma.empresas import normalizar_empresa
from suite_juviar.plataforma.identidad.api.dependencias import SesionActual, exigir_permiso
from suite_juviar.plataforma.terceros.telefono import TelefonoInvalido
from suite_juviar.plataforma.terceros.telefono import normalizar as normalizar_telefono

from .tablero_fila import _escribir as _escribir_dmz
from .tablero_fila import _leer as _leer_dmz
from .tablero_fila import sedes

router = APIRouter(prefix="/personal-bot", tags=["bot"])
Autorizado = Annotated[object, Depends(exigir_permiso("bot.personal.gestionar"))]
EMPRESAS = set(EMPRESAS_DEL_GRUPO)


def _con_empresa(fila: Any) -> Any:
    """La DMZ puede tener filas (o historial) con el código viejo de la empresa."""
    if isinstance(fila, dict):
        return {k: normalizar_empresa(v) if k == "empresa" else _con_empresa(v) for k, v in fila.items()}
    return fila


def _leer(consulta: str, parametros: dict[str, Any]) -> list[dict[str, Any]]:
    return [_con_empresa(f) for f in _leer_dmz(consulta, parametros)]


def _escribir(consulta: str, parametros: dict[str, Any]) -> dict[str, Any]:
    return _con_empresa(_escribir_dmz(consulta, parametros))

_buscar: Callable[..., list[Any]] | None = None
_obtener: Callable[[str], Any] | None = None


def configurar(buscar: Callable[..., list[Any]], obtener: Callable[[str], Any]) -> None:
    global _buscar, _obtener
    _buscar, _obtener = buscar, obtener


def _legajos() -> tuple[Callable[..., list[Any]], Callable[[str], Any]]:
    if _buscar is None or _obtener is None:
        raise HTTPException(503, "Los legajos no están conectados.")
    return _buscar, _obtener


class Alta(BaseModel):
    telefono: str = Field(min_length=8, max_length=30)
    legajo: str = Field(pattern=r"^[0-9A-Za-z-]{1,20}$")
    tipo: Literal["personal", "mando_medio"]


def _persona(p: Any) -> dict[str, str]:
    return {"legajo": p.legajo, "nombre": p.nombre_completo, "empresa": p.empresa,
            "sector": p.sector, "puesto": p.puesto}


@router.get("")
def listar(_: Autorizado):
    return _leer(
        """SELECT p.telefono, p.legajo, p.nombre, p.empresa, p.tipo, p.activo, p.alta_por, p.alta_en,
                  p.actualizado_por, p.actualizado_en, p.recorrido_id, r.nombre AS recorrido, r.sede AS recorrido_sede,
                  -- infra/047; por to_jsonb para que ande también en una base sin la migración.
                  COALESCE((to_jsonb(p) -> 'mantenimiento')::boolean, false) AS mantenimiento,
                  to_jsonb(p) ->> 'bodega' AS bodega
             FROM consulta.telefono_personal p
             LEFT JOIN fila.recorrido_micro r ON r.id = p.recorrido_id
            ORDER BY p.activo DESC, p.nombre""",
        {},
    )


@router.get("/recorridos")
def recorridos(_: Autorizado):
    """Recorridos del micro activos, para asignarle a cada empleado el suyo (infra/042)."""
    return _leer(
        "SELECT id, sede, nombre FROM fila.recorrido_micro WHERE activo ORDER BY sede, lower(nombre)", {})


class Recorrido(BaseModel):
    recorrido_id: int | None = Field(default=None, ge=1)


@router.post("/{telefono}/recorrido")
def asignar_recorrido(datos: Recorrido, sesion: SesionActual, _: Autorizado,
                      telefono: str = Path(pattern=r"^\d{8,20}$")):
    return _escribir(
        "SELECT * FROM consulta.asignar_recorrido_personal(%(telefono)s, %(recorrido)s, %(actor)s)",
        {"telefono": telefono, "recorrido": datos.recorrido_id, "actor": sesion.actor},
    )


class Mantenimiento(BaseModel):
    mantenimiento: bool
    bodega: str = Field(default="", max_length=30)  # vacío: todas las bodegas


@router.post("/{telefono}/mantenimiento")
def marcar_mantenimiento(datos: Mantenimiento, sesion: SesionActual, _: Autorizado,
                         telefono: str = Path(pattern=r"^\d{8,20}$")):
    """Personal de Mantenimiento (infra/047): registra por WhatsApp el trabajo hecho y los lunes
    recibe lo que vence en su bodega."""
    bodega = datos.bodega.strip() if datos.mantenimiento else ""
    if bodega and bodega not in sedes():
        raise HTTPException(422, "Elegí una bodega de la lista.")
    fila = _escribir(
        "SELECT * FROM consulta.marcar_mantenimiento_personal(%(telefono)s, %(mantenimiento)s, %(bodega)s, %(actor)s)",
        {"telefono": telefono, "mantenimiento": datos.mantenimiento, "bodega": bodega or None, "actor": sesion.actor},
    )
    return {"telefono": fila.get("telefono"), "mantenimiento": fila.get("mantenimiento"), "bodega": fila.get("bodega")}


@router.get("/personas")
def buscar_personas(_: Autorizado, q: str = ""):
    texto = q.strip()
    if len(texto) < 2:
        return []
    buscar = _legajos()[0]
    encontrados = buscar(legajo=texto) if texto.isdigit() else buscar(apellido=texto)
    return [_persona(p) for p in encontrados[:20]]


@router.get("/{telefono}/historial")
def historial(_: Autorizado, telefono: str = Path(pattern=r"^\d{8,20}$")):
    return _leer(
        """SELECT tipo, actor, antes, despues, momento FROM consulta.personal_evento
            WHERE telefono = %(telefono)s ORDER BY momento DESC LIMIT 50""",
        {"telefono": telefono},
    )


@router.post("", status_code=201)
def guardar(datos: Alta, sesion: SesionActual, _: Autorizado):
    try:
        telefono = normalizar_telefono(datos.telefono)
    except TelefonoInvalido as exc:
        raise HTTPException(422, str(exc)) from exc
    obtener = _legajos()[1]
    persona = obtener(datos.legajo)
    if persona is None:
        raise HTTPException(404, "Ese legajo no existe.")
    empresa = normalizar_empresa(str(persona.empresa).upper())
    if empresa not in EMPRESAS:
        raise HTTPException(409, f"El legajo es de una empresa que el bot no atiende ({persona.empresa}).")
    return _escribir(
        "SELECT * FROM consulta.guardar_personal(%(telefono)s, %(legajo)s, %(nombre)s, %(empresa)s, %(tipo)s, %(actor)s)",
        {"telefono": telefono, "legajo": persona.legajo, "nombre": persona.nombre_completo,
         "empresa": empresa, "tipo": datos.tipo, "actor": sesion.actor},
    )


@router.post("/{telefono}/baja")
def baja(sesion: SesionActual, _: Autorizado, telefono: str = Path(pattern=r"^\d{8,20}$")):
    return _escribir(
        "SELECT * FROM consulta.baja_personal(%(telefono)s, %(actor)s)",
        {"telefono": telefono, "actor": sesion.actor},
    )
