from __future__ import annotations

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


class FuenteSimuladaEnProduccion(Exception):
    pass
