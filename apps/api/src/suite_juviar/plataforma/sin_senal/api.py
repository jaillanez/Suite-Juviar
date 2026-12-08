"""Idempotencia de los envíos del celular y parámetros de «trabajar sin señal».

Uso en un endpoint de alta (después de las dependencias de permiso del router)::

    def pedir(entrada: Entrada, sesion: SesionActual, envio: EnvioCelular):
        return envio.registrar(lambda: servicio.pedir(..., momento=envio.momento))

Sin la cabecera ``X-Envio-Id`` todo sigue como antes (Gestión en la computadora).
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from suite_juviar.plataforma.identidad.api.dependencias import SesionActual, exigir_permiso

from .almacen import AlmacenSinSenal, ruta_por_defecto

ID_VALIDO = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
# Un celular con la hora un poco adelantada no se rechaza: se toma la hora de llegada.
ADELANTO_TOLERADO = timedelta(minutes=10)

_almacen: AlmacenSinSenal | None = None
_NUEVO = object()


def configurar(almacen: AlmacenSinSenal | None) -> None:
    global _almacen
    _almacen = almacen


def almacen() -> AlmacenSinSenal:
    global _almacen
    if _almacen is None:
        _almacen = AlmacenSinSenal(ruta_por_defecto())
    return _almacen


def dias_pendientes() -> int:
    return almacen().dias_pendientes()


def momento_de(texto: str | None, *, ahora: datetime | None = None, dias: int | None = None) -> datetime | None:
    """La hora real en que se cargó en el celular. Más vieja que los días de Parámetros: se rechaza."""
    valor = (texto or "").strip()[:40]
    if not valor:
        return None
    try:
        momento = datetime.fromisoformat(valor)
    except ValueError:
        raise HTTPException(422, "La hora de carga del celular no se entiende.") from None
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=UTC)
    ahora = ahora or datetime.now(UTC)
    dias = dias if dias is not None else dias_pendientes()
    if momento > ahora + ADELANTO_TOLERADO:
        return ahora
    if momento < ahora - timedelta(days=dias):
        raise HTTPException(422, f"Esto se cargó en el celular hace más de {dias} días y ya no se puede "
                                 "enviar solo. Cargalo de nuevo o avisale a tu jefe.")
    return momento


@dataclass
class Envio:
    """Lo que el celular mandó en las cabeceras; ``id`` vacío = pedido común de Gestión."""

    id: str | None
    momento: datetime | None
    ruta: str
    actor: str
    _almacen: AlmacenSinSenal | None = field(default=None, repr=False)

    def _previo(self) -> Any:
        """La respuesta guardada de la primera vez, o ``_NUEVO`` si hay que registrarlo ahora."""
        assert self.id and self._almacen
        previo = self._almacen.reservar(self.id, self.ruta, self.actor, self.momento)
        if previo is None:
            return _NUEVO
        if previo.ruta != self.ruta or previo.actor != self.actor:
            raise HTTPException(409, "Ese envío ya se usó para otra cosa. Cargalo de nuevo.")
        if previo.estado != "listo":
            # Otro reintento lo está guardando ahora: el celular vuelve a probar en un rato.
            raise HTTPException(503, "Se está guardando. Probá de nuevo en un momento.")
        return json.loads(previo.respuesta or "null")

    def registrar[T](self, hacer: Callable[[], T]) -> T | Any:
        """Registra una sola vez por identificador; un reintento recibe la misma respuesta."""
        if not self.id:
            return hacer()
        previo = self._previo()
        if previo is not _NUEVO:
            return previo
        try:
            resultado = jsonable_encoder(hacer())
        except BaseException:
            self._almacen.liberar(self.id)  # type: ignore[union-attr]
            raise
        self._almacen.terminar(self.id, resultado)  # type: ignore[union-attr]
        return resultado

    async def registrar_async[T](self, hacer: Callable[[], Awaitable[T]]) -> T | Any:
        if not self.id:
            return await hacer()
        previo = self._previo()
        if previo is not _NUEVO:
            return previo
        try:
            resultado = jsonable_encoder(await hacer())
        except BaseException:
            self._almacen.liberar(self.id)  # type: ignore[union-attr]
            raise
        self._almacen.terminar(self.id, resultado)  # type: ignore[union-attr]
        return resultado


def _envio(request: Request, actor: str, envio_id: str | None, momento: str | None) -> Envio:
    envio_id = (envio_id or "").strip() or None
    if envio_id and not ID_VALIDO.match(envio_id):
        raise HTTPException(422, "El identificador del envío no es válido.")
    return Envio(envio_id, momento_de(momento), f"{request.method} {request.url.path}", actor,
                 almacen() if envio_id else None)


def envio_celular(
    request: Request,
    sesion: SesionActual,
    envio_id: Annotated[str | None, Header(alias="X-Envio-Id")] = None,
    momento: Annotated[str | None, Header(alias="X-Envio-Momento")] = None,
) -> Envio:
    return _envio(request, sesion.actor, envio_id, momento)


def envio_publico(
    request: Request,
    envio_id: Annotated[str | None, Header(alias="X-Envio-Id")] = None,
    momento: Annotated[str | None, Header(alias="X-Envio-Momento")] = None,
) -> Envio:
    """Pantallas públicas sin sesión (QR de asistencia)."""
    return _envio(request, "publico", envio_id, momento)


EnvioCelular = Annotated[Envio, Depends(envio_celular)]
EnvioPublico = Annotated[Envio, Depends(envio_publico)]


class ParametrosEntrada(BaseModel):
    dias_pendientes: int = Field(ge=1, le=60)
    kb_maximo_foto: int = Field(ge=100, le=3000)


router = APIRouter(prefix="/sin-senal", tags=["sin señal"])


@router.get("/parametros")
def ver_parametros() -> dict[str, object]:
    """Público: sólo dos números que usa el celular (incluso la página del QR de asistencia)."""
    datos = almacen().parametros()
    return {"dias_pendientes": datos["dias_pendientes"], "kb_maximo_foto": datos["kb_maximo_foto"]}


@router.get("/parametros/detalle", dependencies=[Depends(exigir_permiso("parametros.gestionar"))])
def detalle_parametros() -> dict[str, object]:
    return almacen().parametros()


@router.put("/parametros", dependencies=[Depends(exigir_permiso("parametros.gestionar"))])
def guardar_parametros(entrada: ParametrosEntrada, sesion: SesionActual) -> dict[str, object]:
    try:
        return almacen().guardar_parametros(entrada.model_dump(), sesion.actor)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
