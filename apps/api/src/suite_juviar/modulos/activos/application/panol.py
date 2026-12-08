"""Pañol de Mantenimiento: catálogo, stock por bodega, vales de consumo, mínimos y kits del preventivo.

* Gestiona el pañol (ingresos, ajustes, entregas y catálogo) quien tenga `activos.panol.gestionar`;
  pide vales quien tenga `activos.panol.pedir` (por perfil, no por persona).
* Lo entregado cuesta el último precio de ingreso del insumo y suma a los gastos del equipo y de su
  centro de costos (lo lee `CostosDeEquipos` con `consumos_por_equipo`).
* Al llegar al mínimo se avisa por mail (destinatarios y canal en Parámetros; sin nadie elegido, a
  Compras). El aviso queda guardado y se reintenta si el correo falla.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from threading import RLock
from typing import Any
from uuid import uuid4

from ..domain.modelos import BODEGAS, EstadoActivo, texto_numero
from ..domain.panol import (
    ESTADOS_VALE_TEXTO,
    TIPOS_MOVIMIENTO_TEXTO,
    AvisoPanol,
    EstadoVale,
    Insumo,
    ItemKit,
    ItemVale,
    KitTarea,
    MovimientoPanol,
    ParametrosPanol,
    TipoMovimientoPanol,
    Vale,
    en_el_minimo,
    normalizar_codigo_insumo,
    numero_vale,
    validar_bodega,
    validar_cantidad,
)
from ..domain.preventivo import EstadoVencimiento, Frecuencia
from ..domain.puertos import RepositorioPanol
from .preventivo import EnviarCorreo, GestionarPreventivo
from .servicios import ZONA_LOCAL, fecha_local

_registro = logging.getLogger(__name__)
PERFIL_COMPRAS = "COMPRAS"
INTENTOS_AVISO = 20
DIAS_CONSUMO = 30
_EPS = 1e-9
# Orden de trabajo vista desde el pañol: (id, «OT-0001», código del equipo, abierta).
BuscarOrden = Callable[[str], tuple[str, str, str, bool]]


def _ahora() -> datetime:
    return datetime.now(UTC)


def _cantidad(valor: float) -> str:
    return texto_numero(round(valor, 3))


class GestionarPanol:
    def __init__(self, repo: RepositorioPanol, preventivo: GestionarPreventivo, *,
                 enviar_correo: EnviarCorreo | None = None, buscar_orden: BuscarOrden | None = None,
                 reloj: Callable[[], datetime] = _ahora) -> None:
        self.repo = repo
        self.preventivo = preventivo
        self.activos = preventivo.activos
        self._enviar_correo = enviar_correo
        self._buscar_orden = buscar_orden
        self._reloj = reloj
        self.bloqueo = RLock()  # una escritura a la vez (también lo toma el cierre de una OT)
        self._bloqueo_avisos = RLock()

    # --- Parámetros --------------------------------------------------------
    def parametros(self) -> ParametrosPanol:
        return self.repo.parametros.get("panol") or ParametrosPanol()

    def guardar_parametros(self, actor: str, *, permitir_negativo: bool, canal_reposicion: str,
                           destinatarios: Iterable[str], kit_modo: str) -> ParametrosPanol:
        destinatarios = tuple(dict.fromkeys(str(d) for d in destinatarios))
        if set(destinatarios) - {u["id"] for u in self.preventivo.usuarios_para_avisos()}:
            raise ValueError("Alguna de las personas elegidas ya no está activa o no tiene mail.")
        nuevos = ParametrosPanol(permitir_negativo, canal_reposicion, destinatarios, kit_modo, actor,
                                 self._reloj())
        self.repo.parametros["panol"] = nuevos
        return nuevos

    def vista_parametros(self) -> dict[str, Any]:
        p = self.parametros()
        return {**asdict(p), "destinatarios": list(p.destinatarios),
                "compras": [u["nombre"] for u in self._compras_por_defecto()]}

    def _compras_por_defecto(self) -> list[dict[str, Any]]:
        return [u for u in self.preventivo.usuarios_para_avisos() if u.get("perfil") == PERFIL_COMPRAS]

    # --- Catálogo ----------------------------------------------------------
    def insumos(self, incluir_bajas: bool = True) -> list[Insumo]:
        return sorted((i for i in self.repo.insumos.values() if incluir_bajas or i.activo),
                      key=lambda i: i.codigo)

    def insumo(self, insumo_id: str) -> Insumo:
        insumo = self.repo.insumos.get(insumo_id)
        if insumo is None:
            codigo = normalizar_codigo_insumo(insumo_id)
            insumo = next((i for i in self.repo.insumos.values() if i.codigo == codigo), None)
        if insumo is None:
            raise LookupError("No existe ese insumo en el catálogo del pañol.")
        return insumo

    def guardar_insumo(self, actor: str, *, codigo: str, nombre: str, unidad: str, stock_minimo: float = 0,
                       ubicacion: str = "", activo: bool = True, insumo_id: str | None = None) -> Insumo:
        codigo = normalizar_codigo_insumo(codigo)
        with self.bloqueo:
            if insumo_id is not None:
                self.insumo(insumo_id)
            if any(i.codigo == codigo and i.id != insumo_id for i in self.repo.insumos.values()):
                raise ValueError(f"Ya hay un insumo con el código {codigo}.")
            insumo = Insumo(insumo_id or str(uuid4()), codigo, nombre.strip(), unidad.strip(), stock_minimo,
                            ubicacion.strip(), activo, actor, self._reloj())
            self.repo.insumos[insumo.id] = insumo
            return insumo

    def baja_insumo(self, insumo_id: str, actor: str) -> Insumo:
        """Baja lógica: deja de ofrecerse para pedir e ingresar; lo cargado se sigue viendo."""
        with self.bloqueo:
            insumo = replace(self.insumo(insumo_id), activo=False, actualizado_por=actor,
                             actualizado_en=self._reloj())
            self.repo.insumos[insumo.id] = insumo
            return insumo

    def _activo(self, insumo_id: str) -> Insumo:
        insumo = self.insumo(insumo_id)
        if not insumo.activo:
            raise ValueError(f"El insumo {insumo.codigo} está dado de baja.")
        return insumo

    # --- Stock ------------------------------------------------------------
    def _movimientos(self) -> list[MovimientoPanol]:
        return sorted(self.repo.movimientos.values(), key=lambda m: m.numero)

    def _stock(self, movimientos: Iterable[MovimientoPanol] | None = None) -> dict[tuple[str, str], float]:
        stock: dict[tuple[str, str], float] = defaultdict(float)
        for m in self._movimientos() if movimientos is None else movimientos:
            stock[(m.insumo_id, m.bodega)] += m.cantidad
        return {k: round(v, 6) for k, v in stock.items()}

    def stock_de(self, insumo_id: str, bodega: str) -> float:
        return self._stock().get((insumo_id, bodega), 0.0)

    def _ultimos_precios(self, movimientos: Iterable[MovimientoPanol] | None = None) -> dict[str, float]:
        """El último precio de ingreso de cada insumo (en cualquier bodega)."""
        precios: dict[str, float] = {}
        for m in self._movimientos() if movimientos is None else movimientos:
            if m.tipo is TipoMovimientoPanol.INGRESO and m.precio_unitario is not None:
                precios[m.insumo_id] = m.precio_unitario
        return precios

    def vista_stock(self) -> dict[str, Any]:
        """Una fila por insumo con el stock de cada bodega. Una bodega se muestra si el insumo tuvo
        movimientos ahí; el mínimo se controla en esas bodegas."""
        movimientos = self._movimientos()
        stock = self._stock(movimientos)
        precios = self._ultimos_precios(movimientos)
        filas = []
        for insumo in self.insumos():
            por_bodega = {b: stock[(insumo.id, b)] for b in BODEGAS if (insumo.id, b) in stock}
            if not insumo.activo and not any(abs(v) > _EPS for v in por_bodega.values()):
                continue
            filas.append({
                **self._vista_insumo(insumo), "stock": por_bodega,
                "total": round(sum(por_bodega.values()), 6), "ultimo_precio": precios.get(insumo.id),
                "en_minimo": [b for b, v in por_bodega.items() if en_el_minimo(v, insumo.stock_minimo)],
            })
        return {"bodegas": BODEGAS, "insumos": filas}

    @staticmethod
    def _vista_insumo(insumo: Insumo) -> dict[str, Any]:
        return {**asdict(insumo), "insumo_id": insumo.id, "texto": insumo.texto}

    def para_reponer(self) -> list[dict[str, Any]]:
        """Insumos que llegaron al mínimo (o quedaron debajo) en alguna bodega, con el consumo reciente."""
        movimientos = self._movimientos()
        stock = self._stock(movimientos)
        precios = self._ultimos_precios(movimientos)
        desde = fecha_local(self._reloj()) - timedelta(days=DIAS_CONSUMO)
        consumo: dict[tuple[str, str], float] = defaultdict(float)
        for m in movimientos:
            if m.tipo in {TipoMovimientoPanol.EGRESO, TipoMovimientoPanol.DEVOLUCION} and m.vale_id \
                    and fecha_local(m.fecha) >= desde:
                consumo[(m.insumo_id, m.bodega)] -= m.cantidad
        pendiente = self._pedido_pendiente()
        filas = []
        for (insumo_id, bodega), cantidad in stock.items():
            insumo = self.repo.insumos.get(insumo_id)
            if insumo is None or not insumo.activo or not en_el_minimo(cantidad, insumo.stock_minimo):
                continue
            filas.append({
                **self._vista_insumo(insumo), "bodega": bodega, "bodega_nombre": BODEGAS[bodega],
                "stock_actual": cantidad, "faltan": round(insumo.stock_minimo - cantidad, 6),
                "consumo_30_dias": round(consumo[(insumo_id, bodega)], 6), "ultimo_precio": precios.get(insumo_id),
                "pedido_en_vales": round(pendiente[(insumo_id, bodega)], 6),
            })
        return sorted(filas, key=lambda f: (f["bodega"], f["codigo"]))

    def _pedido_pendiente(self) -> dict[tuple[str, str], float]:
        pendiente: dict[tuple[str, str], float] = defaultdict(float)
        for vale in self.repo.vales.values():
            if vale.estado is EstadoVale.PENDIENTE:
                for item in vale.items:
                    pendiente[(item.insumo_id, vale.bodega)] += item.cantidad
        return pendiente

    # --- Movimientos -------------------------------------------------------
    def _registrar(self, tipo: TipoMovimientoPanol, insumo: Insumo, bodega: str, cantidad: float, actor: str,
                   stock: dict[tuple[str, str], float], numero: int, **extra: Any) -> MovimientoPanol:
        """Anota un movimiento (con el bloqueo tomado). `stock` y `numero` los lleva quien llama para
        que varios renglones de una misma operación se validen juntos."""
        antes = stock.get((insumo.id, bodega), 0.0)
        despues = round(antes + cantidad, 6)
        if despues < -_EPS and not self.parametros().permitir_negativo:
            raise ValueError(f"No alcanza el stock de {insumo.codigo} en {BODEGAS[bodega]}: hay "
                             f"{_cantidad(antes)} {insumo.unidad} y se necesitan {_cantidad(abs(cantidad))}.")
        movimiento = MovimientoPanol(str(uuid4()), numero, tipo, insumo.id, bodega, round(cantidad, 6), despues,
                                     self._reloj(), actor, **extra)
        stock[(insumo.id, bodega)] = despues
        return movimiento

    def _guardar_movimientos(self, movimientos: list[MovimientoPanol], antes: dict[tuple[str, str], float]
                             ) -> None:
        for m in movimientos:
            self.repo.movimientos[m.id] = m
        # Aviso a Compras: sólo cuando la operación cruza el mínimo (no en cada egreso que sigue debajo).
        finales = {(m.insumo_id, m.bodega): m.stock_resultante for m in movimientos}
        for (insumo_id, bodega), final in finales.items():
            insumo = self.repo.insumos[insumo_id]
            if en_el_minimo(final, insumo.stock_minimo) and \
                    not en_el_minimo(antes.get((insumo_id, bodega), 0.0), insumo.stock_minimo):
                self._aviso_minimo(insumo, bodega, final)

    def _siguiente_movimiento(self) -> int:
        return max((m.numero for m in self.repo.movimientos.values()), default=0) + 1

    def ingresar(self, bodega: str, items: Iterable[tuple[str, float, float | None]], actor: str, *,
                 remito: str = "", orden_compra: str = "") -> list[MovimientoPanol]:
        """Ingreso al pañol: (insumo, cantidad, precio unitario opcional) por renglón."""
        validar_bodega(bodega)
        items = list(items)
        if not items:
            raise ValueError("Agregá al menos un insumo al ingreso.")
        with self.bloqueo:
            stock = self._stock()
            antes = dict(stock)
            numero = self._siguiente_movimiento()
            movimientos = []
            for insumo_id, cantidad, precio in items:
                insumo = self._activo(insumo_id)
                validar_cantidad(cantidad)
                movimientos.append(self._registrar(
                    TipoMovimientoPanol.INGRESO, insumo, bodega, cantidad, actor, stock, numero + len(movimientos),
                    precio_unitario=precio, remito=remito.strip()[:40], orden_compra=orden_compra.strip()[:40]))
            self._guardar_movimientos(movimientos, antes)
        self.enviar_avisos()
        return movimientos

    def ajustar(self, bodega: str, insumo_id: str, contado: float, motivo: str, actor: str) -> MovimientoPanol:
        """Ajuste por inventario: se carga lo que se contó y el movimiento es la diferencia."""
        validar_bodega(bodega)
        if not motivo.strip():
            raise ValueError("Indicá el motivo del ajuste.")
        if contado < 0 and not self.parametros().permitir_negativo:
            raise ValueError("Lo contado no puede ser negativo.")
        with self.bloqueo:
            insumo = self.insumo(insumo_id)
            stock = self._stock()
            antes = dict(stock)
            diferencia = round(contado - stock.get((insumo.id, bodega), 0.0), 6)
            if abs(diferencia) < _EPS:
                raise ValueError("Lo contado coincide con el stock: no hace falta ajustar.")
            movimiento = self._registrar(TipoMovimientoPanol.AJUSTE, insumo, bodega, diferencia, actor, stock,
                                         self._siguiente_movimiento(), motivo=motivo.strip()[:300])
            self._guardar_movimientos([movimiento], antes)
        self.enviar_avisos()
        return movimiento

    def devolver(self, vale_id: str, insumo_id: str, cantidad: float, actor: str, motivo: str = ""
                 ) -> MovimientoPanol:
        """Lo que sobró de un vale vuelve al pañol: suma stock y se descuenta del gasto del equipo."""
        validar_cantidad(cantidad)
        with self.bloqueo:
            vale = self.obtener_vale(vale_id)
            if vale.estado is not EstadoVale.ENTREGADO:
                raise ValueError(f"El {vale.vale} todavía no se entregó: no hay nada para devolver.")
            insumo = self.insumo(insumo_id)
            item = next((i for i in vale.items if i.insumo_id == insumo.id), None)
            if item is None:
                raise ValueError(f"El {vale.vale} no tiene {insumo.codigo}.")
            if cantidad > item.consumida + _EPS:
                raise ValueError(f"Del {vale.vale} se pueden devolver hasta {_cantidad(item.consumida)} "
                                 f"{insumo.unidad} de {insumo.codigo}.")
            stock = self._stock()
            antes = dict(stock)
            movimiento = self._registrar(
                TipoMovimientoPanol.DEVOLUCION, insumo, vale.bodega, cantidad, actor, stock,
                self._siguiente_movimiento(), precio_unitario=item.precio_unitario, motivo=motivo.strip()[:300],
                vale_id=vale.id, codigo=vale.codigo, ot=vale.ot)
            items = tuple(replace(i, devuelta=round(i.devuelta + cantidad, 6)) if i is item else i
                          for i in vale.items)
            self._guardar_movimientos([movimiento], antes)
            self.repo.vales[vale.id] = replace(vale, items=items)
        return movimiento

    def movimientos(self, desde: date, hasta: date, bodega: str | None = None, insumo_id: str | None = None,
                    tipo: str | None = None) -> list[dict[str, Any]]:
        if desde > hasta:
            raise ValueError("La fecha «desde» no puede ser posterior a «hasta».")
        buscado = self.insumo(insumo_id).id if insumo_id else None
        vales = {v.id: v.vale for v in self.repo.vales.values()}
        filas = []
        for m in reversed(self._movimientos()):
            dia = fecha_local(m.fecha)
            if not desde <= dia <= hasta or (bodega and m.bodega != bodega) or (buscado and m.insumo_id != buscado) \
                    or (tipo and m.tipo.value != tipo):
                continue
            insumo = self.repo.insumos.get(m.insumo_id)
            filas.append({
                **asdict(m), "tipo_texto": TIPOS_MOVIMIENTO_TEXTO[m.tipo], "bodega_nombre": BODEGAS[m.bodega],
                "insumo_codigo": insumo.codigo if insumo else "", "insumo_nombre": insumo.nombre if insumo else "",
                "unidad": insumo.unidad if insumo else "", "importe": m.importe, "vale": vales.get(m.vale_id, ""),
            })
        return filas

    COLUMNAS_CSV = (("numero", "N.º"), ("fecha", "Fecha y hora"), ("tipo_texto", "Movimiento"),
                    ("bodega_nombre", "Bodega"), ("insumo_codigo", "Código"), ("insumo_nombre", "Insumo"),
                    ("unidad", "Unidad"), ("cantidad", "Cantidad"), ("stock_resultante", "Stock después"),
                    ("precio_unitario", "Precio unitario"), ("importe", "Importe"), ("vale", "Vale"),
                    ("codigo", "Equipo"), ("ot", "OT"), ("remito", "Remito"), ("orden_compra", "OC"),
                    ("motivo", "Motivo"), ("actor", "Quién"))

    def filas_csv(self, filas: list[dict[str, Any]]) -> list[list[Any]]:
        def celda(clave: str, valor: Any) -> Any:
            if clave == "fecha":
                return valor.astimezone(ZONA_LOCAL).strftime("%d/%m/%Y %H:%M")
            if isinstance(valor, float):
                return texto_numero(valor) if clave not in {"precio_unitario", "importe"} \
                    else f"{valor:.2f}".replace(".", ",")
            return "" if valor is None else valor
        return [[celda(clave, f[clave]) for clave, _ in self.COLUMNAS_CSV] for f in filas]

    # --- Vales de consumo -------------------------------------------------
    def _siguiente_vale(self) -> int:
        return max((v.numero for v in self.repo.vales.values()), default=0) + 1

    def obtener_vale(self, vale_id: str) -> Vale:
        vale = self.repo.vales.get(vale_id)
        if vale is None:
            numero = numero_vale(vale_id)
            vale = next((v for v in self.repo.vales.values() if numero and v.numero == numero), None)
        if vale is None:
            raise LookupError("No existe ese vale de consumo.")
        return vale

    def bodega_del_equipo(self, codigo: str) -> str:
        activo = self.activos.obtener(codigo)
        sector = self.activos.repo.sectores.get(activo.sector_id)
        return sector.bodega if sector else ""

    def _items(self, items: Iterable[tuple[str, float]], bodega: str, stock: dict[tuple[str, str], float]
               ) -> tuple[ItemVale, ...]:
        resultado = []
        for insumo_id, cantidad in items:
            insumo = self._activo(insumo_id)
            validar_cantidad(cantidad)
            resultado.append(ItemVale(insumo.id, round(cantidad, 6),
                                      sin_stock=stock.get((insumo.id, bodega), 0.0) + _EPS < cantidad))
        return tuple(resultado)

    def pedir_vale(self, actor: str, items: Iterable[tuple[str, float]], *, codigo: str = "", orden_id: str = "",
                   bodega: str = "", nota: str = "", origen: str = "gestion") -> Vale:
        """Para una OT (el equipo sale de la OT) o para un equipo. Sin bodega, la del equipo."""
        ot = ""
        with self.bloqueo:
            if orden_id:
                if self._buscar_orden is None:
                    raise ValueError("Las órdenes de trabajo no están disponibles.")
                orden_id, ot, codigo_ot, abierta = self._buscar_orden(orden_id)
                if not abierta:
                    raise ValueError(f"La {ot} ya no está abierta: pedí el vale para el equipo.")
                if codigo and self.activos.obtener(codigo).codigo != codigo_ot:
                    raise ValueError(f"La {ot} es de otro equipo ({codigo_ot}).")
                codigo = codigo_ot
            if not codigo:
                raise ValueError("Elegí la orden de trabajo o el equipo para el que es el vale.")
            activo = self.activos.obtener(codigo)
            if activo.estado is EstadoActivo.DE_BAJA:
                raise ValueError("El equipo está dado de baja.")
            bodega = bodega or self.bodega_del_equipo(activo.codigo)
            validar_bodega(bodega)
            vale = Vale(str(uuid4()), self._siguiente_vale(), bodega, activo.codigo,
                        self._items(items, bodega, self._stock()), actor, self._reloj(), origen, orden_id, ot,
                        nota.strip()[:300])
            self.repo.vales[vale.id] = vale
            return vale

    def entregar(self, vale_id: str, actor: str, entregas: dict[str, float] | None = None) -> Vale:
        """El pañolero entrega el vale. `entregas`: cuánto se entrega de cada insumo (sin dato, lo pedido;
        0 = no se entrega). Descuenta stock y fija el costo con el último precio de ingreso."""
        vale = self._entregar(vale_id, actor, entregas)
        self.enviar_avisos()
        return vale

    def _entregar(self, vale_id: str, actor: str, entregas: dict[str, float] | None = None) -> Vale:
        with self.bloqueo:
            vale = self.obtener_vale(vale_id)
            if vale.estado is not EstadoVale.PENDIENTE:
                raise ValueError(f"El {vale.vale} ya está {ESTADOS_VALE_TEXTO[vale.estado].lower()}.")
            entregas = {self.insumo(k).id: v for k, v in (entregas or {}).items()}
            if set(entregas) - {i.insumo_id for i in vale.items}:
                raise ValueError("Hay insumos que no están en el vale.")
            stock = self._stock()
            antes = dict(stock)
            precios = self._ultimos_precios()
            numero = self._siguiente_movimiento()
            movimientos, items = [], []
            for item in vale.items:
                cantidad = entregas.get(item.insumo_id, item.cantidad)
                if not 0 <= cantidad <= item.cantidad + _EPS:
                    raise ValueError("No se puede entregar más de lo pedido ni una cantidad negativa.")
                precio = precios.get(item.insumo_id)
                if cantidad > 0:
                    movimientos.append(self._registrar(
                        TipoMovimientoPanol.EGRESO, self.repo.insumos[item.insumo_id], vale.bodega, -cantidad,
                        actor, stock, numero + len(movimientos), precio_unitario=precio, vale_id=vale.id,
                        codigo=vale.codigo, ot=vale.ot))
                items.append(replace(item, entregada=round(cantidad, 6), precio_unitario=precio))
            if not movimientos:
                raise ValueError("No se entrega nada: si no va, anulá el vale.")
            self._guardar_movimientos(movimientos, antes)
            vale = replace(vale, items=tuple(items), estado=EstadoVale.ENTREGADO, entregado_por=actor,
                           entregado_en=self._reloj())
            self.repo.vales[vale.id] = vale
            return vale

    def anular(self, vale_id: str, motivo: str, actor: str, *, gestiona: bool = True) -> Vale:
        if not motivo.strip():
            raise ValueError("Indicá el motivo de la anulación.")
        with self.bloqueo:
            vale = self.obtener_vale(vale_id)
            if vale.estado is not EstadoVale.PENDIENTE:
                raise ValueError(f"El {vale.vale} ya está {ESTADOS_VALE_TEXTO[vale.estado].lower()}.")
            if not gestiona and vale.pedido_por != actor:
                raise PermissionError("Sólo lo anula quien lo pidió o el pañol.")
            vale = replace(vale, estado=EstadoVale.ANULADO, anulado_por=actor, anulado_en=self._reloj(),
                           anulado_motivo=motivo.strip()[:300])
            self.repo.vales[vale.id] = vale
            return vale

    def anular_de_orden(self, orden_id: str, motivo: str, actor: str) -> int:
        """Una OT rechazada: sus vales pendientes ya no van."""
        anulados = 0
        for vale in list(self.repo.vales.values()):
            if vale.orden_id == orden_id and vale.estado is EstadoVale.PENDIENTE:
                self.anular(vale.id, motivo, actor)
                anulados += 1
        return anulados

    def validar_salida(self, bodega: str, items: Iterable[tuple[str, float]]) -> None:
        """Antes de cerrar una OT: que los insumos existan y alcance el stock (sin mover nada)."""
        validar_bodega(bodega)
        stock = self._stock()
        pedido: dict[str, float] = defaultdict(float)
        for insumo_id, cantidad in items:
            insumo = self._activo(insumo_id)
            validar_cantidad(cantidad)
            pedido[insumo.id] += cantidad
        if self.parametros().permitir_negativo:
            return
        for insumo_id, cantidad in pedido.items():
            hay = stock.get((insumo_id, bodega), 0.0)
            if hay + _EPS < cantidad:
                insumo = self.repo.insumos[insumo_id]
                raise ValueError(f"No alcanza el stock de {insumo.codigo} en {BODEGAS[bodega]}: hay "
                                 f"{_cantidad(hay)} {insumo.unidad}.")

    def salida_de_orden(self, orden_id: str, ot: str, codigo: str, bodega: str, items: Iterable[tuple[str, float]],
                        actor: str) -> Vale | None:
        """Al cerrar una OT: los repuestos que salen del pañol quedan como un vale entregado de esa OT."""
        items = list(items)
        if not items:
            return None
        with self.bloqueo:
            agrupados: dict[str, float] = defaultdict(float)
            for insumo_id, cantidad in items:
                agrupados[self.insumo(insumo_id).id] += cantidad
            vale = Vale(str(uuid4()), self._siguiente_vale(), bodega, codigo,
                        self._items(agrupados.items(), bodega, self._stock()), actor, self._reloj(), "ot", orden_id,
                        ot, "Salió del pañol al cerrar la orden de trabajo.")
            self.repo.vales[vale.id] = vale
            try:
                vale = self._entregar(vale.id, actor)
            except Exception:
                del self.repo.vales[vale.id]
                raise
        self.enviar_avisos()
        return vale

    def vista_vale(self, vale: Vale) -> dict[str, Any]:
        activo = self.activos.repo.activos.get(vale.codigo)
        stock = self._stock() if vale.estado is EstadoVale.PENDIENTE else {}
        items = []
        for item in vale.items:
            insumo = self.repo.insumos.get(item.insumo_id)
            items.append({**asdict(item), "codigo": insumo.codigo if insumo else "",
                          "nombre": insumo.nombre if insumo else "", "unidad": insumo.unidad if insumo else "",
                          "consumida": item.consumida, "costo": item.costo,
                          "stock_actual": stock.get((item.insumo_id, vale.bodega)) if stock else None,
                          "alcanza": stock.get((item.insumo_id, vale.bodega), 0.0) + _EPS >= item.cantidad
                          if stock else None})
        return {**asdict(vale), "vale": vale.vale, "items": items, "estado_texto": ESTADOS_VALE_TEXTO[vale.estado],
                "bodega_nombre": BODEGAS.get(vale.bodega, vale.bodega),
                "descripcion": activo.descripcion if activo else "", "costo": vale.costo,
                "sin_stock": any(i["alcanza"] is False for i in items) if stock else vale.sin_stock}

    def vales(self, estado: str | None = None, desde: date | None = None, hasta: date | None = None,
              orden_id: str | None = None, codigo: str | None = None) -> list[dict[str, Any]]:
        """`estado` «pendiente» muestra todos los pendientes sin mirar fechas; los demás, por fecha del pedido."""
        filas = []
        for vale in self.repo.vales.values():
            if (estado and vale.estado.value != estado) or (orden_id and vale.orden_id != orden_id) \
                    or (codigo and vale.codigo != codigo):
                continue
            if estado != EstadoVale.PENDIENTE.value:
                dia = fecha_local(vale.pedido_en)
                if (desde and dia < desde) or (hasta and dia > hasta):
                    continue
            filas.append(self.vista_vale(vale))
        return sorted(filas, key=lambda f: f["numero"], reverse=True)

    def de_orden(self, orden_id: str) -> list[dict[str, Any]]:
        return [self.vista_vale(v) for v in sorted(self.repo.vales.values(), key=lambda v: v.numero)
                if v.orden_id == orden_id]

    def consumos_por_equipo(self) -> list[dict[str, Any]]:
        """Gasto de pañol de cada vale entregado (lo devuelto ya descontado), para los gastos del equipo."""
        lineas = []
        for vale in self.repo.vales.values():
            if vale.estado is not EstadoVale.ENTREGADO or vale.entregado_en is None:
                continue
            nombres = []
            for item in vale.items:
                insumo = self.repo.insumos.get(item.insumo_id)
                if item.consumida > _EPS:
                    nombres.append(f"{_cantidad(item.consumida)} {insumo.unidad if insumo else ''} "
                                   f"{insumo.nombre if insumo else ''}".replace("  ", " ").strip())
            if not nombres:
                continue
            lineas.append({"codigo": vale.codigo, "fecha": fecha_local(vale.entregado_en), "vale": vale.vale,
                           "ot": vale.ot, "detalle": ", ".join(nombres)[:300], "total": vale.costo,
                           "sin_precio": any(i.precio_unitario is None and i.consumida > _EPS for i in vale.items)})
        return lineas

    # --- Kit del preventivo -----------------------------------------------
    def kit(self, tarea_id: str) -> KitTarea:
        return self.repo.kits.get(tarea_id) or KitTarea(tarea_id)

    def guardar_kit(self, tarea_id: str, items: Iterable[tuple[str, float]], actor: str) -> KitTarea:
        self.preventivo._tarea(tarea_id)  # que la tarea exista
        agrupados = []
        for insumo_id, cantidad in items:
            agrupados.append(ItemKit(self._activo(insumo_id).id, round(cantidad, 6)))
        kit = KitTarea(tarea_id, tuple(agrupados), actor, self._reloj())
        if kit.items:
            self.repo.kits[tarea_id] = kit
        else:
            self.repo.kits.pop(tarea_id, None)
        return kit

    def vista_kit(self, kit: KitTarea) -> dict[str, Any]:
        items = []
        for item in kit.items:
            insumo = self.repo.insumos.get(item.insumo_id)
            items.append({**asdict(item), "codigo": insumo.codigo if insumo else "",
                          "nombre": insumo.nombre if insumo else "", "unidad": insumo.unidad if insumo else "",
                          "activo": insumo.activo if insumo else False})
        return {**asdict(kit), "items": items}

    def kits(self) -> dict[str, dict[str, Any]]:
        return {tarea_id: self.vista_kit(kit) for tarea_id, kit in self.repo.kits.items()}

    def revisar_kits(self) -> list[str]:
        """Lo llama el proceso de fondo: las tareas por uso que llegaron al porcentaje del ciclo (o ya
        vencieron) y tienen kit arman su pedido al pañol (o sólo avisan). Una vez por ciclo."""
        if not len(self.repo.kits):
            return []
        modo = self.parametros().kit_modo
        hechos = []
        for fila in self.preventivo.vencimientos():
            uso = Frecuencia(fila["frecuencia"]).por_uso
            if not uso or not (fila.get("preparar") or fila["estado"] == EstadoVencimiento.VENCIDA.value):
                continue
            kit = self.repo.kits.get(fila["tarea_id"])
            if kit is None or not kit.items or fila["proximas_horas"] is None:
                continue
            ciclo = f"{fila['codigo']}|{fila['tarea_id']}|{fila['proximas_horas']:g}"
            if ciclo in self.repo.ciclos or not fila.get("bodega"):
                continue
            try:
                hechos.append(self._kit_de_ciclo(fila, kit, ciclo, modo))
            except (ValueError, LookupError) as exc:
                _registro.warning("No se pudo armar el kit de %s: %s", ciclo, exc)
        if hechos:
            self.enviar_avisos()
        return hechos

    def _kit_de_ciclo(self, fila: dict[str, Any], kit: KitTarea, ciclo: str, modo: str) -> str:
        equipo = f"{fila['codigo']} {fila['descripcion']}"
        momento = f"va el {fila['usado']} % del ciclo" if fila.get("usado") is not None else "llegó al aviso"
        renglones = [(i.insumo_id, i.cantidad) for i in kit.items
                     if (x := self.repo.insumos.get(i.insumo_id)) is not None and x.activo]
        if modo == "aviso" or not renglones:
            self.repo.ciclos[ciclo] = "aviso"
            self._crear_aviso("kit", f"Preparar el kit de {fila['tarea']} para {fila['codigo']}",
                              f"El equipo {equipo} {momento} para «{fila['tarea']}».\n\nKit del pañol "
                              f"({BODEGAS.get(fila['bodega'], fila['bodega'])}):\n" + self._lineas_kit(kit) +
                              "\n\nEn Parámetros está elegido que sólo se avise: el pedido se arma a mano.")
            return "aviso"
        vale = self.pedir_vale("automático", renglones, codigo=fila["codigo"], bodega=fila["bodega"],
                               origen="preventivo", nota=f"Kit de «{fila['tarea']}» ({momento}).")
        vale = replace(vale, tarea_id=fila["tarea_id"], ciclo=ciclo)
        self.repo.vales[vale.id] = vale
        self.repo.ciclos[ciclo] = vale.id
        if vale.sin_stock:
            faltan = [i for i in vale.items if i.sin_stock]
            self._crear_aviso(
                "kit_sin_stock", f"Kit sin stock: {vale.vale} para {fila['codigo']}",
                f"Se armó el {vale.vale} con el kit de «{fila['tarea']}» para {equipo} ({momento}), pero en "
                f"{BODEGAS[vale.bodega]} no alcanza el stock de:\n" +
                "\n".join(f"- {self._texto_item(i.insumo_id, i.cantidad)}" for i in faltan) +
                "\n\nEl vale queda pendiente de entrega en el pañol.")
        return vale.id

    def _texto_item(self, insumo_id: str, cantidad: float) -> str:
        insumo = self.repo.insumos.get(insumo_id)
        if insumo is None:
            return f"{_cantidad(cantidad)} (insumo borrado)"
        return f"{insumo.codigo} {insumo.nombre}: {_cantidad(cantidad)} {insumo.unidad}"

    def _lineas_kit(self, kit: KitTarea) -> str:
        return "\n".join(f"- {self._texto_item(i.insumo_id, i.cantidad)}" for i in kit.items)

    # --- Avisos por mail --------------------------------------------------
    def _aviso_minimo(self, insumo: Insumo, bodega: str, stock: float) -> None:
        self._crear_aviso(
            "minimo", f"Pañol: reponer {insumo.codigo} en {BODEGAS[bodega]}",
            f"El insumo {insumo.texto} llegó al stock mínimo en el pañol de {BODEGAS[bodega]}.\n\n"
            f"Stock actual: {_cantidad(stock)} {insumo.unidad}\nMínimo: {_cantidad(insumo.stock_minimo)} "
            f"{insumo.unidad}\n\nEs un aviso: no es un pedido ni recomienda una cantidad. La lista completa está en "
            "Gestión → Equipos y activos → Pañol → Para reponer.")

    def _crear_aviso(self, clase: str, asunto: str, cuerpo: str) -> None:
        if self.parametros().canal_reposicion == "ninguno":
            return
        aviso = AvisoPanol(str(uuid4()), clase, asunto,
                           cuerpo + "\n\nEste mail lo manda Suite Juviar. Quién lo recibe se elige en Parámetros → "
                           "Pañol.", self._reloj())
        self.repo.avisos[aviso.id] = aviso

    def _destinos(self) -> list[str]:
        p = self.parametros()
        usuarios = self.preventivo.usuarios_para_avisos()
        elegidos = [u for u in usuarios if u["id"] in set(p.destinatarios)] if p.destinatarios \
            else self._compras_por_defecto()
        return [u["email"] for u in elegidos]

    def enviar_avisos(self) -> int:
        """Manda los avisos pendientes (también lo llama el proceso de fondo para reintentar)."""
        if not self._bloqueo_avisos.acquire(blocking=False):
            return 0
        try:
            pendientes = sorted((a for a in self.repo.avisos.values() if a.pendiente and a.intentos < INTENTOS_AVISO),
                                key=lambda a: a.creado_en)
            if not pendientes:
                return 0
            if self.parametros().canal_reposicion == "ninguno":
                return 0
            destinos = self._destinos()
            enviados = 0
            for aviso in pendientes:
                error = ""
                salieron: list[str] = []
                if not destinos:
                    error = "No hay a quién mandarle el mail (elegilo en Parámetros → Pañol)."
                elif self._enviar_correo is None:
                    error = "Falta cargar la casilla de correo en Parámetros."
                else:
                    for destino in destinos:
                        try:
                            if self._enviar_correo(destino, aviso.asunto, aviso.cuerpo):
                                salieron.append(destino)
                            else:
                                error = "Falta cargar la casilla de correo en Parámetros."
                        except Exception as exc:  # noqa: BLE001 - un destino con problemas no frena a los demás
                            _registro.warning("No salió el aviso del pañol a %s: %s", destino, exc)
                            error = "No se pudo mandar el mail."
                if salieron:
                    self.repo.avisos[aviso.id] = replace(aviso, enviado_en=self._reloj(), intentos=aviso.intentos + 1,
                                                         error="", destinos=tuple(salieron))
                    enviados += 1
                else:
                    self.repo.avisos[aviso.id] = replace(aviso, intentos=aviso.intentos + 1, error=error)
            return enviados
        finally:
            self._bloqueo_avisos.release()

    def avisos(self, limite: int = 30) -> list[dict[str, Any]]:
        return [{**asdict(a), "pendiente": a.pendiente}
                for a in sorted(self.repo.avisos.values(), key=lambda a: a.creado_en, reverse=True)[:limite]]
