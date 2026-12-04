"""Ingreso con correo y contraseña, y administración de usuarios de Gestión."""

from __future__ import annotations

import os
import secrets
import threading
import time
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from suite_juviar.plataforma.terceros.telefono import TelefonoInvalido
from suite_juviar.plataforma.terceros.telefono import normalizar as normalizar_telefono

from ..application.ingreso import DURACION_SESION
from ..domain.recuperacion import (
    RESPUESTA_PEDIDO,
    EnlaceDeRecuperacionInvalido,
    EnvioWhatsAppFallido,
)
from ..domain.usuarios import DatosDeUsuarioInvalidos, IngresoInvalido, Usuario
from .dependencias import (
    COOKIE_SESION,
    SesionActual,
    enlace_clave_configurado,
    exigir_permiso,
    identidad_es_simulada,
    servicio_enlace_clave,
    servicio_ingreso,
    servicio_recuperacion,
)

Token = Annotated[str | None, Cookie(alias=COOKIE_SESION)]


class IngresoEntrada(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    clave: str = Field(min_length=1, max_length=200)
    empresa: str | None = None


class CambioClaveEntrada(BaseModel):
    actual: str = Field(min_length=1, max_length=200)
    nueva: str = Field(min_length=1, max_length=200)


class RecuperarEntrada(BaseModel):
    email: str = Field(min_length=1, max_length=200)


class RestablecerEntrada(BaseModel):
    token: str = Field(min_length=1, max_length=200)
    clave: str = Field(min_length=1, max_length=200)


class EmpresaEntrada(BaseModel):
    empresa: str


class UsuarioEntrada(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    nombre: str = Field(min_length=1, max_length=120)
    perfil: str
    empresas: list[str] = Field(min_length=1, max_length=2)
    # Sin contraseña inicial cuando se manda el enlace por WhatsApp: la persona la elige.
    clave_inicial: str | None = Field(default=None, max_length=200)
    celular: str | None = Field(default=None, max_length=40)
    sector: str | None = Field(default=None, max_length=80)
    enviar_whatsapp: bool = False


class UsuarioCambios(BaseModel):
    nombre: str = Field(min_length=1, max_length=120)
    perfil: str
    empresas: list[str] = Field(min_length=1, max_length=2)
    activo: bool
    celular: str | None = Field(default=None, max_length=40)  # si no viene, no se toca
    sector: str | None = Field(default=None, max_length=80)  # si no viene, no se toca


class ClaveTemporalEntrada(BaseModel):
    clave_temporal: str | None = Field(default=None, max_length=200)
    enviar_whatsapp: bool = False


def _celular(texto: str | None) -> str | None:
    """Vacío: sin celular. Si no, 549 + área + número, como en el resto de la suite."""
    if not (texto or "").strip():
        return None
    try:
        return normalizar_telefono(texto)
    except TelefonoInvalido as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Celular inválido: {exc}.") from exc


class _LimitePorOrigen:
    """Pocos intentos por equipo para canjear enlaces: el código no se puede adivinar, pero
    tampoco hace falta dejar probar sin freno."""

    def __init__(self, maximo: int, ventana_s: float) -> None:
        self.maximo, self.ventana_s = maximo, ventana_s
        self._intentos: dict[str, list[float]] = {}
        self._bloqueo = threading.Lock()

    def permitir(self, origen: str) -> bool:
        ahora = time.monotonic()
        with self._bloqueo:
            if len(self._intentos) > 5000:
                self._intentos = {k: v for k, v in self._intentos.items() if v and ahora - v[-1] < self.ventana_s}
            recientes = [t for t in self._intentos.get(origen, []) if ahora - t < self.ventana_s]
            if len(recientes) >= self.maximo:
                self._intentos[origen] = recientes
                return False
            self._intentos[origen] = [*recientes, ahora]
            return True


_limite_restablecer = _LimitePorOrigen(20, 15 * 60)


def _publico(usuario: Usuario) -> dict[str, object]:
    return {
        "id": usuario.id, "email": usuario.email, "nombre": usuario.nombre,
        "perfil": usuario.perfil, "empresas": list(usuario.empresas), "activo": usuario.activo,
        "debe_cambiar_clave": usuario.debe_cambiar_clave,
        "creado_en": usuario.creado_en.isoformat(),
        "celular": usuario.celular,
        "sector": usuario.sector,
    }


def _poner_cookie(respuesta: Response, token: str) -> None:
    respuesta.set_cookie(
        COOKIE_SESION, token, max_age=int(DURACION_SESION.total_seconds()), httponly=True,
        secure=os.getenv("SJ_COOKIE_SEGURA", "1").strip() != "0", samesite="strict", path="/",
    )


def _datos_invalidos(exc: Exception) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


router = APIRouter(prefix="/ingreso", tags=["ingreso"])


@router.get("/estado")
def estado() -> dict[str, bool]:
    return {"identidad_real": not identidad_es_simulada()}


@router.post("")
def ingresar(entrada: IngresoEntrada, respuesta: Response, request: Request):
    origen = request.client.host if request.client else ""
    try:
        token, _ = servicio_ingreso().ingresar(
            entrada.email, entrada.clave, entrada.empresa, origen=origen
        )
    except IngresoInvalido as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
    _poner_cookie(respuesta, token)
    return yo(token)


@router.get("/yo")
def yo(token: Token = None):
    resuelto = servicio_ingreso().resolver(token) if token else None
    if resuelto is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Falta una sesión autenticada.")
    usuario, sesion = resuelto
    return {**_publico(usuario), "empresa_sesion": sesion.empresa}


@router.post("/salir")
def salir(respuesta: Response, token: Token = None):
    if token:
        servicio_ingreso().salir(token)
    respuesta.delete_cookie(COOKIE_SESION, path="/")
    return {"ok": True}


@router.post("/clave")
def cambiar_clave(entrada: CambioClaveEntrada, token: Token = None):
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Falta una sesión autenticada.")
    try:
        servicio_ingreso().cambiar_clave_propia(token, entrada.actual, entrada.nueva)
    except IngresoInvalido as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
    except DatosDeUsuarioInvalidos as exc:
        raise _datos_invalidos(exc) from exc
    return yo(token)


@router.post("/recuperar")
def recuperar(entrada: RecuperarEntrada, request: Request):
    """Siempre la misma respuesta, exista o no el correo; el envío sigue en segundo plano."""
    origen = request.client.host if request.client else ""
    servicio_recuperacion().pedir(entrada.email, origen=origen)
    return {"ok": True, "mensaje": RESPUESTA_PEDIDO}


@router.post("/restablecer")
def restablecer(entrada: RestablecerEntrada, request: Request):
    origen = request.client.host if request.client else ""
    if not _limite_restablecer.permitir(origen):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            "Demasiados intentos desde este equipo. Esperá 15 minutos y probá de nuevo.")
    try:
        servicio_recuperacion().restablecer(entrada.token, entrada.clave, origen=origen)
    except EnlaceDeRecuperacionInvalido as exc:
        raise HTTPException(status.HTTP_410_GONE, str(exc)) from exc
    except DatosDeUsuarioInvalidos as exc:
        raise _datos_invalidos(exc) from exc
    return {"ok": True}


@router.put("/empresa")
def cambiar_empresa(entrada: EmpresaEntrada, sesion: SesionActual, token: Token = None):
    del sesion  # exige una sesión válida y con la contraseña ya cambiada
    try:
        servicio_ingreso().cambiar_empresa(token or "", entrada.empresa)
    except IngresoInvalido as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
    except DatosDeUsuarioInvalidos as exc:
        raise _datos_invalidos(exc) from exc
    return yo(token)


usuarios = APIRouter(
    prefix="/usuarios",
    tags=["usuarios"],
    dependencies=[Depends(exigir_permiso("identidad.usuarios.gestionar"))],
)


@usuarios.get("")
def listar_usuarios():
    enlace = enlace_clave_configurado()
    estados = enlace.estados() if enlace else {}
    return [{**_publico(u), "envio_clave": estados.get(u.id)} for u in servicio_ingreso().repositorio.listar()]


def _clave_que_nadie_conoce() -> str:
    """Con el enlace por WhatsApp no hay contraseña provisoria: queda una al azar que no se
    muestra ni se guarda en claro, y la persona elige la suya con el enlace."""
    return secrets.token_urlsafe(24)


@usuarios.post("")
def crear_usuario(entrada: UsuarioEntrada, sesion: SesionActual):
    celular = _celular(entrada.celular)
    enlace = None
    if entrada.enviar_whatsapp:
        if not celular:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Para mandar el enlace por WhatsApp cargá el celular.")
        enlace = servicio_enlace_clave()  # si no está configurado, no se crea nada
    elif not entrada.clave_inicial:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Escribí la contraseña inicial.")
    try:
        usuario = servicio_ingreso().crear_usuario(
            sesion.actor, entrada.email, entrada.nombre, entrada.perfil, entrada.empresas,
            entrada.clave_inicial if enlace is None else _clave_que_nadie_conoce(), celular=celular,
            sector=entrada.sector,
        )
    except DatosDeUsuarioInvalidos as exc:
        raise _datos_invalidos(exc) from exc
    respuesta = _publico(usuario)
    if enlace is not None:
        try:
            respuesta["whatsapp"] = {"ok": True, "destino": enlace.enviar(sesion.actor, usuario)}
        except EnvioWhatsAppFallido as exc:
            respuesta["whatsapp"] = {"ok": False, "mensaje": str(exc)}
    return respuesta


@usuarios.put("/{usuario_id}")
def modificar_usuario(usuario_id: str, entrada: UsuarioCambios, sesion: SesionActual):
    try:
        usuario = servicio_ingreso().modificar_usuario(
            sesion.actor, usuario_id, nombre=entrada.nombre, perfil=entrada.perfil,
            empresas=entrada.empresas, activo=entrada.activo,
            **({"celular": _celular(entrada.celular)} if "celular" in entrada.model_fields_set else {}),
            **({"sector": entrada.sector} if "sector" in entrada.model_fields_set else {}),
        )
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except DatosDeUsuarioInvalidos as exc:
        raise _datos_invalidos(exc) from exc
    return _publico(usuario)


@usuarios.post("/{usuario_id}/clave")
def restablecer_clave(usuario_id: str, entrada: ClaveTemporalEntrada, sesion: SesionActual):
    """Contraseña provisoria escrita por quien administra, o enlace por WhatsApp para que la
    persona elija la suya (primero se deja el WhatsApp; si eso falla, no cambia nada)."""
    if entrada.enviar_whatsapp:
        usuario = servicio_ingreso().repositorio.obtener(usuario_id)
        if usuario is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Usuario inexistente.")
        try:
            destino = servicio_enlace_clave().enviar(sesion.actor, usuario)
        except EnvioWhatsAppFallido as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        servicio_ingreso().restablecer_clave(sesion.actor, usuario_id, _clave_que_nadie_conoce())
        return {"ok": True, "whatsapp": {"ok": True, "destino": destino}}
    if not entrada.clave_temporal:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Escribí la contraseña provisoria.")
    try:
        servicio_ingreso().restablecer_clave(sesion.actor, usuario_id, entrada.clave_temporal)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except DatosDeUsuarioInvalidos as exc:
        raise _datos_invalidos(exc) from exc
    return {"ok": True}


@usuarios.get("/accesos")
def accesos():
    return servicio_ingreso().repositorio.eventos()
