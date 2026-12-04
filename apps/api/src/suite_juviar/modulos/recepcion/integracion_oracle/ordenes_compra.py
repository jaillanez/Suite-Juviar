"""Órdenes de compra de uva desde Oracle (infra/052): ``python -m ...integracion_oracle.ordenes_compra``.

La uva orgánica se valida por la orden de compra: si la descripción del producto dice
«orgánica» (las palabras están en Gestión → Parámetros → Fila de uva), el productor queda como
orgánico de la temporada. La base DMZ decide cuáles son orgánicas (fila.cargar_ordenes_compra).

Todavía no se sabe de qué vista o tabla de Oracle sale la orden de compra, así que nada está
fijo en el código: la vista y sus columnas se configuran por entorno. Sin RECEPCION_OC_VISTA el
worker no hace nada y la bodega sube las órdenes en Excel desde Gestión (o las carga a mano).

    RECEPCION_OC_VISTA                vista o tabla (puede llevar esquema: ESQUEMA.VISTA)
    RECEPCION_OC_COLUMNA_CUIT         columna con el CUIT del proveedor
    RECEPCION_OC_COLUMNA_NUMERO       columna con el número de la orden
    RECEPCION_OC_COLUMNA_DESCRIPCION  columna con la descripción del producto
    RECEPCION_OC_COLUMNA_FECHA        (opcional) columna de fecha para traer sólo la temporada
    RECEPCION_OC_SEDE                 (opcional) planta cuyo Oracle se lee; por defecto la primera activa
"""

from __future__ import annotations

import logging
import os
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

log = logging.getLogger("recepcion.ordenes_compra")

# Nombre de tabla, vista o columna de Oracle, con esquema opcional. Nada de espacios ni SQL suelto:
# el valor viene del entorno y se pega en la consulta.
_IDENTIFICADOR = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]{0,127}(\.[A-Za-z][A-Za-z0-9_$#]{0,127})?$")
ACTOR = "oracle:ordenes_compra"


def _identificador(nombre: str, valor: str) -> str:
    if not _IDENTIFICADOR.fullmatch(valor):
        raise RuntimeError(f"{nombre} no es un nombre de Oracle válido")
    return valor


@dataclass(frozen=True)
class ConfigOrdenes:
    vista: str
    columna_cuit: str
    columna_numero: str
    columna_descripcion: str
    columna_fecha: str | None = None
    sede: str | None = None

    @classmethod
    def desde_entorno(cls, entorno: dict[str, str] | None = None) -> ConfigOrdenes | None:
        """None si no se configuró la vista: la lectura desde Oracle queda apagada."""
        env = os.environ if entorno is None else entorno
        vista = env.get("RECEPCION_OC_VISTA", "").strip()
        if not vista:
            return None

        def columna(variable: str, obligatoria: bool = True) -> str | None:
            valor = env.get(variable, "").strip()
            if not valor:
                if obligatoria:
                    raise RuntimeError(f"Falta la variable de entorno {variable}")
                return None
            return _identificador(variable, valor)

        return cls(
            vista=_identificador("RECEPCION_OC_VISTA", vista),
            columna_cuit=columna("RECEPCION_OC_COLUMNA_CUIT") or "",
            columna_numero=columna("RECEPCION_OC_COLUMNA_NUMERO") or "",
            columna_descripcion=columna("RECEPCION_OC_COLUMNA_DESCRIPCION") or "",
            columna_fecha=columna("RECEPCION_OC_COLUMNA_FECHA", obligatoria=False),
            sede=env.get("RECEPCION_OC_SEDE", "").strip() or None,
        )

    def consulta(self) -> str:
        sql = (f"SELECT {self.columna_cuit} AS CUIT, {self.columna_numero} AS NUMERO, "
               f"{self.columna_descripcion} AS DESCRIPCION FROM {self.vista}")
        if self.columna_fecha:
            sql += f" WHERE {self.columna_fecha} >= :desde"
        return sql


def temporada_actual(hoy: date) -> int:
    """Igual que la base (fila._temporada_oferta): de junio en adelante, la cosecha que viene."""
    return hoy.year + 1 if hoy.month >= 6 else hoy.year


def inicio_temporada(temporada: int) -> datetime:
    return datetime(temporada - 1, 6, 1)


def normalizar(filas: list[dict[str, Any]]) -> tuple[list[dict[str, str]], int]:
    """Filas de Oracle → [{"cuit", "numero", "descripcion"}] sin repetidas. Devuelve también
    cuántas se descartaron (sin CUIT de 11 números, sin número o sin descripción)."""
    vistas: dict[tuple[str, str], dict[str, str]] = {}
    descartadas = 0
    for fila in filas:
        cuit = re.sub(r"\D", "", str(fila.get("CUIT") or ""))
        numero = fila.get("NUMERO")
        if isinstance(numero, float) and numero.is_integer():
            numero = int(numero)
        numero = str(numero).strip() if numero is not None else ""
        descripcion = " ".join(str(fila.get("DESCRIPCION") or "").split())[:500]
        if len(cuit) != 11 or not 1 <= len(numero) <= 40 or not descripcion:
            descartadas += 1
            continue
        vistas[(cuit, numero)] = {"cuit": cuit, "numero": numero, "descripcion": descripcion}
    return list(vistas.values()), descartadas


def leer_oracle(fuente, config: ConfigOrdenes, desde: datetime) -> list[dict[str, Any]]:
    with fuente.conectar() as conexion, conexion.cursor() as cursor:
        cursor.arraysize = 1000
        if config.columna_fecha:
            cursor.execute(config.consulta(), desde=desde)
        else:
            cursor.execute(config.consulta())
        nombres = [descripcion[0] for descripcion in cursor.description]
        return [dict(zip(nombres, fila)) for fila in cursor]


def publicar(dsn_dmz: str, temporada: int, filas: list[dict[str, str]]) -> dict[str, int]:
    """La base DMZ marca las orgánicas con las palabras de los parámetros (infra/052)."""
    import psycopg
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb

    with psycopg.connect(dsn_dmz, row_factory=dict_row) as conexion:
        fila = conexion.execute(
            "SELECT * FROM fila.cargar_ordenes_compra(%s, %s, 'oracle', %s)",
            (temporada, Jsonb(filas), ACTOR),
        ).fetchone()
    return dict(fila or {})


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    config_oc = ConfigOrdenes.desde_entorno()
    if config_oc is None:
        log.info("sin RECEPCION_OC_VISTA: las órdenes de compra se suben en Excel desde Gestión")
        return 0
    from .config import Config
    from .fuente_oracle import FuenteOracle

    config = Config.desde_entorno()
    sede = next((s for s in config.sedes if s.codigo == config_oc.sede), None) if config_oc.sede else None
    sede = sede or (config.sedes[0] if config.sedes else None)
    if sede is None:
        log.error("no hay ninguna planta activa para leer las órdenes de compra")
        return 1
    temporada = temporada_actual(date.today())
    try:
        crudas = leer_oracle(FuenteOracle(sede, config.usuario, config.clave), config_oc,
                             inicio_temporada(temporada))
        filas, descartadas = normalizar(crudas)
        if not filas:
            log.warning("Oracle no devolvió órdenes de compra válidas (%d descartadas)", descartadas)
            return 0
        resultado = publicar(config.dsn_dmz, temporada, filas)
    except Exception:
        log.exception("no se pudieron leer o publicar las órdenes de compra")
        return 1
    log.info("órdenes de compra %s: %d leídas, %d descartadas, %s", temporada, len(filas), descartadas, resultado)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
