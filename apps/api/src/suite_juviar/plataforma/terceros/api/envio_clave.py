"""Enlaces para elegir la clave que salen por WhatsApp: Gestión los deja en la cola del bot.

La cola es fila.aviso_personal en la DMZ (infra/048); Gestión escribe con el rol
gestion_tablero sólo a través de las funciones de la base, que validan y ponen límites. El
bot borra el código de la cola apenas lo manda (o cuando deja de intentar).
"""

from __future__ import annotations

import json
from typing import Any

from .tablero_fila import _escribir, _leer


def encolar_enlace_clave(celular: str, plantilla: str, texto: str, parametros: list[str]) -> int:
    """Enlace de Gestión (usuarios): devuelve el número de aviso para seguir el envío."""
    fila = _escribir(
        "SELECT fila.encolar_enlace_clave(%(telefono)s, %(plantilla)s, %(texto)s, %(parametros)s::jsonb) AS id",
        {"telefono": celular, "plantilla": plantilla, "texto": texto, "parametros": json.dumps(parametros)},
    )
    return int(fila["id"])


def estado_envios(avisos: list[int]) -> dict[int, dict[str, Any]]:
    """Número de aviso → {"estado": "enviado" | "fallo" | "pendiente", "momento", "detalle"}."""
    if not avisos:
        return {}
    filas = _leer("SELECT * FROM fila.estado_envios_clave(%(ids)s::bigint[])", {"ids": list(avisos)})
    return {int(f["id"]): {"estado": f["estado"], "momento": f["momento"], "detalle": f["detalle"]} for f in filas}
