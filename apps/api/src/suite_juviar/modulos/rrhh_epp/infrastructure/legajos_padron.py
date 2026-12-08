"""Fuente de legajos con el Excel de Nexus que sube RRHH, empresa por empresa.

Para cada empresa que ya tiene su Excel cargado se usan esos datos; para la que todavía no,
sigue el personal simulado del YAML. Cuando las dos empresas están cargadas, la fuente deja de
ser simulada.

En producción (`sin_simulados=True`) nunca se usa el personal simulado: la empresa sin Excel queda
sin personal hasta que RRHH lo suba, y Gestión avisa «Falta subir el Excel de Nexus de …».
"""

from __future__ import annotations

import re
import unicodedata
from typing import Protocol

from suite_juviar.plataforma.empresas import EMPRESAS, normalizar_empresa

from ..domain.modelos_mvp import Legajo


class Padron(Protocol):
    def empresas_cargadas(self) -> set[str]: ...

    def por_legajo(self) -> dict[str, dict[str, object]]: ...


class FuenteRespaldo(Protocol):
    def obtener(self, legajo: str) -> Legajo | None: ...

    def listar_activos(self) -> list[Legajo]: ...


class Sectores(Protocol):
    @property
    def sectores_conocidos(self) -> list[str]: ...

    def nombre_sector(self, sector_codigo: str) -> str: ...


def _clave(texto: object) -> str:
    plano = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plano.casefold()).split())


def _codigo(texto: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "-", _clave(texto).upper()).strip("-")


class SinRespaldo:
    """Producción: no hay personal simulado detrás del padrón."""

    def obtener(self, legajo: str) -> Legajo | None:
        return None

    def listar_activos(self) -> list[Legajo]:
        return []


class LegajosConPadron:
    def __init__(self, padron: Padron, respaldo: FuenteRespaldo, sectores: Sectores | None = None,
                 sin_simulados: bool = False) -> None:
        self._padron = padron
        self._sin_simulados = sin_simulados
        self._respaldo = SinRespaldo() if sin_simulados else respaldo
        self._sectores = sectores

    @property
    def fuente(self) -> str:
        if self._sin_simulados:
            return "NEXUS"
        return "NEXUS" if set(EMPRESAS) <= self._padron.empresas_cargadas() else "SIMULADA"

    def empresas_sin_excel(self) -> list[str]:
        cargadas = self._padron.empresas_cargadas()
        return [e for e in EMPRESAS if e not in cargadas]

    def _codigo_sector(self, persona: dict[str, object]) -> str:
        """El código de la matriz de EPP: el del Excel si vino; si no, el sector de la matriz con
        el mismo nombre; si no hay, el nombre en mayúsculas."""
        propio = str(persona.get("sector_codigo") or "").strip()
        if propio:
            return propio
        nombre = str(persona.get("sector") or "")
        if self._sectores is not None:
            buscado = _clave(nombre)
            for codigo in self._sectores.sectores_conocidos:
                if _clave(self._sectores.nombre_sector(codigo)) == buscado or _clave(codigo) == buscado:
                    return codigo
        return _codigo(nombre)

    def _a_legajo(self, persona: dict[str, object]) -> Legajo:
        puesto = str(persona.get("puesto") or "")
        return Legajo(
            legajo=str(persona["legajo"]),
            nombre=str(persona.get("nombre") or ""),
            apellido=str(persona.get("apellido") or ""),
            dni=str(persona.get("dni") or ""),
            puesto_codigo=str(persona.get("puesto_codigo") or "").strip() or _codigo(puesto),
            puesto=puesto,
            sector_codigo=self._codigo_sector(persona),
            sector=str(persona.get("sector") or ""),
            empresa=str(persona.get("empresa") or ""),
            tipo_vinculo=str(persona.get("condicion") or "PERMANENTE"),
            activo=bool(persona.get("activo", True)),
        )

    def _todos(self) -> list[Legajo]:
        cargadas = self._padron.empresas_cargadas()
        propios = [self._a_legajo(p) for p in self._padron.por_legajo().values()]
        vistos = {p.legajo for p in propios}
        simulados = [p for p in self._respaldo.listar_activos()
                     if normalizar_empresa(p.empresa) not in cargadas and p.legajo not in vistos]
        return [*propios, *simulados]

    def obtener(self, legajo: str) -> Legajo | None:
        legajo = str(legajo).strip()
        persona = self._padron.por_legajo().get(legajo)
        if persona is not None:
            return self._a_legajo(persona)
        simulado = self._respaldo.obtener(legajo)
        if simulado is not None and normalizar_empresa(simulado.empresa) in self._padron.empresas_cargadas():
            return None
        return simulado

    def listar_activos(self) -> list[Legajo]:
        return sorted((p for p in self._todos() if p.activo), key=lambda p: (p.apellido, p.nombre))

    def buscar(self, texto: str, limite: int = 20) -> list[Legajo]:
        t = (texto or "").strip().lower()
        if not t:
            return []
        encontrados = [p for p in self.listar_activos()
                       if t in p.legajo.lower() or t in p.dni.lower() or t in p.apellido.lower()
                       or t in p.nombre.lower()]
        return encontrados[:limite]
