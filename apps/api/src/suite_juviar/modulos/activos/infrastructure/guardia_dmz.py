"""Remitos que ve la guardia y mensajes de WhatsApp de mantenimiento, en la base de la fila (infra/041),
y el trabajo hecho que manda el personal de Mantenimiento por WhatsApp (infra/047).

Gestión no escribe las tablas: usa funciones de la base que validan y dejan quién hizo cada cosa.
"""

from __future__ import annotations

import json

import psycopg
from psycopg.rows import dict_row

from ..domain.puertos import MensajeEntrante, Salida, TrabajoEntrante
from ..domain.remitos import Remito


class PuertaSinConfigurar:
    """Sin conexión a la base de la fila (pruebas o servidor sin configurar)."""

    def publicar(self, remito: Remito) -> None:
        raise RuntimeError("Falta configurar la conexión con la guardia.")

    def anular(self, remito_id: str, actor: str) -> None:
        raise RuntimeError("Falta configurar la conexión con la guardia.")

    def salidas(self, remito_ids: list[str]) -> dict[str, Salida]:
        return {}

    def tomar_mensajes(self) -> list[MensajeEntrante]:
        return []

    def confirmar_mensajes(self, ids: list[str]) -> None:
        return None

    def tomar_trabajos(self) -> list[TrabajoEntrante]:
        return []

    def confirmar_trabajos(self, ids: list[str]) -> None:
        return None

    def escribir(self, registro_id, clave, texto, pregunta, opciones) -> bool:
        raise RuntimeError("Falta configurar la conexión con la base de la fila.")

    def personal_mantenimiento(self) -> list[dict]:
        return []

    def encolar_semanal(self, telefono, semana, texto, parametros) -> bool:
        raise RuntimeError("Falta configurar la conexión con la base de la fila.")

    def encolar_aviso_ot(self, telefono, numero, texto, parametros) -> bool:
        raise RuntimeError("Falta configurar la conexión con la base de la fila.")


class PuertaDMZ:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def _conectar(self) -> psycopg.Connection:
        return psycopg.connect(self._dsn, connect_timeout=5, row_factory=dict_row)

    def publicar(self, remito: Remito) -> None:
        assert remito.firma is not None
        items = [{"descripcion": i.descripcion, "codigo": i.codigo, "cantidad": i.cantidad} for i in remito.items]
        try:
            with self._conectar() as cn:
                cn.execute("SELECT fila.publicar_remito(%s, %s::integer, %s, %s, %s, %s::jsonb, %s, %s)",
                           (remito.id, remito.numero, remito.bodega, remito.destino, remito.motivo,
                            json.dumps(items), remito.firma.modo.value, remito.firma.por))
        except psycopg.errors.RaiseException as exc:
            raise ValueError(exc.diag.message_primary or "la base rechazó el remito") from exc

    def anular(self, remito_id: str, actor: str) -> None:
        try:
            with self._conectar() as cn:
                cn.execute("SELECT fila.anular_remito(%s, %s)", (remito_id, actor))
        except psycopg.errors.RaiseException as exc:
            raise ValueError(exc.diag.message_primary or "la base rechazó la anulación") from exc

    def salidas(self, remito_ids: list[str]) -> dict[str, Salida]:
        with self._conectar() as cn:
            filas = cn.execute("SELECT * FROM fila.salidas_remitos(%s::text[])", (remito_ids,)).fetchall()
        return {f["id"]: Salida(f["salio_en"], f["salio_por"]) for f in filas}

    def tomar_mensajes(self) -> list[MensajeEntrante]:
        with self._conectar() as cn:
            filas = cn.execute("SELECT * FROM fila.mensajes_mantenimiento_pendientes(50)").fetchall()
        return [MensajeEntrante(str(f["id"]), f["telefono"], f["nombre"], f["texto"] or "", f["recibido_en"],
                                bytes(f["foto"]) if f["foto"] is not None else None, f["foto_tipo"] or "")
                for f in filas]

    def confirmar_mensajes(self, ids: list[str]) -> None:
        with self._conectar() as cn:
            cn.execute("SELECT fila.confirmar_mensajes_mantenimiento(%s::bigint[])", ([int(i) for i in ids],))

    # --- Trabajo hecho por WhatsApp (infra/047) -----------------------------------------
    def tomar_trabajos(self) -> list[TrabajoEntrante]:
        with self._conectar() as cn:
            filas = cn.execute("SELECT * FROM fila.registros_mantenimiento_pendientes(20)").fetchall()
        return [TrabajoEntrante(str(f["id"]), f["telefono"], f["nombre"], f["bodega"], f["tipo"], f["texto"] or "",
                                f["recibido_en"], bytes(f["archivo"]) if f["archivo"] is not None else None,
                                f["archivo_tipo"] or "", str(f["responde_a"]) if f["responde_a"] else None)
                for f in filas]

    def confirmar_trabajos(self, ids: list[str]) -> None:
        with self._conectar() as cn:
            cn.execute("SELECT fila.confirmar_registros_mantenimiento(%s::bigint[])", ([int(i) for i in ids],))

    def escribir(self, registro_id: str, clave: str, texto: str, pregunta: str | None,
                 opciones: list[str] | None) -> bool:
        try:
            with self._conectar() as cn:
                fila = cn.execute("SELECT fila.escribir_mantenimiento(%s, %s, %s, %s, %s::jsonb) AS nuevo",
                                  (int(registro_id), clave, texto, pregunta,
                                   json.dumps(opciones) if opciones else None)).fetchone()
        except psycopg.errors.RaiseException as exc:
            raise ValueError(exc.diag.message_primary or "la base rechazó el mensaje") from exc
        return bool(fila["nuevo"])

    def personal_mantenimiento(self) -> list[dict]:
        with self._conectar() as cn:
            filas = cn.execute(
                """SELECT telefono, nombre, bodega FROM consulta.telefono_personal
                    WHERE activo AND mantenimiento ORDER BY nombre""").fetchall()
        return [dict(f) for f in filas]

    def encolar_semanal(self, telefono: str, semana: str, texto: str, parametros: list[str]) -> bool:
        try:
            with self._conectar() as cn:
                fila = cn.execute(
                    "SELECT fila.encolar_aviso_semanal_mantenimiento(%s, %s, %s, %s::jsonb) AS nuevo",
                    (telefono, semana, texto, json.dumps(parametros))).fetchone()
        except psycopg.errors.RaiseException as exc:
            raise ValueError(exc.diag.message_primary or "la base rechazó el aviso") from exc
        return bool(fila["nuevo"])

    def encolar_aviso_ot(self, telefono: str, numero: int, texto: str, parametros: list[str]) -> bool:
        try:
            with self._conectar() as cn:
                fila = cn.execute(
                    "SELECT fila.encolar_aviso_ot_mantenimiento(%s, %s::integer, %s, %s::jsonb) AS nuevo",
                    (telefono, numero, texto, json.dumps(parametros))).fetchone()
        except psycopg.errors.RaiseException as exc:
            raise ValueError(exc.diag.message_primary or "la base rechazó el aviso") from exc
        return bool(fila["nuevo"])
