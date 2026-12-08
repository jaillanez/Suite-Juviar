"""La cartelera en la base de la fila (DMZ, infra/056), con el rol gestion_tablero.

Gestión no escribe las tablas: usa funciones de la base que validan y ponen límites.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from suite_juviar.plataforma.empresas import normalizar_empresa


class PuertaSinConfigurar:
    """Sin conexión a la base de la fila (pruebas o servidor sin configurar)."""

    def _falta(self):
        raise RuntimeError("Falta configurar la conexión con la base de la fila.")

    def celulares(self) -> dict[str, str]:
        return self._falta()

    def publicar(self, *args: Any) -> None:
        self._falta()

    def retirar(self, ref: str, actor: str) -> None:
        self._falta()

    def destinatario(self, *args: Any) -> int:
        return self._falta()

    def encolar(self, destinatario_id: int, texto: str, parametros: list[str]) -> int:
        return self._falta()

    def estado(self, refs: list[str]) -> list[dict[str, Any]]:
        return []


class PuertaDMZ:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def _conectar(self) -> psycopg.Connection:
        return psycopg.connect(self._dsn, connect_timeout=5, row_factory=dict_row)

    def _funcion(self, consulta: str, parametros: tuple) -> dict[str, Any] | None:
        try:
            with self._conectar() as cn:
                return cn.execute(consulta, parametros).fetchone()
        except psycopg.errors.RaiseException as exc:
            raise ValueError(exc.diag.message_primary or "la base rechazó el aviso") from exc

    def celulares(self) -> dict[str, str]:
        with self._conectar() as cn:
            filas = cn.execute("SELECT telefono, legajo, empresa FROM consulta.telefono_personal WHERE activo").fetchall()
        return {f"{normalizar_empresa(f['empresa'])}:{f['legajo']}": f["telefono"] for f in filas}

    def publicar(self, ref: str, remitente: str, titulo: str, texto: str, adjunto: bytes | None,
                 adjunto_tipo: str | None, adjunto_nombre: str | None, desde: date, hasta: date,
                 pide_confirmacion: bool, actor: str) -> None:
        self._funcion("SELECT fila.cartelera_publicar(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                      (ref, remitente, titulo, texto, adjunto, adjunto_tipo, adjunto_nombre, desde, hasta,
                       pide_confirmacion, actor))

    def retirar(self, ref: str, actor: str) -> None:
        self._funcion("SELECT fila.cartelera_retirar(%s, %s)", (ref, actor))

    def destinatario(self, ref: str, empresa: str, legajo: str, nombre: str, canal: str, telefono: str | None,
                     token_hash: str) -> int:
        fila = self._funcion("SELECT fila.cartelera_destinatario(%s, %s, %s, %s, %s, %s, %s) AS id",
                             (ref, empresa, legajo, nombre, canal, telefono, token_hash))
        return int(fila["id"])  # type: ignore[index]

    def encolar(self, destinatario_id: int, texto: str, parametros: list[str]) -> int:
        fila = self._funcion("SELECT fila.cartelera_encolar(%s, %s, %s) AS id",
                             (destinatario_id, texto, Jsonb(parametros)))
        return int(fila["id"])  # type: ignore[index]

    def estado(self, refs: list[str]) -> list[dict[str, Any]]:
        with self._conectar() as cn:
            filas = cn.execute("SELECT * FROM fila.cartelera_estado(%s::text[])", (refs,)).fetchall()
        return [{**f, "empresa": normalizar_empresa(f["empresa"])} for f in filas]
