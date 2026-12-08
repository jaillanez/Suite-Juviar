"""Carga del padrón de personal desde el Excel de Nexus: vista previa, confirmación y consulta.

Lo cargado reemplaza al personal simulado de esa empresa en toda la suite (EPP, legajo, turnos,
salud, buscador): lo leen los adaptadores que arma la composición.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from threading import RLock
from uuid import uuid4

from suite_juviar.plataforma.empresas import EMPRESAS, normalizar_empresa

from ..domain.modelos import (
    CAMPOS,
    TITULOS,
    aplicar,
    comparar,
    datos_que_trae,
    leer_personas,
    mapeo_completo,
    nombre_completo,
    validar_mapeo,
)
from ..domain.puertos import RepositorioPadron

CLAVE_MAPEO = "mapeo"
CLAVE_VERSION = "version"
VIGENCIA_VISTA_PREVIA = timedelta(hours=2)
# Si una carga da de baja a más de esta parte del padrón, se avisa antes de confirmar.
PROPORCION_BAJAS_SOSPECHOSA = 0.3


def _ahora() -> datetime:
    return datetime.now(UTC)


def _huella(padron: Mapping[str, object]) -> str:
    return hashlib.sha256(json.dumps(padron, sort_keys=True, default=str).encode()).hexdigest()


class GestionarPadron:
    def __init__(self, repo: RepositorioPadron, ahora: Callable[[], datetime] = _ahora) -> None:
        self.repo = repo
        self._ahora = ahora
        self._bloqueo = RLock()
        self._cache: tuple[object, dict[str, dict[str, dict[str, object]]]] | None = None

    # --- Configuración de columnas (Parámetros) --------------------------------------------

    def mapeo(self) -> dict[str, object]:
        guardado = self.repo.parametros.get(CLAVE_MAPEO)
        datos = mapeo_completo(guardado if isinstance(guardado, dict) else None)
        extra = guardado if isinstance(guardado, dict) else {}
        return {**datos, "campos": [{"campo": c, "titulo": t} for c, t in CAMPOS],
                "actualizado_por": extra.get("actualizado_por"), "actualizado_en": extra.get("actualizado_en")}

    def cambiar_mapeo(self, columnas: Mapping[str, Sequence[str]], palabras_temporario: Sequence[str],
                      actor: str) -> dict[str, object]:
        datos = validar_mapeo(columnas, palabras_temporario)
        self.repo.parametros[CLAVE_MAPEO] = {**datos, "actualizado_por": actor,
                                             "actualizado_en": self._ahora().isoformat()}
        return self.mapeo()

    # --- Lectura para el resto de la suite ---------------------------------------------------

    def _todo(self) -> dict[str, dict[str, dict[str, object]]]:
        """Padrón de todas las empresas cargadas. Se relee sólo si hubo una carga nueva."""
        version = self.repo.parametros.get(CLAVE_VERSION)
        with self._bloqueo:
            if self._cache is not None and self._cache[0] == version and version is not None:
                return self._cache[1]
            todo = {normalizar_empresa(e): dict(self.repo.padron[e]) for e in list(self.repo.padron)}
            self._cache = (version, todo)
            return todo

    def empresas_cargadas(self) -> set[str]:
        return {empresa for empresa, personas in self._todo().items() if personas}

    def empresas_sin_excel(self) -> list[str]:
        cargadas = self.empresas_cargadas()
        return [e for e in EMPRESAS if e not in cargadas]

    def personas(self, empresa: str) -> list[dict[str, object]]:
        return list(self._todo().get(normalizar_empresa(empresa), {}).values())

    def persona(self, legajo: str) -> dict[str, object] | None:
        legajo = str(legajo).strip()
        for empresa in sorted(self._todo()):
            persona = self._todo()[empresa].get(legajo)
            if persona is not None:
                return persona
        return None

    def por_legajo(self) -> dict[str, dict[str, object]]:
        """Todas las personas cargadas, por legajo. Si un legajo se repite en las dos empresas
        gana la primera en orden alfabético (se avisa al cargar)."""
        resultado: dict[str, dict[str, object]] = {}
        for empresa in sorted(self._todo(), reverse=True):
            resultado.update(self._todo()[empresa])
        return resultado

    # --- Carga del Excel ---------------------------------------------------------------------

    def vista_previa(self, empresa: str, nombre_archivo: str, filas: Sequence[Sequence[object]],
                     actor: str) -> dict[str, object]:
        empresa = normalizar_empresa((empresa or "").strip().upper())
        if empresa not in EMPRESAS:
            raise ValueError("Elegí la empresa del Excel (ENAV o JUVIAR).")
        lectura = leer_personas(filas, self.mapeo())
        if lectura.errores and not lectura.personas:
            raise ValueError(" ".join(lectura.errores[:3]))
        actuales = dict(self.repo.padron.get(empresa, {}))
        traidos = datos_que_trae(lectura.columnas)
        comparacion = comparar(actuales, lectura.personas, traidos)
        avisos = list(lectura.avisos)
        activos = sum(1 for p in actuales.values() if p.get("activo", True))
        if activos and len(comparacion.bajas) > activos * PROPORCION_BAJAS_SOSPECHOSA:
            avisos.insert(0, f"Ojo: esta carga da de baja a {len(comparacion.bajas)} de {activos} personas. "
                             "Revisá que sea el Excel completo de la empresa correcta.")
        otras = {e: p for e, p in self._todo().items() if e != empresa}
        for otra, personas in otras.items():
            repetidos = sorted(legajo for legajo in lectura.personas
                               if legajo in personas and personas[legajo].get("activo", True))
            if repetidos:
                avisos.append(f"Hay {len(repetidos)} legajo(s) que también están en {otra} "
                              f"({', '.join(repetidos[:10])}{'…' if len(repetidos) > 10 else ''}). "
                              "La suite identifica a cada persona por el legajo: revisalo antes de confirmar.")
        faltan = [TITULOS[c] for c, _ in CAMPOS
                  if c not in lectura.columnas and c not in {"apellido_nombre", "apellido", "nombre",
                                                             "sector_codigo", "puesto_codigo"}]
        codigo = uuid4().hex
        momento = self._ahora()
        with self._bloqueo:
            self._limpiar_vencidas(momento)
            self.repo.vistas_previas[codigo] = {
                "empresa": empresa, "archivo": (nombre_archivo or "nexus.xlsx").strip()[:200],
                "personas": lectura.personas, "traidos": sorted(traidos), "creada_por": actor,
                "creada_en": momento.isoformat(), "huella": _huella(actuales),
                "altas": len(comparacion.altas), "cambios": len(comparacion.cambios),
                "bajas": len(comparacion.bajas),
            }
        return {
            "codigo": codigo, "empresa": empresa, "archivo": nombre_archivo, "total": len(lectura.personas),
            "altas": comparacion.altas, "cambios": comparacion.cambios, "bajas": comparacion.bajas,
            "sin_cambios": comparacion.sin_cambios, "errores": lectura.errores, "avisos": avisos,
            "columnas": [{"campo": c, "titulo": TITULOS[c], "encabezado": lectura.columnas[c]}
                         for c, _ in CAMPOS if c in lectura.columnas],
            "columnas_faltantes": faltan, "fila_titulos": lectura.fila_encabezado,
            "primera_carga": not actuales,
        }

    def _limpiar_vencidas(self, momento: datetime) -> None:
        for codigo in list(self.repo.vistas_previas):
            vista = self.repo.vistas_previas.get(codigo) or {}
            creada = datetime.fromisoformat(str(vista.get("creada_en") or momento.isoformat()))
            if momento - creada > VIGENCIA_VISTA_PREVIA:
                self.repo.vistas_previas.pop(codigo, None)

    def confirmar(self, codigo: str, actor: str) -> dict[str, object]:
        momento = self._ahora()
        with self._bloqueo:
            vista = self.repo.vistas_previas.get(codigo)
            if vista is None:
                raise LookupError("La vista previa ya no está (venció o ya se confirmó). Subí el Excel de nuevo.")
            creada = datetime.fromisoformat(str(vista["creada_en"]))
            if momento - creada > VIGENCIA_VISTA_PREVIA:
                self.repo.vistas_previas.pop(codigo, None)
                raise LookupError("La vista previa venció. Subí el Excel de nuevo.")
            empresa = str(vista["empresa"])
            actuales = dict(self.repo.padron.get(empresa, {}))
            if _huella(actuales) != vista["huella"]:
                self.repo.vistas_previas.pop(codigo, None)
                raise ValueError("Mientras tanto alguien cargó otro Excel de esta empresa. Subilo de nuevo para "
                                 "ver la vista previa actualizada.")
            personas: dict[str, dict[str, str]] = vista["personas"]  # type: ignore[assignment]
            traidos = set(vista["traidos"])  # type: ignore[arg-type]
            comparacion = comparar(actuales, personas, traidos)
            self.repo.padron[empresa] = aplicar(actuales, personas, traidos, empresa, momento.isoformat())
            registro = {
                "id": uuid4().hex, "empresa": empresa, "archivo": vista["archivo"], "subido_por": actor,
                "subido_en": momento.isoformat(), "personas": len(personas),
                "altas": [a["legajo"] for a in comparacion.altas],
                "cambios": [c["legajo"] for c in comparacion.cambios],
                "bajas": [b["legajo"] for b in comparacion.bajas],
            }
            self.repo.registrar_carga(registro)
            self.repo.parametros[CLAVE_VERSION] = uuid4().hex
            self.repo.vistas_previas.pop(codigo, None)
            self._cache = None
        return self._vista_carga(registro)

    @staticmethod
    def _vista_carga(registro: Mapping[str, object]) -> dict[str, object]:
        return {**registro, "cantidad_altas": len(registro["altas"]),  # type: ignore[arg-type]
                "cantidad_cambios": len(registro["cambios"]),  # type: ignore[arg-type]
                "cantidad_bajas": len(registro["bajas"])}  # type: ignore[arg-type]

    def cargas(self, empresa: str | None = None) -> list[dict[str, object]]:
        empresa = normalizar_empresa(empresa) if empresa else None
        return [self._vista_carga(r) for r in sorted(self.repo.cargas(), key=lambda r: str(r["subido_en"]),
                                                      reverse=True)
                if not empresa or r["empresa"] == empresa]

    def estado(self) -> list[dict[str, object]]:
        """Por empresa: si ya se cargó un Excel, cuántas personas hay y la última carga."""
        cargas = self.cargas()
        resultado = []
        for empresa in EMPRESAS:
            personas = self.personas(empresa)
            ultima = next((c for c in cargas if c["empresa"] == empresa), None)
            resultado.append({
                "empresa": empresa, "cargado": bool(personas),
                "activos": sum(1 for p in personas if p.get("activo", True)),
                "bajas": sum(1 for p in personas if not p.get("activo", True)),
                "ultima_carga": ultima,
            })
        return resultado

    def listado(self, empresa: str, incluir_bajas: bool = False) -> list[dict[str, object]]:
        personas = [p for p in self.personas(empresa) if incluir_bajas or p.get("activo", True)]
        return sorted(({**p, "nombre_completo": nombre_completo(p)} for p in personas),
                      key=lambda p: str(p["nombre_completo"]))
