"""Exámenes periódicos: tabla de riesgos, exámenes hechos y vencimientos por persona."""

from __future__ import annotations

from collections.abc import Callable, Mapping, MutableMapping, Sequence
from datetime import UTC, date, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from ..domain.examenes import (
    AL_DIA,
    CRITERIOS,
    DIAS_AVISO_POR_DEFECTO,
    POR_VENCER,
    REGLAS_EJEMPLO,
    SIN_REGISTRO,
    TEXTO_ESTADO,
    TOPE_REGLAS,
    VENCIDO,
    ReglaExamen,
    clave,
    examenes_de,
    regla_a_dict,
    regla_desde,
)

ZONA = ZoneInfo("America/Argentina/San_Juan")
CLAVE_PARAMETROS = "parametros"
ORDEN_ESTADO = {VENCIDO: 0, SIN_REGISTRO: 1, POR_VENCER: 2, AL_DIA: 3}


def hoy_local() -> date:
    return datetime.now(ZONA).date()


def _dato(persona: object, nombre: str) -> str:
    return str(getattr(persona, nombre, "") or "")


class GestionarExamenes:
    def __init__(self, parametros: MutableMapping[str, object], realizados: MutableMapping[str, dict],
                 fuente_personas, auditar: Callable[[str, str | None, str], None] | None = None,
                 hoy: Callable[[], date] = hoy_local) -> None:
        self.parametros = parametros
        self.realizados = realizados
        self.fuente_personas = fuente_personas
        self._auditar = auditar or (lambda actor, legajo, accion: None)
        self._hoy = hoy

    # --- Parámetros -------------------------------------------------------------------------

    def _guardados(self) -> dict[str, object]:
        valor = self.parametros.get(CLAVE_PARAMETROS)
        return valor if isinstance(valor, dict) else {}

    def reglas(self) -> list[ReglaExamen]:
        guardados = self._guardados()
        if "reglas" not in guardados:
            return list(REGLAS_EJEMPLO)
        return [regla_desde(r) for r in guardados["reglas"]]  # type: ignore[union-attr]

    def dias_aviso(self) -> int:
        valor = self._guardados().get("dias_aviso")
        return valor if isinstance(valor, int) and not isinstance(valor, bool) else DIAS_AVISO_POR_DEFECTO

    def vista_parametros(self) -> dict[str, object]:
        guardados = self._guardados()
        return {"dias_aviso": self.dias_aviso(), "dias_aviso_por_defecto": DIAS_AVISO_POR_DEFECTO,
                "reglas": [regla_a_dict(r) for r in self.reglas()],
                "criterios": [{"codigo": c, "titulo": t} for c, t in CRITERIOS.items()],
                "actualizado_por": guardados.get("actualizado_por"),
                "actualizado_en": guardados.get("actualizado_en")}

    def cambiar_parametros(self, dias_aviso: int, reglas: Sequence[Mapping[str, object]],
                           actor: str) -> dict[str, object]:
        if isinstance(dias_aviso, bool) or not isinstance(dias_aviso, int) or not 1 <= dias_aviso <= 365:
            raise ValueError("Los días de aviso tienen que ser de 1 a 365.")
        if len(reglas) > TOPE_REGLAS:
            raise ValueError(f"La tabla admite hasta {TOPE_REGLAS} filas.")
        limpias: list[ReglaExamen] = []
        vistas: set[tuple[str, str, str]] = set()
        for datos in reglas:
            regla = regla_desde({**datos, "id": str(datos.get("id") or "") or uuid4().hex})
            repetida = (regla.criterio, clave(regla.valor), clave(regla.examen))
            if repetida in vistas:
                raise ValueError(f"La fila «{CRITERIOS[regla.criterio]}: {regla.valor} → {regla.examen}» está "
                                 "repetida.")
            vistas.add(repetida)
            limpias.append(regla)
        self.parametros[CLAVE_PARAMETROS] = {
            "dias_aviso": dias_aviso, "reglas": [regla_a_dict(r) for r in limpias],
            "actualizado_por": actor, "actualizado_en": datetime.now(UTC).isoformat()}
        self._auditar(actor, None, "CAMBIO_TABLA_EXAMENES_PERIODICOS")
        return self.vista_parametros()

    # --- Exámenes hechos ---------------------------------------------------------------------

    def realizados_de(self, legajo: str) -> list[dict[str, object]]:
        return sorted((dict(r) for r in self.realizados.values() if r.get("legajo") == legajo),
                      key=lambda r: str(r["fecha"]), reverse=True)

    def registrar(self, legajo: str, examen: str, fecha: date, observacion: str, actor: str) -> dict[str, object]:
        if self.fuente_personas is None or self.fuente_personas.obtener(legajo) is None:
            raise LookupError("El legajo no existe en el padrón de personal.")
        examen = " ".join((examen or "").split())
        if not examen or len(examen) > 120:
            raise ValueError("Escribí qué examen se hizo.")
        if fecha > self._hoy():
            raise ValueError("La fecha del examen no puede ser posterior a hoy.")
        if fecha.year < 1990:
            raise ValueError("Revisá la fecha del examen.")
        registro = {"id": uuid4().hex, "legajo": legajo, "examen": examen, "fecha": fecha.isoformat(),
                    "observacion": " ".join((observacion or "").split())[:300], "cargado_por": actor,
                    "cargado_en": datetime.now(UTC).isoformat()}
        self.realizados[registro["id"]] = registro
        self._auditar(actor, legajo, "REGISTRO_EXAMEN_PERIODICO")
        return registro

    # --- Vencimientos ------------------------------------------------------------------------

    def _de(self, persona, reglas: list[ReglaExamen], realizados: list[dict], hoy: date) -> list[dict[str, object]]:
        datos = {"puesto": _dato(persona, "puesto"), "sector": _dato(persona, "sector"),
                 "categoria": _dato(persona, "categoria"), "fecha_ingreso": _dato(persona, "fecha_ingreso")}
        return examenes_de(datos, reglas, realizados, hoy, self.dias_aviso())

    def de_persona(self, legajo: str, actor: str) -> dict[str, object]:
        persona = self.fuente_personas.obtener(legajo) if self.fuente_personas is not None else None
        if persona is None:
            raise LookupError("El legajo no existe en el padrón de personal.")
        self._auditar(actor, legajo, "CONSULTA_EXAMENES_PERIODICOS")
        realizados = self.realizados_de(legajo)
        return {"legajo": legajo, "nombre_completo": persona.nombre_completo,
                "dias_aviso": self.dias_aviso(),
                "examenes": self._de(persona, self.reglas(), realizados, self._hoy()),
                "realizados": realizados}

    def vencimientos(self, actor: str, *, empresa: str | None = None, sector: str | None = None,
                     estado: str | None = None) -> dict[str, object]:
        if self.fuente_personas is None:
            return {"filas": [], "resumen": {}, "dias_aviso": self.dias_aviso(), "sectores": []}
        personas = self.fuente_personas.buscar(empresa=empresa or None)
        reglas = self.reglas()
        hoy = self._hoy()
        por_legajo: dict[str, list[dict]] = {}
        for r in self.realizados.values():
            por_legajo.setdefault(str(r.get("legajo")), []).append(r)
        sectores = sorted({_dato(p, "sector") for p in personas if _dato(p, "sector")})
        filas = []
        for p in personas:
            if sector and clave(_dato(p, "sector")) != clave(sector):
                continue
            for examen in self._de(p, reglas, por_legajo.get(p.legajo, []), hoy):
                filas.append({"legajo": p.legajo, "nombre_completo": p.nombre_completo, "empresa": p.empresa,
                              "sector": p.sector, "puesto": p.puesto, "categoria": _dato(p, "categoria"),
                              **examen})
        resumen = {e: sum(1 for f in filas if f["estado"] == e) for e in TEXTO_ESTADO}
        if estado:
            filas = [f for f in filas if f["estado"] == estado]
        filas.sort(key=lambda f: (ORDEN_ESTADO[str(f["estado"])], str(f["vence_el"] or ""),
                                  str(f["nombre_completo"])))
        self._auditar(actor, None, "CONSULTA_EXAMENES_PERIODICOS")
        return {"filas": filas, "resumen": resumen, "dias_aviso": self.dias_aviso(), "sectores": sectores,
                "sin_reglas": not any(not r.ejemplo for r in reglas)}
