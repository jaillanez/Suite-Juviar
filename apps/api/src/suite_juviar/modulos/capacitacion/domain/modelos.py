from __future__ import annotations

from dataclasses import MISSING, dataclass, fields
from datetime import date, datetime, time, timedelta, tzinfo
from uuid import UUID


def _obligatorio(nombre: str, valor: str) -> None:
    if not valor or not valor.strip():
        raise ValueError(f"{nombre} no puede estar vacío")


def _leer_estado_guardado(self, estado: list[object] | tuple[object, ...]) -> None:
    """Se guarda con pickle. Lo guardado antes de agregar un campo trae menos valores: el
    __setstate__ que arma dataclasses con slots dejaría ese campo sin asignar (AttributeError
    al leerlo), así que los que faltan toman su valor por defecto. Los campos nuevos van al final."""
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
class Tema:
    id: str
    nombre: str
    horas: float
    periodicidad_meses: int | None = None

    def __post_init__(self) -> None:
        _obligatorio("El identificador del tema", self.id)
        _obligatorio("El nombre del tema", self.nombre)
        if (
            isinstance(self.horas, bool)
            or not isinstance(self.horas, int | float)
            or self.horas <= 0
        ):
            raise ValueError("Las horas del tema deben ser mayores a cero")
        if self.periodicidad_meses is not None and self.periodicidad_meses <= 0:
            raise ValueError("La periodicidad debe ser mayor a cero")


@dataclass(frozen=True, slots=True)
class Dictado:
    id: str
    tema_id: str
    fecha: date
    instructor: str
    duracion_horas: float = 1.0
    convocatoria_tipo: str | None = None
    convocatoria_detalle: str | None = None
    convocados: tuple[str, ...] = ()
    # Turno del dictado, con el mismo «desde/hasta» que los cronogramas de Turnos.
    # Van al final: los dictados guardados antes no los tienen y se leen sin horario.
    hora_desde: time | None = None
    hora_hasta: time | None = None

    __getstate__ = _estado
    __setstate__ = _leer_estado_guardado

    @property
    def horario(self) -> str | None:
        if self.hora_desde is None or self.hora_hasta is None:
            return None
        return f"{self.hora_desde:%H:%M} a {self.hora_hasta:%H:%M}"

    def __post_init__(self) -> None:
        _obligatorio("El identificador del dictado", self.id)
        _obligatorio("El tema del dictado", self.tema_id)
        _obligatorio("El instructor", self.instructor)
        if self.duracion_horas <= 0:
            raise ValueError("La duración debe ser mayor a cero")
        if self.convocatoria_tipo not in {None, "SECTOR", "PUESTO", "LISTA"}:
            raise ValueError("Tipo de convocatoria inválido")
        if self.convocatoria_tipo and not self.convocados:
            raise ValueError("Una convocatoria debe declarar las personas alcanzadas")
        if (self.hora_desde is None) != (self.hora_hasta is None):
            raise ValueError("Indicá el horario completo: desde y hasta.")
        if self.hora_desde is not None and self.hora_hasta is not None and self.hora_hasta <= self.hora_desde:
            raise ValueError("El horario «hasta» tiene que ser posterior a «desde».")


@dataclass(frozen=True, slots=True)
class Participante:
    legajo: str
    nombre_completo: str
    supervisor: bool = False

    def __post_init__(self) -> None:
        _obligatorio("El legajo", self.legajo)
        _obligatorio("El nombre", self.nombre_completo)


# Asistencia que la propia persona registró escaneando el QR del dictado con su celular.
QR_CELULAR = "QR_CELULAR"
# Ventana por defecto para registrarse con el QR; se cambia en Parámetros.
MINUTOS_ANTES_QR = 30
MINUTOS_DESPUES_QR = 30


@dataclass(frozen=True, slots=True)
class Asistencia:
    dictado_id: str
    participante: Participante
    presente: bool
    firma_id: UUID | None
    estado_firma: str
    # Van al final: las asistencias guardadas antes no los tienen y se leen en None.
    registrada_en: datetime | None = None
    hora_dispositivo: str | None = None

    __getstate__ = _estado
    __setstate__ = _leer_estado_guardado

    def __post_init__(self) -> None:
        _obligatorio("El dictado", self.dictado_id)
        _obligatorio("El estado de firma", self.estado_firma)
        if not self.presente and self.firma_id is not None:
            raise ValueError("Una ausencia no puede tener firma de asistencia")


def ventana_qr(dictado: Dictado, minutos_antes: int, minutos_despues: int,
              zona: tzinfo) -> tuple[datetime, datetime]:
    """Desde cuándo y hasta cuándo se puede registrar la asistencia con el QR. Un dictado sin turno
    (los cargados antes de que existiera) abre todo el día de la fecha."""
    desde = datetime.combine(dictado.fecha, dictado.hora_desde or time(0, 0), zona)
    hasta = datetime.combine(dictado.fecha, dictado.hora_hasta or time(23, 59, 59), zona)
    return desde - timedelta(minutes=minutos_antes), hasta + timedelta(minutes=minutos_despues)


@dataclass(frozen=True, slots=True)
class AlertaSupervisor:
    tema_id: str
    legajo: str
    porcentaje: float
    umbral: float


@dataclass(frozen=True, slots=True)
class AnulacionAsistencia:
    dictado_id: str
    legajo: str
    motivo: str
    anulada_por: str
    anulada_en: datetime

    def __post_init__(self) -> None:
        _obligatorio("El dictado", self.dictado_id)
        _obligatorio("El legajo", self.legajo)
        _obligatorio("El motivo", self.motivo)
        _obligatorio("El actor", self.anulada_por)


FIRMADA_EN_PAPEL = "FIRMADA_EN_PAPEL"


@dataclass(frozen=True, slots=True)
class FilaPlanilla:
    """Una persona tal como se leyó (o se corrigió) en la planilla escaneada."""

    legajo: str
    nombre_completo: str
    presente: bool | None  # None: la lectura no pudo decidir; la define quien revisa


@dataclass(frozen=True, slots=True)
class PlanillaEscaneada:
    id: str
    dictado_id: str
    nombre_archivo: str
    cargada_en: datetime
    cargada_por: str
    filas: tuple[FilaPlanilla, ...]
    motor: str
    mensaje: str
    estado: str = "PENDIENTE"  # PENDIENTE, APROBADA o DESCARTADA
    revisada_por: str | None = None
    revisada_en: datetime | None = None
    motivo_descarte: str | None = None
    resultado: dict | None = None


@dataclass(frozen=True, slots=True)
class EnvioInvitacion:
    """Último envío por correo de la invitación a un dictado."""

    dictado_id: str
    enviado_en: datetime
    enviado_por: str
    invitados: int
    enviados: int
    sin_correo: tuple[str, ...]
    fallidos: tuple[str, ...]
    correo_configurado: bool
    mensaje: str
