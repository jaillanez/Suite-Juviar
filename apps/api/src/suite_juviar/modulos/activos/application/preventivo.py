"""Plan de mantenimiento preventivo, vencimientos, registro de lo hecho y avisos por mail."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from threading import RLock
from typing import Any
from uuid import uuid4

from ..domain.modelos import (
    BODEGAS,
    Activo,
    EstadoActivo,
    RepuestoCambiado,
    nombre_medidor,
    normalizar_codigo,
    texto_numero,
    tipo_de_foto,
    unidad_medidor,
)
from ..domain.preventivo import (
    DIAS_SEMANA,
    MESES,
    AjusteTarea,
    EnvioAviso,
    EstadoVencimiento,
    FotoTrabajo,
    Frecuencia,
    MantenimientoHecho,
    ParametrosPreventivo,
    PasoResultado,
    TareaPreventiva,
    Vencimiento,
    calcular_por_horas,
    estado_por_fecha,
    proximo_por_dias,
    proximo_por_vendimia,
    ritmo_horas,
    texto_frecuencia,
)
from ..domain.puertos import RepositorioPreventivo
from .plan_ejemplo import normalizar, tareas_de_ejemplo
from .servicios import ZONA_LOCAL, GestionarActivos, fecha_local

_registro = logging.getLogger(__name__)
_ORDEN_ESTADO = {EstadoVencimiento.VENCIDA: 0, EstadoVencimiento.SIN_HORAS: 1, EstadoVencimiento.ESTE_MES: 2,
                 EstadoVencimiento.AL_DIA: 3}
_ORDEN_IMPORTANCIA = {"alta": 0, "media": 1, "baja": 2, "": 3}
ESTADOS_TEXTO = {EstadoVencimiento.VENCIDA: "Vencida", EstadoVencimiento.ESTE_MES: "Vence este mes",
                 EstadoVencimiento.AL_DIA: "Al día", EstadoVencimiento.SIN_HORAS: "Falta la lectura"}
ORIGENES_FOTO = ("gestion", "celular", "whatsapp")

# Usuario de la suite que puede recibir avisos: id, nombre, email, perfil, activo.
ListarUsuarios = Callable[[], list[dict[str, Any]]]
EnviarCorreo = Callable[[str, str, str], bool]


def _ahora() -> datetime:
    return datetime.now(UTC)


def _pesos(valor: float) -> str:
    entero, decimales = f"{valor:,.2f}".split(".")
    return f"$ {entero.replace(',', '.')},{decimales}"


def _fecha_texto(d: date | None) -> str:
    return d.strftime("%d/%m/%Y") if d else "—"


def _numero(valor: float) -> str:
    return texto_numero(round(valor))


class GestionarPreventivo:
    def __init__(self, repo: RepositorioPreventivo, activos: GestionarActivos,
                 listar_usuarios: ListarUsuarios = list, enviar_correo: EnviarCorreo | None = None,
                 reloj: Callable[[], datetime] = _ahora, dias_maximos_taller: Callable[[], int | None] = lambda: None
                 ) -> None:
        self.repo = repo
        self.activos = activos
        self._listar_usuarios = listar_usuarios
        self._enviar_correo = enviar_correo
        self._reloj = reloj
        self._dias_maximos_taller = dias_maximos_taller
        self._bloqueo = RLock()
        self._bloqueo_envios = RLock()

    def hoy(self) -> date:
        return fecha_local(self._reloj())

    # --- Parámetros ------------------------------------------------------
    def parametros(self) -> ParametrosPreventivo:
        return self.repo.parametros.get("preventivo") or ParametrosPreventivo()

    def guardar_parametros(self, actor: str, **valores: Any) -> ParametrosPreventivo:
        destinatarios = tuple(dict.fromkeys(str(d) for d in valores.pop("destinatarios", ())))
        conocidos = {u["id"] for u in self.usuarios_para_avisos()}
        desconocidos = [d for d in destinatarios if d not in conocidos]
        if desconocidos:
            raise ValueError("Alguna de las personas elegidas ya no está activa o no tiene mail.")
        nuevos = replace(self.parametros(), **valores, destinatarios=destinatarios, actualizado_por=actor,
                         actualizado_en=self._reloj())
        self.repo.parametros["preventivo"] = nuevos
        return nuevos

    def usuarios_para_avisos(self) -> list[dict[str, Any]]:
        """Usuarios activos de la suite con mail: entre ellos se eligen quiénes reciben los avisos."""
        try:
            usuarios = self._listar_usuarios()
        except Exception:  # noqa: BLE001 - sin el ingreso configurado no hay a quién elegir
            _registro.warning("No se pudieron leer los usuarios de la suite.", exc_info=True)
            return []
        return sorted(({"id": str(u["id"]), "nombre": u.get("nombre") or u["email"], "email": u["email"],
                        "perfil": u.get("perfil", "")}
                       for u in usuarios if u.get("activo") and u.get("email")),
                      key=lambda u: u["nombre"].casefold())

    PERFILES_MANTENIMIENTO = frozenset({"MANTENIMIENTO", "ENCARGADO_MANTENIMIENTO"})

    def personal_mantenimiento(self) -> list[str]:
        """Nombres de los usuarios activos del sector Mantenimiento: entre ellos se elige quién lo hizo."""
        try:
            usuarios = self._listar_usuarios()
        except Exception:  # noqa: BLE001 - sin el ingreso configurado se escribe el nombre a mano
            _registro.warning("No se pudieron leer los usuarios de la suite.", exc_info=True)
            return []
        nombres = {(u.get("nombre") or "").strip() for u in usuarios
                   if u.get("activo") and u.get("perfil") in self.PERFILES_MANTENIMIENTO}
        return sorted((n for n in nombres if n), key=str.casefold)

    # --- Plan por tipo ---------------------------------------------------
    def tareas(self, tipo_id: str | None = None) -> list[TareaPreventiva]:
        return sorted((t for t in self.repo.tareas.values() if not tipo_id or t.tipo_id == tipo_id),
                      key=lambda t: (t.tipo_id, t.nombre.casefold()))

    def _tarea(self, tarea_id: str) -> TareaPreventiva:
        try:
            return self.repo.tareas[tarea_id]
        except KeyError:
            raise LookupError("Esa tarea del plan ya no existe.") from None

    def guardar_tarea(self, tipo_id: str, nombre: str, frecuencia: str, cada: int | None, pasos: Iterable[str],
                      actor: str, tarea_id: str | None = None) -> TareaPreventiva:
        self.activos._tipo(tipo_id)
        frecuencia_ok = self._frecuencia(frecuencia)
        with self._bloqueo:
            if tarea_id:
                actual = self._tarea(tarea_id)
                if actual.tipo_id != tipo_id:
                    raise ValueError("Una tarea no se puede pasar a otro tipo de equipo; creala de nuevo.")
            if any(t.id != tarea_id and t.tipo_id == tipo_id and normalizar(t.nombre) == normalizar(nombre)
                   for t in self.repo.tareas.values()):
                raise ValueError("Ese tipo de equipo ya tiene una tarea con ese nombre.")
            # Al editarla deja de ser «de ejemplo»: ya la revisó alguien.
            tarea = TareaPreventiva(tarea_id or str(uuid4()), tipo_id, nombre.strip(), frecuencia_ok,
                                    None if frecuencia_ok is Frecuencia.VENDIMIA else cada,
                                    tuple(p.strip() for p in pasos if p.strip()), False, actor, self._reloj())
            self.repo.tareas[tarea.id] = tarea
            return tarea

    def eliminar_tarea(self, tarea_id: str) -> None:
        with self._bloqueo:
            self._tarea(tarea_id)
            del self.repo.tareas[tarea_id]
            for clave in [c for c, a in self.repo.ajustes.items() if a.tarea_id == tarea_id]:
                del self.repo.ajustes[clave]

    def cargar_ejemplo(self, actor: str) -> dict[str, Any]:
        """Agrega tareas de ejemplo a los tipos que existen; no toca ni repite las ya cargadas."""
        creadas: dict[str, int] = {}
        sin_ejemplo: list[str] = []
        with self._bloqueo:
            for tipo in sorted(self.activos.repo.tipos.values(), key=lambda t: t.nombre.casefold()):
                modelo = tareas_de_ejemplo(tipo.nombre)
                if not modelo:
                    sin_ejemplo.append(tipo.nombre)
                    continue
                existentes = {normalizar(t.nombre) for t in self.repo.tareas.values() if t.tipo_id == tipo.id}
                for nombre, frecuencia, cada, pasos in modelo:
                    if normalizar(nombre) in existentes:
                        continue
                    tarea = TareaPreventiva(str(uuid4()), tipo.id, nombre, frecuencia, cada, pasos, True, actor,
                                            self._reloj())
                    self.repo.tareas[tarea.id] = tarea
                    creadas[tipo.nombre] = creadas.get(tipo.nombre, 0) + 1
        return {"creadas": sum(creadas.values()), "por_tipo": creadas, "sin_ejemplo": sin_ejemplo}

    @staticmethod
    def _frecuencia(valor: str) -> Frecuencia:
        try:
            return Frecuencia(valor)
        except ValueError:
            raise ValueError("Elegí la frecuencia: cada tantos días, cada tantas horas, ciclos o km, o antes "
                             "de vendimia.") from None

    # --- Ajuste por equipo -----------------------------------------------
    def ajustar(self, codigo: str, tarea_id: str, activa: bool, frecuencia: str | None, cada: int | None,
                actor: str) -> AjusteTarea:
        activo = self.activos.obtener(codigo)
        tarea = self._tarea(tarea_id)
        if tarea.tipo_id != activo.tipo_id:
            raise ValueError("Esa tarea no es del plan de este tipo de equipo.")
        propia = self._frecuencia(frecuencia) if frecuencia else None
        if propia is not None and propia is tarea.frecuencia and (cada if propia is not Frecuencia.VENDIMIA
                                                                   else None) == tarea.cada:
            propia = None  # es la misma del tipo
        ajuste = AjusteTarea(activo.codigo, tarea_id, activa, propia,
                             None if propia in (None, Frecuencia.VENDIMIA) else cada, actor, self._reloj())
        clave = AjusteTarea.clave(activo.codigo, tarea_id)
        with self._bloqueo:
            if ajuste.activa and ajuste.frecuencia is None:
                self.repo.ajustes.pop(clave, None)  # vuelve a ser igual que el tipo
            else:
                self.repo.ajustes[clave] = ajuste
        return ajuste

    def quitar_ajuste(self, codigo: str, tarea_id: str) -> None:
        self.repo.ajustes.pop(AjusteTarea.clave(self.activos.obtener(codigo).codigo, tarea_id), None)

    # --- Registro de lo hecho --------------------------------------------
    def registrar(self, codigo: str, tarea_id: str | None, fecha: date, hecho_por: str, actor: str, *,
                  otro: str = "", minutos: int | None = None, observaciones: str = "",
                  pasos_hechos: Iterable[str] = (), horas: float | None = None,
                  repuestos: Iterable[RepuestoCambiado] = (),
                  pasos_resultado: Iterable[PasoResultado] = (),
                  fotos: Iterable[tuple[bytes, str]] = (), origen_fotos: str = "gestion",
                  cargado_en: datetime | None = None) -> MantenimientoHecho:
        """`fotos`: (contenido, paso) — el paso vacío es una foto de todo el trabajo.
        `cargado_en`: la hora real en que se cargó en el celular (sin señal, enviado después)."""
        fotos = list(fotos)
        if origen_fotos not in ORIGENES_FOTO:
            raise ValueError("Origen de foto desconocido.")
        with self._bloqueo:
            activo = self.activos.obtener(codigo)
            if activo.estado is EstadoActivo.DE_BAJA:
                raise ValueError("El equipo está dado de baja.")
            if fecha > self.hoy():
                raise ValueError("La fecha no puede ser posterior a hoy.")
            resultados = tuple(pasos_resultado)
            pasos = tuple(dict.fromkeys(p.strip() for p in pasos_hechos if p.strip()))
            if resultados:
                pasos = tuple(r.paso for r in resultados if r.resultado != "no_hecho")
            if tarea_id:
                tarea = self._tarea(tarea_id)
                if tarea.tipo_id != activo.tipo_id:
                    raise ValueError("Esa tarea no es del plan de este tipo de equipo.")
                if set(pasos) - set(tarea.pasos) or {r.paso for r in resultados} - set(tarea.pasos):
                    raise ValueError("Hay pasos que no son de esa tarea.")
                if resultados:
                    faltan = [p for p in tarea.pasos if p not in {r.paso for r in resultados}]
                    if faltan:
                        raise ValueError(f"Marcá cómo terminó cada paso. Falta: «{faltan[0]}».")
                    orden = {p: i for i, p in enumerate(tarea.pasos)}
                    resultados = tuple(sorted({r.paso: r for r in resultados}.values(), key=lambda r: orden[r.paso]))
                nombre = tarea.nombre
                frecuencia, _ = self._frecuencia_de(activo, tarea)
                if frecuencia.medidor == activo.medidor and activo.usa_horometro and horas is None:
                    raise ValueError(f"Esta tarea va por {activo.medidor} de uso: cargá lo que marca el "
                                     f"{activo.nombre_medidor}.")
            else:
                if not otro.strip():
                    raise ValueError("Contá qué trabajo se hizo.")
                nombre = otro.strip()
                if pasos or resultados:
                    raise ValueError("Un trabajo fuera del plan no tiene pasos para tildar.")
            if horas is not None and not activo.usa_horometro:
                raise ValueError("Este equipo no tiene horómetro ni contador de uso. Marcalo en «Editar datos».")
            recibido = self._reloj()
            pasos_validos = set(self._tarea(tarea_id).pasos) if tarea_id else set()
            guardar: list[tuple[FotoTrabajo, bytes]] = []
            for contenido, paso in fotos:
                paso = (paso or "").strip()
                if paso and paso not in pasos_validos:
                    raise ValueError("Hay una foto de un paso que no es de esa tarea.")
                guardar.append((FotoTrabajo(str(uuid4()), tipo_de_foto(contenido), paso, origen_fotos,
                                            self._reloj()), contenido))
            hecho = MantenimientoHecho(str(uuid4()), activo.codigo, tarea_id or None, nombre, fecha,
                                       hecho_por.strip(), minutos, observaciones.strip(), pasos, horas,
                                       tuple(repuestos), actor, min(cargado_en, recibido) if cargado_en else recibido,
                                       resultados, tuple(f for f, _ in guardar),  # valida el máximo de fotos
                                       recibido_en=recibido)
            for foto, contenido in guardar:
                self.repo.fotos[foto.id] = contenido
            self.repo.hechos[hecho.id] = hecho
            # La lectura más nueva pasa a ser la del equipo; una carga atrasada con menos horas no la pisa.
            if horas is not None and (activo.horas_actuales is None or horas > activo.horas_actuales):
                momento = datetime.combine(fecha, datetime.min.time(), ZONA_LOCAL) + timedelta(hours=12)
                self.activos.cargar_horas(activo.codigo, horas, actor, "mantenimiento",
                                          momento if fecha < self.hoy() else None)
            return hecho

    def eliminar_hecho(self, hecho_id: str) -> None:
        with self._bloqueo:
            hecho = self.repo.hechos.get(hecho_id)
            if hecho is None:
                raise LookupError("Ese registro ya no existe.")
            del self.repo.hechos[hecho_id]
            for foto in hecho.fotos:
                self.repo.fotos.pop(foto.id, None)

    def foto(self, hecho_id: str, foto_id: str) -> tuple[bytes, FotoTrabajo]:
        hecho = self.repo.hechos.get(hecho_id)
        foto = next((f for f in hecho.fotos if f.id == foto_id), None) if hecho else None
        contenido = self.repo.fotos.get(foto_id) if foto else None
        if foto is None or contenido is None:
            raise LookupError("Esa foto no está en el trabajo.")
        return contenido, foto

    def hechos(self, desde: date | None = None, hasta: date | None = None, codigo: str | None = None
               ) -> list[dict[str, Any]]:
        tipos = self.activos.repo.tipos
        filas = []
        for h in self.repo.hechos.values():
            if codigo and h.codigo != normalizar_codigo(codigo):
                continue
            if (desde and h.fecha < desde) or (hasta and h.fecha > hasta):
                continue
            activo = self.activos.repo.activos.get(h.codigo)
            tipo = tipos.get(activo.tipo_id) if activo else None
            filas.append({**asdict(h), "descripcion": activo.descripcion if activo else "",
                          "tipo": tipo.nombre if tipo else "", "costo_repuestos": h.costo_repuestos,
                          "fuera_del_plan": h.tarea_id is None, "cumplimiento": h.cumplimiento,
                          "con_problemas": h.con_problemas,
                          "unidad": unidad_medidor(activo.medidor) if activo else "h",
                          # Cargado por el personal de Mantenimiento desde WhatsApp (infra/047).
                          "por_whatsapp": h.cargado_por.startswith("WhatsApp")})
        return sorted(filas, key=lambda f: (f["fecha"], f["cargado_en"] or datetime.min.replace(tzinfo=UTC)),
                      reverse=True)

    # --- Vencimientos ----------------------------------------------------
    def _frecuencia_de(self, activo: Activo, tarea: TareaPreventiva) -> tuple[Frecuencia, int | None]:
        ajuste = self.repo.ajustes.get(AjusteTarea.clave(activo.codigo, tarea.id))
        if ajuste and ajuste.frecuencia is not None:
            return ajuste.frecuencia, ajuste.cada
        return tarea.frecuencia, tarea.cada

    def _base(self, activo: Activo) -> date:
        if activo.fecha_instalacion:
            return activo.fecha_instalacion
        return fecha_local(activo.alta_en) if activo.alta_en else self.hoy()

    def _plan(self, activo: Activo, hechos: list[MantenimientoHecho], tareas: list[TareaPreventiva],
              lecturas: list[tuple[date, float]], hoy: date, parametros: ParametrosPreventivo
              ) -> list[dict[str, Any]]:
        filas = []
        for tarea in tareas:
            if tarea.tipo_id != activo.tipo_id:
                continue
            ajuste = self.repo.ajustes.get(AjusteTarea.clave(activo.codigo, tarea.id))
            frecuencia, cada = self._frecuencia_de(activo, tarea)
            propios = [h for h in hechos if h.tarea_id == tarea.id]
            ultima = max(propios, key=lambda h: (h.fecha, h.horas or 0), default=None)
            fila: dict[str, Any] = {
                "tarea_id": tarea.id, "tarea": tarea.nombre, "pasos": list(tarea.pasos), "ejemplo": tarea.ejemplo,
                "frecuencia": frecuencia.value, "cada": cada, "frecuencia_texto": texto_frecuencia(frecuencia, cada),
                "frecuencia_tipo": texto_frecuencia(tarea.frecuencia, tarea.cada),
                "ajustada": ajuste is not None and ajuste.frecuencia is not None,
                "activa": ajuste.activa if ajuste else True,
                "ultima": ultima.fecha if ultima else None, "ultima_horas": ultima.horas if ultima else None,
                "aplica": True, "motivo": "", "unidad": unidad_medidor(frecuencia.medidor or activo.medidor),
            }
            if not fila["activa"]:
                fila.update(aplica=False, motivo="Desactivada para este equipo")
            elif frecuencia.por_uso and (not activo.usa_horometro or activo.medidor != frecuencia.medidor):
                fila.update(aplica=False, motivo=f"Va por {frecuencia.value} de uso y el equipo "
                                                 f"no tiene {nombre_medidor(frecuencia.value)}")
            if not fila["aplica"]:
                filas.append({**fila, "estado": None, "proximo": None, "proximas_horas": None,
                              "horas_restantes": None, "dias_restantes": None, "usado": None, "preparar": False})
                continue
            if frecuencia.por_uso:
                base_horas = None
                if ultima is not None:
                    base_horas = ultima.horas
                    if base_horas is None:  # hecho sin lectura: la última lectura hasta ese día
                        previas = [h for d, h in lecturas if d <= ultima.fecha]
                        base_horas = previas[-1] if previas else None
                elif lecturas:
                    base_horas = lecturas[0][1]  # desde que se empezó a anotar el horómetro
                venc = calcular_por_horas(base_horas, activo.horas_actuales, cada or 0, ritmo_horas(lecturas), hoy,
                                          parametros.aviso_uso)
            else:
                ultima_fecha = ultima.fecha if ultima else None
                if frecuencia is Frecuencia.VENDIMIA:
                    proximo = proximo_por_vendimia(ultima_fecha, self._base(activo), parametros.vendimia_mes,
                                                   parametros.vendimia_dia)
                else:
                    proximo = proximo_por_dias(ultima_fecha, self._base(activo), cada or 1)
                venc = Vencimiento(estado_por_fecha(proximo, hoy), proximo)
            filas.append({**fila, "estado": venc.estado.value, "proximo": venc.proximo,
                          "proximas_horas": venc.proximas_horas, "horas_restantes": venc.horas_restantes,
                          "dias_restantes": (venc.proximo - hoy).days if venc.proximo else None,
                          "usado": venc.usado, "preparar": venc.preparar})
        return filas

    def _contexto(self) -> tuple[list[TareaPreventiva], dict[str, list[MantenimientoHecho]],
                                 dict[str, list[tuple[date, float]]]]:
        hechos: dict[str, list[MantenimientoHecho]] = {}
        for h in self.repo.hechos.values():
            hechos.setdefault(h.codigo, []).append(h)
        lecturas: dict[str, list[tuple[date, float]]] = {}
        equipos = self.activos.repo.activos
        for x in sorted(self.activos.repo.lecturas(), key=lambda x: x.fecha):
            activo = equipos.get(x.codigo)
            if activo is not None and x.medidor != activo.medidor:
                continue  # le cambiaron el contador: las lecturas del anterior no sirven para calcular
            lecturas.setdefault(x.codigo, []).append((fecha_local(x.fecha), x.horas))
        return list(self.repo.tareas.values()), hechos, lecturas

    def plan_equipo(self, codigo: str) -> dict[str, Any]:
        activo = self.activos.obtener(codigo)
        tareas, hechos, lecturas = self._contexto()
        plan = self._plan(activo, hechos.get(activo.codigo, []), tareas, lecturas.get(activo.codigo, []),
                          self.hoy(), self.parametros())
        return {**self._vista_plan(activo, plan), "hechos": self.hechos(codigo=activo.codigo)}

    def para_celular(self) -> list[dict[str, Any]]:
        """Ficha y plan de cada equipo en uso, para que el celular lea su QR en la finca sin señal."""
        tareas, hechos, lecturas = self._contexto()
        hoy, parametros = self.hoy(), self.parametros()
        salida = []
        for activo in list(self.activos.repo.activos.values()):
            if activo.estado is EstadoActivo.DE_BAJA:
                continue
            plan = self._plan(activo, hechos.get(activo.codigo, []), tareas, lecturas.get(activo.codigo, []),
                              hoy, parametros)
            ficha = self.activos.ficha(activo.codigo)
            ficha.pop("lecturas_horometro", None)
            ficha["historial"] = ficha["historial"][:8]
            salida.append({"equipo": ficha, "plan": {**self._vista_plan(activo, plan), "hechos": []}})
        return salida

    def _vista_plan(self, activo: Activo, plan: list[dict[str, Any]]) -> dict[str, Any]:
        return {"codigo": activo.codigo, "dado_de_baja": activo.estado is EstadoActivo.DE_BAJA,
                "usa_horometro": activo.usa_horometro, "horas_actuales": activo.horas_actuales,
                "medidor": activo.medidor, "unidad": activo.unidad, "nombre_medidor": activo.nombre_medidor,
                "descripcion": activo.descripcion,
                "plan": sorted(plan, key=lambda f: (not f["aplica"], _ORDEN_ESTADO.get(
                    EstadoVencimiento(f["estado"]) if f["estado"] else EstadoVencimiento.AL_DIA, 9),
                    f["proximo"] or date.max))}

    def vencimientos(self, bodega: str | None = None, sector_id: str | None = None, tipo_id: str | None = None,
                     estado: str | None = None, hoy: date | None = None) -> list[dict[str, Any]]:
        hoy = hoy or self.hoy()
        parametros = self.parametros()
        tareas, hechos, lecturas = self._contexto()
        filas = []
        for activo in self.activos.repo.activos.values():
            if activo.estado is EstadoActivo.DE_BAJA:
                continue
            if (tipo_id and activo.tipo_id != tipo_id) or (sector_id and activo.sector_id != sector_id):
                continue
            sector = self.activos.repo.sectores.get(activo.sector_id)
            if bodega and (not sector or sector.bodega != bodega):
                continue
            tipo = self.activos.repo.tipos.get(activo.tipo_id)
            for fila in self._plan(activo, hechos.get(activo.codigo, []), tareas, lecturas.get(activo.codigo, []),
                                   hoy, parametros):
                if not fila["aplica"] or (estado and fila["estado"] != estado):
                    continue
                filas.append({
                    **fila, "codigo": activo.codigo, "descripcion": activo.descripcion,
                    "tipo": tipo.nombre if tipo else "", "sector": sector.nombre if sector else "",
                    "bodega": sector.bodega if sector else "",
                    "bodega_nombre": BODEGAS.get(sector.bodega, "") if sector else "",
                    "importancia": activo.importancia, "en_taller": activo.estado is EstadoActivo.EN_TALLER,
                    "horas_actuales": activo.horas_actuales, "medidor": activo.medidor,
                })
        filas.sort(key=lambda f: (_ORDEN_ESTADO[EstadoVencimiento(f["estado"])], f["proximo"] or date.max,
                                  _ORDEN_IMPORTANCIA.get(f["importancia"], 3), f["codigo"]))
        return filas

    # --- Resúmenes por mail ----------------------------------------------
    def _costos_mes(self, anio: int, mes: int) -> dict[str, Any]:
        def del_mes(d: date) -> bool:
            return (d.year, d.month) == (anio, mes)

        hechos = [h for h in self.repo.hechos.values() if del_mes(h.fecha)]
        reparaciones = [r for r in self.activos.repo.reparaciones.values()
                        if r.regreso_en is not None and del_mes(fecha_local(r.regreso_en))]
        repuestos = sum(h.costo_repuestos for h in hechos)
        taller = sum(r.costo or 0 for r in reparaciones)
        return {"mantenimientos": len(hechos), "repuestos": repuestos, "reparaciones": len(reparaciones),
                "taller": taller, "total": repuestos + taller}

    def _en_taller_demorados(self, hoy: date) -> list[dict[str, Any]]:
        limite = self._dias_maximos_taller()
        filas = []
        for r in self.activos.repo.reparaciones.values():
            if not r.abierta:
                continue
            dias = (hoy - fecha_local(r.salida_en)).days
            if limite is None or dias > limite:
                activo = self.activos.repo.activos.get(r.codigo)
                filas.append({"codigo": r.codigo, "descripcion": activo.descripcion if activo else "",
                              "taller": r.taller, "dias": dias})
        return sorted(filas, key=lambda f: -f["dias"])

    def lecturas_pendientes(self, hoy: date | None = None, bodega: str | None = None) -> list[dict[str, Any]]:
        """Equipos con contador de uso (en planta) a los que hace más de los días de Parámetros que no se
        les carga la lectura, o que nunca la tuvieron."""
        hoy = hoy or self.hoy()
        dias = self.parametros().dias_lecturas
        ultimas: dict[str, date] = {}
        equipos = self.activos.repo.activos
        for x in self.activos.repo.lecturas():
            activo = equipos.get(x.codigo)
            if activo is not None and x.medidor == activo.medidor:
                ultimas[x.codigo] = max(ultimas.get(x.codigo, date.min), fecha_local(x.fecha))
        filas = []
        for activo in equipos.values():
            if not activo.usa_horometro or activo.estado is not EstadoActivo.EN_PLANTA:
                continue
            sector = self.activos.repo.sectores.get(activo.sector_id)
            if bodega and (not sector or sector.bodega != bodega):
                continue
            ultima = ultimas.get(activo.codigo) if activo.horas_actuales is not None else None
            if ultima is not None and (hoy - ultima).days < dias:
                continue
            filas.append({"codigo": activo.codigo, "descripcion": activo.descripcion, "medidor": activo.medidor,
                          "nombre_medidor": activo.nombre_medidor, "ultima": ultima,
                          "dias": (hoy - ultima).days if ultima else None,
                          "sector": sector.nombre if sector else "",
                          "bodega_nombre": BODEGAS.get(sector.bodega, "") if sector else ""})
        return sorted(filas, key=lambda f: (f["ultima"] is not None, f["ultima"] or date.min, f["codigo"]))

    @staticmethod
    def linea_lectura(f: dict[str, Any]) -> str:
        cuando = f"última hace {f['dias']} días" if f["ultima"] else "nunca se cargó"
        return f"- {f['codigo']} {f['descripcion']} · {f['nombre_medidor']} · {cuando}"

    @staticmethod
    def linea_kit(f: dict[str, Any]) -> str:
        return (f"- {f['codigo']} {f['descripcion']} · {f['tarea']} · va el {f['usado']} % "
                f"({_numero(f['horas_restantes'])} {f['unidad']} para la próxima) · prepará el kit de repuestos")

    @staticmethod
    def _linea(f: dict[str, Any]) -> str:
        if f["frecuencia"] in {"horas", "ciclos", "km"} and f["horas_restantes"] is not None:
            cuando = (f"pasó {_numero(abs(f['horas_restantes']))} {f['unidad']}" if f["horas_restantes"] <= 0
                      else f"faltan {_numero(f['horas_restantes'])} {f['unidad']}")
            if f["proximo"] and f["horas_restantes"] > 0:
                cuando += f" (cerca del {_fecha_texto(f['proximo'])})"
        else:
            cuando = _fecha_texto(f["proximo"])
        lugar = "en taller externo" if f["en_taller"] else f"{f['sector']} ({f['bodega_nombre']})"
        importancia = f" · importancia {f['importancia']}" if f["importancia"] else ""
        return f"- {f['codigo']} {f['descripcion']} · {f['tarea']} · {cuando} · {lugar}{importancia}"

    def armar_resumen(self, tipo: str, hoy: date | None = None) -> tuple[str, str]:
        hoy = hoy or self.hoy()
        parametros = self.parametros()
        filas = self.vencimientos(hoy=hoy)
        vencidas = [f for f in filas if f["estado"] == EstadoVencimiento.VENCIDA.value]
        sin_horas = [f for f in filas if f["estado"] == EstadoVencimiento.SIN_HORAS.value]
        kits = [f for f in filas if f.get("preparar")]
        partes: list[str] = []

        def seccion(titulo: str, lineas: list[str], vacio: str) -> None:
            partes.append(f"{titulo}\n" + ("\n".join(lineas) if lineas else vacio))

        if tipo == "semanal":
            hasta = hoy + timedelta(days=self.parametros().dias_anticipacion)
            proximas = [f for f in filas if f["estado"] != EstadoVencimiento.VENCIDA.value and f["proximo"]
                        and hoy <= f["proximo"] <= hasta]
            asunto = f"Mantenimiento: lo que vence hasta el {_fecha_texto(hasta)}"
            partes.append(f"Aviso semanal de mantenimiento preventivo del {_fecha_texto(hoy)}.")
            seccion(f"VENCE HASTA EL {_fecha_texto(hasta)} ({len(proximas)})", [self._linea(f) for f in proximas],
                    "Nada para estos días.")
            seccion(f"YA VENCIDAS ({len(vencidas)})", [self._linea(f) for f in vencidas], "Ninguna.")
        else:
            este_mes = [f for f in filas if f["estado"] == EstadoVencimiento.ESTE_MES.value]
            anterior = (hoy.replace(day=1) - timedelta(days=1))
            costos = self._costos_mes(anterior.year, anterior.month)
            demorados = self._en_taller_demorados(hoy)
            limite = self._dias_maximos_taller()
            asunto = f"Resumen de mantenimiento de {MESES[hoy.month - 1]} {hoy.year}"
            partes.append(f"Resumen mensual de mantenimiento preventivo del {_fecha_texto(hoy)}.")
            seccion(f"VENCIDAS ({len(vencidas)})", [self._linea(f) for f in vencidas], "Ninguna.")
            seccion(f"VENCEN EN {MESES[hoy.month - 1].upper()} ({len(este_mes)})",
                    [self._linea(f) for f in este_mes], "Ninguna.")
            seccion(("EN TALLER EXTERNO HACE MÁS DE " f"{limite} DÍAS" if limite else "EN TALLER EXTERNO")
                    + f" ({len(demorados)})",
                    [f"- {d['codigo']} {d['descripcion']} · {d['taller']} · hace {d['dias']} días" for d in demorados],
                    "Ninguno.")
            seccion(f"GASTO DE {MESES[anterior.month - 1].upper()} {anterior.year}", [
                f"- Talleres externos: {_pesos(costos['taller'])} ({costos['reparaciones']} reparaciones)",
                (f"- Repuestos de mantenimientos en planta: {_pesos(costos['repuestos'])} "
                f"({costos['mantenimientos']} mantenimientos)"),
                f"- Total: {_pesos(costos['total'])}",
            ], "")
        if kits:
            seccion(f"LLEGARON AL {parametros.aviso_uso} % DEL USO: PREPARAR EL KIT DE REPUESTOS ({len(kits)})",
                    [self.linea_kit(f) for f in kits], "")
        if parametros.recordar_lecturas:
            pendientes = self.lecturas_pendientes(hoy)
            if pendientes:
                seccion(f"CARGAR LA LECTURA DEL CONTADOR (cada {parametros.dias_lecturas} días) ({len(pendientes)})",
                        [self.linea_lectura(f) for f in pendientes], "")
        elif sin_horas:
            seccion(f"EQUIPOS CON CONTADOR SIN LECTURA CARGADA ({len({f['codigo'] for f in sin_horas})})",
                    [f"- {c}" for c in sorted({f["codigo"] for f in sin_horas})], "")
        partes.append("Este mail lo manda Suite Juviar. Los detalles están en Gestión → Equipos y activos → "
                      "Preventivo. Quién lo recibe se elige en Parámetros.")
        return asunto, "\n\n".join(partes)

    def _destinos(self) -> list[str]:
        elegidos = set(self.parametros().destinatarios)
        return [u["email"] for u in self.usuarios_para_avisos() if u["id"] in elegidos]

    def _mandar(self, tipo: str, clave: str, prueba: bool, actor: str, hoy: date) -> EnvioAviso:
        destinos = self._destinos()
        if not destinos:
            raise ValueError("Elegí en Parámetros quién recibe los avisos de mantenimiento.")
        if self._enviar_correo is None:
            raise ValueError("Falta cargar la casilla de correo en Parámetros.")
        asunto, cuerpo = self.armar_resumen(tipo, hoy)
        if prueba:
            asunto = f"[Prueba] {asunto}"
        enviados = []
        for destino in destinos:
            try:
                if not self._enviar_correo(destino, asunto, cuerpo):
                    raise ValueError("Falta cargar la casilla de correo en Parámetros.")
            except ValueError:
                raise
            except Exception:  # noqa: BLE001 - un destino con problemas no frena a los demás
                _registro.exception("No se pudo mandar el aviso de mantenimiento a %s.", destino)
                continue
            enviados.append(destino)
        if not enviados:
            raise ValueError("No se pudo mandar el mail a nadie. Revisá la casilla de correo en Parámetros.")
        envio = EnvioAviso(clave, tipo, self._reloj(), tuple(enviados), asunto, prueba, actor)
        self.repo.envios[clave] = envio
        return envio

    def enviar_ahora(self, tipo: str, actor: str) -> EnvioAviso:
        """Botón «Enviar resumen ahora»: para probar. No cuenta como el envío del mes o la semana."""
        if tipo not in {"mensual", "semanal"}:
            raise ValueError("Elegí el resumen mensual o el aviso semanal.")
        with self._bloqueo_envios:
            return self._mandar(tipo, f"prueba:{uuid4()}", True, actor, self.hoy())

    def pendientes(self, ahora: datetime | None = None) -> list[tuple[str, str]]:
        """Qué resúmenes ya corresponde mandar y todavía no salieron: (tipo, clave)."""
        momento = (ahora or self._reloj()).astimezone(ZONA_LOCAL)
        hoy = momento.date()
        p = self.parametros()
        if momento.hour < p.hora_envio:
            return []
        lista = []
        clave = f"mensual:{hoy:%Y-%m}"
        if hoy.day >= p.dia_resumen and clave not in self.repo.envios:
            lista.append(("mensual", clave))
        if p.aviso_semanal:
            anio, semana, _ = hoy.isocalendar()
            clave = f"semanal:{anio}-W{semana:02d}"
            if hoy.weekday() >= p.dia_semanal and clave not in self.repo.envios:
                lista.append(("semanal", clave))
        return lista

    def revisar_envios(self, ahora: datetime | None = None) -> list[EnvioAviso]:
        """Lo llama el proceso de fondo: manda lo que toca y anota la clave para no repetirlo."""
        enviados = []
        with self._bloqueo_envios:
            hoy = (ahora or self._reloj()).astimezone(ZONA_LOCAL).date()
            for tipo, clave in self.pendientes(ahora):
                if not self.parametros().destinatarios:
                    break  # nadie elegido: no se manda ni se marca como enviado
                try:
                    enviados.append(self._mandar(tipo, clave, False, "automático", hoy))
                except ValueError as exc:
                    _registro.warning("No salió el aviso de mantenimiento %s: %s", clave, exc)
        return enviados

    def envios(self, limite: int = 20) -> list[dict[str, Any]]:
        return [asdict(e) for e in sorted(self.repo.envios.values(), key=lambda e: e.enviado_en,
                                          reverse=True)[:limite]]

    def vista_parametros(self) -> dict[str, Any]:
        p = self.parametros()
        return {**asdict(p), "destinatarios": list(p.destinatarios), "dia_semanal_texto": DIAS_SEMANA[p.dia_semanal]}
