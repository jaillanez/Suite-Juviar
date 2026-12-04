"""Exámenes periódicos de la ART: qué examen le toca a cada persona y cuándo vence.

La tabla de riesgos (por puesto, sector o categoría → examen y cada cuántos meses) se carga en
Parámetros. No se precarga ninguna lista real: sólo dos filas marcadas como ejemplo, que no se
aplican a nadie.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import date, timedelta

CRITERIOS = {"PUESTO": "Puesto", "SECTOR": "Sector", "CATEGORIA": "Categoría"}
DIAS_AVISO_POR_DEFECTO = 30
VENCIDO = "VENCIDO"
POR_VENCER = "POR_VENCER"
AL_DIA = "AL_DIA"
SIN_REGISTRO = "SIN_REGISTRO"
TEXTO_ESTADO = {VENCIDO: "Vencido", POR_VENCER: "Por vencer", AL_DIA: "Al día",
                SIN_REGISTRO: "Sin examen registrado"}
TOPE_REGLAS = 500


@dataclass(frozen=True, slots=True)
class ReglaExamen:
    id: str
    criterio: str
    valor: str
    examen: str
    frecuencia_meses: int
    ejemplo: bool = False

    def __post_init__(self) -> None:
        if self.criterio not in CRITERIOS:
            raise ValueError("Cada fila tiene que ser por puesto, sector o categoría.")
        for nombre, valor in (("el puesto, sector o categoría", self.valor), ("el examen", self.examen)):
            if not str(valor).strip():
                raise ValueError(f"Falta {nombre} en una fila de la tabla de exámenes.")
            if len(str(valor)) > 120:
                raise ValueError(f"En una fila, {nombre} es demasiado largo.")
        if isinstance(self.frecuencia_meses, bool) or not isinstance(self.frecuencia_meses, int) \
                or not 1 <= self.frecuencia_meses <= 120:
            raise ValueError("La frecuencia tiene que ser de 1 a 120 meses.")


REGLAS_EJEMPLO = (
    ReglaExamen("ejemplo-1", "SECTOR", "Ejemplo: sector con ruido", "Audiometría (ejemplo)", 12, True),
    ReglaExamen("ejemplo-2", "PUESTO", "Ejemplo: puesto con uso de químicos", "Espirometría (ejemplo)", 12, True),
)


def regla_desde(datos: Mapping[str, object]) -> ReglaExamen:
    return ReglaExamen(
        id=str(datos.get("id") or ""), criterio=str(datos.get("criterio") or "").upper(),
        valor=" ".join(str(datos.get("valor") or "").split()),
        examen=" ".join(str(datos.get("examen") or "").split()),
        frecuencia_meses=datos.get("frecuencia_meses"),  # type: ignore[arg-type]
        ejemplo=bool(datos.get("ejemplo", False)),
    )


def regla_a_dict(regla: ReglaExamen) -> dict[str, object]:
    return asdict(regla)


def clave(texto: object) -> str:
    """Para comparar sin mayúsculas, tildes ni espacios de más."""
    plano = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plano.casefold()).split())


def sumar_meses(fecha: date, meses: int) -> date:
    total = fecha.year * 12 + fecha.month - 1 + meses
    anio, mes = divmod(total, 12)
    for dia in (fecha.day, 30, 29, 28):
        try:
            return date(anio, mes + 1, dia)
        except ValueError:
            continue
    raise ValueError("Fecha inválida")


def _fecha(valor: object) -> date | None:
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor)) if valor else None
    except ValueError:
        return None


def examenes_de(persona: Mapping[str, object], reglas: Iterable[ReglaExamen],
                realizados: Iterable[Mapping[str, object]], hoy: date, dias_aviso: int) -> list[dict[str, object]]:
    """Exámenes que le corresponden a la persona, con su vencimiento.

    Si coinciden varias filas para el mismo examen manda la frecuencia más corta. El vencimiento se
    cuenta desde el último examen registrado; si no hay ninguno, desde la fecha de ingreso (el
    preocupacional); si tampoco se sabe, queda «Sin examen registrado»."""
    por_examen: dict[str, dict[str, object]] = {}
    for regla in reglas:
        if regla.ejemplo:
            continue
        dato = persona.get(regla.criterio.lower())
        if not dato or clave(dato) != clave(regla.valor):
            continue
        k = clave(regla.examen)
        actual = por_examen.get(k)
        motivo = f"{CRITERIOS[regla.criterio]}: {regla.valor}"
        if actual is None:
            por_examen[k] = {"examen": regla.examen, "frecuencia_meses": regla.frecuencia_meses,
                             "motivos": [motivo]}
        else:
            actual["frecuencia_meses"] = min(int(actual["frecuencia_meses"]), regla.frecuencia_meses)  # type: ignore[call-overload]
            actual["motivos"].append(motivo)  # type: ignore[union-attr]
    ultimos: dict[str, date] = {}
    for r in realizados:
        fecha = _fecha(r.get("fecha"))
        k = clave(r.get("examen"))
        if fecha is not None and (k not in ultimos or fecha > ultimos[k]):
            ultimos[k] = fecha
    ingreso = _fecha(persona.get("fecha_ingreso"))
    resultado = []
    for k, datos in sorted(por_examen.items()):
        ultimo = ultimos.get(k)
        base = ultimo or ingreso
        frecuencia = int(datos["frecuencia_meses"])  # type: ignore[call-overload]
        vence = sumar_meses(base, frecuencia) if base else None
        if vence is None:
            estado = SIN_REGISTRO
        elif vence < hoy:
            estado = VENCIDO
        elif vence <= hoy + timedelta(days=dias_aviso):
            estado = POR_VENCER
        else:
            estado = AL_DIA
        resultado.append({
            **datos, "ultimo": ultimo.isoformat() if ultimo else None,
            "cuenta_desde": "ULTIMO_EXAMEN" if ultimo else ("INGRESO" if ingreso else None),
            "vence_el": vence.isoformat() if vence else None,
            "dias": (vence - hoy).days if vence else None,
            "estado": estado, "estado_texto": TEXTO_ESTADO[estado],
        })
    return resultado
