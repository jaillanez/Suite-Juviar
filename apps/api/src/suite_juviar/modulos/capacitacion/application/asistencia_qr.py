"""Asistencia por QR: el QR de cada dictado se muestra sólo en la pantalla de la sala y cambia
cada minuto. Quien asiste lo escanea con su celular, escribe su legajo y su DNI completo y queda
registrado, sólo mientras la ventana del dictado está abierta.

* El QR lleva una referencia fija del dictado y una clave que rota cada 60 segundos
  (HMAC del dictado y del minuto); se acepta la del minuto actual y la del anterior. Una foto del
  QR que circule por WhatsApp deja de servir enseguida. No va impreso en la planilla.
* Al abrir la página con una clave vigente se entrega un pase firmado de 5 minutos para completar
  el formulario: escribir el legajo y el DNI lleva más que un minuto.
* Si el dictado tiene convocados, sólo ellos se pueden registrar; si no, cualquiera del padrón.
* La página es pública: nunca devuelve datos de la persona, sólo «Registrado» o un error
  genérico, y corta los intentos fallidos por equipo y por legajo (el escrito y el real). Los
  contadores viven en memoria: la API de Gestión corre en un solo proceso (infra/gestion).
* Sin señal (finca, sala sin cobertura): la página guarda legajo, DNI, la clave del minuto del QR y
  la hora del celular, y los manda al volver la señal. El servidor busca el minuto cuya clave
  coincide cerca de esa hora (dentro de los días de Parámetros → Celular sin señal) y controla la
  ventana del dictado con ese minuto. Queda la hora del celular y la de llegada.
* La dirección del equipo es la que deja uvicorn: sólo toma X-Forwarded-For de Caddy
  (FORWARDED_ALLOW_IPS), igual que el ingreso y /subir.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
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
CLAVE_SECRETO = "secreto_qr"
SEGUNDOS_QR = 60
SEGUNDOS_PASE = 5 * 60
# Sin señal: cuántos minutos puede estar corrida la hora del celular respecto de la del QR.
MINUTOS_RELOJ_CORRIDO = 30
ERROR_GENERICO = "No pudimos registrar tu asistencia. Revisá el legajo y el DNI."
ERROR_VENCIDO = "El código ya cambió. Escaneá de nuevo el QR que se ve en la pantalla."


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
    """El DNI completo (7 u 8 números, con puntos o sin ellos). Sin ceros a la izquierda."""
    real = _digitos(dni_real).lstrip("0")
    dado = _digitos(escrito).lstrip("0")
    return bool(real) and len(dado) >= 7 and hmac.compare_digest(real, dado)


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

    def _secreto(self) -> bytes:
        secreto = self._parametros.get(CLAVE_SECRETO)
        if not isinstance(secreto, bytes):
            secreto = secrets.token_bytes(32)
            self._parametros[CLAVE_SECRETO] = secreto
        return secreto

    def _firma(self, texto: str) -> str:
        digest = hmac.new(self._secreto(), texto.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest[:15]).decode()

    def _minuto(self) -> int:
        return int(self._ahora().timestamp() // SEGUNDOS_QR)

    def clave_rotativa(self, dictado: Dictado) -> tuple[str, int]:
        """La clave del minuto actual y cuántos segundos le quedan."""
        ahora = self._ahora().timestamp()
        return self._firma(f"qr:{dictado.id}:{self._minuto()}"), SEGUNDOS_QR - int(ahora % SEGUNDOS_QR)

    def clave_vigente(self, dictado: Dictado, clave: str) -> bool:
        minuto = self._minuto()
        clave = (clave or "")[:40]
        return any(hmac.compare_digest(self._firma(f"qr:{dictado.id}:{m}"), clave) for m in (minuto, minuto - 1))

    def _pase(self, dictado: Dictado) -> str:
        vence = int(self._ahora().timestamp()) + SEGUNDOS_PASE
        return f"{vence}.{self._firma(f'pase:{dictado.id}:{vence}')}"

    def _pase_vigente(self, dictado: Dictado, pase: str) -> bool:
        vence, _, firma = (pase or "")[:80].partition(".")
        if not vence.isdigit() or int(vence) < self._ahora().timestamp():
            return False
        return hmac.compare_digest(self._firma(f"pase:{dictado.id}:{vence}"), firma)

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
                "solo_convocados": bool(dictado.convocados),
                "abre": desde.strftime("%H:%M"), "cierra": hasta.strftime("%H:%M"),
                "abre_en": desde.isoformat(), "cierra_en": hasta.isoformat()}

    # --- Registro ------------------------------------------------------------------------

    def _dictado_o_error(self, codigo: str, origen: str) -> Dictado:
        dictado = self.dictado_de(codigo)
        if dictado is None:
            self._limite_equipo.fallo(f"equipo:{origen}")
            raise ErrorQR("codigo", "Este código QR no es válido. Pedile al instructor que lo muestre de nuevo.")
        if self._limite_equipo.bloqueado(f"equipo:{origen}"):
            raise ErrorQR("demasiados", "Demasiados intentos. Esperá unos minutos o avisale al instructor.")
        return dictado

    def abrir(self, codigo: str, clave: str, origen: str) -> dict[str, object]:
        """Al escanear: con la clave del minuto (o del anterior) devuelve el tema y un pase de 5 minutos."""
        dictado = self._dictado_o_error(codigo, origen)
        if not self.clave_vigente(dictado, clave):
            self._limite_equipo.fallo(f"equipo:{origen}")
            raise ErrorQR("vencido", ERROR_VENCIDO)
        return {**self.resumen(dictado), "pase": self._pase(dictado)}

    def momento_de_clave(self, dictado: Dictado, clave: str, hora_dispositivo: str | None,
                         dias: int) -> datetime | None:
        """Sin señal: el minuto en que se escaneó el QR, comprobado con su clave (HMAC del minuto).

        Se busca alrededor de la hora que marcaba el celular (por si tenía la hora corrida) y sólo
        dentro de los días que el celular guarda lo pendiente. La hora que vale es la de la clave,
        no la del celular: una foto del QR sigue sirviendo sólo para el minuto en que se sacó."""
        clave = (clave or "")[:40]
        valor = _hora_dispositivo(hora_dispositivo)
        if not clave or not valor:
            return None
        declarada = datetime.fromisoformat(valor)
        if declarada.tzinfo is None:
            declarada = declarada.replace(tzinfo=ZONA)
        ahora = self._minuto()
        centro = int(declarada.timestamp() // SEGUNDOS_QR)
        piso = ahora - max(1, dias) * 24 * 60
        for minuto in sorted(range(centro - MINUTOS_RELOJ_CORRIDO, centro + MINUTOS_RELOJ_CORRIDO + 1),
                             key=lambda m: abs(m - centro)):
            if piso <= minuto <= ahora and hmac.compare_digest(self._firma(f"qr:{dictado.id}:{minuto}"), clave):
                return datetime.fromtimestamp(minuto * SEGUNDOS_QR, ZONA)
        return None

    def registrar(self, codigo: str, pase: str, legajo: str, dni: str, hora_dispositivo: str | None,
                  origen: str, *, clave: str = "", dias_sin_senal: int = 7) -> Asistencia:
        """Con pase vigente, en el momento. Sin señal, con la clave del minuto del QR: la ventana
        del dictado se controla con la hora en que se escaneó, no con la de llegada."""
        dictado = self._dictado_o_error(codigo, origen)
        momento = self._ahora()
        if not self._pase_vigente(dictado, pase):
            escaneo = self.momento_de_clave(dictado, clave, hora_dispositivo, dias_sin_senal)
            if escaneo is None:
                raise ErrorQR("vencido", ERROR_VENCIDO)
            momento = escaneo
        legajo = (legajo or "").strip()[:20]
        # Se cuenta por lo que se escribió y, si existe, por el legajo real (que «0012» y «12» sumen juntos).
        claves = [f"{dictado.id}:escrito:{legajo.casefold()}"]
        persona = self._obtener(legajo) if self._obtener and legajo else None
        if persona is not None:
            claves.append(f"{dictado.id}:legajo:{persona.legajo}")
        if any(self._limite_legajo.bloqueado(c) for c in claves):
            raise ErrorQR("demasiados", "Demasiados intentos. Esperá unos minutos o avisale al instructor.")
        desde, hasta = self.ventana(dictado)
        if momento < desde:
            raise ErrorQR("todavia_no", f"Todavía no empezó: la asistencia se toma desde las {desde:%H:%M}.")
        if momento > hasta:
            raise ErrorQR("cerrada", "La toma de asistencia de este dictado ya cerró. Avisale al instructor.")
        convocado = persona is not None and (not dictado.convocados or persona.legajo in dictado.convocados)
        if persona is None or not convocado or not dni_coincide(getattr(persona, "dni", ""), dni):
            self._limite_equipo.fallo(f"equipo:{origen}")
            for clave_limite in claves:
                self._limite_legajo.fallo(clave_limite)
            raise ErrorQR("datos", ERROR_GENERICO)
        # Una vez por persona y dictado: si ya figura (por QR, planilla o tablet) no se toca.
        for previa, anulacion in self._repo.asistencias_del_dictado_con_anuladas(dictado.id):
            if previa.participante.legajo == persona.legajo:
                if anulacion is not None:
                    raise ErrorQR("anulada", "Tu asistencia a este dictado fue anulada. Hablá con el instructor.")
                return previa
        asistencia = Asistencia(
            dictado.id, Participante(persona.legajo, persona.nombre_completo), True, None, QR_CELULAR,
            registrada_en=datetime.now(UTC), hora_dispositivo=_hora_dispositivo(hora_dispositivo),
        )
        self._repo.guardar_asistencia(asistencia)
        return asistencia
