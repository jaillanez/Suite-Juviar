from __future__ import annotations

import re
from dataclasses import MISSING, dataclass, fields
from datetime import date, datetime
from enum import StrEnum

from suite_juviar.plataforma.empresas import EMPRESAS as EMPRESAS_DEL_GRUPO
from suite_juviar.plataforma.empresas import normalizar_empresa

_PREFIJO = re.compile(r"^[A-Z]{2,5}$")
_CODIGO_ESCRITO = re.compile(r"^([A-Z]{2,5})[\s\-_.]*0*(\d{1,6})$")


def normalizar_codigo(texto: str) -> str:
    """Código de equipo como lo guarda la suite: «bom-1», «BOM 1» o «BOM1» → «BOM-0001»."""
    limpio = (texto or "").strip().upper()
    hallado = _CODIGO_ESCRITO.match(limpio)
    return f"{hallado.group(1)}-{int(hallado.group(2)):04d}" if hallado else limpio


# Orden de trabajo de taller (OTT): número correlativo de cada salida a un taller externo.
_OTT_ESCRITA = re.compile(r"^OTT[\s\-_.]*0*(\d{1,6})$")


def texto_ott(numero: int | None) -> str:
    """12 → «OTT-0012»; sin número, vacío."""
    return f"OTT-{numero:04d}" if numero else ""


def numero_ott(texto: str) -> int | None:
    """«ott 12», «OTT12» u «OTT-0012» → 12; si no es una OTT, None."""
    hallado = _OTT_ESCRITA.match((texto or "").strip().upper())
    return int(hallado.group(1)) if hallado and int(hallado.group(1)) > 0 else None


# Papeles de una reparación: presupuesto del proveedor y factura o remito valorizado.
CLASES_ADJUNTO = {"presupuesto": "Presupuesto del proveedor", "factura": "Factura o remito valorizado"}
ARCHIVO_MAXIMO = 10 * 1024 * 1024
ADJUNTOS_MAXIMOS = 10
PDF = "application/pdf"


def tipo_de_archivo(contenido: bytes) -> str:
    """Foto (JPG, PNG o WEBP) o PDF, de hasta 10 MB; un PDF cortado o dañado no se acepta."""
    if not contenido:
        raise ValueError("No llegó el archivo: elegilo de nuevo.")
    if len(contenido) > ARCHIVO_MAXIMO:
        raise ValueError("El archivo es muy grande: el máximo es 10 MB.")
    if contenido.startswith(b"%PDF-"):
        if len(contenido) < 200 or b"%%EOF" not in contenido[-2048:]:
            raise ValueError("El PDF está cortado o dañado: volvé a bajarlo o sacale una foto.")
        return PDF
    if contenido.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if contenido[:4] == b"RIFF" and contenido[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("El archivo tiene que ser una foto (JPG, PNG o WEBP) o un PDF.")


FOTOS_IMAGEN = ("image/jpeg", "image/png", "image/webp")


def tipo_de_foto(contenido: bytes) -> str:
    """Sólo fotos (JPG, PNG o WEBP) de hasta 10 MB."""
    tipo = tipo_de_archivo(contenido)
    if tipo not in FOTOS_IMAGEN:
        raise ValueError("Tiene que ser una foto (JPG, PNG o WEBP).")
    return tipo


# El grupo es uno solo; lo que importa es en qué bodega está cada equipo.
BODEGAS = {"chimbas": "Chimbas", "media-agua": "Media Agua", "lavalle": "Lavalle"}
# A qué empresa del grupo se imputa la factura de una reparación.
EMPRESAS = EMPRESAS_DEL_GRUPO
# Qué tan grave es que el equipo se pare: ordena los avisos de mantenimiento.
IMPORTANCIAS = ("alta", "media", "baja")
# Contador de uso del equipo: qué mide, cómo se llama el aparato y la unidad corta.
MEDIDORES = {"horas": ("horómetro", "h"), "ciclos": ("contador de ciclos", "ciclos"),
             "km": ("cuentakilómetros", "km")}
LECTURA_MAXIMA = 1e10  # un contador de ciclos puede pasar los mil millones


def nombre_medidor(medidor: str) -> str:
    return MEDIDORES.get(medidor, MEDIDORES["horas"])[0]


def unidad_medidor(medidor: str) -> str:
    return MEDIDORES.get(medidor, MEDIDORES["horas"])[1]


def texto_numero(valor: float) -> str:
    """1250000 → «1.250.000»; 12,5 → «12,5»."""
    texto = f"{valor:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return texto.removesuffix(",0")


def texto_lectura(valor: float, medidor: str) -> str:
    return f"{texto_numero(valor)} {unidad_medidor(medidor)}"


def estado_guardado(self) -> list[object]:
    return [getattr(self, f.name) for f in fields(self)]


def leer_estado_guardado(self, estado: list[object] | tuple[object, ...]) -> None:
    """Se guarda con pickle. Lo guardado antes de agregar un campo trae menos valores: el
    __setstate__ que arma dataclasses con slots dejaría ese campo sin asignar (AttributeError
    al leerlo), así que los que faltan toman su valor por defecto."""
    campos = fields(self)
    if len(estado) > len(campos):
        raise ValueError(f"{type(self).__name__} guardado tiene más datos de los que se conocen.")
    for campo, valor in zip(campos, estado, strict=False):
        object.__setattr__(self, campo.name, valor)
    for campo in campos[len(estado):]:
        if campo.default is not MISSING:
            valor = campo.default
        elif campo.default_factory is not MISSING:
            valor = campo.default_factory()
        else:
            raise ValueError(f"A {type(self).__name__} guardado le falta «{campo.name}».")
        object.__setattr__(self, campo.name, valor)


def _obligatorio(nombre: str, valor: str | None) -> None:
    if not valor or not valor.strip():
        raise ValueError(f"{nombre} no puede estar vacío.")


@dataclass(frozen=True, slots=True)
class TipoActivo:
    """Clase de bien que se etiqueta: bombas, maquinarias, muebles…"""

    id: str
    nombre: str
    prefijo: str

    def __post_init__(self) -> None:
        _obligatorio("El nombre del tipo", self.nombre)
        if not _PREFIJO.match(self.prefijo):
            raise ValueError("El prefijo del código debe tener de 2 a 5 letras, sin números ni espacios.")


@dataclass(frozen=True, slots=True)
class Sector:
    id: str
    nombre: str
    bodega: str

    def __post_init__(self) -> None:
        _obligatorio("El nombre del sector", self.nombre)
        if self.bodega not in BODEGAS:
            raise ValueError("Elegí la bodega: Chimbas, Media Agua o Lavalle.")


@dataclass(frozen=True, slots=True)
class CentroCosto:
    """Centro de costos al que se imputa lo que se gasta en un equipo. Se da de baja sin borrarlo:
    los equipos y los gastos viejos siguen mostrando a qué centro fueron."""

    id: str
    codigo: str
    nombre: str
    activo: bool = True
    actualizado_por: str = ""
    actualizado_en: datetime | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        _obligatorio("El código del centro de costos", self.codigo)
        _obligatorio("El nombre del centro de costos", self.nombre)
        if len(self.codigo) > 20:
            raise ValueError("El código del centro de costos puede tener hasta 20 caracteres.")

    @property
    def texto(self) -> str:
        return f"{self.codigo} · {self.nombre}"


class EstadoActivo(StrEnum):
    EN_PLANTA = "EN_PLANTA"
    EN_TALLER = "EN_TALLER"
    DE_BAJA = "DE_BAJA"


@dataclass(frozen=True, slots=True)
class Activo:
    codigo: str
    tipo_id: str
    descripcion: str
    sector_id: str
    marca: str = ""
    modelo: str = ""
    numero_serie: str = ""
    estado: EstadoActivo = EstadoActivo.EN_PLANTA
    alta_en: datetime | None = None
    alta_por: str = ""
    baja_motivo: str = ""
    baja_en: datetime | None = None
    baja_por: str = ""
    # Ficha ampliada: todo opcional, los equipos cargados antes quedan con estos valores.
    fecha_instalacion: date | None = None
    proveedor: str = ""
    garantia_hasta: date | None = None
    valor: float | None = None
    datos_tecnicos: str = ""
    importancia: str = ""  # alta | media | baja | "" (sin cargar)
    usa_horometro: bool = False  # tiene contador de uso (horómetro, ciclos o km)
    horas_actuales: float | None = None  # lo que marca el contador, en la unidad de `medidor`
    # Al final: los equipos guardados antes cuentan horas.
    medidor: str = "horas"  # horas | ciclos | km
    # Al final: los equipos guardados antes quedan sin centro de costos.
    centro_costo_id: str = ""

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        _obligatorio("El código", self.codigo)
        if self.medidor not in MEDIDORES:
            raise ValueError("El contador de uso tiene que ser de horas, ciclos o km.")
        _obligatorio("La descripción", self.descripcion)
        _obligatorio("El sector", self.sector_id)
        if self.importancia and self.importancia not in IMPORTANCIAS:
            raise ValueError("La importancia tiene que ser alta, media o baja.")
        if self.valor is not None and not 0 <= self.valor < 1e12:
            raise ValueError("El valor del equipo no puede ser negativo.")
        if self.horas_actuales is not None and not 0 <= self.horas_actuales < LECTURA_MAXIMA:
            raise ValueError("Lo que marca el contador no puede ser negativo.")

    @property
    def nombre_medidor(self) -> str:
        return nombre_medidor(self.medidor)

    @property
    def unidad(self) -> str:
        return unidad_medidor(self.medidor)


@dataclass(frozen=True, slots=True)
class LecturaHorometro:
    """Cada vez que se anota lo que marca el contador de uso (horas, ciclos o km) de un equipo."""

    codigo: str
    horas: float  # el valor leído, en la unidad de `medidor`
    fecha: datetime
    actor: str
    origen: str = "ficha"  # ficha | mantenimiento | celular | whatsapp
    medidor: str = "horas"  # al final: las lecturas guardadas antes son de horómetro
    # Al final: cargada sin señal en el celular, `fecha` es la hora real de la lectura y esta la de llegada.
    recibida_en: datetime | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado


@dataclass(frozen=True, slots=True)
class RepuestoCambiado:
    """Sólo registro de lo que se cambió, sin stock (lo que sale del pañol va por vale de consumo)."""

    descripcion: str
    cantidad: float = 1
    costo: float | None = None

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        _obligatorio("La descripción del repuesto", self.descripcion)
        if not 0 < self.cantidad < 1e6:
            raise ValueError("La cantidad del repuesto tiene que ser más de cero.")
        if self.costo is not None and not 0 <= self.costo < 1e10:
            raise ValueError("El costo del repuesto no puede ser negativo.")


class TipoMovimiento(StrEnum):
    ALTA = "ALTA"
    TRASLADO = "TRASLADO"
    SALIDA_TALLER = "SALIDA_TALLER"
    REGRESO_TALLER = "REGRESO_TALLER"
    BAJA = "BAJA"


@dataclass(frozen=True, slots=True)
class Movimiento:
    codigo: str
    tipo: TipoMovimiento
    fecha: datetime
    actor: str
    desde_sector_id: str | None = None
    hacia_sector_id: str | None = None
    detalle: str = ""


@dataclass(frozen=True, slots=True)
class AdjuntoReparacion:
    """Un papel de la reparación. El archivo se guarda aparte (por su id) para no cargarlo en cada consulta."""

    id: str
    clase: str  # presupuesto | factura
    tipo: str  # image/jpeg | image/png | image/webp | application/pdf
    cargado_por: str
    cargado_en: datetime
    nombre: str = ""
    monto: float | None = None
    numero: str = ""  # número de la factura o del remito valorizado
    origen: str = "gestion"  # gestion | whatsapp

    __getstate__ = estado_guardado
    __setstate__ = leer_estado_guardado

    def __post_init__(self) -> None:
        if self.clase not in CLASES_ADJUNTO:
            raise ValueError("El papel tiene que ser un presupuesto o una factura.")
        if self.monto is not None and not 0 <= self.monto < 1e10:
            raise ValueError("El importe no puede ser negativo.")


@dataclass(frozen=True, slots=True)
class Reparacion:
    """Una salida a taller externo; queda abierta hasta que el equipo vuelve."""

    id: str
    codigo: str
    taller: str
    motivo: str
    salida_en: datetime
    salida_por: str
    regreso_en: datetime | None = None
    regreso_por: str | None = None
    costo: float | None = None
    trabajo_realizado: str = ""
    empresa: str | None = None  # a quién va la factura; se carga al volver del taller
    repuestos: tuple[RepuestoCambiado, ...] = ()  # lo que cambió el taller, sólo registro
    # Al final: las guardadas antes cargan igual (sin número hasta que se les asigna uno, sin papeles).
    numero: int | None = None  # OTT correlativa
    adjuntos: tuple[AdjuntoReparacion, ...] = ()
    # Orden de Compra que Compras cargó en Oracle y alguien con permiso tipea acá (al final: las
    # guardadas antes quedan sin OC).
    oc_numero: str = ""
    oc_importe: float | None = None
    oc_por: str = ""
    oc_en: datetime | None = None

    __getstate__ = estado_guardado

    def __setstate__(self, estado: list[object] | tuple[object, ...]) -> None:
        leer_estado_guardado(self, estado)
        # Las guardadas antes de corregir el nombre traen el código viejo de la empresa.
        object.__setattr__(self, "empresa", normalizar_empresa(self.empresa))

    def __post_init__(self) -> None:
        object.__setattr__(self, "empresa", normalizar_empresa(self.empresa))
        _obligatorio("El taller", self.taller)
        if self.empresa is not None and self.empresa not in EMPRESAS:
            raise ValueError("Elegí a qué empresa va la factura: ENAV o Juviar.")
        _obligatorio("El motivo", self.motivo)
        if self.costo is not None and self.costo < 0:
            raise ValueError("El costo no puede ser negativo.")
        if self.oc_importe is not None and not 0 < self.oc_importe < 1e10:
            raise ValueError("El importe de la orden de compra tiene que ser más de cero.")
        if len(self.adjuntos) > ADJUNTOS_MAXIMOS:
            raise ValueError(f"Una reparación puede tener hasta {ADJUNTOS_MAXIMOS} papeles adjuntos.")

    @property
    def abierta(self) -> bool:
        return self.regreso_en is None

    @property
    def ott(self) -> str:
        return texto_ott(self.numero)

    @property
    def tiene_oc(self) -> bool:
        return bool(self.oc_numero)
