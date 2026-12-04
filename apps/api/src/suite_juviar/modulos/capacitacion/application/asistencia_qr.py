"""Asistencia por QR: cada dictado tiene un código propio que se proyecta o va impreso en la
planilla. Quien asiste lo escanea con su celular, escribe su legajo y su DNI (o los últimos
números) y queda registrado, sólo mientras la ventana del dictado está abierta.

La página es pública: nunca devuelve datos de la persona, sólo «Registrado» o un error genérico,
y corta los intentos fallidos por equipo y por legajo.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from collections.abc import Callable, MutableMapping
from datetime import UTC, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from ..domain.modelos import (
    MINUTOS_ANTES_QR,
    MINUTOS_DESPUES_QR,
    QR_CELULAR,
    Asistencia,
    Dictado,
    Participante,
    ventana_qr,
)
from ..domain.puertos import RepositorioCapacitacion

ZONA = ZoneInfo("America/Argentina/San_Juan")
CLAVE_VENTANA = "ventana_qr"
ERROR_GENERICO = "No pudimos registrar tu asistencia. Revisá el legajo y el DNI."


class PersonaIdentificable(Protocol):
    legajo: str
    nombre_completo: str
    dni: str


ObtenerPersona = Callable[[str], PersonaIdentificable | None]


class ErrorQR(Exception):
    """`motivo`: codigo, todavia_no, cerrada, datos, demasiados. El mensaje se puede mostrar."""

    def __init__(self, motivo: str, mensaje: str) -> None:
        super().__init__(mensaje)
        self.motivo = motivo


class LimiteIntentos:
    """Cuenta los intentos fallidos por clave en una ventana de tiempo (memoria del proceso)."""

    def __init__(self, maximo: int, ventana_s: float, reloj: Callable[[], float] = time.monotonic) -> None:
        self.maximo, self.ventana_s, self._reloj = maximo, ventana_s, reloj
        self._fallas: dict[str, list[float]] = {}
        self._bloqueo = threading.Lock()

    def _recientes(self, clave: str, ahora: float) -> list[float]:
        return [t for t in self._fallas.get(clave, []) if ahora - t < self.ventana_s]

    def bloqueado(self, clave: str) -> bool:
        with self._bloqueo:
            return len(self._recientes(clave, self._reloj())) >= self.maximo

    def fallo(self, clave: str) -> None:
        ahora = self._reloj()
        with self._bloqueo:
            if len(self._fallas) > 5000:
                self._fallas = {k: v for k, v in self._fallas.items() if v and ahora - v[-1] < self.ventana_s}
            self._fallas[clave] = [*self._recientes(clave, ahora), ahora]


def _digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto or "")


def dni_coincide(dni_real: str, escrito: str) -> bool:
    """El DNI completo, o sus últimos números (4 o más). Sin ceros a la izquierda."""
    real = _digitos(dni_real).lstrip("0")
    dado = _digitos(escrito).lstrip("0")
    if not real or len(_digitos(escrito)) < 4:
        return False
    return real == dado if len(dado) >= 7 else real.endswith(_digitos(escrito))


def _hora_dispositivo(texto: str | None) -> str | None:
    """La hora que marcaba el celular, tal como la mandó (ISO 8601). Si no se entiende, nada."""
    valor = (texto or "").strip()[:40]
    if not valor:
        return None
    try:
        datetime.fromisoformat(valor)
    except ValueError:
        return None
    return valor


class AsistenciaPorQR:
    def __init__(
        self,
        repositorio: RepositorioCapacitacion,
        codigos: MutableMapping[str, str],
        codigo_por_dictado: MutableMapping[str, str],
        parametros: MutableMapping[str, object],
        obtener_persona: ObtenerPersona | None = None,
        ahora: Callable[[], datetime] = lambda: datetime.now(ZONA),
        limite_equipo: LimiteIntentos | None = None,
        limite_legajo: LimiteIntentos | None = None,
    ) -> None:
        self._repo = repositorio
        self._codigos = codigos
        self._por_dictado = codigo_por_dictado
        self._parametros = parametros
        self._obtener = obtener_persona
        self._ahora = ahora
        # Una planta entera puede salir a internet con la misma dirección: el tope por equipo es
        # amplio; el que frena adivinar un DNI es el de cada legajo.
        self._limite_equipo = limite_equipo or LimiteIntentos(40, 15 * 60)
        self._limite_legajo = limite_legajo or LimiteIntentos(5, 15 * 60)

    # --- Parámetros ----------------------------------------------------------------------

    def minutos(self) -> tuple[int, int]:
        valor = self._parametros.get(CLAVE_VENTANA)
        if isinstance(valor, dict):
            return int(valor["minutos_antes"]), int(valor["minutos_despues"])
        return MINUTOS_ANTES_QR, MINUTOS_DESPUES_QR

    def vista_parametros(self) -> dict[str, object]:
        valor = self._parametros.get(CLAVE_VENTANA)
        datos = valor if isinstance(valor, dict) else {}
        antes, despues = self.minutos()
        return {"minutos_antes": antes, "minutos_despues": despues,
                "por_defecto": {"minutos_antes": MINUTOS_ANTES_QR, "minutos_despues": MINUTOS_DESPUES_QR},
                "actualizado_por": datos.get("actualizado_por"), "actualizado_en": datos.get("actualizado_en")}

    def guardar_parametros(self, minutos_antes: int, minutos_despues: int, actor: str) -> dict[str, object]:
        for valor in (minutos_antes, minutos_despues):
            if isinstance(valor, bool) or not isinstance(valor, int) or not 0 <= valor <= 24 * 60:
                raise ValueError("Los minutos tienen que ir de 0 a 1440 (un día).")
        self._parametros[CLAVE_VENTANA] = {
            "minutos_antes": minutos_antes, "minutos_despues": minutos_despues,
            "actualizado_por": actor, "actualizado_en": datetime.now(UTC).isoformat(),
        }
        return self.vista_parametros()

    # --- Código de cada dictado ----------------------------------------------------------

    def codigo_de(self, dictado: Dictado) -> str:
        """El código del QR del dictado; se crea la primera vez que se pide y no cambia."""
        codigo = self._por_dictado.get(dictado.id)
        if codigo is None:
            codigo = secrets.token_urlsafe(18)
            self._codigos[codigo] = dictado.id
            self._por_dictado[dictado.id] = codigo
        return codigo

    def dictado_de(self, codigo: str) -> Dictado | None:
        if not codigo or len(codigo) > 64:
            return None
        dictado_id = self._codigos.get(codigo)
        return self._repo.obtener_dictado(dictado_id) if dictado_id else None

    def ventana(self, dictado: Dictado) -> tuple[datetime, datetime]:
        return ventana_qr(dictado, *self.minutos(), ZONA)

    def estado(self, dictado: Dictado) -> str:
        desde, hasta = self.ventana(dictado)
        ahora = self._ahora()
        return "todavia_no" if ahora < desde else "cerrada" if ahora > hasta else "abierta"

    def resumen(self, dictado: Dictado) -> dict[str, object]:
        """Lo que se puede mostrar en público: el tema y el horario, nada de las personas."""
        tema = self._repo.obtener_tema(dictado.tema_id)
        desde, hasta = self.ventana(dictado)
        return {"tema": tema.nombre if tema else "", "fecha": dictado.fecha.isoformat(),
                "horario": dictado.horario, "estado": self.estado(dictado),
                "abre": desde.strftime("%H:%M"), "cierra": hasta.strftime("%H:%M"),
                "abre_en": desde.isoformat(), "cierra_en": hasta.isoformat()}

    # --- Registro ------------------------------------------------------------------------

    def registrar(self, codigo: str, legajo: str, dni: str, hora_dispositivo: str | None,
                  origen: str) -> Asistencia:
        dictado = self.dictado_de(codigo)
        if dictado is None:
            self._limite_equipo.fallo(f"equipo:{origen}")
            raise ErrorQR("codigo", "Este código QR no es válido. Pedile al instructor que lo muestre de nuevo.")
        legajo = (legajo or "").strip()[:20]
        clave_legajo = f"{dictado.id}:{legajo.casefold()}"
        if self._limite_equipo.bloqueado(f"equipo:{origen}") or self._limite_legajo.bloqueado(clave_legajo):
            raise ErrorQR("demasiados", "Demasiados intentos. Esperá unos minutos o avisale al instructor.")
        desde, hasta = self.ventana(dictado)
        ahora = self._ahora()
        if ahora < desde:
            raise ErrorQR("todavia_no", f"Todavía no empezó: la asistencia se toma desde las {desde:%H:%M}.")
        if ahora > hasta:
            raise ErrorQR("cerrada", "La toma de asistencia de este dictado ya cerró. Avisale al instructor.")
        persona = self._obtener(legajo) if self._obtener and legajo else None
        if persona is None or not dni_coincide(getattr(persona, "dni", ""), dni):
            self._limite_equipo.fallo(f"equipo:{origen}")
            self._limite_legajo.fallo(clave_legajo)
            raise ErrorQR("datos", ERROR_GENERICO)
        # Una vez por persona y dictado: si ya figura (por QR, planilla o tablet) no se toca.
        for previa, _anulacion in self._repo.asistencias_del_dictado_con_anuladas(dictado.id):
            if previa.participante.legajo == persona.legajo:
                return previa
        asistencia = Asistencia(
            dictado.id, Participante(persona.legajo, persona.nombre_completo), True, None, QR_CELULAR,
            registrada_en=datetime.now(UTC), hora_dispositivo=_hora_dispositivo(hora_dispositivo),
        )
        self._repo.guardar_asistencia(asistencia)
        return asistencia
