"""Órdenes de trabajo internas (OT): pedido, aprobación del jefe, trabajo y cierre con horas y repuestos.

* La pide cualquiera con acceso a Mantenimiento, en Gestión o desde el celular.
* La aprueba, la rechaza (con motivo) y la cierra quien tenga el permiso `activos.ot.aprobar`
  (por perfil, no por persona).
* Al cerrarla se registra como un trabajo hecho en planta (fuera del plan): las horas y los repuestos
  suman a los gastos del equipo como cualquier otro mantenimiento.
* Cuando entra una nueva, se le avisa al jefe por el canal elegido en Parámetros (mail o WhatsApp).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from dataclasses import asdict, replace
from datetime import UTC, date, datetime
from threading import RLock
from typing import Any
from uuid import uuid4

from ..domain.modelos import EstadoActivo, RepuestoCambiado
from ..domain.ordenes import (
    ABIERTAS,
    ESTADOS_OT_TEXTO,
    EstadoOT,
    OrdenTrabajo,
    ParametrosOrdenes,
    numero_ot,
)
from ..domain.puertos import RepositorioOrdenes
from .panol import GestionarPanol
from .preventivo import EnviarCorreo, GestionarPreventivo
from .servicios import fecha_local

_registro = logging.getLogger(__name__)
PERFIL_JEFE = "ENCARGADO_MANTENIMIENTO"
# Aviso por WhatsApp al jefe: (telefono, numero de la OT, texto, parametros de la plantilla) → nuevo.
AvisarWhatsapp = Callable[[str, int, str, list[str]], bool]
# Celulares del personal de Mantenimiento: telefono, nombre, bodega.
ListarCelulares = Callable[[], list[dict[str, Any]]]
PEDIDO_MAXIMO = 500


def _ahora() -> datetime:
    return datetime.now(UTC)


class OrdenesDeTrabajo:
    def __init__(self, repo: RepositorioOrdenes, preventivo: GestionarPreventivo, *,
                 enviar_correo: EnviarCorreo | None = None, avisar_whatsapp: AvisarWhatsapp | None = None,
                 celulares: ListarCelulares = list, reloj: Callable[[], datetime] = _ahora) -> None:
        self.repo = repo
        self.preventivo = preventivo
        self.activos = preventivo.activos
        self._enviar_correo = enviar_correo
        self._avisar_whatsapp = avisar_whatsapp
        self._celulares = celulares
        self._reloj = reloj
        self._bloqueo = RLock()
        # Pañol: los repuestos que salen al cerrar y los vales de cada OT (lo conecta la app).
        self.panol: GestionarPanol | None = None

    # --- Parámetros del aviso --------------------------------------------
    def parametros(self) -> ParametrosOrdenes:
        return self.repo.parametros.get("ordenes") or ParametrosOrdenes()

    def guardar_parametros(self, canal: str, destinatarios: Iterable[str], telefonos: Iterable[str],
                           actor: str) -> ParametrosOrdenes:
        destinatarios = tuple(dict.fromkeys(str(d) for d in destinatarios))
        telefonos = tuple(dict.fromkeys(str(t).strip() for t in telefonos if str(t).strip()))
        if set(destinatarios) - {u["id"] for u in self.preventivo.usuarios_para_avisos()}:
            raise ValueError("Alguna de las personas elegidas ya no está activa o no tiene mail.")
        if telefonos and set(telefonos) - {c["telefono"] for c in self.celulares()}:
            raise ValueError("Algún celular elegido ya no está cargado como personal de Mantenimiento.")
        if canal == "whatsapp" and not telefonos:
            raise ValueError("Elegí a qué celular le llega el aviso por WhatsApp.")
        nuevos = ParametrosOrdenes(canal, destinatarios, telefonos, actor, self._reloj())
        self.repo.parametros["ordenes"] = nuevos
        return nuevos

    def celulares(self) -> list[dict[str, Any]]:
        try:
            return list(self._celulares())
        except Exception:  # noqa: BLE001 - sin la base de la fila no hay celulares para elegir
            _registro.warning("No se pudieron leer los celulares de Mantenimiento.", exc_info=True)
            return []

    def vista_parametros(self) -> dict[str, Any]:
        p = self.parametros()
        return {**asdict(p), "destinatarios": list(p.destinatarios), "telefonos": list(p.telefonos),
                "jefes": [u["nombre"] for u in self._jefes_por_defecto()]}

    def _jefes_por_defecto(self) -> list[dict[str, Any]]:
        return [u for u in self.preventivo.usuarios_para_avisos() if u.get("perfil") == PERFIL_JEFE]

    # --- Circuito ----------------------------------------------------------
    def _siguiente(self) -> int:
        return max((o.numero for o in self.repo.ordenes.values()), default=0) + 1

    def obtener(self, orden_id: str) -> OrdenTrabajo:
        orden = self.repo.ordenes.get(orden_id)
        if orden is None:
            numero = numero_ot(orden_id)
            orden = next((o for o in self.repo.ordenes.values() if numero and o.numero == numero), None)
        if orden is None:
            raise LookupError("No existe esa orden de trabajo.")
        return orden

    def pedir(self, codigo: str, pedido: str, actor: str, origen: str = "gestion",
              momento: datetime | None = None) -> OrdenTrabajo:
        """`momento`: la hora real en que se pidió en el celular (cargada sin señal y enviada después)."""
        pedido = pedido.strip()
        if len(pedido) > PEDIDO_MAXIMO:
            raise ValueError(f"El pedido puede tener hasta {PEDIDO_MAXIMO} letras.")
        with self._bloqueo:
            activo = self.activos.obtener(codigo)
            if activo.estado is EstadoActivo.DE_BAJA:
                raise ValueError("El equipo está dado de baja.")
            recibida = self._reloj()
            orden = OrdenTrabajo(str(uuid4()), self._siguiente(), activo.codigo, pedido, actor,
                                 min(momento, recibida) if momento else recibida, origen, recibida_en=recibida)
            self.repo.ordenes[orden.id] = orden
        aviso = self._avisar(orden, activo.descripcion)
        orden = replace(orden, aviso=aviso)
        self.repo.ordenes[orden.id] = orden
        return orden

    def aprobar(self, orden_id: str, actor: str, asignada_a: str = "") -> OrdenTrabajo:
        with self._bloqueo:
            orden = self.obtener(orden_id)
            if orden.estado is not EstadoOT.PEDIDA:
                raise ValueError(f"La {orden.ot} ya está {ESTADOS_OT_TEXTO[orden.estado].lower()}.")
            return self._guardar(replace(orden, estado=EstadoOT.APROBADA, aprobada_por=actor,
                                         aprobada_en=self._reloj(), asignada_a=asignada_a.strip()[:120]))

    def rechazar(self, orden_id: str, motivo: str, actor: str) -> OrdenTrabajo:
        if not motivo.strip():
            raise ValueError("Indicá el motivo del rechazo.")
        with self._bloqueo:
            orden = self.obtener(orden_id)
            if orden.estado not in {EstadoOT.PEDIDA, EstadoOT.APROBADA}:
                raise ValueError(f"La {orden.ot} ya está {ESTADOS_OT_TEXTO[orden.estado].lower()}: no se puede rechazar.")
            orden = self._guardar(replace(orden, estado=EstadoOT.RECHAZADA, rechazo_motivo=motivo.strip()[:300],
                                          rechazada_por=actor, rechazada_en=self._reloj()))
        if self.panol is not None:
            self.panol.anular_de_orden(orden.id, f"La {orden.ot} fue rechazada.", actor)
        return orden

    def empezar(self, orden_id: str, actor: str) -> OrdenTrabajo:
        with self._bloqueo:
            orden = self.obtener(orden_id)
            if orden.estado is not EstadoOT.APROBADA:
                raise ValueError(f"Para empezar la {orden.ot} primero la tiene que aprobar el jefe de Mantenimiento."
                                 if orden.estado is EstadoOT.PEDIDA else
                                 f"La {orden.ot} ya está {ESTADOS_OT_TEXTO[orden.estado].lower()}.")
            return self._guardar(replace(orden, estado=EstadoOT.EN_CURSO, iniciada_por=actor,
                                         iniciada_en=self._reloj()))

    def cerrar(self, orden_id: str, actor: str, *, fecha: date, hecho_por: str, trabajo_realizado: str,
               minutos: int | None = None, repuestos: Iterable[RepuestoCambiado] = (),
               panol: Iterable[tuple[str, float]] = (), bodega_panol: str = "") -> OrdenTrabajo:
        """Se cierra una aprobada o en curso. Lo hecho queda como trabajo en planta del equipo.
        `repuestos`: los cargados a mano (sin pañol). `panol`: (insumo, cantidad) que salen del pañol de
        `bodega_panol` (sin bodega, la del equipo): descuentan stock y su costo suma al equipo."""
        panol = list(panol)
        if panol and self.panol is None:
            raise ValueError("El pañol no está disponible.")
        if not trabajo_realizado.strip():
            raise ValueError("Contá qué trabajo se hizo.")
        # Con el pañol bloqueado: entre controlar el stock y sacarlo no entra otro movimiento.
        with self._bloqueo, (self.panol.bloqueo if self.panol is not None else nullcontext()):
            orden = self.obtener(orden_id)
            if orden.estado not in {EstadoOT.APROBADA, EstadoOT.EN_CURSO}:
                raise ValueError(f"Sólo se cierra una orden aprobada o en curso; la {orden.ot} está "
                                 f"{ESTADOS_OT_TEXTO[orden.estado].lower()}.")
            if panol and self.panol is not None:
                bodega_panol = bodega_panol or self.panol.bodega_del_equipo(orden.codigo)
                self.panol.validar_salida(bodega_panol, panol)
            hecho = self.preventivo.registrar(
                orden.codigo, None, fecha, hecho_por, actor, otro=f"{orden.ot}: {orden.pedido}"[:200],
                minutos=minutos, observaciones=trabajo_realizado, repuestos=tuple(repuestos))
            orden = self._guardar(replace(
                orden, estado=EstadoOT.CERRADA, cerrada_por=actor, cerrada_en=self._reloj(), fecha_trabajo=fecha,
                trabajo_realizado=trabajo_realizado.strip()[:1000], hecho_id=hecho.id))
            if panol and self.panol is not None:
                self.panol.salida_de_orden(orden.id, orden.ot, orden.codigo, bodega_panol, panol, actor)
            return orden

    def _guardar(self, orden: OrdenTrabajo) -> OrdenTrabajo:
        self.repo.ordenes[orden.id] = orden
        return orden

    # --- Consultas ---------------------------------------------------------
    def vista(self, orden: OrdenTrabajo) -> dict[str, Any]:
        activo = self.activos.repo.activos.get(orden.codigo)
        hecho = self.preventivo.repo.hechos.get(orden.hecho_id) if orden.hecho_id else None
        return {**asdict(orden), "ot": orden.ot, "abierta": orden.abierta,
                "estado_texto": ESTADOS_OT_TEXTO[orden.estado],
                "descripcion": activo.descripcion if activo else "",
                "minutos": hecho.minutos if hecho else None, "hecho_por": hecho.hecho_por if hecho else "",
                "repuestos": [asdict(r) for r in hecho.repuestos] if hecho else [],
                "costo_repuestos": hecho.costo_repuestos if hecho else 0, **self._panol_de(orden)}

    def _panol_de(self, orden: OrdenTrabajo) -> dict[str, Any]:
        vales = self.panol.de_orden(orden.id) if self.panol is not None else []
        return {"vales": vales, "costo_panol": round(sum(v["costo"] for v in vales if v["estado"] == "entregado"), 2)}

    def listar(self, estado: str | None = None, desde: date | None = None, hasta: date | None = None,
               codigo: str | None = None) -> list[dict[str, Any]]:
        """`estado`: uno de los estados, o «abiertas» (pedidas, aprobadas y en curso: sin mirar las fechas,
        para que no se pierda ninguna pendiente). Las demás se filtran por la fecha del pedido."""
        buscado = self.activos.obtener(codigo).codigo if codigo else None
        filas = []
        for orden in self.repo.ordenes.values():
            if buscado and orden.codigo != buscado:
                continue
            if estado == "abiertas":
                if orden.estado not in ABIERTAS:
                    continue
            else:
                if estado and orden.estado.value != estado:
                    continue
                dia = fecha_local(orden.pedida_en)
                if (desde and dia < desde) or (hasta and dia > hasta):
                    continue
            filas.append(self.vista(orden))
        return sorted(filas, key=lambda f: f["numero"], reverse=True)

    # --- Aviso al jefe -----------------------------------------------------
    def _avisar(self, orden: OrdenTrabajo, descripcion: str) -> str:
        p = self.parametros()
        if p.canal == "ninguno":
            return "Sin aviso (apagado en Parámetros)."
        texto = (f"Orden de trabajo nueva {orden.ot}: {orden.codigo} {descripcion}. Pedido: {orden.pedido}. "
                 f"La pidió {orden.pedida_por}. Para aprobarla o rechazarla entrá a Gestión → Equipos y activos → "
                 "Órdenes de trabajo.")
        try:
            if p.canal == "whatsapp":
                return self._avisar_por_whatsapp(orden, descripcion, texto, p)
            return self._avisar_por_mail(orden, texto, p)
        except Exception as exc:  # noqa: BLE001 - la orden queda pedida aunque el aviso no salga
            _registro.warning("No salió el aviso de la %s: %s", orden.ot, exc, exc_info=True)
            return f"No salió el aviso: {exc}" if isinstance(exc, ValueError) else "No salió el aviso."

    def _avisar_por_mail(self, orden: OrdenTrabajo, texto: str, p: ParametrosOrdenes) -> str:
        usuarios = self.preventivo.usuarios_para_avisos()
        elegidos = [u for u in usuarios if u["id"] in set(p.destinatarios)] if p.destinatarios \
            else self._jefes_por_defecto()
        if not elegidos:
            raise ValueError("no hay a quién mandarle el mail (elegilo en Parámetros).")
        enviar = self._enviar_correo
        if enviar is None:
            raise ValueError("falta cargar la casilla de correo en Parámetros.")
        enviados = 0
        for usuario in elegidos:
            try:
                enviados += bool(enviar(usuario["email"], f"Orden de trabajo nueva {orden.ot}", texto))
            except Exception:  # noqa: BLE001 - un destino con problemas no frena a los demás
                _registro.exception("No se pudo mandar el aviso de la %s a %s.", orden.ot, usuario["email"])
        if not enviados:
            raise ValueError("no se pudo mandar el mail. Revisá la casilla de correo en Parámetros.")
        return f"Aviso por mail a {enviados} {'persona' if enviados == 1 else 'personas'}."

    def _avisar_por_whatsapp(self, orden: OrdenTrabajo, descripcion: str, texto: str, p: ParametrosOrdenes) -> str:
        if self._avisar_whatsapp is None:
            raise ValueError("falta la conexión con el bot de WhatsApp.")
        if not p.telefonos:
            raise ValueError("no hay celular elegido en Parámetros.")
        parametros = [orden.ot, f"{orden.codigo} {descripcion}".strip()[:120], orden.pedido[:300],
                      orden.pedida_por[:80]]
        enviados = 0
        for telefono in p.telefonos:
            try:
                self._avisar_whatsapp(telefono, orden.numero, texto, parametros)
                enviados += 1
            except Exception:  # noqa: BLE001 - un celular con problemas no frena a los demás
                _registro.exception("No se pudo encolar el aviso de la %s.", orden.ot)
        if not enviados:
            raise ValueError("el bot de WhatsApp no tomó el aviso.")
        return f"Aviso por WhatsApp a {enviados} {'celular' if enviados == 1 else 'celulares'}."
