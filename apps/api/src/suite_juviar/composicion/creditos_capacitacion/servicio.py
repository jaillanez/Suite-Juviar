"""Propuestas de horas a favor: se calculan con el reloj y RRHH las aprueba o rechaza.

- Nada entra al banco de horas sin la aprobación de RRHH (una por una o varias juntas).
- Cada propuesta tiene una clave fija (origen + empresa + legajo + dictado + fecha). Volver a
  subir fichadas o volver a calcular actualiza las pendientes, nunca duplica, y no toca las ya
  aprobadas o rechazadas. La aprobada queda unida al movimiento del banco que generó.
- Fail-closed con la empresa: sólo se propone a quien figura en el padrón en una sola empresa, con
  fichadas de esa empresa; al aprobar se vuelve a comprobar contra el padrón.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, MutableMapping
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, time, timedelta
from threading import RLock
from typing import Any, Protocol
from uuid import uuid4
from zoneinfo import ZoneInfo

from suite_juviar.modulos.capacitacion.domain.cruce_reloj import (
    Marca,
    intervalos_en_planta,
    resumen_marcas,
)
from suite_juviar.modulos.turnos.application.novedades import GestionarNovedades
from suite_juviar.modulos.turnos.domain.novedades import TipoMovimiento, es_otro
from suite_juviar.plataforma.empresas import EMPRESAS, normalizar_empresa

from .calculo import (
    ParametrosCreditos,
    a_acreditar,
    en_cosecha,
    minutos_en_el_dia,
    minutos_fuera_de_turno,
    repartir_tope,
    restar,
    semana_de,
)

ZONA = ZoneInfo("America/Argentina/San_Juan")
CAPACITACION = "CAPACITACION"
FERIADO = "FERIADO"
ORIGENES = {CAPACITACION: "Capacitación fuera del turno", FERIADO: "Feriado trabajado en cosecha"}
# Origen del banco de horas que se usa al aprobar (si RRHH lo sacó de la lista, va como «Otro»).
ORIGEN_BANCO = {CAPACITACION: "Capacitación fuera de horario", FERIADO: "Feriado trabajado en cosecha"}
PROPUESTA, APROBADA, RECHAZADA = "PROPUESTA", "APROBADA", "RECHAZADA"
ESTADOS = {PROPUESTA: "Pendiente", APROBADA: "Aprobada", RECHAZADA: "Rechazada"}
DIAS_MAXIMOS = 370
LOTE_MAXIMO = 500
CLAVE_PARAMETROS = "creditos"

OMISIONES = {
    "sin_horario": "Dictados sin horario cargado (no se puede saber si fue fuera del turno)",
    "tema_excluido": "Asistencias a temas que no suman horas (Parámetros)",
    "sin_padron": "Personas que no están en el padrón de personal",
    "legajo_repetido": "Legajos que figuran en las dos empresas (cargalos a mano)",
    "sin_reloj": "Días sin el Excel del reloj de esa empresa",
    "sin_cronograma": "Personas sin turnos cargados esa semana en el cronograma",
    "en_turno": "Capacitaciones dentro del turno o sin fichadas fuera del turno",
    "bajo_minimo": "Menos que el mínimo para acreditar",
    "tope_dia": "Ya llegaron al tope de horas del día",
    "resuelta": "Ya aprobadas o rechazadas antes (no se vuelven a proponer)",
}


class DictadoLeido(Protocol):
    id: str
    tema_id: str
    fecha: date
    hora_desde: time | None
    hora_hasta: time | None


class PersonaLeida(Protocol):
    legajo: str
    nombre_completo: str
    empresa: str
    sector: str


class FichadaLeida(Protocol):
    legajo: str
    empresa: str
    momento: datetime
    tipo: str


class PlanLeido(Protocol):
    legajo: str
    fecha: date
    desde: time
    hasta: time


def _hora(valor: time) -> str:
    return valor.strftime("%H:%M")


def _empresa(valor: object) -> str:
    return str(normalizar_empresa(str(valor or "").strip().upper()))


def clave_de(origen: str, empresa: str, legajo: str, fecha: date, dictado_id: str = "") -> str:
    return f"{origen}|{empresa}|{legajo}|{dictado_id}|{fecha.isoformat()}"


class CreditosCapacitacion:
    def __init__(self, *, novedades: GestionarNovedades,
                 dictados: Callable[[], Iterable[DictadoLeido]],
                 tema: Callable[[str], Any],
                 temas: Callable[[], Iterable[Any]],
                 presentes: Callable[[], Iterable[tuple[str, str]]],
                 personas: Callable[[], Iterable[PersonaLeida]],
                 cronogramas: Callable[[date, date], Iterable[PlanLeido]],
                 fichadas: Callable[[date, date], Iterable[FichadaLeida]],
                 tolerancia: Callable[[], int],
                 correo_de: Callable[[str], str | None],
                 propuestas: MutableMapping[str, dict],
                 parametros: MutableMapping[str, object],
                 reloj: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.novedades = novedades
        self._dictados = dictados
        self._tema = tema
        self._temas = temas
        self._presentes = presentes
        self._personas = personas
        self._cronogramas = cronogramas
        self._fichadas = fichadas
        self._tolerancia = tolerancia
        self._correo_de = correo_de
        self._propuestas = propuestas
        self._guardados = parametros
        self._reloj = reloj
        self._bloqueo = RLock()

    def hoy(self) -> date:
        return self._reloj().astimezone(ZONA).date()

    # --- Parámetros ------------------------------------------------------------------------

    def parametros(self) -> ParametrosCreditos:
        # Se guarda como diccionario: un campo nuevo toma su valor por defecto y uno viejo se ignora.
        guardado = self._guardados.get(CLAVE_PARAMETROS)
        if not isinstance(guardado, dict):
            return ParametrosCreditos()
        conocidos = set(asdict(ParametrosCreditos()))
        try:
            return ParametrosCreditos(**{k: v for k, v in guardado.items() if k in conocidos})
        except TypeError:
            return ParametrosCreditos()

    def vista_parametros(self) -> dict[str, object]:
        p = self.parametros()
        temas = sorted(({"id": t.id, "nombre": t.nombre} for t in self._temas()), key=lambda t: t["nombre"].casefold())
        return {**asdict(p), "por_defecto": asdict(ParametrosCreditos()), "temas": temas,
                "tolerancia_minutos": self._tolerancia(),
                "modos_redondeo": [{"valor": k, "titulo": v} for k, v in
                                   (("abajo", "Hacia abajo"), ("cercano", "Al más cercano"))]}

    def guardar_parametros(self, datos: dict[str, Any], actor: str) -> dict[str, object]:
        permitidos = {k for k in asdict(ParametrosCreditos()) if k not in {"actualizado_por", "actualizado_en"}}
        extra = set(datos) - permitidos
        if extra:
            raise ValueError(f"Dato desconocido: {', '.join(sorted(extra))}.")
        nuevos = replace(self.parametros(), **{
            **datos,
            "temas_excluidos": tuple(datos.get("temas_excluidos", self.parametros().temas_excluidos)),
            "feriados": tuple(datos.get("feriados", self.parametros().feriados)),
        }, actualizado_por=actor, actualizado_en=self._reloj()).validar()
        self._guardados[CLAVE_PARAMETROS] = asdict(nuevos)
        return self.vista_parametros()

    # --- Cálculo ---------------------------------------------------------------------------

    def _rango(self, desde: date, hasta: date) -> tuple[date, date]:
        if hasta < desde:
            raise ValueError("La fecha «hasta» tiene que ser igual o posterior a «desde».")
        if (hasta - desde).days > DIAS_MAXIMOS:
            raise ValueError("Elegí un período de hasta un año.")
        return desde, hasta

    def recalcular(self, desde: date, hasta: date) -> dict[str, object]:
        """Busca en el reloj las horas a favor del período y deja las propuestas al día."""
        desde, hasta = self._rango(desde, hasta)
        p = self.parametros()
        tolerancia = self._tolerancia()
        omitidas: Counter[str] = Counter()

        # Padrón: legajo → empresas en que figura (el legajo puede repetirse entre empresas).
        empresas_de: dict[str, set[str]] = defaultdict(set)
        persona_de: dict[tuple[str, str], PersonaLeida] = {}
        for persona in self._personas():
            empresa = _empresa(persona.empresa)
            if empresa not in EMPRESAS:
                continue
            empresas_de[persona.legajo].add(empresa)
            persona_de[(empresa, persona.legajo)] = persona

        def empresa_unica(legajo: str) -> str | None:
            empresas = empresas_de.get(legajo, set())
            if not empresas:
                omitidas["sin_padron"] += 1
                return None
            if len(empresas) > 1:
                omitidas["legajo_repetido"] += 1
                return None
            return next(iter(empresas))

        # Reloj: fichadas de cada persona (empresa + legajo) y días con Excel de cada empresa.
        marcas: dict[tuple[str, str], list[Marca]] = defaultdict(list)
        dias_con_datos: set[tuple[str, date]] = set()
        for fichada in self._fichadas(desde - timedelta(days=1), hasta + timedelta(days=1)):
            empresa = _empresa(getattr(fichada, "empresa", ""))
            marcas[(empresa, fichada.legajo)].append(Marca(fichada.momento, fichada.tipo))
            if empresa:
                dias_con_datos.add((empresa, fichada.momento.replace(tzinfo=None).date()))

        def tramos(empresa: str, legajo: str, dia: date):
            # Sólo las fichadas de su empresa (y las viejas, sin empresa), del día anterior al siguiente.
            # La misma fichada repetida (dos Excel que se pisan) cuenta una vez.
            propias = list(dict.fromkeys([*marcas.get((empresa, legajo), []), *marcas.get(("", legajo), [])]))
            cercanas = [m for m in propias if abs((m.momento.replace(tzinfo=None).date() - dia).days) <= 1]
            return intervalos_en_planta(cercanas), cercanas

        candidatos: dict[str, dict[str, Any]] = {}

        # Feriados trabajados en cosecha.
        feriados = {d for d in p.feriados if desde <= d <= hasta and en_cosecha(d, p.cosecha_desde, p.cosecha_hasta)
                    } if p.feriados_activo else set()
        for dia in sorted(feriados):
            for empresa, legajo in sorted({k for k, v in marcas.items()
                                           if any(m.momento.replace(tzinfo=None).date() == dia for m in v)}):
                if not empresa:
                    continue
                if empresa_unica(legajo) != empresa:
                    continue
                en_planta, cercanas = tramos(empresa, legajo, dia)
                resultado = a_acreditar(minutos_en_el_dia(dia, en_planta), p, p.multiplicador_feriado)
                if resultado is None:
                    omitidas["bajo_minimo"] += 1
                    continue
                persona = persona_de[(empresa, legajo)]
                candidatos[clave_de(FERIADO, empresa, legajo, dia)] = {
                    "origen": FERIADO, "empresa": empresa, "legajo": legajo, "nombre": persona.nombre_completo,
                    "sector": persona.sector, "fecha": dia, "dictado_id": "", "tema_id": "", "tema": "",
                    "horario": "", "turno": "", "fichadas": resumen_marcas(cercanas, dia), "inicio": "00:00",
                    "minutos_detectados": minutos_en_el_dia(dia, en_planta), "minutos": resultado[0],
                    "multiplicador": p.multiplicador_feriado, "horas": resultado[1]}
        con_feriado = {(c["empresa"], c["legajo"], c["fecha"]) for c in candidatos.values()}

        # Capacitaciones fuera del turno.
        if p.activo:
            planes: dict[tuple[str, date], PlanLeido] = {}
            semanas_con_turno: set[tuple[str, date]] = set()
            lunes, _ = semana_de(desde)
            _, domingo = semana_de(hasta)
            for plan in self._cronogramas(lunes, domingo):
                planes[(plan.legajo, plan.fecha)] = plan
                semanas_con_turno.add((plan.legajo, semana_de(plan.fecha)[0]))
            excluidos = set(p.temas_excluidos)
            # Presentes de cada dictado (dictado → legajos), en una sola lectura.
            presentes: dict[str, list[str]] = defaultdict(list)
            for dictado_id, legajo in self._presentes():
                if legajo not in presentes[dictado_id]:
                    presentes[dictado_id].append(legajo)
            for dictado in sorted(self._dictados(), key=lambda d: (d.fecha, d.hora_desde or time(0), d.id)):
                if not desde <= dictado.fecha <= hasta:
                    continue
                asistentes = presentes.get(dictado.id, [])
                if dictado.tema_id in excluidos:
                    omitidas["tema_excluido"] += len(asistentes)
                    continue
                if dictado.hora_desde is None or dictado.hora_hasta is None:
                    omitidas["sin_horario"] += 1
                    continue
                tema = self._tema(dictado.tema_id)
                ventana = (datetime.combine(dictado.fecha, dictado.hora_desde),
                           datetime.combine(dictado.fecha, dictado.hora_hasta))
                for legajo in asistentes:
                    empresa = empresa_unica(legajo)
                    if empresa is None or (empresa, legajo, dictado.fecha) in con_feriado:
                        continue
                    if (empresa, dictado.fecha) not in dias_con_datos:
                        omitidas["sin_reloj"] += 1
                        continue
                    plan = planes.get((legajo, dictado.fecha))
                    if plan is None and not (p.dia_sin_turno_es_franco
                                             and (legajo, semana_de(dictado.fecha)[0]) in semanas_con_turno):
                        omitidas["sin_cronograma"] += 1
                        continue
                    turno = (datetime.combine(plan.fecha, plan.desde), datetime.combine(plan.fecha, plan.hasta)
                             ) if plan else None
                    en_planta, cercanas = tramos(empresa, legajo, dictado.fecha)
                    detectados = minutos_fuera_de_turno(ventana, turno, en_planta, tolerancia)
                    if detectados <= 0 or not restar(ventana, turno):
                        omitidas["en_turno"] += 1
                        continue
                    resultado = a_acreditar(detectados, p, p.multiplicador)
                    if resultado is None:
                        omitidas["bajo_minimo"] += 1
                        continue
                    persona = persona_de[(empresa, legajo)]
                    candidatos[clave_de(CAPACITACION, empresa, legajo, dictado.fecha, dictado.id)] = {
                        "origen": CAPACITACION, "empresa": empresa, "legajo": legajo,
                        "nombre": persona.nombre_completo, "sector": persona.sector, "fecha": dictado.fecha,
                        "dictado_id": dictado.id, "tema_id": dictado.tema_id,
                        "tema": tema.nombre if tema else dictado.tema_id,
                        "horario": f"{_hora(dictado.hora_desde)} a {_hora(dictado.hora_hasta)}",
                        "turno": f"{_hora(plan.desde)} a {_hora(plan.hasta)}" if plan else "Franco",
                        "fichadas": resumen_marcas(cercanas, dictado.fecha), "inicio": _hora(dictado.hora_desde),
                        "minutos_detectados": detectados, "minutos": resultado[0],
                        "multiplicador": p.multiplicador, "horas": resultado[1]}

        with self._bloqueo:
            guardadas = dict(self._propuestas.items())
            # Lo ya aprobado o rechazado no se vuelve a proponer.
            for clave in [c for c in candidatos if c in guardadas and guardadas[c]["estado"] != PROPUESTA]:
                omitidas["resuelta"] += 1
                candidatos.pop(clave)
            self._aplicar_tope(candidatos, guardadas, p, omitidas)
            manuales = self._creditos_manuales(guardadas)
            nuevas = actualizadas = quitadas = 0
            ahora = self._reloj()
            for clave, datos in candidatos.items():
                horas_mano = manuales.get((datos["legajo"], datos["fecha"]), 0.0)
                datos["aviso"] = (f"Ya tiene {_horas(horas_mano)} cargadas a mano ese día: revisá que no sea "
                                  "lo mismo." if horas_mano else "")
                anterior = guardadas.get(clave)
                if anterior is None:
                    self._propuestas[clave] = {**datos, "id": str(uuid4()), "clave": clave, "estado": PROPUESTA,
                                               "creada_en": ahora, "actualizada_en": ahora, "resuelta_por": None,
                                               "resuelta_en": None, "motivo_rechazo": None, "movimiento_id": None}
                    nuevas += 1
                elif any(anterior.get(k) != v for k, v in datos.items()):
                    self._propuestas[clave] = {**anterior, **datos, "actualizada_en": ahora}
                    actualizadas += 1
            # Pendientes que ya no corresponden (asistencia anulada, fichadas corregidas, Parámetros).
            for clave, anterior in guardadas.items():
                if (anterior["estado"] == PROPUESTA and clave not in candidatos
                        and desde <= anterior["fecha"] <= hasta):
                    del self._propuestas[clave]
                    quitadas += 1
        return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "nuevas": nuevas,
                "actualizadas": actualizadas, "quitadas": quitadas, "tolerancia_minutos": tolerancia,
                "capacitaciones_activas": p.activo, "feriados_activos": p.feriados_activo,
                "omitidas": [{"motivo": k, "texto": OMISIONES[k], "cantidad": n}
                             for k, n in omitidas.items() if n]}

    def _aplicar_tope(self, candidatos: dict[str, dict], guardadas: dict[str, dict], p: ParametrosCreditos,
                      omitidas: Counter[str]) -> None:
        if p.tope_horas_dia is None:
            for datos in candidatos.values():
                datos["tope_aplicado"] = False
            return
        aprobadas: dict[tuple[str, str, date], float] = defaultdict(float)
        for g in guardadas.values():
            if g["estado"] == APROBADA and not self._anulada_en_banco(g):
                aprobadas[(g["empresa"], g["legajo"], g["fecha"])] += float(g["horas"])
        por_dia: dict[tuple[str, str, date], list[str]] = defaultdict(list)
        for clave, datos in candidatos.items():
            por_dia[(datos["empresa"], datos["legajo"], datos["fecha"])].append(clave)
        for dia, claves in por_dia.items():
            claves.sort(key=lambda c: (candidatos[c]["inicio"], c))
            pedidas = [candidatos[c]["horas"] for c in claves]
            for clave, pedida, dada in zip(claves, pedidas, repartir_tope(pedidas, aprobadas[dia], p.tope_horas_dia),
                                           strict=True):
                if dada <= 0:
                    omitidas["tope_dia"] += 1
                    candidatos.pop(clave)
                    continue
                candidatos[clave]["horas"] = dada
                candidatos[clave]["tope_aplicado"] = dada < pedida

    def _creditos_manuales(self, guardadas: dict[str, dict]) -> dict[tuple[str, date], float]:
        """Créditos vigentes cargados a mano (no salen de una propuesta), por legajo y día."""
        de_propuestas = {g.get("movimiento_id") for g in guardadas.values() if g.get("movimiento_id")}
        salida: dict[tuple[str, date], float] = defaultdict(float)
        for m in self.novedades.estado.banco_horas.values():
            if m.tipo is TipoMovimiento.CREDITO and not m.anulado and m.id not in de_propuestas:
                salida[(m.persona.legajo, m.fecha)] += m.horas
        return salida

    def _anulada_en_banco(self, propuesta: dict) -> bool:
        movimiento = self.novedades.estado.banco_horas.get(propuesta.get("movimiento_id") or "")
        return bool(movimiento and movimiento.anulado)

    # --- Consulta --------------------------------------------------------------------------

    def listar(self, desde: date, hasta: date, *, empresa: str | None = None, estado: str | None = None,
               origen: str | None = None) -> list[dict[str, object]]:
        desde, hasta = self._rango(desde, hasta)
        empresa = _empresa(empresa) if empresa else None
        if empresa and empresa not in EMPRESAS:
            raise ValueError("Elegí ENAV o JUVIAR.")
        if estado and estado not in ESTADOS:
            raise ValueError("Estado desconocido.")
        if origen and origen not in ORIGENES:
            raise ValueError("Origen desconocido.")
        filas = [self._vista(g) for g in self._propuestas.values()
                 if desde <= g["fecha"] <= hasta and (not empresa or g["empresa"] == empresa)
                 and (not estado or g["estado"] == estado) and (not origen or g["origen"] == origen)]
        return sorted(filas, key=lambda f: (f["fecha"], f["empresa"], f["nombre"], f["inicio"]), reverse=True)

    def _vista(self, g: dict) -> dict[str, object]:
        return {k: v for k, v in {
            **g, "fecha": g["fecha"].isoformat(), "estado_texto": ESTADOS[g["estado"]],
            "origen_texto": ORIGENES[g["origen"]], "anulada_en_banco": self._anulada_en_banco(g),
            "creada_en": _iso(g.get("creada_en")), "actualizada_en": _iso(g.get("actualizada_en")),
            "resuelta_en": _iso(g.get("resuelta_en")),
        }.items() if k != "clave"}

    def _por_ids(self, ids: Iterable[str]) -> tuple[dict[str, tuple[str, dict]], list[str]]:
        pedidos = list(dict.fromkeys(ids))
        if not pedidos:
            raise ValueError("Elegí al menos una propuesta.")
        if len(pedidos) > LOTE_MAXIMO:
            raise ValueError(f"Se pueden resolver hasta {LOTE_MAXIMO} propuestas juntas.")
        buscados = set(pedidos)
        por_id = {g["id"]: (clave, g) for clave, g in self._propuestas.items() if g["id"] in buscados}
        return por_id, pedidos

    # --- Resolución ------------------------------------------------------------------------

    def aprobar(self, ids: Iterable[str], actor: str) -> dict[str, object]:
        """Acredita en el banco de horas cada propuesta pendiente. Las que no se pueden, se informan."""
        aprobadas: list[str] = []
        errores: list[dict[str, str]] = []
        with self._bloqueo:
            por_id, pedidos = self._por_ids(ids)
            for pid in pedidos:
                if pid not in por_id:
                    errores.append({"id": pid, "mensaje": "No existe esa propuesta."})
                    continue
                clave, g = por_id[pid]
                try:
                    movimiento_id = self._acreditar(g, actor)
                except (ValueError, LookupError, PermissionError) as exc:
                    errores.append({"id": pid, "legajo": g["legajo"], "mensaje": str(exc)})
                    continue
                self._propuestas[clave] = {**g, "estado": APROBADA, "resuelta_por": actor,
                                           "resuelta_en": self._reloj(), "movimiento_id": movimiento_id}
                aprobadas.append(pid)
        return {"aprobadas": len(aprobadas), "ids": aprobadas, "errores": errores}

    def _acreditar(self, g: dict, actor: str) -> str:
        if g["estado"] != PROPUESTA:
            raise ValueError("Esa propuesta ya está resuelta.")
        correo = (self._correo_de(g["legajo"]) or "").strip()
        # Sin mail no se puede confirmar que no sea el propio empleado quien aprueba: no se acredita.
        if not correo:
            raise PermissionError(
                f"El legajo {g['legajo']} no tiene mail en Legajo ni en Nexus, así que no se puede confirmar "
                "que no sean tus propias horas. Cargale el mail, o que otra persona de RRHH las cargue a mano "
                "en el banco de horas.")
        if correo.casefold() == actor.strip().casefold():
            raise PermissionError("No podés aprobar horas a tu favor: que lo apruebe otra persona de RRHH.")
        persona = self.novedades.persona(g["legajo"])
        if _empresa(persona.empresa) != g["empresa"]:
            raise ValueError(f"El legajo {g['legajo']} figura en otra empresa en el padrón: cargalo a mano.")
        catalogo = self.novedades.parametros().origenes_credito
        buscado = ORIGEN_BANCO[g["origen"]]
        origen = next((o for o in catalogo if o.casefold() == buscado.casefold()), None)
        origen = origen or next((o for o in catalogo if es_otro(o)), "Otro")
        if g["origen"] == CAPACITACION:
            detalle = f"{g['tema']} ({g['horario']}, turno {g['turno']})"
        else:
            detalle = "Feriado trabajado en cosecha"
        detalle += f" · propuesta del reloj, {g['minutos']} min"
        if g["multiplicador"] != 1:
            detalle += f" × {g['multiplicador']:g}".replace(".", ",")
        if es_otro(origen):
            detalle = f"{ORIGENES[g['origen']]}: {detalle}"
        movimiento = self.novedades.acreditar(g["legajo"], g["fecha"], float(g["horas"]), origen, detalle,
                                              actor, actor)
        return movimiento.id

    def rechazar(self, ids: Iterable[str], motivo: str, actor: str) -> dict[str, object]:
        motivo = (motivo or "").strip()
        if not motivo:
            raise ValueError("Contá por qué se rechaza.")
        rechazadas: list[str] = []
        errores: list[dict[str, str]] = []
        with self._bloqueo:
            por_id, pedidos = self._por_ids(ids)
            for pid in pedidos:
                if pid not in por_id:
                    errores.append({"id": pid, "mensaje": "No existe esa propuesta."})
                    continue
                clave, g = por_id[pid]
                if g["estado"] != PROPUESTA:
                    errores.append({"id": pid, "legajo": g["legajo"], "mensaje": "Esa propuesta ya está resuelta."})
                    continue
                self._propuestas[clave] = {**g, "estado": RECHAZADA, "resuelta_por": actor,
                                           "resuelta_en": self._reloj(), "motivo_rechazo": motivo[:300]}
                rechazadas.append(pid)
        return {"rechazadas": len(rechazadas), "ids": rechazadas, "errores": errores}

    def reabrir(self, propuesta_id: str, actor: str) -> dict[str, object]:
        """Una rechazada por error vuelve a pendiente (queda quién la rechazó y por qué)."""
        with self._bloqueo:
            por_id, _ = self._por_ids([propuesta_id])
            if propuesta_id not in por_id:
                raise LookupError("No existe esa propuesta.")
            clave, g = por_id[propuesta_id]
            if g["estado"] != RECHAZADA:
                raise ValueError("Sólo se puede volver a pendiente una propuesta rechazada.")
            nota = f"Rechazada por {g['resuelta_por']}: {g['motivo_rechazo']}. Reabierta por {actor}."
            nueva = {**g, "estado": PROPUESTA, "resuelta_por": None, "resuelta_en": None, "motivo_rechazo": None,
                     "aviso": " ".join(x for x in (g.get("aviso") or "", nota) if x),
                     "actualizada_en": self._reloj()}
            self._propuestas[clave] = nueva
            return self._vista(nueva)


def _iso(valor: object) -> str | None:
    return valor.isoformat() if isinstance(valor, datetime) else None


def _horas(valor: float) -> str:
    return f"{valor:g} h".replace(".", ",")

