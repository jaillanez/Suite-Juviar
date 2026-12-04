"""Cambios de turno, banco de horas y permisos excepcionales.

Todo se carga a mano y queda con quién lo hizo y cuándo. Nada se acredita, descuenta ni
imputa solo: el cambio de turno aprobado se refleja en el cronograma semanal como una
versión nueva (nunca reescribe la anterior) y la conciliación lo toma desde ahí.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..domain.novedades import (
    DatosPersona,
    EstadoCambioTurno,
    FormaDevolucion,
    MovimientoBanco,
    ParametrosNovedades,
    PedidoCambioTurno,
    PermisoExcepcional,
    SaldoBanco,
    TipoMovimiento,
    es_otro,
    horas_entre,
)
from ..domain.puertos import PadronPersonal
from .servicios import ConciliarTurnos

ZONA = ZoneInfo("America/Argentina/San_Juan")
HORAS_MAXIMAS_MOVIMIENTO = 240
ACTIVOS = (EstadoCambioTurno.PEDIDO, EstadoCambioTurno.APROBADO)


class EstadoNovedadesMemoria:
    def __init__(self) -> None:
        self.cambios_turno: dict = {}
        self.banco_horas: dict = {}
        self.permisos: dict = {}
        self.parametros: dict = {}


def _texto(valor: str | None) -> str:
    return (valor or "").strip()


def _exigir(valor: str | None, mensaje: str) -> str:
    texto = _texto(valor)
    if not texto:
        raise ValueError(mensaje)
    return texto


def _horas(valor: float) -> float:
    horas = round(float(valor), 2)
    if horas <= 0:
        raise ValueError("La cantidad de horas tiene que ser mayor que cero.")
    if horas > HORAS_MAXIMAS_MOVIMIENTO:
        raise ValueError(f"No se pueden cargar más de {HORAS_MAXIMAS_MOVIMIENTO} horas en un solo movimiento.")
    return horas


def _del_catalogo(valor: str, catalogo: tuple[str, ...], que: str) -> str:
    elegido = next((x for x in catalogo if x.casefold() == _texto(valor).casefold()), None)
    if elegido is None:
        raise ValueError(f"Elegí {que} de la lista.")
    return elegido


class GestionarNovedades:
    def __init__(self, turnos: ConciliarTurnos, padron: PadronPersonal | None, estado=None,
                 reloj: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.turnos = turnos
        self.padron = padron
        self.estado = estado or EstadoNovedadesMemoria()
        self._reloj = reloj

    def hoy(self) -> date:
        return self._reloj().astimezone(ZONA).date()

    def persona(self, legajo: str) -> DatosPersona:
        legajo = _exigir(legajo, "Indicá el legajo.")
        encontrada = self.padron.obtener(legajo) if self.padron else None
        if encontrada is None:
            raise LookupError(f"No encontramos el legajo {legajo} entre el personal activo.")
        return DatosPersona(encontrada.legajo, encontrada.nombre_completo, encontrada.sector, encontrada.empresa)

    def sectores(self) -> list[str]:
        """Los sectores del personal activo, tal como figuran en los legajos."""
        personas = self.padron.buscar() if self.padron else []
        return sorted({p.sector.strip() for p in personas if (p.sector or "").strip()}, key=str.casefold)

    def persona_en_alcance(self, legajo: str, sector: str | None) -> DatosPersona:
        persona = self.persona(legajo)
        _en_sector(persona, sector)
        return persona

    # --- Parámetros -------------------------------------------------------------------
    def parametros(self) -> ParametrosNovedades:
        return self.estado.parametros.get("novedades") or ParametrosNovedades()

    def guardar_parametros(self, tope_cambios_mes: int, vencimiento_horas_dias: int | None,
                           motivos_permiso: list[str], origenes_credito: list[str],
                           permiso_con_goce_por_defecto: bool, actor: str) -> ParametrosNovedades:
        if not 0 <= tope_cambios_mes <= 31:
            raise ValueError("El tope de cambios por mes va de 0 a 31.")
        if vencimiento_horas_dias is not None and not 1 <= vencimiento_horas_dias <= 3650:
            raise ValueError("El vencimiento de las horas va de 1 a 3650 días, o dejalo vacío para que no venzan.")

        def lista(valores: list[str], que: str) -> tuple[str, ...]:
            limpios: list[str] = []
            for valor in valores:
                texto = _texto(valor)
                if texto and texto.casefold() not in {x.casefold() for x in limpios}:
                    limpios.append(texto)
            if not limpios:
                raise ValueError(f"Cargá al menos {que}.")
            if not any(es_otro(x) for x in limpios):
                limpios.append("Otro")
            return tuple(limpios)

        nuevos = ParametrosNovedades(
            tope_cambios_mes, vencimiento_horas_dias, lista(motivos_permiso, "un motivo de permiso"),
            lista(origenes_credito, "un origen de horas"), permiso_con_goce_por_defecto, actor, self._reloj())
        self.estado.parametros["novedades"] = nuevos
        return nuevos

    # --- Cambios de turno -------------------------------------------------------------
    def cambios_del_mes(self, legajo: str, fecha: date, *, excluir: str | None = None,
                        estados=ACTIVOS) -> int:
        return sum(1 for c in self.estado.cambios_turno.values()
                   if c.persona.legajo == legajo and c.id != excluir and c.estado in estados
                   and (c.fecha.year, c.fecha.month) == (fecha.year, fecha.month))

    def pedir_cambio(self, legajo: str, fecha: date, desde_nuevo: time, hasta_nuevo: time, motivo: str,
                     actor: str, *, desde_original: time | None = None, hasta_original: time | None = None,
                     companero: str | None = None, excepcion_motivo: str | None = None,
                     puede_exceptuar: bool = False, sector: str | None = None) -> PedidoCambioTurno:
        persona = self.persona(legajo)
        _en_sector(persona, sector)
        motivo = _exigir(motivo, "Contá el motivo del cambio.")
        plan = self.turnos.cronograma_del_dia(persona.legajo, fecha)
        if desde_original is None or hasta_original is None:
            if plan is None:
                raise ValueError("Ese día no tiene turno cargado en el cronograma: indicá el turno original.")
            desde_original, hasta_original = plan.desde, plan.hasta
        if hasta_original <= desde_original or hasta_nuevo <= desde_nuevo:
            raise ValueError("En cada turno, la hora de fin tiene que ser posterior a la de inicio.")
        if (desde_original, hasta_original) == (desde_nuevo, hasta_nuevo):
            raise ValueError("El turno nuevo es igual al original.")
        otro = None
        if _texto(companero):
            otro = self.persona(_texto(companero))
            if otro.legajo == persona.legajo:
                raise ValueError("El compañero del intercambio tiene que ser otra persona.")
            _en_sector(otro, sector)
        excepcion = self._excepcion(persona.legajo, fecha, excepcion_motivo, puede_exceptuar)
        pedido = PedidoCambioTurno(
            persona, fecha, desde_original, hasta_original, desde_nuevo, hasta_nuevo, motivo, actor,
            otro, excepcion, actor if excepcion else None, pedido_en=self._reloj())
        self.estado.cambios_turno[pedido.id] = pedido
        return pedido

    def _excepcion(self, legajo: str, fecha: date, motivo: str | None, puede_exceptuar: bool,
                   excluir: str | None = None, estados=ACTIVOS) -> str | None:
        if _texto(motivo) and not puede_exceptuar:
            raise PermissionError("Marcar una excepción al tope de cambios de turno es algo que sólo hace RRHH.")
        tope = self.parametros().tope_cambios_mes
        if self.cambios_del_mes(legajo, fecha, excluir=excluir, estados=estados) < tope:
            return _texto(motivo) or None
        if not _texto(motivo):
            raise ValueError(
                f"Esta persona ya llegó al tope de {tope} cambio(s) de turno en el mes. "
                "Sólo RRHH puede cargarlo como excepción, indicando el motivo.")
        if not puede_exceptuar:
            raise PermissionError("Pasar el tope de cambios de turno es una excepción que sólo marca RRHH.")
        return _texto(motivo)

    def _cambio(self, cambio_id: str, sector: str | None = None) -> PedidoCambioTurno:
        cambio = self.estado.cambios_turno.get(cambio_id)
        if cambio is None:
            raise LookupError("No existe ese cambio de turno.")
        _en_sector(cambio.persona, sector)
        if cambio.companero:
            _en_sector(cambio.companero, sector)
        return cambio

    def _exigir_tardio(self, fecha: date, puede_tardio: bool) -> None:
        if self.turnos.dia_cerrado(fecha) and not puede_tardio:
            raise PermissionError(
                "Ese día ya pasó: el cambio quedaría como regularización tardía y eso lo resuelve RRHH.")

    def _excepcion_al_aprobar(self, cambio: PedidoCambioTurno, motivo: str | None,
                              puede_exceptuar: bool) -> str | None:
        """El tope se vuelve a mirar al aprobar, contra los cambios ya aprobados del mes."""
        if _texto(motivo) and not puede_exceptuar:
            raise PermissionError("Marcar una excepción al tope de cambios de turno es algo que sólo hace RRHH.")
        tope = self.parametros().tope_cambios_mes
        aprobados = self.cambios_del_mes(cambio.persona.legajo, cambio.fecha, excluir=cambio.id,
                                         estados=(EstadoCambioTurno.APROBADO,))
        if aprobados < tope:
            return None
        if not puede_exceptuar:
            raise PermissionError(
                f"Esta persona ya tiene {aprobados} cambio(s) aprobado(s) en el mes (tope {tope}): "
                "aprobarlo es una excepción que sólo hace RRHH.")
        excepcion = _texto(motivo) or cambio.excepcion_motivo
        if not excepcion:
            raise ValueError(f"Ya llegó al tope de {tope} cambio(s) en el mes: indicá el motivo de la excepción.")
        return excepcion

    def resolver_cambio(self, cambio_id: str, aprobar: bool, actor: str, motivo: str | None = None,
                        *, excepcion_motivo: str | None = None, puede_exceptuar: bool = False,
                        puede_tardio: bool = True, sector: str | None = None) -> PedidoCambioTurno:
        cambio = self._cambio(cambio_id, sector)
        if cambio.estado is not EstadoCambioTurno.PEDIDO:
            raise ValueError("Sólo se puede aprobar o rechazar un cambio que está pedido.")
        if not aprobar:
            cambio.motivo_resolucion = _exigir(motivo, "Contá por qué se rechaza.")
            cambio.estado = EstadoCambioTurno.RECHAZADO
        else:
            self._exigir_tardio(cambio.fecha, puede_tardio)
            excepcion = self._excepcion_al_aprobar(cambio, excepcion_motivo, puede_exceptuar)
            notas = [self._reflejar(cambio.persona, cambio.fecha, cambio.desde_nuevo, cambio.hasta_nuevo, actor)]
            if cambio.companero:
                notas.append(f"Compañero {cambio.companero.legajo}: " + self._reflejar(
                    cambio.companero, cambio.fecha, cambio.desde_original, cambio.hasta_original, actor))
            if excepcion:
                cambio.excepcion_motivo, cambio.excepcion_por = excepcion, actor
            cambio.estado = EstadoCambioTurno.APROBADO
            cambio.motivo_resolucion = _texto(motivo) or None
            cambio.reflejo = " ".join(notas)
        cambio.resuelto_por, cambio.resuelto_en = actor, self._reloj()
        self.estado.cambios_turno[cambio.id] = cambio
        return cambio

    def anular_cambio(self, cambio_id: str, actor: str, motivo: str, *, puede_tardio: bool = True,
                      sector: str | None = None) -> PedidoCambioTurno:
        cambio = self._cambio(cambio_id, sector)
        motivo = _exigir(motivo, "Contá por qué se anula.")
        if cambio.estado not in ACTIVOS:
            raise ValueError("Sólo se puede anular un cambio pedido o aprobado.")
        if cambio.estado is EstadoCambioTurno.APROBADO:
            self._exigir_tardio(cambio.fecha, puede_tardio)
            # Se vuelve al turno original con otra versión: el historial muestra las dos.
            nota = self._reflejar(cambio.persona, cambio.fecha, cambio.desde_original, cambio.hasta_original, actor)
            if cambio.companero:
                nota += (f" Revisá el cronograma del compañero {cambio.companero.legajo}: "
                         "quedó con el turno del intercambio.")
            cambio.reflejo = f"{cambio.reflejo or ''} Anulado: {nota}".strip()
        cambio.estado = EstadoCambioTurno.ANULADO
        cambio.motivo_resolucion = motivo
        cambio.resuelto_por, cambio.resuelto_en = actor, self._reloj()
        self.estado.cambios_turno[cambio.id] = cambio
        return cambio

    def _reflejar(self, persona: DatosPersona, fecha: date, desde: time, hasta: time, actor: str) -> str:
        actual = self.turnos.cronograma_del_dia(persona.legajo, fecha)
        if actual is not None and (actual.desde, actual.hasta) == (desde, hasta):
            return "El cronograma ya tenía ese horario."
        _, nota = self.turnos.aplicar_turno(persona.legajo, persona.sector, fecha, desde, hasta, actor)
        return nota

    def listar_cambios(self, *, desde: date | None = None, hasta: date | None = None, sector: str | None = None,
                       empresa: str | None = None, estado: EstadoCambioTurno | None = None,
                       legajo: str | None = None) -> list[PedidoCambioTurno]:
        filas = [c for c in self.estado.cambios_turno.values()
                 if (not desde or c.fecha >= desde) and (not hasta or c.fecha <= hasta)
                 and _coincide(c.persona, sector, empresa, legajo) and (estado is None or c.estado is estado)]
        return sorted(filas, key=lambda c: (c.fecha, c.pedido_en), reverse=True)

    # --- Banco de horas ---------------------------------------------------------------
    def acreditar(self, legajo: str, fecha: date, horas: float, origen: str, detalle: str,
                  autorizado_por: str, actor: str) -> MovimientoBanco:
        persona = self.persona(legajo)
        parametros = self.parametros()
        origen = _del_catalogo(origen, parametros.origenes_credito, "el origen de las horas")
        if es_otro(origen):
            _exigir(detalle, "Con origen «Otro», contá el detalle.")
        vence = fecha + timedelta(days=parametros.vencimiento_horas_dias) if parametros.vencimiento_horas_dias else None
        movimiento = MovimientoBanco(
            persona, TipoMovimiento.CREDITO, fecha, _horas(horas),
            _exigir(autorizado_por, "Indicá quién autorizó."), actor, origen=origen, detalle=_texto(detalle),
            vence_el=vence, registrado_en=self._reloj())
        self.estado.banco_horas[movimiento.id] = movimiento
        return movimiento

    def devolver(self, legajo: str, fecha: date, horas: float, forma: FormaDevolucion, detalle: str,
                 autorizado_por: str, actor: str) -> MovimientoBanco:
        persona = self.persona(legajo)
        movimiento = MovimientoBanco(
            persona, TipoMovimiento.DEBITO, fecha, _horas(horas),
            _exigir(autorizado_por, "Indicá quién autorizó."), actor, forma=FormaDevolucion(forma),
            detalle=_texto(detalle), registrado_en=self._reloj())
        faltante = self._calcular([*self._movimientos(persona.legajo), movimiento])[5]
        if faltante > 0:
            saldo = self._calcular(self._movimientos(persona.legajo), fecha)[4]
            raise ValueError(
                f"No alcanza el saldo: al {fecha:%d/%m/%Y} tiene {_horas_texto(saldo)} disponibles.")
        self.estado.banco_horas[movimiento.id] = movimiento
        return movimiento

    def anular_movimiento(self, movimiento_id: str, actor: str, motivo: str) -> MovimientoBanco:
        movimiento = self.estado.banco_horas.get(movimiento_id)
        if movimiento is None:
            raise LookupError("No existe ese movimiento del banco de horas.")
        if movimiento.anulado:
            raise ValueError("Ese movimiento ya está anulado.")
        motivo = _exigir(motivo, "Contá por qué se anula.")
        restantes = [m for m in self._movimientos(movimiento.persona.legajo) if m.id != movimiento.id]
        if self._calcular(restantes)[5] > 0:
            raise ValueError("Sin esas horas, alguna devolución quedaría sin saldo: anulá primero la devolución.")
        anulado = replace(movimiento, anulado=True, anulado_por=actor, motivo_anulacion=motivo)
        self.estado.banco_horas[movimiento.id] = anulado
        return anulado

    def _movimientos(self, legajo: str, *, con_anulados: bool = False) -> list[MovimientoBanco]:
        return [m for m in self.estado.banco_horas.values()
                if m.persona.legajo == legajo and (con_anulados or not m.anulado)]

    def _calcular(self, movimientos: list[MovimientoBanco], al: date | None = None):
        """Las devoluciones consumen primero las horas más viejas; lo que vence sin usar se pierde."""
        hasta = al or max([self.hoy(), *(m.fecha for m in movimientos)])
        orden = sorted((m for m in movimientos if m.fecha <= hasta),
                       key=lambda m: (m.fecha, m.tipo is TipoMovimiento.DEBITO, m.registrado_en))
        lotes: list[list] = []
        acreditadas = devueltas = vencidas = faltante = 0.0

        def vencer(dia: date) -> float:
            perdidas = sum(lote[0] for lote in lotes if lote[1] and lote[1] < dia)
            lotes[:] = [lote for lote in lotes if not (lote[1] and lote[1] < dia)]
            return perdidas

        for m in orden:
            if m.tipo is TipoMovimiento.CREDITO:
                acreditadas += m.horas
                lotes.append([m.horas, m.vence_el])
                continue
            vencidas += vencer(m.fecha)
            devueltas += m.horas
            resto = m.horas
            for lote in lotes:
                usado = min(lote[0], resto)
                lote[0] -= usado
                resto -= usado
            lotes[:] = [lote for lote in lotes if lote[0] > 1e-9]
            faltante += max(resto, 0)
        vencidas += vencer(hasta)
        saldo = round(sum(lote[0] for lote in lotes), 2)
        proximo = min((lote[1] for lote in lotes if lote[1]), default=None)
        return round(acreditadas, 2), round(devueltas, 2), round(vencidas, 2), proximo, saldo, round(faltante, 2)

    def saldo(self, legajo: str) -> SaldoBanco:
        movimientos = self._movimientos(legajo)
        persona = movimientos[-1].persona if movimientos else self.persona(legajo)
        return self._saldo(persona, movimientos)

    def _saldo(self, persona: DatosPersona, movimientos: list[MovimientoBanco]) -> SaldoBanco:
        acreditadas, devueltas, vencidas, proximo, saldo, _ = self._calcular(movimientos, self.hoy())
        return SaldoBanco(persona, acreditadas, devueltas, vencidas, saldo, proximo)

    def historial_banco(self, legajo: str) -> dict:
        return {"saldo": self.saldo(legajo), "movimientos": sorted(
            self._movimientos(legajo, con_anulados=True), key=lambda m: (m.fecha, m.registrado_en), reverse=True)}

    def saldos(self, *, sector: str | None = None, empresa: str | None = None) -> list[SaldoBanco]:
        por_legajo: dict[str, list[MovimientoBanco]] = {}
        for m in sorted(self.estado.banco_horas.values(), key=lambda m: m.registrado_en):
            if not m.anulado:
                por_legajo.setdefault(m.persona.legajo, []).append(m)
        filas = [self._saldo(movs[-1].persona, movs) for movs in por_legajo.values()
                 if _coincide(movs[-1].persona, sector, empresa, None)]
        return sorted(filas, key=lambda s: (s.persona.empresa, s.persona.sector, s.persona.nombre))

    # --- Permisos excepcionales -------------------------------------------------------
    def registrar_permiso(self, legajo: str, fecha: date, desde: time, hasta: time, motivo: str, detalle: str,
                          autorizado_por: str, actor: str, *, horas: float | None = None,
                          con_goce: bool | None = None) -> PermisoExcepcional:
        persona = self.persona(legajo)
        parametros = self.parametros()
        if hasta <= desde:
            raise ValueError("La hora hasta tiene que ser posterior a la hora desde.")
        motivo = _del_catalogo(motivo, parametros.motivos_permiso, "el motivo")
        if es_otro(motivo):
            _exigir(detalle, "Con motivo «Otro», contá el detalle.")
        permiso = PermisoExcepcional(
            persona, fecha, desde, hasta, _horas(horas if horas is not None else horas_entre(desde, hasta)),
            motivo, _texto(detalle), _exigir(autorizado_por, "Indicá qué supervisor lo autorizó."),
            parametros.permiso_con_goce_por_defecto if con_goce is None else con_goce, actor,
            registrado_en=self._reloj())
        self.estado.permisos[permiso.id] = permiso
        return permiso

    def anular_permiso(self, permiso_id: str, actor: str, motivo: str) -> PermisoExcepcional:
        permiso = self.estado.permisos.get(permiso_id)
        if permiso is None:
            raise LookupError("No existe ese permiso.")
        if permiso.anulado:
            raise ValueError("Ese permiso ya está anulado.")
        anulado = replace(permiso, anulado=True, anulado_por=actor,
                          motivo_anulacion=_exigir(motivo, "Contá por qué se anula."))
        self.estado.permisos[permiso.id] = anulado
        return anulado

    def listar_permisos(self, desde: date, hasta: date, *, sector: str | None = None, empresa: str | None = None,
                        motivo: str | None = None, legajo: str | None = None) -> list[PermisoExcepcional]:
        if hasta < desde:
            raise ValueError("La fecha hasta no puede ser anterior a la fecha desde.")
        filas = [p for p in self.estado.permisos.values()
                 if desde <= p.fecha <= hasta and _coincide(p.persona, sector, empresa, legajo)
                 and (not _texto(motivo) or p.motivo.casefold() == _texto(motivo).casefold())]
        return sorted(filas, key=lambda p: (p.fecha, p.desde), reverse=True)


def _en_sector(persona: DatosPersona, sector: str | None) -> None:
    """Quien no es RRHH sólo opera sobre personas de su sector (como en el cronograma).

    Se responde igual que si no existiera, para no revelar legajos de otros sectores."""
    if sector and persona.sector.casefold() != sector.casefold():
        raise LookupError(f"No encontramos el legajo {persona.legajo} entre el personal activo.")


def _coincide(persona: DatosPersona, sector: str | None, empresa: str | None, legajo: str | None) -> bool:
    return ((not _texto(sector) or persona.sector.casefold() == _texto(sector).casefold())
            and (not _texto(empresa) or persona.empresa.casefold() == _texto(empresa).casefold())
            and (not _texto(legajo) or persona.legajo == _texto(legajo)))


def _horas_texto(horas: float) -> str:
    return f"{horas:g} h".replace(".", ",")
