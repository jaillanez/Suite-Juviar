"""Carga del Excel de fichadas del reloj: lectura, identificación de cada persona y guardado.

Volver a subir el mismo Excel (o uno que se superpone) no duplica nada: el destino descarta las
fichadas que ya tiene. Cada carga queda en el historial con quién, cuándo, qué archivo y cuántas.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from threading import RLock
from uuid import uuid4

from suite_juviar.plataforma.empresas import EMPRESAS, normalizar_empresa

from ..domain.lectura import (
    CAMPOS,
    MODOS_SIN_TIPO,
    ORDENES_FECHA,
    TITULOS,
    FichadaLeida,
    Identificador,
    completar_tipos,
    leer_fichadas,
    parametros_completos,
    validar_parametros,
)
from ..domain.puertos import DestinoFichadas, PersonasDeEmpresa, RepositorioFichadas

CLAVE_PARAMETROS = "parametros"
# Lo que se guarda del detalle de cada carga (filas sin identificar y con errores).
TOPE_DETALLE = 500


def _ahora() -> datetime:
    return datetime.now(UTC)


class ImportarFichadas:
    def __init__(self, repo: RepositorioFichadas, destino: DestinoFichadas, personas_de: PersonasDeEmpresa,
                 ahora: Callable[[], datetime] = _ahora) -> None:
        self.repo = repo
        self._destino = destino
        self._personas_de = personas_de
        self._ahora = ahora
        self._bloqueo = RLock()

    # --- Parámetros ------------------------------------------------------------------------

    def parametros(self) -> dict[str, object]:
        guardado = self.repo.parametros.get(CLAVE_PARAMETROS)
        extra = guardado if isinstance(guardado, dict) else {}
        return {**parametros_completos(extra), "campos": [{"campo": c, "titulo": t} for c, t in CAMPOS],
                "modos_sin_tipo": [{"valor": k, "titulo": v} for k, v in MODOS_SIN_TIPO.items()],
                "ordenes_fecha": [{"valor": k, "titulo": v} for k, v in ORDENES_FECHA.items()],
                "actualizado_por": extra.get("actualizado_por"), "actualizado_en": extra.get("actualizado_en")}

    def cambiar_parametros(self, datos: Mapping[str, object], actor: str) -> dict[str, object]:
        limpios = validar_parametros(datos)
        self.repo.parametros[CLAVE_PARAMETROS] = {**limpios, "actualizado_por": actor,
                                                  "actualizado_en": self._ahora().isoformat()}
        return self.parametros()

    # --- Carga -----------------------------------------------------------------------------

    def importar(self, empresa: str, nombre_archivo: str, filas: Sequence[Sequence[object]],
                 actor: str) -> dict[str, object]:
        empresa = normalizar_empresa((empresa or "").strip().upper())
        if empresa not in EMPRESAS:
            raise ValueError("Elegí la empresa del Excel (ENAV o JUVIAR).")
        parametros = parametros_completos(self.repo.parametros.get(CLAVE_PARAMETROS))  # type: ignore[arg-type]
        lectura = leer_fichadas(filas, parametros)
        identificador = Identificador(self._personas_de(empresa))
        identificadas: list[tuple[str, FichadaLeida]] = []
        sin_identificar: list[dict[str, object]] = []
        for leida in lectura.registros:
            legajo = identificador.legajo_de(leida)
            if legajo is None:
                sin_identificar.append({"fila": leida.fila, "legajo": leida.legajo, "dni": leida.dni,
                                        "cuil": leida.cuil, "nombre": leida.nombre,
                                        "momento": leida.momento.isoformat(timespec="minutes")})
            else:
                identificadas.append((legajo, leida))
        avisos = list(lectura.avisos)
        if identificador.vacio:
            avisos.insert(0, f"No hay personal cargado de {empresa}: subí primero el Excel de Nexus "
                             "(Legajos → Subir Excel de Nexus) para poder reconocer a cada persona.")
        fichadas = completar_tipos(identificadas, str(parametros["sin_tipo"]))
        with self._bloqueo:
            nuevas = self._destino.guardar_lote(empresa, fichadas) if fichadas else []
            importadas = sum(1 for n in nuevas if n)
            momentos = [f.momento for f in fichadas]
            registro: dict[str, object] = {
                "id": uuid4().hex, "empresa": empresa, "archivo": (nombre_archivo or "reloj.xlsx").strip()[:200],
                "subido_por": actor, "subido_en": self._ahora().isoformat(),
                "leidas": lectura.leidas, "importadas": importadas, "repetidas": len(fichadas) - importadas,
                "sin_identificar": len(sin_identificar), "invalidas": len(lectura.invalidas),
                "tipo_deducido": sum(1 for f in fichadas if f.inferido),
                "personas": len({f.legajo for f in fichadas}),
                "desde": min(momentos).date().isoformat() if momentos else None,
                "hasta": max(momentos).date().isoformat() if momentos else None,
                "columnas": [{"campo": c, "titulo": TITULOS[c], "encabezado": lectura.columnas[c]}
                             for c, _ in CAMPOS if c in lectura.columnas],
                "fila_titulos": lectura.fila_encabezado, "avisos": avisos,
                "detalle_sin_identificar": sin_identificar[:TOPE_DETALLE],
                "detalle_invalidas": lectura.invalidas[:TOPE_DETALLE],
            }
            self.repo.registrar_importacion(registro)
        return registro

    # --- Historial ---------------------------------------------------------------------------

    @staticmethod
    def _resumen(registro: Mapping[str, object]) -> dict[str, object]:
        return {k: v for k, v in registro.items() if not k.startswith("detalle_")}

    def historial(self, empresa: str | None = None) -> list[dict[str, object]]:
        empresa = normalizar_empresa(empresa.strip().upper()) if empresa else None
        registros = sorted(self.repo.importaciones(), key=lambda r: str(r["subido_en"]), reverse=True)
        return [self._resumen(r) for r in registros if not empresa or r["empresa"] == empresa]

    def detalle(self, identificador: str) -> dict[str, object]:
        registro = next((r for r in self.repo.importaciones() if r.get("id") == identificador), None)
        if registro is None:
            raise LookupError("No existe esa carga.")
        return dict(registro)

    def estado(self) -> list[dict[str, object]]:
        """Por empresa, la última carga del reloj."""
        historial = self.historial()
        return [{"empresa": e, "ultima_carga": next((r for r in historial if r["empresa"] == e), None)}
                for e in EMPRESAS]
