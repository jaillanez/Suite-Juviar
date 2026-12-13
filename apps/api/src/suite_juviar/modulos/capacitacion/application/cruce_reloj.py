"""Pestaña «Cruce con el reloj»: quién figura presente en un dictado y qué muestra el reloj."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, MutableMapping
from datetime import UTC, date, datetime, timedelta

from suite_juviar.plataforma.empresas import normalizar_empresa

from ..domain.cruce_reloj import (
    ALERTAS,
    ESTADOS,
    SIN_DATOS,
    TOLERANCIA_MAXIMA,
    TOLERANCIA_MINUTOS,
    Marca,
    evaluar,
    resumen_marcas,
)
from ..domain.modelos import Dictado
from ..domain.puertos import FuenteMarcasReloj, PadronPersonal, RepositorioCapacitacion

CLAVE_TOLERANCIA = "cruce_reloj"
DIAS_MAXIMOS = 370


class CruceConReloj:
    def __init__(self, repo: RepositorioCapacitacion, dictados: Callable[[], Iterable[Dictado]],
                 reloj: FuenteMarcasReloj | None, parametros: MutableMapping[str, object],
                 ahora: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._repo = repo
        self._dictados = dictados
        self._reloj = reloj
        self._parametros = parametros
        self._ahora = ahora

    # --- Parámetros ------------------------------------------------------------------------

    def tolerancia(self) -> int:
        guardado = self._parametros.get(CLAVE_TOLERANCIA)
        valor = guardado.get("tolerancia_minutos") if isinstance(guardado, dict) else None
        return int(valor) if isinstance(valor, int) and 0 <= valor <= TOLERANCIA_MAXIMA else TOLERANCIA_MINUTOS

    def vista_parametros(self) -> dict[str, object]:
        guardado = self._parametros.get(CLAVE_TOLERANCIA)
        extra = guardado if isinstance(guardado, dict) else {}
        return {"tolerancia_minutos": self.tolerancia(), "por_defecto": TOLERANCIA_MINUTOS,
                "maximo": TOLERANCIA_MAXIMA, "actualizado_por": extra.get("actualizado_por"),
                "actualizado_en": extra.get("actualizado_en")}

    def guardar_parametros(self, tolerancia_minutos: int, actor: str) -> dict[str, object]:
        if not 0 <= tolerancia_minutos <= TOLERANCIA_MAXIMA:
            raise ValueError(f"La tolerancia tiene que estar entre 0 y {TOLERANCIA_MAXIMA} minutos.")
        self._parametros[CLAVE_TOLERANCIA] = {"tolerancia_minutos": tolerancia_minutos, "actualizado_por": actor,
                                              "actualizado_en": self._ahora().isoformat()}
        return self.vista_parametros()

    # --- Cruce -------------------------------------------------------------------------------

    def cruzar(self, desde: date, hasta: date, padron: PadronPersonal | None = None, *,
               empresa: str | None = None, sector: str | None = None, estado: str | None = None,
               solo_alertas: bool = False, mostrar_persona: bool = True) -> dict[str, object]:
        """`padron` se usa para saber la empresa y el sector de cada asistente (el legajo puede
        repetirse entre empresas). `mostrar_persona=False`: quien consulta no tiene acceso a legajos;
        la empresa y el sector se usan para cruzar pero no se muestran ni se filtra por ellos."""
        if hasta < desde:
            raise ValueError("La fecha «hasta» tiene que ser igual o posterior a «desde».")
        if (hasta - desde).days > DIAS_MAXIMOS:
            raise ValueError("Elegí un período de hasta un año.")
        if not mostrar_persona:
            empresa = sector = None
        empresa = normalizar_empresa(empresa.strip().upper()) if empresa else None
        tolerancia = self.tolerancia()
        personas = {p.legajo: p for p in padron.buscar()} if padron else {}
        dictados = sorted((d for d in self._dictados() if desde <= d.fecha <= hasta),
                          key=lambda d: (d.fecha, d.hora_desde or datetime.min.time()))
        marcas: dict[str, list[tuple[str, Marca]]] = defaultdict(list)
        dias_con_datos: set[tuple[str, date]] = set()
        if self._reloj is not None and dictados:
            for fichada in self._reloj.listar(desde - timedelta(days=1), hasta + timedelta(days=1)):
                fichada_empresa = normalizar_empresa(str(getattr(fichada, "empresa", "") or "").upper())
                marcas[fichada.legajo].append((fichada_empresa, Marca(fichada.momento, fichada.tipo)))
                dias_con_datos.add((fichada_empresa, fichada.momento.date()))
                dias_con_datos.add(("", fichada.momento.date()))
        filas: list[dict[str, object]] = []
        for dictado in dictados:
            tema = self._repo.obtener_tema(dictado.tema_id)
            for asistencia in self._repo.asistencias_del_dictado(dictado.id):
                if not asistencia.presente:
                    continue
                legajo = asistencia.participante.legajo
                persona = personas.get(legajo)
                persona_empresa = normalizar_empresa(str(persona.empresa).upper()) if persona else ""
                persona_sector = str(persona.sector) if persona else ""
                if empresa and persona_empresa != empresa:
                    continue
                if sector and persona_sector.casefold() != sector.strip().casefold():
                    continue
                # Sólo cuentan las fichadas de la empresa de la persona (el legajo puede repetirse
                # entre empresas). Sin saber la empresa no se usa ninguna fichada de una empresa:
                # sólo las viejas sin empresa, y si no hay, queda «falta el reloj» (nunca «en planta»).
                propias = [m for e, m in marcas.get(legajo, []) if not e or (persona_empresa and e == persona_empresa)]
                cercanas = [m for m in propias if abs((m.momento.date() - dictado.fecha).days) <= 1]
                hay_datos = bool(persona_empresa) and (persona_empresa, dictado.fecha) in dias_con_datos
                resultado = evaluar(dictado, cercanas, hay_datos, tolerancia)
                filas.append({
                    "dictado_id": dictado.id, "fecha": dictado.fecha.isoformat(),
                    "tema": tema.nombre if tema else dictado.tema_id, "horario": dictado.horario,
                    "legajo": legajo, "nombre_completo": asistencia.participante.nombre_completo,
                    "empresa": persona_empresa if mostrar_persona else "",
                    "sector": persona_sector if mostrar_persona else "",
                    "estado": resultado, "estado_texto": ESTADOS[resultado], "alerta": resultado in ALERTAS,
                    "fichadas": resumen_marcas(cercanas, dictado.fecha),
                })
        conteo = Counter(str(f["estado"]) for f in filas)
        if estado:
            filas = [f for f in filas if f["estado"] == estado]
        if solo_alertas:
            filas = [f for f in filas if f["alerta"]]
        return {
            "desde": desde.isoformat(), "hasta": hasta.isoformat(), "tolerancia_minutos": tolerancia,
            "reloj_conectado": self._reloj is not None, "padron_disponible": padron is not None,
            "padron_sin_permiso": not mostrar_persona,
            "resumen": {e: conteo.get(e, 0) for e in ESTADOS}, "estados": ESTADOS,
            "dictados": len(dictados), "filas": filas,
            "sin_datos": conteo.get(SIN_DATOS, 0),
        }
