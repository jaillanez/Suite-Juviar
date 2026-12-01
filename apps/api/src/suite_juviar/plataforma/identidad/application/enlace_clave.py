"""Enlace por WhatsApp para que una persona elija su contraseña de Gestión.

Lo pide quien administra los usuarios al dar de alta o al restablecer la contraseña, si la
persona tiene celular cargado. Usa el mismo mecanismo que «¿Olvidaste tu contraseña?»: un
código al azar de 256 bits, de un solo uso, del que sólo se guarda el SHA-256 y que lleva a
``/restablecer``; éste vence a las 24 horas. El mensaje lo deja Gestión en la cola del bot en
la DMZ y el bot lo manda con la plantilla ``enlace_clave_gestion`` (o como texto, si Meta
todavía no la aprobó).

El código nunca va a la bitácora ni a los registros: la bitácora dice a qué celular se mandó
(sólo los últimos 4 números).
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from ..domain.recuperacion import (
    ACCESO_GESTION,
    PLANTILLA_WHATSAPP,
    VIGENCIA_ENLACE_WHATSAPP,
    EnvioWhatsAppFallido,
    texto_whatsapp,
)
from ..domain.usuarios import Usuario
from .ingreso import RepositorioUsuarios, ultimos_digitos

registro = logging.getLogger(__name__)

# (celular, plantilla, texto, parámetros de la plantilla) → número de aviso en la cola del bot.
EncolarWhatsApp = Callable[[str, str, str, list[str]], int]
# Números de aviso → {número: {"estado": "enviado" | "fallo" | "pendiente", "momento": ...}}.
EstadoEnvios = Callable[[list[int]], dict[int, dict[str, object]]]


class RepositorioEnlaces(Protocol):
    def reemplazar_enlace(self, usuario_id: str, token_sha256: str, vence: datetime,
                          ahora: datetime) -> None: ...
    def anular_enlaces_de(self, usuario_id: str) -> None: ...
    def anotar_envio_whatsapp(self, usuario_id: str, aviso_id: int, momento: datetime) -> None: ...
    def envios_whatsapp(self) -> dict[str, tuple[int, str]]: ...


class ServicioEnlaceClave:
    def __init__(
        self,
        usuarios: RepositorioUsuarios,
        enlaces: RepositorioEnlaces,
        encolar: EncolarWhatsApp,
        url_publica: str,
        estado: EstadoEnvios | None = None,
        reloj: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.usuarios = usuarios
        self.enlaces = enlaces
        self.encolar = encolar
        self.estado = estado
        self.url_publica = url_publica.rstrip("/")
        self.reloj = reloj

    def enviar(self, actor: str, usuario: Usuario) -> str:
        """Deja el WhatsApp en la cola y devuelve los últimos dígitos del celular.

        Si no se puede, el enlace nuevo se anula (y los anteriores ya quedaron anulados)."""
        if not usuario.celular:
            raise EnvioWhatsAppFallido("Esa persona no tiene celular cargado.")
        if not usuario.activo:
            raise EnvioWhatsAppFallido("La cuenta está sin acceso: activala antes de mandar el enlace.")
        token = secrets.token_urlsafe(32)  # 256 bits
        ahora = self.reloj()
        self.enlaces.reemplazar_enlace(
            usuario.id, hashlib.sha256(token.encode()).hexdigest(), ahora + VIGENCIA_ENLACE_WHATSAPP, ahora)
        # Por texto, el código va después de «#» (no viaja al servidor). El botón de la plantilla
        # tiene la dirección fija en Meta y el código como sufijo: /restablecer/?t=<código>.
        enlace = f"{self.url_publica}/restablecer/#{token}"
        try:
            aviso = self.encolar(usuario.celular, PLANTILLA_WHATSAPP,
                                 texto_whatsapp(ACCESO_GESTION, usuario.email, enlace),
                                 [ACCESO_GESTION, usuario.email, token])
        except Exception as exc:
            self.enlaces.anular_enlaces_de(usuario.id)
            motivo = getattr(exc, "detail", None) or "no se pudo dejar el mensaje para el bot"
            registro.warning("No se pudo encolar el enlace de clave por WhatsApp: %s", type(exc).__name__)
            self.usuarios.registrar_evento(actor, "ENLACE_CLAVE_ERROR", f"{usuario.email}: {motivo}"[:200])
            raise EnvioWhatsAppFallido(f"No se pudo mandar el WhatsApp: {motivo}") from exc
        self.enlaces.anotar_envio_whatsapp(usuario.id, aviso, ahora)
        destino = ultimos_digitos(usuario.celular)
        self.usuarios.registrar_evento(
            actor, "ENLACE_CLAVE_WHATSAPP", f"{usuario.email}: enlace de clave enviado por WhatsApp a {destino}")
        return destino

    def estados(self) -> dict[str, dict[str, object]]:
        """usuario_id → estado del último enlace mandado por WhatsApp (vacío si no se puede saber)."""
        envios = self.enlaces.envios_whatsapp()
        if not envios or self.estado is None:
            return {}
        try:
            por_aviso = self.estado([aviso for aviso, _ in envios.values()])
        except Exception:  # noqa: BLE001 - la lista de usuarios se muestra igual
            registro.warning("No se pudo leer el estado de los WhatsApp de clave", exc_info=True)
            return {}
        return {
            usuario_id: {**por_aviso[aviso], "pedido_en": momento}
            for usuario_id, (aviso, momento) in envios.items() if aviso in por_aviso
        }
