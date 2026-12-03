"""«Mis contactos» del bot (infra/050): lo que necesita el diálogo, sin SQL.

Quien administra los contactos de un productor ve sus celulares, invita a un chofer o
contratista y puede quitarlo. El invitado no queda agregado hasta que él mismo escribe al bot y
acepta: así nunca se da acceso a un número cualquiera sin que su dueño lo sepa. Al aceptar queda
con «ver informes» y recibe los avisos de turnos y los comprobantes de descarga.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

PREFIJO = "549"
TAREA_ADMINISTRAR = "administrar_contactos"


@dataclass(frozen=True)
class ContactoVinculado:
    telefono: str
    tareas: frozenset[str]
    invitado: bool = False  # invitación sin contestar todavía

    @property
    def administra(self) -> bool:
        return TAREA_ADMINISTRAR in self.tareas


@dataclass(frozen=True)
class Invitacion:
    id: int
    clientecuit: str
    productor: str


class ContactoRechazado(Exception):
    """La base no dejó invitar o quitar; el mensaje es el motivo (ver ``motivo_en_palabras``)."""


class Contactos(Protocol):
    def listar(self, clientecuit: str) -> list[ContactoVinculado]: ...
    def invitar(self, clientecuit: str, telefono: str) -> Invitacion: ...
    def quitar(self, clientecuit: str, telefono: str) -> str: ...


MOTIVOS = {
    "sin_permiso": "sólo quien administra los contactos puede agregarlos o quitarlos.",
    "celular_invalido": "ese número no parece un celular. Escribilo con el código de área, por ejemplo 264 412 3456.",
    "es_el_mismo": "ese es tu propio número.",
    "ya_es_contacto": "ese celular ya es contacto de esta cuenta.",
    "es_personal": "ese celular está cargado como personal de la empresa. Pedíselo a la bodega.",
    "tope_invitaciones": "ya mandaste muchas invitaciones hoy. Probá de nuevo mañana.",
    "es_administrador": "ese celular administra los contactos. Para quitarlo, pedíselo a la bodega.",
    "no_es_contacto": "ese celular ya no es contacto de esta cuenta.",
}


def motivo_en_palabras(codigo: str) -> str:
    return MOTIVOS.get(codigo, "no se pudo hacer. Probá de nuevo en un rato.")


def normalizar_celular(texto: str | None) -> str | None:
    """El celular como lo usa WhatsApp (549 + área + número) o None. Igual que
    ``suite_juviar.plataforma.terceros.telefono.normalizar`` y ``consulta.celular_whatsapp``."""
    digitos = re.sub(r"\D", "", texto or "")
    if not digitos:
        return None
    digitos = digitos.removeprefix("00")
    if digitos.startswith("54"):
        digitos = digitos[2:].removeprefix("9")
    digitos = digitos.removeprefix("0")
    if len(digitos) == 12:
        for largo_area in (2, 3, 4):
            if digitos[largo_area:largo_area + 2] == "15":
                digitos = digitos[:largo_area] + digitos[largo_area + 2:]
                break
    return PREFIJO + digitos if re.fullmatch(r"\d{10}", digitos) else None


def mostrar_celular(telefono: str) -> str:
    """«+54 9 264 4123456», como lo muestra Gestión."""
    if not telefono.startswith(PREFIJO) or len(telefono) != 13:
        return telefono
    nacional = telefono.removeprefix(PREFIJO)
    return f"+54 9 {nacional[:3]} {nacional[3:]}"


def que_puede(contacto: ContactoVinculado) -> str:
    if contacto.invitado:
        return "invitado, falta que acepte"
    if contacto.administra:
        return "administra los contactos"
    if "pedir_turnos" in contacto.tareas:
        return "ofrece uva y ve informes" if "ver_informes" in contacto.tareas else "ofrece uva"
    return "ve informes, avisos y comprobantes"
