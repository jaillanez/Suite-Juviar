from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, Field
from pydantic_core import PydanticCustomError

MAX_VARIEDAD = 60


def normalizar_variedad(valor: Any) -> str | None:
    """Variedad declarada: texto libre recortado a 60 caracteres; vacío equivale a nada."""
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise PydanticCustomError("variedad_tipo", "la variedad tiene que ser texto")
    texto = " ".join(valor.split())[:MAX_VARIEDAD].strip()
    return texto or None


VariedadDeclarada = Annotated[str | None, BeforeValidator(normalizar_variedad)]


class AltaPublica(BaseModel):
    sede: str = Field(pattern=r"^[a-z0-9_-]{2,30}$")
    patente: str = Field(min_length=5, max_length=20)
    productor: str = Field(min_length=2, max_length=120)
    telefono: str | None = Field(default=None, pattern=r"^[0-9]{8,20}$")
    variedad: VariedadDeclarada = None
    id_cliente: UUID


class Confirmacion(BaseModel):
    id_cliente: UUID
    clientecuit: str = Field(min_length=5, max_length=40)
    clientecodigo: str | None = Field(default=None, max_length=60)
    declara_organica: bool = False
    productor_revision_manual: bool = False
    variedad: VariedadDeclarada = None
    momento_cliente: datetime


class AltaGuardia(Confirmacion):
    sede: str = Field(pattern=r"^[a-z0-9_-]{2,30}$")
    patente: str = Field(min_length=5, max_length=20)
    productor: str = Field(min_length=2, max_length=120)
    telefono: str | None = Field(default=None, pattern=r"^[0-9]{8,20}$")


class Accion(BaseModel):
    id_cliente: UUID
    momento_cliente: datetime
    motivo: str | None = Field(default=None, max_length=120)
    # Al llamar: para qué lagar (infra/052). Sin lagar se llama como siempre.
    lagar: int | None = Field(default=None, ge=1, le=99)


class PedidoTurno(BaseModel):
    sede: str = Field(pattern=r"^[a-z0-9_-]{2,30}$")
    fecha: str
    clientecuit: str = Field(min_length=5, max_length=40)
    clientecodigo: str | None = Field(default=None, max_length=60)
    camiones: int = Field(ge=1, le=50)
    kg_por_camion: int = Field(ge=1000, le=40000)
    declara_organica: bool = False
    pedido_por: str = Field(min_length=3, max_length=100)
    canal: Literal["whatsapp", "web", "bodega"] = "web"


def _usuario_minusculas(valor: Any) -> Any:
    """El usuario no distingue mayúsculas ni espacios de los costados (la clave sí)."""
    return valor.strip().lower() if isinstance(valor, str) else valor


UsuarioGuardia = Annotated[str, BeforeValidator(_usuario_minusculas), Field(pattern=r"^[a-z0-9._-]{3,30}$")]


class IngresoGuardia(BaseModel):
    usuario: UsuarioGuardia
    clave: str = Field(min_length=1, max_length=200)


class ClavePorEnlace(BaseModel):
    """Página /guardia/clave: el código del enlace de WhatsApp y la clave elegida."""

    token: str = Field(min_length=40, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    nueva: str = Field(min_length=6, max_length=200)


class CodigoCartelera(BaseModel):
    """Página /cartelera: el código del enlace personal de un aviso (infra/056)."""

    token: str = Field(min_length=40, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")


class CambioClave(BaseModel):
    actual: str = Field(min_length=1, max_length=200)
    nueva: str = Field(min_length=6, max_length=200)
