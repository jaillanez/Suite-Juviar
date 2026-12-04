from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Mapping

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from suite_juviar.plataforma.empresas import normalizar_empresa

from ..domain.modelos import TIPO_DOCUMENTO, Adjunto, PersonaLegajo, dni_buscado


class FuenteLegajosSimulada:
    simulada = True

    def __init__(self, personas: list[PersonaLegajo]):
        self._personas = {p.legajo: p for p in personas}

    def obtener(self, legajo: str) -> PersonaLegajo | None:
        return self._personas.get(legajo)

    def buscar(self, *, apellido=None, legajo=None, sector=None, empresa=None, texto=None, dni=None):
        return _filtrar(self._personas.values(), apellido, legajo, sector, empresa, texto, dni)


ORIGEN_EXCEL = "Excel de Nexus"
ORIGEN_SIMULADO = "Nexus simulado"


class FuenteLegajosDesdePuerto:
    """Traduce estructuralmente el puerto existente sin importar RRHH/EPP.

    `extras` devuelve, por legajo, los datos del Excel de Nexus que EPP no usa (CUIL, convenio,
    categoría, centro de costos, fecha de ingreso, condición y mail)."""

    def __init__(self, fuente_existente,
                 extras: Callable[[], Mapping[str, Mapping[str, object]]] | None = None):
        self._fuente = fuente_existente
        self._extras = extras

    @property
    def simulada(self) -> bool:
        return self._fuente.fuente != "NEXUS"

    def _datos_extra(self) -> Mapping[str, Mapping[str, object]]:
        return self._extras() if self._extras is not None else {}

    @staticmethod
    def _proyectar(p, extras: Mapping[str, Mapping[str, object]]) -> PersonaLegajo:
        extra = extras.get(p.legajo)
        if extra is None:
            return PersonaLegajo(p.legajo, p.nombre_completo, p.empresa, p.sector, p.puesto, _dni(p),
                                 origen=ORIGEN_SIMULADO)

        def dato(clave: str) -> str:
            return str(extra.get(clave) or "")
        return PersonaLegajo(
            p.legajo, p.nombre_completo, p.empresa, p.sector, p.puesto, _dni(p),
            cuil=dato("cuil"), convenio=dato("convenio"), categoria=dato("categoria"),
            centro_costos=dato("centro_costos"), fecha_ingreso=dato("fecha_ingreso"),
            condicion=dato("condicion"), correo_nexus=dato("correo"), origen=ORIGEN_EXCEL,
        )

    def obtener(self, legajo: str) -> PersonaLegajo | None:
        persona = self._fuente.obtener(legajo)
        if persona is None:
            return None
        return self._proyectar(persona, self._datos_extra())

    def buscar(self, *, apellido=None, legajo=None, sector=None, empresa=None, texto=None, dni=None):
        extras = self._datos_extra()
        proyectadas = [self._proyectar(p, extras) for p in self._fuente.listar_activos()]
        return _filtrar(proyectadas, apellido, legajo, sector, empresa, texto, dni)

    def buscar_texto(self, texto: str):
        """Busca por cualquier dato que soporte la fuente original (nombre, DNI o legajo)."""
        extras = self._datos_extra()
        return [self._proyectar(p, extras) for p in self._fuente.buscar(texto)]


def _dni(persona) -> str:
    return str(getattr(persona, "dni", "") or "").strip()


def _coincide_dni(persona: PersonaLegajo, filtro: str | None) -> bool:
    """DNI exacto si se escribió un DNI o un CUIL completo; si no, parte del DNI (5 cifras o más,
    para no confundirlo con un número de legajo)."""
    if not filtro:
        return True
    propio = re.sub(r"\D", "", persona.dni).lstrip("0")
    if not propio:
        return False
    buscado = dni_buscado(filtro)
    if buscado is not None:
        return propio == buscado
    digitos = re.sub(r"[\s.\-]", "", filtro)
    return digitos.isdigit() and len(digitos) >= 5 and digitos.lstrip("0") in propio


def _coincide_texto(persona: PersonaLegajo, texto: str | None) -> bool:
    """Un solo cuadro de búsqueda: DNI, CUIL, apellido o legajo."""
    t = (texto or "").strip()
    if not t:
        return True
    if dni_buscado(t) is not None:
        # Un DNI o un CUIL completos identifican a una persona: no se mezcla con legajos parecidos.
        return _coincide_dni(persona, t) or persona.legajo == t
    return (t.casefold() in persona.nombre_completo.casefold() or t.casefold() in persona.legajo.casefold()
            or _coincide_dni(persona, t))


def _filtrar(personas, apellido, legajo, sector, empresa, texto=None, dni=None):
    def contiene(valor: str, filtro: str | None) -> bool:
        return not filtro or filtro.casefold() in valor.casefold()
    empresa = normalizar_empresa(empresa)
    return sorted([
        p for p in personas
        if contiene(p.nombre_completo, apellido) and contiene(p.legajo, legajo)
        and contiene(p.sector, sector) and contiene(p.empresa, empresa)
        and _coincide_dni(p, dni) and _coincide_texto(p, texto)
    ], key=lambda p: (p.nombre_completo, p.legajo))


class AdjuntosCifradosMemoria:
    def __init__(self, clave: bytes):
        if len(clave) not in {16, 24, 32}:
            raise ValueError("La clave AES debe tener 16, 24 o 32 bytes.")
        self._aes = AESGCM(clave)
        self._filas: dict[str, tuple[bytes, bytes]] = {}

    def guardar(self, adjunto: Adjunto) -> None:
        nonce = os.urandom(12)
        plano = json.dumps(
            {"id": adjunto.id, "legajo": adjunto.legajo, "nombre": adjunto.nombre,
             "activo": adjunto.activo, "dado_baja_por": adjunto.dado_baja_por,
             "dado_baja_en": adjunto.dado_baja_en.isoformat() if adjunto.dado_baja_en else None,
             "motivo_baja": adjunto.motivo_baja, "tipo": adjunto.tipo}
        ).encode() + b"\0" + adjunto.contenido
        self._filas[adjunto.id] = (nonce, self._aes.encrypt(nonce, plano, b"legajo-adjunto"))

    def obtener(self, adjunto_id: str) -> Adjunto | None:
        fila = self._filas.get(adjunto_id)
        if fila is None:
            return None
        cabecera, contenido = self._aes.decrypt(fila[0], fila[1], b"legajo-adjunto").split(b"\0", 1)
        datos = json.loads(cabecera)
        from datetime import datetime
        return Adjunto(datos["id"], datos["legajo"], datos["nombre"], contenido,
                       datos.get("activo", True), datos.get("dado_baja_por"),
                       datetime.fromisoformat(datos["dado_baja_en"]) if datos.get("dado_baja_en") else None,
                       datos.get("motivo_baja"), datos.get("tipo") or TIPO_DOCUMENTO)

    def listar(self, legajo: str, incluir_bajas: bool = True) -> list[Adjunto]:
        adjuntos = [self.obtener(i) for i in self._filas]
        return [a for a in adjuntos if a and a.legajo == legajo and (incluir_bajas or a.activo)]

    def reemplazar(self, adjunto: Adjunto) -> None:
        if adjunto.id not in self._filas:
            raise LookupError("Adjunto inexistente")
        self.guardar(adjunto)

    def bytes_persistidos(self, adjunto_id: str) -> bytes:
        return self._filas[adjunto_id][1]
