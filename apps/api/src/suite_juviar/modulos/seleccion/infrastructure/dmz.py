"""Avisos de Selección por WhatsApp: la cola del bot en la base de la fila (DMZ, infra/061).

Gestión no escribe las tablas: usa funciones de la base (rol gestion_tablero) que validan, ponen
topes y no mandan nada a quien pidió la baja.
"""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class PuertaSinConfigurar:
    """Sin conexión a la base de la fila: los avisos quedan anotados como «no salió»."""

    def encolar(self, *args: Any) -> int:
        raise RuntimeError("Falta configurar la conexión con la base de la fila (WhatsApp).")

    def envios(self, ids: list[int]) -> list[dict[str, Any]]:
        return []

    def respuestas(self) -> list[dict[str, Any]]:
        return []

    def confirmar_respuestas(self, ids: list[int]) -> None:
        return None


class PuertaDMZ:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def _conectar(self) -> psycopg.Connection:
        return psycopg.connect(self._dsn, connect_timeout=5, row_factory=dict_row)

    def encolar(self, ref: str, telefono: str, texto: str, plantilla: str, parametros: list[str],
                clave: str) -> int:
        try:
            with self._conectar() as cn:
                fila = cn.execute("SELECT fila.seleccion_encolar(%s, %s, %s, %s, %s, %s) AS id",
                                  (ref, telefono, texto, plantilla, Jsonb(parametros), clave)).fetchone()
        except psycopg.errors.RaiseException as exc:
            raise ValueError(exc.diag.message_primary or "la base rechazó el aviso") from exc
        except psycopg.Error as exc:
            raise RuntimeError("No hubo conexión con la base de la fila.") from exc
        return int(fila["id"])  # type: ignore[index]

    def envios(self, ids: list[int]) -> list[dict[str, Any]]:
        if not ids:
            return []
        with self._conectar() as cn:
            return cn.execute("SELECT * FROM fila.seleccion_envios(%s::bigint[])", (ids[:500],)).fetchall()

    def respuestas(self) -> list[dict[str, Any]]:
        with self._conectar() as cn:
            return cn.execute("SELECT * FROM fila.seleccion_respuestas_pendientes(100)").fetchall()

    def confirmar_respuestas(self, ids: list[int]) -> None:
        if ids:
            with self._conectar() as cn:
                cn.execute("SELECT fila.seleccion_confirmar_respuestas(%s::bigint[])", (ids,))
