"""Envía a revisión de Meta las plantillas del catálogo que todavía no están en la cuenta.

Uso (con META_TOKEN y META_CUENTA_ID cargadas, por ejemplo desde /etc/suite/bot.env):

    python -m consulta_publica.bot.registrar_plantillas            # crea las que faltan
    python -m consulta_publica.bot.registrar_plantillas --listar   # sólo muestra el estado
    python -m consulta_publica.bot.registrar_plantillas --actualizar NOMBRE...  # manda el texto nuevo

Las que ya existen (en cualquier estado) no se tocan: se puede correr las veces que haga falta.
Con --actualizar, las nombradas que Meta rechazó o aprobó se mandan de nuevo con el texto del
catálogo (Meta no deja cambiar una que está en revisión).
Meta revisa cada plantilla nueva; el estado pasa de PENDING a APPROVED o REJECTED.
"""

from __future__ import annotations

import os
import sys

from .meta_cloud import ClienteMeta, ConfigMeta, ErrorMeta
from .plantillas import CATALOGO


def _cliente() -> ClienteMeta:
    token = os.environ.get("META_TOKEN", "").strip()
    cuenta = os.environ.get("META_CUENTA_ID", "").strip()
    if not token or not cuenta:
        raise RuntimeError("Faltan las variables de entorno META_TOKEN y META_CUENTA_ID")
    version = os.environ.get("META_VERSION", "").strip() or "v23.0"
    return ClienteMeta(ConfigMeta(token=token, numero_id="", version=version, cuenta_id=cuenta))


def _existente(existentes: list[dict], idioma: str) -> dict | None:
    return next((p for p in existentes if p.get("language") == idioma), None)


def _estado(existentes: list[dict], idioma: str) -> str | None:
    for plantilla in existentes:
        if plantilla.get("language") == idioma:
            motivo = plantilla.get("rejected_reason")
            estado = str(plantilla.get("status") or "?")
            return f"{estado} ({motivo})" if motivo and motivo != "NONE" else estado
    return None


def registrar(cliente: ClienteMeta, listar: bool = False, salida=print, actualizar: frozenset[str] = frozenset()) -> int:
    """Devuelve cuántas plantillas no se pudieron crear (0 si salió todo bien)."""
    fallas = 0
    for plantilla in CATALOGO.values():
        try:
            existentes = cliente.plantillas(plantilla.nombre)
            estado = _estado(existentes, plantilla.idioma)
        except ErrorMeta as exc:
            salida(f"{plantilla.nombre}: no se pudo consultar ({exc})")
            fallas += 1
            continue
        if plantilla.nombre in actualizar and estado is not None and not listar:
            anterior = _existente(existentes, plantilla.idioma) or {}
            if str(anterior.get("status")) not in {"REJECTED", "APPROVED", "PAUSED"}:
                salida(f"{plantilla.nombre}: {estado}; Meta no deja cambiarla en este estado")
                continue
            try:
                cliente.editar_plantilla(str(anterior.get("id") or ""), plantilla.para_registrar())
            except (ErrorMeta, ValueError) as exc:
                salida(f"{plantilla.nombre}: Meta no aceptó el cambio ({exc})")
                fallas += 1
                continue
            salida(f"{plantilla.nombre}: texto nuevo enviado a revisión")
            continue
        if estado is not None or listar:
            salida(f"{plantilla.nombre}: {estado or 'no está en la cuenta'}")
            continue
        if plantilla.documento:
            # Meta pide un PDF de ejemplo ya subido: se carga a mano en el Administrador de WhatsApp.
            salida(f"{plantilla.nombre}: lleva un PDF; cargala a mano en el Administrador de WhatsApp "
                   "con el mismo nombre y texto")
            continue
        try:
            respuesta = cliente.crear_plantilla(plantilla.para_registrar())
        except ErrorMeta as exc:
            salida(f"{plantilla.nombre}: Meta no la aceptó ({exc})")
            fallas += 1
            continue
        salida(f"{plantilla.nombre}: enviada a revisión, {respuesta.get('status') or 'PENDING'}")
    return fallas


def main(argumentos: list[str]) -> int:
    opciones = argumentos[1:]
    actualizar = frozenset(opciones[opciones.index("--actualizar") + 1:]) if "--actualizar" in opciones else frozenset()
    resto = opciones[:opciones.index("--actualizar")] if "--actualizar" in opciones else opciones
    if any(a != "--listar" for a in resto) or ("--actualizar" in opciones and not actualizar) \
            or any(n not in CATALOGO for n in actualizar):
        print("uso: python -m consulta_publica.bot.registrar_plantillas [--listar] [--actualizar NOMBRE...]")
        return 2
    return 1 if registrar(_cliente(), listar="--listar" in resto, actualizar=actualizar) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
