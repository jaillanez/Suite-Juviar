from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from suite_juviar.plataforma.empresas import normalizar_empresa

MARCA_SIMULADA = "DATOS SIMULADOS — SIN VALIDEZ"


@dataclass(frozen=True, slots=True)
class PersonaLegajo:
    legajo: str
    nombre_completo: str
    empresa: str
    sector: str
    puesto: str
    # Lo trae la misma fuente maestra (hoy Nexus simulado). Vacío si la fuente no lo informa.
    dni: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "empresa", normalizar_empresa(self.empresa))


@dataclass(frozen=True, slots=True)
class Adjunto:
    id: str
    legajo: str
    nombre: str
    contenido: bytes
    activo: bool = True
    dado_baja_por: str | None = None
    dado_baja_en: datetime | None = None
    motivo_baja: str | None = None

    def dar_baja(self, motivo: str, actor: str) -> Adjunto:
        if not motivo.strip():
            raise ValueError("La baja lógica requiere un motivo.")
        return Adjunto(
            self.id, self.legajo, self.nombre, self.contenido, False,
            actor, datetime.now(UTC), motivo.strip(),
        )


_CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalizar_correo(correo: str | None) -> str | None:
    """Correo de contacto de la persona; vacío es «sin correo»."""
    valor = (correo or "").strip().lower()
    if not valor:
        return None
    if len(valor) > 200 or not _CORREO.match(valor):
        raise ValueError("El correo no es válido. Escribilo como nombre@dominio.com.")
    return valor


def dni_buscado(texto: str | None) -> str | None:
    """DNI que se busca si el texto es un DNI o un CUIL; None si es otra cosa (apellido, legajo).

    El CUIL tiene 11 números (con guiones o sin ellos) y el DNI son los números 3 al 10.
    Un DNI puede venir con puntos (27.443.110). Se comparan sin ceros a la izquierda."""
    valor = (texto or "").strip()
    digitos = re.sub(r"[\s.\-]", "", valor)
    if not digitos.isdigit():
        return None
    if len(digitos) == 11:
        return digitos[2:10].lstrip("0")
    if 7 <= len(digitos) <= 8:
        return digitos.lstrip("0")
    return None


class FuenteSimuladaEnProduccion(Exception):
    pass
