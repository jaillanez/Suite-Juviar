from __future__ import annotations

import re
from dataclasses import MISSING, dataclass, fields
from datetime import UTC, date, datetime

from suite_juviar.plataforma.empresas import normalizar_empresa

MARCA_SIMULADA = "DATOS SIMULADOS — SIN VALIDEZ"

# Clase de cada adjunto cifrado del legajo. Los guardados antes no la tienen: son documentos.
TIPO_DOCUMENTO = "DOCUMENTO"
TIPO_FOTO = "FOTO"
TIPO_DDJJ_DOMICILIO = "DDJJ_DOMICILIO"
TIPOS_ADJUNTO = frozenset({TIPO_DOCUMENTO, TIPO_FOTO, TIPO_DDJJ_DOMICILIO})

# Vigencia por defecto de la DDJJ de domicilio; se cambia en Parámetros.
MESES_VIGENCIA_DDJJ_DOMICILIO = 12
TOPE_FOTO = 5 * 1024 * 1024
TOPE_PAPEL_DDJJ = 10 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class PersonaLegajo:
    legajo: str
    nombre_completo: str
    empresa: str
    sector: str
    puesto: str
    # Lo trae la misma fuente maestra (hoy Nexus simulado). Vacío si la fuente no lo informa.
    dni: str = ""
    # Datos del Excel de Nexus que sube RRHH (vacíos con el personal simulado). Siempre al final.
    cuil: str = ""
    convenio: str = ""
    categoria: str = ""
    centro_costos: str = ""
    fecha_ingreso: str = ""
    condicion: str = ""
    correo_nexus: str = ""
    origen: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "empresa", normalizar_empresa(self.empresa))


@dataclass(frozen=True, slots=True)
class Adjunto:
    id: str
    legajo: str
    nombre: str
    contenido: bytes
    activo: bool = True
    dado_baja_por: str | None = None
    dado_baja_en: datetime | None = None
    motivo_baja: str | None = None
    tipo: str = TIPO_DOCUMENTO

    def dar_baja(self, motivo: str, actor: str) -> Adjunto:
        if not motivo.strip():
            raise ValueError("La baja lógica requiere un motivo.")
        return Adjunto(
            self.id, self.legajo, self.nombre, self.contenido, False,
            actor, datetime.now(UTC), motivo.strip(), self.tipo,
        )


def tipo_de_imagen(contenido: bytes) -> str | None:
    """Tipo MIME de una foto JPG, PNG o WEBP según sus primeros bytes; None si no es ninguna."""
    if contenido.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(contenido) > 12 and contenido[:4] == b"RIFF" and contenido[8:12] == b"WEBP":
        return "image/webp"
    return None


def tipo_de_papel(contenido: bytes) -> str | None:
    """El papel firmado de la DDJJ: foto (JPG, PNG, WEBP) o PDF."""
    if contenido.startswith(b"%PDF-"):
        return "application/pdf"
    return tipo_de_imagen(contenido)


def _leer_estado_guardado(self, estado: list[object] | tuple[object, ...]) -> None:
    """Se guarda con pickle: lo guardado antes de agregar un campo trae menos valores y los que
    faltan toman su valor por defecto. Los campos nuevos van siempre al final."""
    campos = fields(self)
    if len(estado) > len(campos):
        raise ValueError(f"{type(self).__name__} guardado tiene más datos de los que se conocen.")
    for campo, valor in zip(campos, estado, strict=False):
        object.__setattr__(self, campo.name, valor)
    for campo in campos[len(estado):]:
        if campo.default is MISSING:
            raise ValueError(f"A {type(self).__name__} guardado le falta «{campo.name}».")
        object.__setattr__(self, campo.name, campo.default)


def _estado(self) -> list[object]:
    return [getattr(self, campo.name) for campo in fields(self)]


@dataclass(frozen=True, slots=True)
class DomicilioDeclarado:
    """Una declaración jurada de domicilio del trabajador. No se corrige ni se borra: una nueva
    la reemplaza como vigente y la anterior queda en el historial."""

    id: str
    legajo: str
    calle: str
    numero: str
    localidad: str
    departamento: str
    provincia: str
    fecha_declaracion: date
    adjunto_id: str
    cargada_por: str
    cargada_en: datetime
    piso_depto: str = ""
    barrio: str = ""
    codigo_postal: str = ""
    referencia: str = ""

    __getstate__ = _estado
    __setstate__ = _leer_estado_guardado

    def __post_init__(self) -> None:
        for nombre, valor in (("La calle", self.calle), ("El número", self.numero),
                              ("La localidad", self.localidad), ("El departamento", self.departamento),
                              ("La provincia", self.provincia)):
            if not valor or not valor.strip():
                raise ValueError(f"{nombre} es obligatorio.")
        for nombre in ("calle", "numero", "localidad", "departamento", "provincia", "piso_depto",
                       "barrio", "codigo_postal", "referencia"):
            valor = getattr(self, nombre)
            if len(valor) > 200:
                raise ValueError("Uno de los datos del domicilio es demasiado largo.")
            object.__setattr__(self, nombre, " ".join(valor.split()))

    def vence_el(self, meses: int) -> date:
        return sumar_meses(self.fecha_declaracion, meses)

    def vencida(self, meses: int, hoy: date) -> bool:
        return self.vence_el(meses) < hoy


def sumar_meses(fecha: date, meses: int) -> date:
    """La misma fecha `meses` después; si ese día no existe (31 de un mes de 30), el último del mes."""
    total = fecha.year * 12 + fecha.month - 1 + meses
    anio, mes = divmod(total, 12)
    mes += 1
    for dia in (fecha.day, 30, 29, 28):
        try:
            return date(anio, mes, dia)
        except ValueError:
            continue
    raise ValueError("Fecha inválida")


def vigente(declaraciones: list[DomicilioDeclarado] | tuple[DomicilioDeclarado, ...]) -> DomicilioDeclarado | None:
    """La última declarada (por fecha de la declaración y, a igual fecha, la última cargada)."""
    return max(declaraciones, key=lambda d: (d.fecha_declaracion, d.cargada_en), default=None)


_CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalizar_correo(correo: str | None) -> str | None:
    """Correo de contacto de la persona; vacío es «sin correo»."""
    valor = (correo or "").strip().lower()
    if not valor:
        return None
    if len(valor) > 200 or not _CORREO.match(valor):
        raise ValueError("El correo no es válido. Escribilo como nombre@dominio.com.")
    return valor


def dni_buscado(texto: str | None) -> str | None:
    """DNI que se busca si el texto es un DNI o un CUIL; None si es otra cosa (apellido, legajo).

    El CUIL tiene 11 números (con guiones o sin ellos) y el DNI son los números 3 al 10.
    Un DNI puede venir con puntos (27.443.110). Se comparan sin ceros a la izquierda."""
    valor = (texto or "").strip()
    digitos = re.sub(r"[\s.\-]", "", valor)
    if not digitos.isdigit():
        return None
    if len(digitos) == 11:
        return digitos[2:10].lstrip("0")
    if 7 <= len(digitos) <= 8:
        return digitos.lstrip("0")
    return None


class FuenteSimuladaEnProduccion(Exception):
    pass
