"""Remitos de salida: carga, firma del Encargado, salida por guardia y control del regreso."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Any
from uuid import uuid4

from ..domain.modelos import BODEGAS, EstadoActivo, normalizar_codigo, numero_ott, texto_ott
from ..domain.puertos import PuertaGuardia, RepositorioRemitos
from ..domain.remitos import (
    EstadoRemito,
    Firma,
    ItemRemito,
    MensajeWhatsapp,
    ModoFirma,
    ModoWhatsapp,
    ParametrosRemitos,
    Remito,
)
from . import salidas
from .servicios import GestionarActivos

_registro = logging.getLogger(__name__)
_ABIERTOS = {EstadoRemito.BORRADOR, EstadoRemito.AUTORIZADO, EstadoRemito.AFUERA}


def _ahora() -> datetime:
    return datetime.now(UTC)


class GestionarRemitos:
    def __init__(self, repo: RepositorioRemitos, activos: GestionarActivos, puerta: PuertaGuardia,
                 reloj: Callable[[], datetime] = _ahora) -> None:
        self.repo = repo
        self.activos = activos
        self.puerta = puerta
        self._reloj = reloj
        self._bloqueo = RLock()

    # --- Parámetros ------------------------------------------------------
    def parametros(self) -> ParametrosRemitos:
        return self.repo.parametros.get("remitos") or ParametrosRemitos()

    def guardar_parametros(self, dias_maximos_fuera: int | None, modo_whatsapp: str, actor: str) -> ParametrosRemitos:
        try:
            modo = ModoWhatsapp(modo_whatsapp)
        except ValueError:
            raise ValueError("Elegí cómo entra lo que llega por WhatsApp.") from None
        nuevos = ParametrosRemitos(dias_maximos_fuera, modo, actor, self._reloj())
        self.repo.parametros["remitos"] = nuevos
        return nuevos

    # --- Carga -----------------------------------------------------------
    def obtener(self, remito_id: str) -> Remito:
        try:
            return self.repo.remitos[remito_id]
        except KeyError:
            raise LookupError("No existe ese remito.") from None

    def _items(self, items: list[dict[str, Any]], remito_id: str | None) -> tuple[ItemRemito, ...]:
        armados = []
        for item in items:
            codigo = (item.get("codigo") or "").strip().upper() or None
            descripcion = (item.get("descripcion") or "").strip()
            if codigo:
                activo = self.activos.obtener(codigo)
                codigo = activo.codigo
                if activo.estado is EstadoActivo.DE_BAJA:
                    raise ValueError(f"{codigo} está dado de baja.")
                if activo.estado is EstadoActivo.EN_TALLER:
                    raise ValueError(f"{codigo} ya figura en un taller externo.")
                otro = self._remito_abierto_con(codigo, remito_id)
                if otro:
                    raise ValueError(f"{codigo} ya está en el remito N.º {otro.numero}.")
                descripcion = descripcion or activo.descripcion
            armados.append(ItemRemito(descripcion[:200], codigo, int(item.get("cantidad") or 1)))
        return tuple(armados)

    def _remito_abierto_con(self, codigo: str, salvo: str | None) -> Remito | None:
        return next((r for r in self.repo.remitos.values()
                     if r.id != salvo and r.estado in _ABIERTOS and any(i.codigo == codigo and i.afuera for i in r.items)),
                    None)

    def crear(self, bodega: str, destino: str, motivo: str, items: list[dict[str, Any]], actor: str,
              origen: str = "gestion", foto: bytes | None = None, foto_tipo: str = "") -> Remito:
        with self._bloqueo:
            numero = max((r.numero for r in self.repo.remitos.values()), default=0) + 1
            remito = Remito(str(uuid4()), numero, bodega.strip(), destino.strip()[:120], motivo.strip()[:300],
                            self._items(items, None), actor, self._reloj(), origen, foto, foto_tipo)
            self.repo.remitos[remito.id] = remito
            return remito

    def editar(self, remito_id: str, bodega: str, destino: str, motivo: str, items: list[dict[str, Any]]) -> Remito:
        with self._bloqueo:
            remito = self.obtener(remito_id)
            if remito.estado is not EstadoRemito.BORRADOR:
                raise ValueError("Sólo se puede cambiar un remito que todavía no se firmó.")
            nuevo = replace(remito, bodega=bodega.strip(), destino=destino.strip()[:120], motivo=motivo.strip()[:300],
                            items=self._items(items, remito.id))
            self.repo.remitos[remito.id] = nuevo
            return nuevo

    # --- Firma, anulación y salida ----------------------------------------
    def firmar(self, remito_id: str, modo: str, imagen: bytes | None, actor: str) -> Remito:
        with self._bloqueo:
            remito = self.obtener(remito_id)
            if remito.estado is not EstadoRemito.BORRADOR:
                raise ValueError("Ese remito ya está firmado o anulado.")
            try:
                modo_firma = ModoFirma(modo)
            except ValueError:
                raise ValueError("Elegí si firmás en el celular o en papel.") from None
            # Se vuelve a controlar: un equipo pudo haber salido por otro camino desde que se cargó.
            self._items([asdict(i) for i in remito.items], remito.id)
            firmado = replace(remito, firma=Firma(modo_firma, actor, self._reloj(),
                                                   imagen if modo_firma is ModoFirma.CELULAR else None))
            # Sin la guardia enterada no sirve: si la base de la fila no responde, no queda firmado.
            try:
                self.puerta.publicar(firmado)
            except Exception as exc:
                _registro.exception("No se pudo publicar el remito %s a la guardia.", remito.numero)
                raise ValueError("No se pudo avisar a la guardia. Probá de nuevo en unos minutos.") from exc
            self.repo.remitos[remito.id] = firmado
            return firmado

    def anular(self, remito_id: str, motivo: str, actor: str) -> Remito:
        if not motivo.strip():
            raise ValueError("Indicá por qué se anula.")
        with self._bloqueo:
            self.sincronizar()
            remito = self.obtener(remito_id)
            if remito.estado not in {EstadoRemito.BORRADOR, EstadoRemito.AUTORIZADO}:
                raise ValueError("Ese remito ya salió de la planta o está anulado; no se puede anular.")
            if remito.estado is EstadoRemito.AUTORIZADO:
                try:
                    self.puerta.anular(remito.id, actor)
                except ValueError:
                    raise
                except Exception as exc:
                    _registro.exception("No se pudo anular el remito %s en la guardia.", remito.numero)
                    raise ValueError("No se pudo avisar a la guardia. Probá de nuevo en unos minutos.") from exc
            anulado = replace(remito, anulado_en=self._reloj(), anulado_por=actor, anulado_motivo=motivo.strip()[:300])
            self.repo.remitos[remito.id] = anulado
            return anulado

    def sincronizar(self) -> int:
        """Trae de la base de la fila las salidas que marcó la guardia y lo que llegó por WhatsApp."""
        with self._bloqueo:
            esperando = [r.id for r in self.repo.remitos.values() if r.estado is EstadoRemito.AUTORIZADO]
            salidas = self.puerta.salidas(esperando) if esperando else {}
            for remito_id, salida in salidas.items():
                remito = self.repo.remitos.get(remito_id)
                if remito is None or remito.estado is not EstadoRemito.AUTORIZADO:
                    continue
                self.repo.remitos[remito_id] = replace(remito, salio_en=salida.salio_en, salio_por=salida.salio_por)
                for item in remito.items:
                    if not item.codigo:
                        continue
                    try:
                        self.activos.enviar_a_taller(item.codigo, remito.destino,
                                                     f"Remito N.º {remito.numero}: {remito.motivo}", salida.salio_por)
                    except (ValueError, LookupError):
                        _registro.warning("El equipo %s del remito %s no se pudo pasar a taller.",
                                          item.codigo, remito.numero)
            self._recibir_mensajes()
            return len(salidas)

    # --- Regreso ---------------------------------------------------------
    def marcar_regreso(self, remito_id: str, indice: int, actor: str) -> Remito:
        """Herramienta sin código que volvió. Los equipos con código vuelven por su ficha."""
        with self._bloqueo:
            remito = self.obtener(remito_id)
            if remito.estado is not EstadoRemito.AFUERA:
                raise ValueError("Ese remito no tiene cosas afuera.")
            if not 0 <= indice < len(remito.items):
                raise LookupError("Ese ítem no está en el remito.")
            item = remito.items[indice]
            if item.codigo:
                raise ValueError(f"{item.codigo} vuelve registrando el regreso del taller, con su costo.")
            if not item.afuera:
                raise ValueError("Ese ítem ya volvió.")
            items = list(remito.items)
            items[indice] = replace(item, volvio_en=self._reloj(), volvio_por=actor)
            nuevo = replace(remito, items=tuple(items))
            self.repo.remitos[remito.id] = nuevo
            return nuevo

    def regreso_equipo(self, remito_id: str, codigo: str, costo: float, trabajo: str, sector_id: str,
                       empresa: str, actor: str, repuestos: tuple | list = (),
                       factura: dict[str, Any] | None = None) -> Remito:
        with self._bloqueo:
            remito = self.obtener(remito_id)
            codigo = normalizar_codigo(codigo)
            if remito.estado is not EstadoRemito.AFUERA or not any(i.codigo == codigo and i.afuera for i in remito.items):
                raise ValueError(f"{codigo} no figura afuera en este remito.")
            self.activos.registrar_regreso(codigo, costo, trabajo, sector_id, actor, empresa, repuestos, factura)
            return self._conciliar(remito)

    def ordenes_de(self, remito: Remito) -> dict[str, dict[str, str]]:
        """La orden de taller (OTT) de cada equipo del remito, una vez que salió: código → id y número."""
        if remito.salio_en is None:
            return {}
        codigos = {i.codigo for i in remito.items if i.codigo}
        ordenes: dict[str, dict[str, str]] = {}
        for r in sorted(self.activos.repo.reparaciones.values(), key=lambda r: r.salida_en):
            if r.codigo in codigos and r.codigo not in ordenes and r.numero and r.salida_en >= remito.salio_en:
                ordenes[r.codigo] = {"id": r.id, "ott": r.ott}
        return ordenes

    def _conciliar(self, remito: Remito) -> Remito:
        """Un equipo cuyo regreso se cargó desde su ficha también vuelve en el remito."""
        if remito.estado is not EstadoRemito.AFUERA or remito.salio_en is None:
            return remito
        items, cambio = list(remito.items), False
        for n, item in enumerate(items):
            if not item.codigo or not item.afuera:
                continue
            vuelta = next((r for r in self.activos.repo.reparaciones.values()
                           if r.codigo == item.codigo and r.regreso_en and r.salida_en >= remito.salio_en), None)
            if vuelta:
                items[n] = replace(item, volvio_en=vuelta.regreso_en, volvio_por=vuelta.regreso_por or "")
                cambio = True
        if not cambio:
            return remito
        nuevo = replace(remito, items=tuple(items))
        self.repo.remitos[remito.id] = nuevo
        return nuevo

    # --- WhatsApp --------------------------------------------------------
    def _recibir_mensajes(self) -> None:
        recibidos = self.puerta.tomar_mensajes()
        if not recibidos:
            return
        for entrante in recibidos:
            if entrante.id in self.repo.mensajes:
                continue
            self._incorporar(MensajeWhatsapp(entrante.id, entrante.telefono, entrante.nombre,
                                             entrante.texto[:1000], entrante.recibido_en, entrante.foto,
                                             entrante.foto_tipo))
        self.puerta.confirmar_mensajes([m.id for m in recibidos])

    def _incorporar(self, mensaje: MensajeWhatsapp) -> None:
        if self.parametros().modo_whatsapp is ModoWhatsapp.DIRECTO:
            remito = self._remito_desde(mensaje, f"whatsapp:{mensaje.nombre}")
            mensaje = replace(mensaje, remito_id=remito.id)
        self.repo.mensajes[mensaje.id] = mensaje

    def recibir_aviso(self, mensaje_id: str, telefono: str, nombre: str, texto: str, recibido_en: datetime) -> None:
        """Aviso de falla que llegó como «trabajo hecho» y la persona confirmó que era una falla
        (infra/047): entra a la misma bandeja que los mensajes de mantenimiento."""
        with self._bloqueo:
            if mensaje_id not in self.repo.mensajes:
                self._incorporar(MensajeWhatsapp(mensaje_id, telefono, nombre, texto[:1000], recibido_en))

    def datos_de_texto(self, texto: str) -> dict[str, Any]:
        """Lo que se reconoce en el texto: equipos (sin dudas y que pueden salir), bodega, destino y motivo.
        Un equipo con varios candidatos queda como ítem sin código: el Encargado lo elige al editar."""
        texto = texto.strip()
        codigos = []
        for mencion in salidas.menciones_de_equipos(texto, self.activos.repo.tipos, self.activos.repo.activos):
            if len(mencion) != 1:
                continue
            try:
                self._items([{"codigo": mencion[0].codigo}], None)
            except (ValueError, LookupError):
                continue
            codigos.append(mencion[0].codigo)
        bodegas = {self._bodega_de(c) for c in codigos} - {""}
        return {
            "codigos": codigos,
            "herramienta": "" if codigos else (salidas.objeto_de(texto) or texto[:200] or "Ver la foto"),
            "bodega": bodegas.pop() if len(bodegas) == 1 else ("" if bodegas else salidas.bodega_en_texto(texto)),
            "destino": salidas.destino_de(texto),
            "motivo": salidas.motivo_de(texto) or texto[:300],
        }

    def _bodega_de(self, codigo: str) -> str:
        activo = self.activos.repo.activos.get(codigo)
        sector = self.activos.repo.sectores.get(activo.sector_id) if activo else None
        return sector.bodega if sector else ""

    @staticmethod
    def items_de_datos(datos: dict[str, Any]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = [{"codigo": c} for c in datos.get("codigos") or []]
        if datos.get("herramienta"):
            items.append({"descripcion": str(datos["herramienta"])[:200]})
        return items or [{"descripcion": "Ver la foto"}]

    def validar_items(self, items: list[dict[str, Any]]) -> None:
        """Que los equipos puedan salir (no están dados de baja, en un taller ni en otro remito)."""
        self._items(items, None)

    def _remito_desde(self, mensaje: MensajeWhatsapp, actor: str) -> Remito:
        datos = mensaje.datos or self.datos_de_texto(mensaje.texto)
        bodega = datos.get("bodega") if datos.get("bodega") in BODEGAS else ""
        return self.crear(bodega or "", datos.get("destino") or "", datos.get("motivo") or mensaje.texto[:300],
                          self.items_de_datos(datos), actor, "whatsapp", mensaje.foto, mensaje.foto_tipo)

    def recibir_salida(self, mensaje_id: str, telefono: str, nombre: str, texto: str, recibido_en: datetime,
                       datos: dict[str, Any], foto: bytes | None = None, foto_tipo: str = "") -> Remito | None:
        """Salida a taller que la persona de Mantenimiento confirmó por WhatsApp. En modo directo se
        arma el borrador; en revisión queda en la bandeja, ya identificada, para «Armar remito»."""
        with self._bloqueo:
            existente = self.repo.mensajes.get(mensaje_id)
            if existente is not None:
                return self.repo.remitos.get(existente.remito_id or "")
            self.validar_items(self.items_de_datos(datos))
            mensaje = MensajeWhatsapp(mensaje_id, telefono, nombre, texto[:1000], recibido_en, foto,
                                      foto_tipo if foto else "", datos=dict(datos))
            remito = None
            if self.parametros().modo_whatsapp is ModoWhatsapp.DIRECTO:
                remito = self._remito_desde(mensaje, f"whatsapp:{nombre}")
                mensaje = replace(mensaje, remito_id=remito.id)
            self.repo.mensajes[mensaje.id] = mensaje
            return remito

    def usar_como_presupuesto(self, mensaje_id: str, reparacion_id: str, monto: float | None, actor: str) -> None:
        """La foto que llegó por WhatsApp es el presupuesto del proveedor de una reparación que sigue en el taller."""
        with self._bloqueo:
            mensaje = self.obtener_mensaje(mensaje_id)
            if mensaje.remito_id or mensaje.descartado_por or mensaje.reparacion_id:
                raise ValueError("Ese mensaje ya se usó o se descartó.")
            if mensaje.foto is None:
                raise ValueError("Ese mensaje no trae foto.")
            self.activos.adjuntar(reparacion_id, "presupuesto", mensaje.foto, actor, monto=monto,
                                  nombre=f"WhatsApp de {mensaje.nombre}", origen="whatsapp", solo_abierta=True)
            self.repo.mensajes[mensaje.id] = replace(mensaje, reparacion_id=reparacion_id)

    def mensajes(self) -> list[dict[str, Any]]:
        return [self._vista_mensaje(m) for m in sorted(self.repo.mensajes.values(), key=lambda m: m.recibido_en,
                                                       reverse=True)]

    def _vista_mensaje(self, m: MensajeWhatsapp) -> dict[str, Any]:
        remito = self.repo.remitos.get(m.remito_id or "")
        reparacion = self.activos.repo.reparaciones.get(m.reparacion_id or "") if m.reparacion_id else None
        return {"id": m.id, "nombre": m.nombre, "texto": m.texto, "recibido_en": m.recibido_en,
                "con_foto": m.foto is not None, "remito_id": m.remito_id,
                "identificado": self._identificado(m.datos) if m.datos else "",
                "remito_numero": remito.numero if remito else None,
                "reparacion_id": m.reparacion_id, "presupuesto_de": reparacion.ott if reparacion else "",
                "presupuesto_codigo": reparacion.codigo if reparacion else "",
                "descartado": bool(m.descartado_por),
                "pendiente": not m.remito_id and not m.descartado_por and not m.reparacion_id}

    def _identificado(self, datos: dict[str, Any]) -> str:
        """«BOM-0003 · Chimbas → Taller Pérez»: lo que la persona ya confirmó por WhatsApp."""
        que = ", ".join([*(datos.get("codigos") or []), *([datos["herramienta"]] if datos.get("herramienta") else [])])
        return f"{que} · {BODEGAS.get(datos.get('bodega') or '', 'sin bodega')} → {datos.get('destino') or 'sin destino'}"

    def obtener_mensaje(self, mensaje_id: str) -> MensajeWhatsapp:
        try:
            return self.repo.mensajes[mensaje_id]
        except KeyError:
            raise LookupError("No existe ese mensaje.") from None

    def armar_desde_mensaje(self, mensaje_id: str, actor: str) -> Remito:
        with self._bloqueo:
            mensaje = self.obtener_mensaje(mensaje_id)
            if mensaje.remito_id or mensaje.descartado_por or mensaje.reparacion_id:
                raise ValueError("Ese mensaje ya se usó o se descartó.")
            remito = self._remito_desde(mensaje, actor)
            self.repo.mensajes[mensaje.id] = replace(mensaje, remito_id=remito.id)
            return remito

    def descartar_mensaje(self, mensaje_id: str, actor: str) -> None:
        with self._bloqueo:
            mensaje = self.obtener_mensaje(mensaje_id)
            if mensaje.remito_id:
                raise ValueError("Ese mensaje ya tiene un remito.")
            if mensaje.reparacion_id:
                raise ValueError("Ese mensaje ya se usó como presupuesto.")
            self.repo.mensajes[mensaje.id] = replace(mensaje, descartado_por=actor)

    # --- Consultas -------------------------------------------------------
    def vista(self, remito: Remito) -> dict[str, Any]:
        remito = self._conciliar(remito)
        ordenes = self.ordenes_de(remito)
        limite = self.parametros().dias_maximos_fuera
        demorado = bool(limite and remito.estado is EstadoRemito.AFUERA and remito.salio_en
                        and self._reloj() - remito.salio_en > timedelta(days=limite))
        return {
            "id": remito.id, "numero": remito.numero, "bodega": remito.bodega,
            "bodega_nombre": BODEGAS.get(remito.bodega, ""), "destino": remito.destino, "motivo": remito.motivo,
            "items": [{**asdict(i), "ott": ordenes.get(i.codigo or "", {}).get("ott", ""),
                       "reparacion_id": ordenes.get(i.codigo or "", {}).get("id")} for i in remito.items],
            "estado": remito.estado.value,
            "creado_por": remito.creado_por, "creado_en": remito.creado_en, "origen": remito.origen,
            "con_foto": remito.foto is not None,
            "firma": ({"modo": remito.firma.modo.value, "por": remito.firma.por, "en": remito.firma.en}
                      if remito.firma else None),
            "salio_en": remito.salio_en, "salio_por": remito.salio_por,
            "anulado_en": remito.anulado_en, "anulado_por": remito.anulado_por, "anulado_motivo": remito.anulado_motivo,
            "afuera": sum(1 for i in remito.items if i.afuera) if remito.salio_en else 0,
            "dias_afuera": (self._reloj() - remito.salio_en).days if remito.salio_en else None,
            "demorado": demorado,
        }

    def listar(self, estado: str | None = None, texto: str | None = None) -> list[dict[str, Any]]:
        filas = [self.vista(r) for r in self.repo.remitos.values()]
        if estado:
            filas = [f for f in filas if f["estado"] == estado]
        if texto and texto.strip():
            filas = [f for f in filas if self._coincide(f, texto)]
        return sorted(filas, key=lambda f: (not f["demorado"], -f["numero"]))

    @staticmethod
    def _coincide(fila: dict[str, Any], texto: str) -> bool:
        """Busca por número de remito, orden de taller (OTT), destino, motivo y lo que lleva."""
        buscado = texto.strip().casefold()
        ott = texto_ott(numero_ott(texto))
        if ott:
            return any(i["ott"] == ott for i in fila["items"])
        if buscado.lstrip("n.º° ").isdigit() and int(buscado.lstrip("n.º° ")) == fila["numero"]:
            return True
        return buscado in " ".join([fila["destino"], fila["motivo"], fila["bodega_nombre"],
                                    *(f"{i['codigo'] or ''} {i['descripcion']}" for i in fila["items"])]).casefold()
