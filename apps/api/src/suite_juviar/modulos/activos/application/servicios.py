"""Alta de activos, traslados entre sectores y reparaciones en talleres externos."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta, timezone
from threading import RLock
from typing import Any
from uuid import uuid4

from ..domain.costos import PORCENTAJE_DIFERENCIA_OC, control_oc
from ..domain.modelos import (
    BODEGAS,
    CLASES_ADJUNTO,
    EMPRESAS,
    Activo,
    AdjuntoReparacion,
    CentroCosto,
    EstadoActivo,
    LecturaHorometro,
    Movimiento,
    Reparacion,
    RepuestoCambiado,
    Sector,
    TipoActivo,
    TipoMovimiento,
    normalizar_codigo,
    numero_ott,
    texto_ott,
    tipo_de_archivo,
)
from ..domain.puertos import RepositorioActivos

# San Juan no cambia la hora en verano: UTC−3 todo el año.
ZONA_LOCAL = timezone(timedelta(hours=-3), "San Juan")
# Datos de la ficha ampliada que se pueden cambiar desde «Editar datos».
CAMPOS_FICHA = ("descripcion", "marca", "modelo", "numero_serie", "fecha_instalacion", "proveedor",
                "garantia_hasta", "valor", "datos_tecnicos", "importancia", "usa_horometro", "medidor",
                "centro_costo_id")
SIN_CENTRO = "sin"  # filtro: los equipos que todavía no tienen centro de costos


def _ahora() -> datetime:
    return datetime.now(UTC)


def fecha_local(momento: datetime) -> date:
    return (momento if momento.tzinfo else momento.replace(tzinfo=UTC)).astimezone(ZONA_LOCAL).date()


def _limpio(campo: str, valor: Any) -> Any:
    if isinstance(valor, str):
        valor = valor.strip()
        if campo == "importancia":
            valor = valor.lower()
    return valor


def _mismo_nombre(a: str, b: str) -> bool:
    return a.strip().casefold() == b.strip().casefold()


class GestionarActivos:
    def __init__(self, repo: RepositorioActivos,
                 porcentaje_oc: Callable[[], int] = lambda: PORCENTAJE_DIFERENCIA_OC) -> None:
        self.repo = repo
        # Diferencia con la OC desde la que avisa la OTT (Parámetros → Costos de equipos).
        self.porcentaje_oc = porcentaje_oc
        # Una sola escritura a la vez: el correlativo no se repite y no se borra un tipo o sector en uso.
        self._bloqueo = RLock()
        self._numerar_reparaciones()

    # --- Orden de trabajo de taller (OTT) ----------------------------------
    def _numerar_reparaciones(self) -> None:
        """Las reparaciones cargadas antes de la OTT reciben su número, por orden de salida (una sola vez)."""
        with self._bloqueo:
            sin_numero = sorted((r for r in self.repo.reparaciones.values() if not r.numero),
                                key=lambda r: r.salida_en)
            if not sin_numero:
                return
            siguiente = self._siguiente_ott()
            for reparacion in sin_numero:
                self.repo.reparaciones[reparacion.id] = replace(reparacion, numero=siguiente)
                siguiente += 1

    def _siguiente_ott(self) -> int:
        return max((r.numero or 0 for r in self.repo.reparaciones.values()), default=0) + 1

    def obtener_reparacion(self, reparacion_id: str) -> Reparacion:
        try:
            return self.repo.reparaciones[reparacion_id]
        except KeyError:
            raise LookupError("No existe esa reparación.") from None

    def buscar_ott(self, texto: str) -> Reparacion:
        numero = numero_ott(texto)
        hallada = next((r for r in self.repo.reparaciones.values() if numero and r.numero == numero), None)
        if hallada is None:
            raise LookupError(f"No hay ninguna orden de taller {texto.strip().upper()}.")
        return hallada

    # --- Papeles de la reparación (presupuesto y factura) ------------------
    def adjuntar(self, reparacion_id: str, clase: str, contenido: bytes, actor: str, *, nombre: str = "",
                 monto: float | None = None, numero: str = "", origen: str = "gestion",
                 solo_abierta: bool = False) -> Reparacion:
        if clase not in CLASES_ADJUNTO:
            raise ValueError("El papel tiene que ser un presupuesto o una factura.")
        tipo = tipo_de_archivo(contenido)
        with self._bloqueo:
            reparacion = self.obtener_reparacion(reparacion_id)
            if solo_abierta and not reparacion.abierta:
                raise ValueError(f"La reparación {reparacion.ott} ya volvió del taller.")
            adjunto = AdjuntoReparacion(str(uuid4()), clase, tipo, actor, _ahora(), nombre.strip()[:120], monto,
                                        numero.strip()[:40], origen)
            nueva = replace(reparacion, adjuntos=(*reparacion.adjuntos, adjunto))  # valida el máximo
            self.repo.archivos[adjunto.id] = contenido
            self.repo.reparaciones[nueva.id] = nueva
            return nueva

    def archivo(self, reparacion_id: str, adjunto_id: str) -> tuple[bytes, AdjuntoReparacion]:
        reparacion = self.obtener_reparacion(reparacion_id)
        adjunto = next((a for a in reparacion.adjuntos if a.id == adjunto_id), None)
        contenido = self.repo.archivos.get(adjunto_id) if adjunto else None
        if adjunto is None or contenido is None:
            raise LookupError("Ese papel no está en la reparación.")
        return contenido, adjunto

    def vista_reparacion(self, reparacion: Reparacion, porcentaje_oc: int | None = None) -> dict[str, Any]:
        activo = self.repo.activos.get(reparacion.codigo)
        centro = self.repo.centros.get(activo.centro_costo_id) if activo and activo.centro_costo_id else None
        porcentaje = self.porcentaje_oc() if porcentaje_oc is None else porcentaje_oc
        return {**asdict(reparacion), "ott": reparacion.ott, "abierta": reparacion.abierta,
                "descripcion": activo.descripcion if activo else "",
                "centro_costo_id": centro.id if centro else "", "centro_costo": centro.texto if centro else "",
                **control_oc(reparacion, porcentaje), "porcentaje_oc": porcentaje}

    # --- Orden de Compra (la carga Compras en Oracle; acá se tipea el número y el importe) ---
    def cargar_oc(self, reparacion_id: str, numero: str, importe: float, actor: str) -> Reparacion:
        numero = numero.strip().upper()
        if not numero:
            raise ValueError("Escribí el número de la orden de compra.")
        with self._bloqueo:
            reparacion = self.obtener_reparacion(reparacion_id)
            nueva = replace(reparacion, oc_numero=numero[:40], oc_importe=importe, oc_por=actor, oc_en=_ahora())
            self.repo.reparaciones[nueva.id] = nueva
            return nueva

    def ordenes_taller(self, desde: date | None = None, hasta: date | None = None, sin_oc: bool = False,
                       texto: str | None = None, centro_costo: str | None = None) -> list[dict[str, Any]]:
        """Las OTT que salieron entre esas fechas (todas si no se eligen), con o sin OC."""
        buscado = (texto or "").strip().casefold()
        porcentaje = self.porcentaje_oc()
        filas = []
        for r in self.repo.reparaciones.values():
            dia = fecha_local(r.salida_en)
            if (desde and dia < desde) or (hasta and dia > hasta) or (sin_oc and r.tiene_oc):
                continue
            fila = self.vista_reparacion(r, porcentaje)
            if centro_costo and fila["centro_costo_id"] != ("" if centro_costo == SIN_CENTRO else centro_costo):
                continue
            if buscado and buscado not in " ".join(str(fila[c]) for c in (
                    "ott", "codigo", "descripcion", "taller", "motivo", "oc_numero")).casefold():
                continue
            filas.append(fila)
        return sorted(filas, key=lambda f: f["numero"] or 0, reverse=True)

    # --- Centros de costos (se cargan en Parámetros) -----------------------
    def centros(self, incluir_bajas: bool = True) -> list[CentroCosto]:
        return sorted((c for c in self.repo.centros.values() if incluir_bajas or c.activo),
                      key=lambda c: (not c.activo, c.codigo.casefold()))

    def guardar_centro(self, codigo: str, nombre: str, actor: str, centro_id: str | None = None,
                       activo: bool = True) -> CentroCosto:
        codigo, nombre = codigo.strip().upper(), nombre.strip()
        with self._bloqueo:
            if any(c.id != centro_id and c.codigo.casefold() == codigo.casefold() for c in self.repo.centros.values()):
                raise ValueError(f"Ya hay un centro de costos con el código {codigo}.")
            if centro_id:
                self._centro(centro_id)
            centro = CentroCosto(centro_id or str(uuid4()), codigo, nombre, activo, actor, _ahora())
            self.repo.centros[centro.id] = centro
            return centro

    def baja_centro(self, centro_id: str, actor: str) -> CentroCosto:
        """Baja lógica: deja de ofrecerse para equipos nuevos; los que ya lo tienen lo siguen mostrando."""
        with self._bloqueo:
            centro = replace(self._centro(centro_id), activo=False, actualizado_por=actor, actualizado_en=_ahora())
            self.repo.centros[centro.id] = centro
            return centro

    def _centro(self, centro_id: str) -> CentroCosto:
        try:
            return self.repo.centros[centro_id]
        except KeyError:
            raise LookupError("Centro de costos inexistente.") from None

    def _validar_centro(self, centro_id: str, anterior: str = "") -> None:
        if not centro_id or centro_id == anterior:
            return  # sin centro, o el mismo que ya tenía (aunque después se haya dado de baja)
        if not self._centro(centro_id).activo:
            raise ValueError("Ese centro de costos está dado de baja: elegí otro.")

    def reparaciones_abiertas(self) -> list[dict[str, Any]]:
        """Las que siguen en el taller: a una de ellas se le puede asignar un presupuesto que llegó por WhatsApp."""
        return [self.vista_reparacion(r) for r in sorted(
            (r for r in self.repo.reparaciones.values() if r.abierta), key=lambda r: r.numero or 0, reverse=True)]

    # --- Tipos de activo -------------------------------------------------
    def guardar_tipo(self, nombre: str, prefijo: str, tipo_id: str | None = None) -> TipoActivo:
        prefijo = prefijo.strip().upper()
        with self._bloqueo:
            for otro in self.repo.tipos.values():
                if otro.id == tipo_id:
                    continue
                if _mismo_nombre(otro.nombre, nombre):
                    raise ValueError("Ya existe un tipo con ese nombre.")
                if otro.prefijo == prefijo:
                    raise ValueError(f"El prefijo {prefijo} ya lo usa «{otro.nombre}».")
            if tipo_id:
                actual = self._tipo(tipo_id)
                if actual.prefijo != prefijo and self._usado_por_tipo(tipo_id):
                    raise ValueError("No se puede cambiar el prefijo: ya hay etiquetas impresas con él.")
            tipo = TipoActivo(tipo_id or str(uuid4()), nombre.strip(), prefijo)
            self.repo.tipos[tipo.id] = tipo
        return tipo

    def eliminar_tipo(self, tipo_id: str) -> None:
        with self._bloqueo:
            self._tipo(tipo_id)
            if self._usado_por_tipo(tipo_id):
                raise ValueError("No se puede eliminar: hay activos cargados de este tipo.")
            del self.repo.tipos[tipo_id]

    def _usado_por_tipo(self, tipo_id: str) -> bool:
        return any(a.tipo_id == tipo_id for a in self.repo.activos.values())

    def _tipo(self, tipo_id: str) -> TipoActivo:
        try:
            return self.repo.tipos[tipo_id]
        except KeyError:
            raise LookupError("Tipo de activo inexistente.") from None

    # --- Sectores --------------------------------------------------------
    def guardar_sector(self, nombre: str, bodega: str, sector_id: str | None = None) -> Sector:
        with self._bloqueo:
            if any(s.id != sector_id and s.bodega == bodega and _mismo_nombre(s.nombre, nombre)
                   for s in self.repo.sectores.values()):
                raise ValueError("Esa bodega ya tiene un sector con ese nombre.")
            if sector_id:
                actual = self._sector(sector_id)
                if actual.bodega != bodega and any(a.sector_id == sector_id for a in self.repo.activos.values()):
                    raise ValueError("No se puede cambiar la bodega: hay equipos en este sector. Trasladalos primero.")
            sector = Sector(sector_id or str(uuid4()), nombre.strip(), bodega)
            self.repo.sectores[sector.id] = sector
            return sector

    def eliminar_sector(self, sector_id: str) -> None:
        with self._bloqueo:
            self._sector(sector_id)
            if any(a.sector_id == sector_id for a in self.repo.activos.values()):
                raise ValueError("No se puede eliminar: hay activos ubicados en este sector.")
            del self.repo.sectores[sector_id]

    def _sector(self, sector_id: str) -> Sector:
        try:
            return self.repo.sectores[sector_id]
        except KeyError:
            raise LookupError("Sector inexistente.") from None

    # --- Activos ---------------------------------------------------------
    def dar_de_alta(self, tipo_id: str, descripcion: str, sector_id: str, actor: str,
                    marca: str = "", modelo: str = "", numero_serie: str = "", *,
                    horas_actuales: float | None = None, **ficha: Any) -> Activo:
        tipo = self._tipo(tipo_id)
        self._sector(sector_id)
        extra = {c: _limpio(c, v) for c, v in ficha.items() if c in CAMPOS_FICHA}
        self._validar_centro(extra.get("centro_costo_id") or "")
        with self._bloqueo:
            patron = re.compile(rf"^{tipo.prefijo}-(\d+)$")
            usados = [int(m.group(1)) for c in self.repo.activos if (m := patron.match(c))]
            codigo = f"{tipo.prefijo}-{max(usados, default=0) + 1:04d}"
            activo = Activo(codigo, tipo_id, descripcion.strip(), sector_id, marca.strip(),
                            modelo.strip(), numero_serie.strip(), EstadoActivo.EN_PLANTA, _ahora(), actor,
                            **extra)
            self._validar_fechas(activo)
            self.repo.activos[codigo] = activo
        self.repo.registrar_movimiento(Movimiento(codigo, TipoMovimiento.ALTA, activo.alta_en, actor,
                                                  hacia_sector_id=sector_id))
        if horas_actuales is not None:
            activo = self.cargar_horas(codigo, horas_actuales, actor)
        return activo

    def editar(self, codigo: str, actor: str = "", **cambios: Any) -> Activo:
        """Cambia sólo los datos que llegan; las horas se cargan con `cargar_horas` (quedan en el historial)."""
        desconocidos = set(cambios) - set(CAMPOS_FICHA) - {"horas_actuales"}
        if desconocidos:
            raise ValueError(f"Dato desconocido: {', '.join(sorted(desconocidos))}.")
        horas = cambios.pop("horas_actuales", None)
        with self._bloqueo:
            actual = self.obtener(codigo)
            self._no_de_baja(actual)
            activo = replace(actual, **{c: _limpio(c, v) for c, v in cambios.items()})
            self._validar_centro(activo.centro_costo_id, actual.centro_costo_id)
            # Sin contador, o con otro contador (de horas a ciclos…), la lectura anterior ya no vale.
            if activo.horas_actuales is not None and (not activo.usa_horometro or activo.medidor != actual.medidor):
                activo = replace(activo, horas_actuales=None)
            self._validar_fechas(activo)
            self.repo.activos[activo.codigo] = activo
            if horas is not None and horas != activo.horas_actuales:
                activo = self.cargar_horas(activo.codigo, horas, actor)
            return activo

    @staticmethod
    def _validar_fechas(activo: Activo) -> None:
        hoy = fecha_local(_ahora())
        if activo.fecha_instalacion and activo.fecha_instalacion > hoy:
            raise ValueError("La fecha de compra o instalación no puede ser posterior a hoy.")
        if activo.garantia_hasta and activo.fecha_instalacion and activo.garantia_hasta < activo.fecha_instalacion:
            raise ValueError("La garantía no puede terminar antes de la compra o instalación.")

    def cargar_horas(self, codigo: str, horas: float, actor: str, origen: str = "ficha",
                     momento: datetime | None = None) -> Activo:
        """Anota lo que marca el contador de uso (horas, ciclos o km) y lo deja en el historial con fecha y quién."""
        with self._bloqueo:
            activo = self.obtener(codigo)
            self._no_de_baja(activo)
            if not activo.usa_horometro:
                raise ValueError("Este equipo no tiene horómetro ni contador de uso. Marcalo en «Editar datos».")
            recibida = _ahora()
            momento = min(momento, recibida) if momento else None
            # Una lectura atrasada (cargada sin señal y enviada después) queda en el historial, pero no
            # pisa lo que marca el equipo si ya hay una más nueva.
            mas_nueva = momento is not None and any(x.fecha > momento for x in self.lecturas_de(activo.codigo))
            nuevo = replace(activo, horas_actuales=horas)  # valida el rango
            if not mas_nueva:
                activo = nuevo
                self.repo.activos[activo.codigo] = activo
            self.repo.registrar_lectura(LecturaHorometro(activo.codigo, horas, momento or recibida, actor, origen,
                                                         activo.medidor, recibida_en=recibida))
            return activo

    def lecturas_de(self, codigo: str) -> list[LecturaHorometro]:
        return sorted((x for x in self.repo.lecturas() if x.codigo == codigo), key=lambda x: x.fecha)

    def obtener(self, codigo: str) -> Activo:
        escrito = codigo.strip().upper()
        for clave in dict.fromkeys((escrito, normalizar_codigo(escrito))):
            try:
                return self.repo.activos[clave]
            except KeyError:
                continue
        raise LookupError(f"No hay ningún activo con el código {escrito}.")

    def trasladar(self, codigo: str, hacia_sector_id: str, actor: str, detalle: str = "") -> Activo:
        with self._bloqueo:
            activo = self.obtener(codigo)
            self._sector(hacia_sector_id)
            self._no_de_baja(activo)
            if activo.estado is EstadoActivo.EN_TALLER:
                raise ValueError("El equipo está en un taller externo; primero registrá su regreso.")
            if activo.sector_id == hacia_sector_id:
                raise ValueError("El equipo ya está en ese sector.")
            self.repo.activos[activo.codigo] = replace(activo, sector_id=hacia_sector_id)
            self.repo.registrar_movimiento(Movimiento(activo.codigo, TipoMovimiento.TRASLADO, _ahora(), actor,
                                                      activo.sector_id, hacia_sector_id, detalle.strip()))
            return self.repo.activos[activo.codigo]

    def enviar_a_taller(self, codigo: str, taller: str, motivo: str, actor: str) -> Reparacion:
        with self._bloqueo:
            activo = self.obtener(codigo)
            self._no_de_baja(activo)
            if activo.estado is EstadoActivo.EN_TALLER:
                raise ValueError("El equipo ya figura en un taller externo.")
            reparacion = Reparacion(str(uuid4()), activo.codigo, taller.strip(), motivo.strip(), _ahora(), actor,
                                    numero=self._siguiente_ott())
            self.repo.reparaciones[reparacion.id] = reparacion
            self.repo.activos[activo.codigo] = replace(activo, estado=EstadoActivo.EN_TALLER)
            self.repo.registrar_movimiento(Movimiento(activo.codigo, TipoMovimiento.SALIDA_TALLER, reparacion.salida_en,
                                                      actor, activo.sector_id, None,
                                                      f"{reparacion.ott} · {reparacion.taller}: {reparacion.motivo}"))
            return reparacion

    def registrar_regreso(self, codigo: str, costo: float, trabajo_realizado: str, hacia_sector_id: str,
                          actor: str, empresa: str,
                          repuestos: tuple[RepuestoCambiado, ...] | list[RepuestoCambiado] = (),
                          factura: dict[str, Any] | None = None) -> Reparacion:
        """`factura`: la factura o el remito valorizado del taller (contenido, nombre, numero, monto), opcional."""
        if factura is not None:
            tipo_de_archivo(factura["contenido"])  # se controla antes de cerrar: si no sirve, no queda a medias
        with self._bloqueo:
            activo = self.obtener(codigo)
            self._sector(hacia_sector_id)
            abierta = next((r for r in self.repo.reparaciones.values() if r.codigo == activo.codigo and r.abierta), None)
            if activo.estado is not EstadoActivo.EN_TALLER or abierta is None:
                raise ValueError("El equipo no figura en un taller externo.")
            cerrada = replace(abierta, regreso_en=_ahora(), regreso_por=actor, costo=costo,
                              trabajo_realizado=trabajo_realizado.strip(), empresa=empresa.strip().upper(),
                              repuestos=tuple(repuestos))
            self.repo.reparaciones[cerrada.id] = cerrada
            self.repo.activos[activo.codigo] = replace(activo, estado=EstadoActivo.EN_PLANTA, sector_id=hacia_sector_id)
            self.repo.registrar_movimiento(Movimiento(activo.codigo, TipoMovimiento.REGRESO_TALLER, cerrada.regreso_en,
                                                      actor, None, hacia_sector_id,
                                                      " · ".join(t for t in (cerrada.ott, cerrada.trabajo_realizado) if t)))
            if factura is not None:
                cerrada = self.adjuntar(cerrada.id, "factura", factura["contenido"], actor,
                                        nombre=factura.get("nombre") or "", monto=factura.get("monto"),
                                        numero=factura.get("numero") or "")
            return cerrada

    def dar_de_baja(self, codigo: str, motivo: str, actor: str) -> Activo:
        if not motivo.strip():
            raise ValueError("Indicá el motivo de la baja.")
        with self._bloqueo:
            activo = self.obtener(codigo)
            self._no_de_baja(activo)
            if activo.estado is EstadoActivo.EN_TALLER:
                raise ValueError("El equipo está en un taller externo; primero registrá su regreso.")
            baja = replace(activo, estado=EstadoActivo.DE_BAJA, baja_motivo=motivo.strip(), baja_en=_ahora(),
                           baja_por=actor)
            self.repo.activos[activo.codigo] = baja
            self.repo.registrar_movimiento(Movimiento(activo.codigo, TipoMovimiento.BAJA, baja.baja_en, actor,
                                                      activo.sector_id, None, baja.baja_motivo))
            return baja

    @staticmethod
    def _no_de_baja(activo: Activo) -> None:
        if activo.estado is EstadoActivo.DE_BAJA:
            raise ValueError("El equipo está dado de baja.")

    # --- Consultas -------------------------------------------------------
    def _reparaciones_de(self, codigo: str) -> list[Reparacion]:
        return sorted((r for r in self.repo.reparaciones.values() if r.codigo == codigo),
                      key=lambda r: r.salida_en, reverse=True)

    def vista(self, activo: Activo) -> dict[str, Any]:
        tipo = self.repo.tipos.get(activo.tipo_id)
        sector = self.repo.sectores.get(activo.sector_id)
        centro = self.repo.centros.get(activo.centro_costo_id) if activo.centro_costo_id else None
        reparaciones = self._reparaciones_de(activo.codigo)
        return {
            **asdict(activo),
            "centro_costo": centro.texto if centro else "",
            "centro_costo_codigo": centro.codigo if centro else "",
            "centro_costo_activo": centro.activo if centro else True,
            "tipo": tipo.nombre if tipo else "",
            "sector": sector.nombre if sector else "",
            "bodega": sector.bodega if sector else "",
            "bodega_nombre": BODEGAS.get(sector.bodega, "") if sector else "",
            "reparaciones": len(reparaciones),
            "costo_reparaciones": sum(r.costo or 0 for r in reparaciones),
            # Gasto en reparaciones según la empresa a la que fue cada factura.
            "costo_por_empresa": {e: sum(r.costo or 0 for r in reparaciones if r.empresa == e) for e in EMPRESAS},
            "ordenes_taller": [r.ott for r in reparaciones if r.numero],
        }

    def listar(self, tipo_id: str | None = None, sector_id: str | None = None,
               texto: str | None = None, mas_reparados: bool = False,
               bodega: str | None = None, centro_costo: str | None = None) -> list[dict[str, Any]]:
        """`centro_costo`: el id del centro, o «sin» para los equipos sin centro."""
        buscado = (texto or "").strip().casefold()
        ott = texto_ott(numero_ott(texto or ""))  # «ott 3» encuentra el equipo de la OTT-0003
        filas = []
        for activo in self.repo.activos.values():
            if tipo_id and activo.tipo_id != tipo_id:
                continue
            if sector_id and activo.sector_id != sector_id:
                continue
            if centro_costo and activo.centro_costo_id != ("" if centro_costo == SIN_CENTRO else centro_costo):
                continue
            fila = self.vista(activo)
            if bodega and fila["bodega"] != bodega:
                continue
            if buscado and buscado not in " ".join(
                str(fila[c]) for c in ("codigo", "descripcion", "marca", "modelo", "numero_serie", "tipo", "sector",
                                       "bodega_nombre", "centro_costo")
            ).casefold() and not (ott and ott in fila["ordenes_taller"]):
                continue
            filas.append(fila)
        filas.sort(key=lambda f: f["codigo"])
        if mas_reparados:  # los equipos que más vuelven al taller, para decidir si conviene reemplazarlos
            filas.sort(key=lambda f: (f["reparaciones"], f["costo_reparaciones"]), reverse=True)
        return filas

    def ficha(self, codigo: str) -> dict[str, Any]:
        activo = self.obtener(codigo)
        nombres = {s.id: f"{s.nombre} ({BODEGAS[s.bodega]})" for s in self.repo.sectores.values()}
        historial = [
            {**asdict(m), "desde_sector": nombres.get(m.desde_sector_id or "", ""),
             "hacia_sector": nombres.get(m.hacia_sector_id or "", "")}
            for m in self.repo.movimientos() if m.codigo == activo.codigo
        ]
        return {
            **self.vista(activo),
            "historial": sorted(historial, key=lambda m: m["fecha"], reverse=True),
            "detalle_reparaciones": [self.vista_reparacion(r) for r in self._reparaciones_de(activo.codigo)],
            "lecturas_horometro": [asdict(x) for x in reversed(self.lecturas_de(activo.codigo))][:50],
            "unidad": activo.unidad, "nombre_medidor": activo.nombre_medidor,
        }
