from __future__ import annotations

import hashlib
from pathlib import Path

from suite_juviar.plataforma.persistencia.sqlite_colecciones import (
    BaseColeccionesSQLite,
    ListaSQLite,
    MapaSQLite,
)

from .extracciones_memoria import ExtraccionesEnMemoria
from .memoria import OriginalesEnMemoria


class OriginalesSQLite(OriginalesEnMemoria):
    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self._por_id = MapaSQLite(base, "seleccion.originales")
        self._por_referencia = MapaSQLite(base, "seleccion.referencias")
        # Resumen (SHA-256) de la referencia de los CV borrados por la retención: el mismo mail o
        # mensaje no vuelve a entrar. La referencia en claro no se guarda (lleva el celular).
        self._borrados = MapaSQLite(base, "seleccion.referencias_borradas")

    def existe_referencia(self, referencia_fuente: str) -> bool:
        return super().existe_referencia(referencia_fuente) or _resumen(referencia_fuente) in self._borrados

    def eliminar_original(self, id_original: str) -> bool:
        original = self._por_id.get(id_original)
        if original is None:
            return False
        self._borrados[_resumen(original.referencia_fuente)] = True
        self._por_referencia.pop(original.referencia_fuente, None)
        del self._por_id[id_original]
        return True


def _resumen(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


class DatosCVSQLite:
    """Lo que se borra de un CV por la retención: extracción, confirmaciones, ficha de la IA."""

    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self._mapas = [MapaSQLite(base, espacio) for espacio in (
            "seleccion.extracciones", "seleccion.fichas_ia", "seleccion.lecturas_ia_errores",
            "seleccion.estados_cv")]
        self._confirmaciones = MapaSQLite(base, "seleccion.confirmaciones")

    def borrar(self, cv_id: str) -> None:
        for mapa in self._mapas:
            mapa.pop(cv_id, None)
        for clave in [c for c in self._confirmaciones if isinstance(c, tuple) and c[0] == cv_id]:
            self._confirmaciones.pop(clave, None)


class ProcesoSQLite:
    """Etapas, postulaciones, entrevistas, evaluaciones, ingreso, avisos y parámetros (infra local)."""

    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self.proceso = MapaSQLite(base, "seleccion.proceso")
        self.historial = ListaSQLite(base, "seleccion.proceso_historial")
        self.postulaciones = MapaSQLite(base, "seleccion.postulaciones")
        self.contactos = MapaSQLite(base, "seleccion.contactos")
        self.bajas = MapaSQLite(base, "seleccion.bajas_avisos")
        self.publico = MapaSQLite(base, "seleccion.publico")
        self.tokens_publicos = MapaSQLite(base, "seleccion.publico_tokens")
        self.entrevistas = MapaSQLite(base, "seleccion.entrevistas")
        self.tokens_evaluacion = MapaSQLite(base, "seleccion.evaluacion_tokens")
        self.evaluaciones = MapaSQLite(base, "seleccion.evaluaciones")
        self.ingresos = MapaSQLite(base, "seleccion.ingresos")
        self.avisos = ListaSQLite(base, "seleccion.avisos_postulante")
        self.parametros = MapaSQLite(base, "seleccion.parametros_proceso")
        self.retencion = ListaSQLite(base, "seleccion.retencion")
        self.retenidos = MapaSQLite(base, "seleccion.retenidos")


class ExtraccionesSQLite(ExtraccionesEnMemoria):
    def __init__(self, ruta: str | Path) -> None:
        base = BaseColeccionesSQLite(ruta)
        self._datos = MapaSQLite(base, "seleccion.extracciones")
        self._confirmaciones = MapaSQLite(base, "seleccion.confirmaciones")
        self._consultas = ListaSQLite(base, "seleccion.consultas")


def busquedas_sqlite(ruta: str | Path):
    return MapaSQLite(BaseColeccionesSQLite(ruta), "seleccion.busquedas")


def fichas_ia_sqlite(ruta: str | Path):
    return MapaSQLite(BaseColeccionesSQLite(ruta), "seleccion.fichas_ia")


def lecturas_ia_errores_sqlite(ruta: str | Path):
    """CV que la IA no pudo leer después de los reintentos, con el motivo."""
    return MapaSQLite(BaseColeccionesSQLite(ruta), "seleccion.lecturas_ia_errores")


def consultas_ia_sqlite(ruta: str | Path):
    return ListaSQLite(BaseColeccionesSQLite(ruta), "seleccion.consultas_ia")


def estados_cv_sqlite(ruta: str | Path):
    return MapaSQLite(BaseColeccionesSQLite(ruta), "seleccion.estados_cv")


def historial_estados_sqlite(ruta: str | Path):
    return ListaSQLite(BaseColeccionesSQLite(ruta), "seleccion.estados_historial")


def correo_rrhh_sqlite(ruta: str | Path):
    return MapaSQLite(BaseColeccionesSQLite(ruta), "seleccion.correo_rrhh")
