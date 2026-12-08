"""Registro de los envíos recibidos desde el celular y parámetros de «trabajar sin señal».

Tabla propia en la base SQLite de los módulos de Gestión (no hace falta migración: se crea sola).
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

DIAS_PENDIENTES = 7  # cuántos días guarda el celular lo que no pudo enviar
KB_FOTO = 450  # tope de cada foto, ya comprimida en el celular
LIMITES = {"dias_pendientes": (1, 60), "kb_maximo_foto": (100, 3000)}
POR_DEFECTO = {"dias_pendientes": DIAS_PENDIENTES, "kb_maximo_foto": KB_FOTO}
# Un envío «en curso» que quedó colgado (se cayó el proceso) se puede retomar pasado este tiempo.
EN_CURSO_VENCE = timedelta(minutes=5)
# Lo ya respondido se conserva para contestar reintentos y como constancia de las dos horas.
CONSERVAR_DIAS = 120


@dataclass(frozen=True, slots=True)
class EnvioGuardado:
    id: str
    ruta: str
    actor: str
    momento_carga: str | None
    recibido_en: str
    estado: str  # en_curso | listo
    respuesta: str | None
    actualizado_en: str


def ruta_por_defecto() -> str:
    return os.getenv("SJ_MODULOS_SQLITE_PATH") or str(Path(__file__).parents[3] / "datos" / "modulos.sqlite3")


class AlmacenSinSenal:
    def __init__(self, ruta: str | Path, reloj=lambda: datetime.now(UTC)) -> None:
        ruta = Path(ruta)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        self._cn = sqlite3.connect(str(ruta), check_same_thread=False, isolation_level=None)
        self._cn.execute("PRAGMA journal_mode=WAL")
        self._cn.execute("PRAGMA busy_timeout=5000")
        self._cn.execute(
            """CREATE TABLE IF NOT EXISTS sin_senal_envio (
                   id TEXT PRIMARY KEY,
                   ruta TEXT NOT NULL,
                   actor TEXT NOT NULL,
                   momento_carga TEXT,
                   recibido_en TEXT NOT NULL,
                   estado TEXT NOT NULL,
                   respuesta TEXT,
                   actualizado_en TEXT NOT NULL
               )"""
        )
        self._cn.execute(
            """CREATE TABLE IF NOT EXISTS sin_senal_parametro (
                   clave TEXT PRIMARY KEY,
                   valor INTEGER NOT NULL,
                   actualizado_por TEXT,
                   actualizado_en TEXT
               )"""
        )
        self._bloqueo = threading.Lock()
        self._reloj = reloj
        self._purgado: datetime | None = None

    # --- Envíos ---------------------------------------------------------------------------

    def _fila(self, envio_id: str) -> EnvioGuardado | None:
        fila = self._cn.execute(
            "SELECT id,ruta,actor,momento_carga,recibido_en,estado,respuesta,actualizado_en"
            " FROM sin_senal_envio WHERE id=?", (envio_id,)).fetchone()
        return EnvioGuardado(*fila) if fila else None

    def obtener(self, envio_id: str) -> EnvioGuardado | None:
        with self._bloqueo:
            return self._fila(envio_id)

    def reservar(self, envio_id: str, ruta: str, actor: str, momento: datetime | None) -> EnvioGuardado | None:
        """Marca el envío «en curso». Devuelve None si es nuevo (hay que registrarlo) o lo que ya había."""
        ahora = self._reloj()
        with self._bloqueo:
            self._purgar(ahora)
            previo = self._fila(envio_id)
            if previo is not None:
                colgado = previo.estado == "en_curso" and \
                    datetime.fromisoformat(previo.actualizado_en) < ahora - EN_CURSO_VENCE
                if not colgado:
                    return previo
                self._cn.execute("DELETE FROM sin_senal_envio WHERE id=?", (envio_id,))
            self._cn.execute(
                "INSERT INTO sin_senal_envio(id,ruta,actor,momento_carga,recibido_en,estado,respuesta,actualizado_en)"
                " VALUES (?,?,?,?,?,'en_curso',NULL,?)",
                (envio_id, ruta, actor, momento.isoformat() if momento else None, ahora.isoformat(),
                 ahora.isoformat()))
            return None

    def terminar(self, envio_id: str, respuesta: object) -> None:
        with self._bloqueo:
            self._cn.execute(
                "UPDATE sin_senal_envio SET estado='listo', respuesta=?, actualizado_en=? WHERE id=?",
                (json.dumps(respuesta, ensure_ascii=False), self._reloj().isoformat(), envio_id))

    def liberar(self, envio_id: str) -> None:
        """El registro falló: se borra la reserva para que un reintento corregido pueda entrar."""
        with self._bloqueo:
            self._cn.execute("DELETE FROM sin_senal_envio WHERE id=? AND estado='en_curso'", (envio_id,))

    def _purgar(self, ahora: datetime) -> None:
        if self._purgado and ahora - self._purgado < timedelta(hours=6):
            return
        self._purgado = ahora
        corte = (ahora - timedelta(days=max(CONSERVAR_DIAS, 2 * self._valor("dias_pendientes")))).isoformat()
        self._cn.execute("DELETE FROM sin_senal_envio WHERE recibido_en < ?", (corte,))

    # --- Parámetros -----------------------------------------------------------------------

    def _valor(self, clave: str) -> int:
        fila = self._cn.execute("SELECT valor FROM sin_senal_parametro WHERE clave=?", (clave,)).fetchone()
        return int(fila[0]) if fila else POR_DEFECTO[clave]

    def parametros(self) -> dict[str, object]:
        with self._bloqueo:
            filas = self._cn.execute(
                "SELECT clave,valor,actualizado_por,actualizado_en FROM sin_senal_parametro").fetchall()
        guardados = {f[0]: f for f in filas}
        ultimo = max((f for f in filas if f[3]), key=lambda f: f[3], default=None)
        return {**{c: int(guardados[c][1]) if c in guardados else v for c, v in POR_DEFECTO.items()},
                "por_defecto": dict(POR_DEFECTO),
                "actualizado_por": ultimo[2] if ultimo else None,
                "actualizado_en": ultimo[3] if ultimo else None}

    def dias_pendientes(self) -> int:
        with self._bloqueo:
            return self._valor("dias_pendientes")

    def guardar_parametros(self, valores: dict[str, int], actor: str) -> dict[str, object]:
        for clave, valor in valores.items():
            if clave not in LIMITES:
                raise ValueError(f"Parámetro desconocido: {clave}.")
            minimo, maximo = LIMITES[clave]
            if isinstance(valor, bool) or not isinstance(valor, int) or not minimo <= valor <= maximo:
                raise ValueError(f"«{clave}» tiene que ir de {minimo} a {maximo}.")
        ahora = self._reloj().isoformat()
        with self._bloqueo:
            for clave, valor in valores.items():
                self._cn.execute(
                    "INSERT INTO sin_senal_parametro(clave,valor,actualizado_por,actualizado_en) VALUES (?,?,?,?)"
                    " ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor,"
                    " actualizado_por=excluded.actualizado_por, actualizado_en=excluded.actualizado_en",
                    (clave, valor, actor, ahora))
        return self.parametros()
