"""Elegir la contraseña de Gestión con un enlace: por correo («¿Olvidaste tu contraseña?») o
por WhatsApp (lo manda quien administra los usuarios, al dar de alta o restablecer).

El enlace lleva un código al azar de 256 bits que sirve una sola vez; el del correo vence a
los 30 minutos y el de WhatsApp a las 24 horas. Pedir otro anula los anteriores. Del código
sólo se guarda el SHA-256.
"""

from __future__ import annotations

from datetime import timedelta

VIGENCIA_ENLACE = timedelta(minutes=30)
VIGENCIA_ENLACE_WHATSAPP = timedelta(hours=24)
VENTANA_PEDIDOS = timedelta(hours=1)
PEDIDOS_POR_CORREO = 3  # por hora
PEDIDOS_POR_ORIGEN = 10  # por hora, sumando todos los correos pedidos desde el mismo equipo

RESPUESTA_PEDIDO = (
    "Si el correo está registrado, te mandamos un enlace para elegir una contraseña nueva. "
    "Revisá tu bandeja de entrada (y la de correo no deseado). El enlace vence en 30 minutos."
)
ASUNTO_CORREO = "Suite Juviar: elegí una contraseña nueva"


def cuerpo_correo(enlace: str) -> str:
    return (
        "Hola:\n\n"
        "Pediste elegir una contraseña nueva para entrar a Gestión de Suite Juviar. "
        "Abrí este enlace:\n\n"
        f"{enlace}\n\n"
        "El enlace vence en 30 minutos y sirve una sola vez.\n"
        "Si no lo pediste, ignorá este correo: tu contraseña no cambia.\n"
    )


# Lo que ve la persona por WhatsApp. El texto es el mismo de la plantilla enlace_clave_gestion
# (apps/consulta/.../bot/plantillas.py); si Meta todavía no la aprobó, sale como texto con el enlace.
ACCESO_GESTION = "Gestión de Suite Juviar"
PLANTILLA_WHATSAPP = "enlace_clave_gestion"


def texto_whatsapp(acceso: str, usuario: str, enlace: str) -> str:
    return (
        f"Hola. Te dieron acceso a {acceso} con el usuario {usuario}. "
        f"Abrí este enlace para elegir tu clave:\n{enlace}\n\n"
        "El enlace vence en 24 horas y sirve una sola vez."
    )


MENSAJE_ENLACE_VENCIDO = (
    "El enlace ya se usó o venció. Pedí uno nuevo desde «¿Olvidaste tu contraseña?» "
    "o a quien te dio el acceso."
)


class EnvioWhatsAppFallido(Exception):
    """No se pudo dejar el WhatsApp para mandar (sin celular, base de la DMZ caída, límite)."""


class EnlaceDeRecuperacionInvalido(Exception):
    """El enlace no existe, ya se usó, venció o la cuenta está inactiva."""
