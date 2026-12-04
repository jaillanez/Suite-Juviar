"""Trabajo hecho por WhatsApp y aviso de los lunes al personal de Mantenimiento (infra/047).

Cómo funciona:
1. La persona de Mantenimiento cuenta lo que hizo (texto, audio o foto de la etiqueta). El bot lo
   deja en la base de la fila y Gestión lo toma cada minuto.
2. El audio se pasa a texto con un servicio externo (sólo queda el texto). La foto se usa para
   leer el código del equipo en el servidor (código de barras o QR de la etiqueta, o el texto).
3. El texto se interpreta con IA (DeepSeek); sin IA, con reglas simples. La IA sólo PROPONE: el
   equipo, la tarea, los pasos y los repuestos se validan contra los datos reales.
4. Si falta algo (qué equipo, qué tarea, las horas del horómetro) se le pregunta, con botones
   cuando hay opciones. Con todo completo se le manda el resumen con «Confirmar», «Corregir» y
   «Cancelar». Sólo lo confirmado se registra, con su nombre como quien lo hizo.
5. Si parece un aviso de falla, se le pregunta; si dice que sí, va a la bandeja del Encargado.
6. Si es una salida a taller («Bomba 3 sale a taller Pérez para cambio de sello»), se reconoce el
   equipo, la bodega de la que sale, el taller y el motivo; se pregunta lo que falta y se le manda
   el resumen para confirmar. Con «Confirmar» se arma el remito (o queda en la bandeja del
   Encargado, según Parámetros). Nada sale sin la firma del Encargado.
7. Si manda una foto sin texto y enseguida un audio o un texto, el bot engancha el mensaje a la
   foto y acá se toman juntos, como un solo pedido: la foto sirve para leer la etiqueta y, si es
   una salida a taller, va al remito.

Los mensajes al empleado se guardan primero acá y después se escriben en la DMZ con una clave
propia: si la DMZ no responde se vuelven a intentar, y nunca salen dos veces.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from threading import RLock
from typing import Any, Protocol

from ..domain.modelos import (
    BODEGAS,
    Activo,
    EstadoActivo,
    RepuestoCambiado,
    normalizar_codigo,
    tipo_de_foto,
)
from ..domain.preventivo import (
    RESULTADOS_PASO,
    EnvioAviso,
    EstadoVencimiento,
    PasoResultado,
)
from ..domain.puertos import PuertaTrabajos, RepositorioTrabajos, TrabajoEntrante
from . import salidas
from .preventivo import GestionarPreventivo
from .salidas import codigos_en_texto, normalizar
from .servicios import ZONA_LOCAL, fecha_local

_registro = logging.getLogger(__name__)

CONFIRMAR, CORREGIR, CANCELAR = "Confirmar", "Corregir", "Cancelar"
ES_TRABAJO, ES_FALLA, ES_SALIDA = "Es un trabajo hecho", "Es una falla", "Es una salida a taller"
SIN_CODIGO = "No tiene código"
OTRO_TRABAJO = "Otro trabajo"
SOLO_LECTURA = "Sólo la lectura"  # mandó lo que marca el contador, sin un trabajo hecho
MAXIMO_OPCIONES = 10  # lo que entra en una lista de WhatsApp
MAXIMO_EQUIPOS_IA = 400  # equipos que se le pasan a la IA para que elija

SIN_TRANSCRIPCION = ("Por ahora no podemos escuchar audios: mandá el trabajo por escrito, por ejemplo "
                     "«BOM-1 revisión semanal, todo bien, 40 minutos».")
AUDIO_NO_ENTENDIDO = "No pudimos entender el audio. Mandalo de nuevo o escribilo, por favor."
AUDIO_FALLO = "No pudimos escuchar el audio (falló el servicio). Escribí el trabajo, por favor."
INTENTOS_AUDIO = 40  # una vuelta cada 15 s: unos 10 minutos de reintentos
PEDIR_EQUIPO = ("¿En qué equipo trabajaste? Mandá el código de la etiqueta (por ejemplo BOM-0001) "
                "o una foto de la etiqueta.")
ERROR_GENERAL = "No pudimos leer tu mensaje. Mandalo de nuevo, por favor."

_TODO_BIEN = re.compile(r"\b(todo (bien|ok|en orden|correcto)|sin novedad(es)?|sin problemas?|nada raro)\b",
                        re.IGNORECASE)
_MINUTOS = re.compile(r"\b(\d{1,4})\s*(?:min|mins|minutos)\b", re.IGNORECASE)
_HORAS_TRABAJO = re.compile(r"\b(\d{1,2}(?:[.,]\d)?)\s*(?:h|hs|hora|horas)\b(?!\s*(?:de\s+)?(?:uso|hor[oó]metro))",
                            re.IGNORECASE)
# Lo que marca el contador de uso: «horómetro 1.250», «contador 1.250.000», «45000 km», «1200000 ciclos».
# Primero el número con puntos de miles; si no, el número entero (antes «1250» se leía como 125).
_NUMERO_LECTURA = r"(\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)"
_HOROMETRO = re.compile(
    r"(?:hor[oó]metro|contador(?:\s+de\s+ciclos)?|cuentakil[oó]metros|kilometraje|od[oó]metro)\D{0,20}?"
    + _NUMERO_LECTURA + r"|" + _NUMERO_LECTURA + r"\s*(?:ciclos|km|kil[oó]metros)\b", re.IGNORECASE)
LECTURA_MAXIMA = 1e10 - 1
_FALLA = re.compile(r"\b(falla|rot[oa]|romp\w*|no anda|no funciona|no arranca|pierde|se par[oó]|se trab[oó]|"
                    r"aver[ií]a\w*|quemad[oa])\b", re.IGNORECASE)
_HECHO = re.compile(r"\b(hice|hicimos|revis[eé]|cambi[eé]|cambiamos|engras\w*|lubric\w*|limpi[eé]|ajust[eé]|"
                    r"termin[eé]|listo)\b", re.IGNORECASE)

Interpretar = Callable[[str, dict[str, Any]], dict[str, Any]]
Transcribir = Callable[[bytes, str], str]
LeerEtiqueta = Callable[[bytes], list[str]]
# (id, teléfono, nombre, texto, recibido_en): pasa un aviso de falla a la bandeja del Encargado.
AvisarFalla = Callable[[str, str, str, str, datetime], None]


class RemitosDeSalida(Protocol):
    """Lo que hace falta de los remitos para la salida a taller (GestionarRemitos)."""

    def validar_items(self, items: list[dict[str, Any]]) -> None: ...

    def items_de_datos(self, datos: dict[str, Any]) -> list[dict[str, Any]]: ...

    def recibir_salida(self, mensaje_id: str, telefono: str, nombre: str, texto: str, recibido_en: datetime,
                       datos: dict[str, Any], foto: bytes | None = None, foto_tipo: str = "") -> Any: ...


def _ahora() -> datetime:
    return datetime.now(UTC)


def _texto(valor: Any, maximo: int) -> str:
    """Texto limpio y acotado de lo que devolvió la IA (o el usuario): nunca otro tipo de dato."""
    if not isinstance(valor, str | int | float) or isinstance(valor, bool):
        return ""
    return " ".join(str(valor).split())[:maximo]


def _numero(valor: Any, minimo: float, maximo: float) -> float | None:
    if isinstance(valor, bool):
        return None
    if isinstance(valor, str):
        valor = valor.strip().replace(" ", "")
        if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", valor):
            valor = valor.replace(".", "")
        valor = valor.replace(",", ".")
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    return numero if minimo <= numero <= maximo else None  # NaN no pasa la comparación


def limpiar_interpretacion(cruda: dict[str, Any] | None) -> dict[str, Any]:
    """Lo que devolvió la IA, sólo con los campos conocidos y en sus rangos (es un dato no confiable)."""
    cruda = cruda if isinstance(cruda, dict) else {}
    intencion = _texto(cruda.get("intencion"), 20).lower()
    pasos = []
    for paso in (cruda.get("pasos") if isinstance(cruda.get("pasos"), list) else [])[:40]:
        if not isinstance(paso, dict):
            continue
        nombre, resultado = _texto(paso.get("paso"), 200), _texto(paso.get("resultado"), 20).lower()
        if nombre and resultado in RESULTADOS_PASO:
            pasos.append({"paso": nombre, "resultado": resultado, "nota": _texto(paso.get("nota"), 300)})
    repuestos = []
    for repuesto in (cruda.get("repuestos") if isinstance(cruda.get("repuestos"), list) else [])[:10]:
        if not isinstance(repuesto, dict):
            continue
        descripcion = _texto(repuesto.get("descripcion"), 120)
        if not descripcion:
            continue
        cantidad = _numero(repuesto.get("cantidad"), 0.001, 999_999) if repuesto.get("cantidad") is not None else 1
        repuestos.append({"descripcion": descripcion, "cantidad": cantidad or 1,
                          "costo": _numero(repuesto.get("costo"), 0, 1e10 - 1) if repuesto.get("costo") else None})
    minutos = _numero(cruda.get("minutos"), 1, 10_000)
    codigo = _texto(cruda.get("codigo"), 20)
    return {
        "intencion": intencion if intencion in {"registro", "falla", "salida", "otro"} else "registro",
        "codigo": normalizar_codigo(codigo) if codigo else "",
        "equipo_texto": _texto(cruda.get("equipo_texto"), 120),
        "tarea_id": _texto(cruda.get("tarea_id"), 64),
        "otro": _texto(cruda.get("otro"), 200),
        "todo_bien": cruda.get("todo_bien") is True,
        "pasos": pasos,
        "repuestos": repuestos,
        "minutos": int(minutos) if minutos else None,
        "horas": _numero(cruda.get("horas"), 0, LECTURA_MAXIMA),
        "observaciones": _texto(cruda.get("observaciones"), 1000),
        "destino": _texto(cruda.get("destino"), 120),
        "motivo": _texto(cruda.get("motivo"), 300),
    }


def interpretar_local(texto: str, catalogo: dict[str, Any]) -> dict[str, Any]:
    """Sin IA: el código, la tarea por su nombre, «todo bien», los minutos y el horómetro."""
    plano = normalizar(texto)
    tarea_id = ""
    for tarea in sorted((t for tipo in catalogo.get("tipos", []) for t in tipo["tareas"]),
                        key=lambda t: -len(t["nombre"])):
        if normalizar(tarea["nombre"]) in plano:
            tarea_id = tarea["id"]
            break
    minutos = None
    if hallado := _MINUTOS.search(texto):
        minutos = int(hallado.group(1))
    elif hallado := _HORAS_TRABAJO.search(texto):
        minutos = round(float(hallado.group(1).replace(",", ".")) * 60)
    horas = None
    if hallado := _HOROMETRO.search(texto):
        horas = _numero(hallado.group(1) or hallado.group(2), 0, LECTURA_MAXIMA)
    falla = bool(_FALLA.search(texto)) and not _HECHO.search(texto) and not _TODO_BIEN.search(texto)
    codigos = codigos_en_texto(texto)
    return limpiar_interpretacion({
        "intencion": "falla" if falla else "registro", "codigo": codigos[0] if codigos else "",
        "equipo_texto": "" if codigos else texto[:120], "tarea_id": tarea_id,
        "todo_bien": bool(_TODO_BIEN.search(texto)), "minutos": minutos, "horas": horas,
        "observaciones": "",
    })


def _cantidad(valor: float) -> str:
    return str(int(valor)) if float(valor).is_integer() else f"{valor:g}".replace(".", ",")


def _horas_texto(valor: float) -> str:
    return f"{valor:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".").removesuffix(",0")


def _fecha_texto(d: date | None) -> str:
    return d.strftime("%d/%m") if d else ""


class TrabajosPorWhatsapp:
    def __init__(self, preventivo: GestionarPreventivo, repo: RepositorioTrabajos, puerta: PuertaTrabajos, *,
                 interpretar: Interpretar | None = None, transcribir: Transcribir | None = None,
                 leer_etiqueta: LeerEtiqueta | None = None, avisar_falla: AvisarFalla | None = None,
                 remitos: RemitosDeSalida | None = None,
                 nombre_ia: str = "DEEPSEEK", nombre_transcripcion: str = "TRANSCRIPCION",
                 reloj: Callable[[], datetime] = _ahora) -> None:
        self.preventivo = preventivo
        self.repo = repo
        self.puerta = puerta
        self._interpretar = interpretar
        self._transcribir = transcribir
        self._leer_etiqueta = leer_etiqueta
        self._avisar_falla = avisar_falla
        self._remitos = remitos
        self._nombre_ia = nombre_ia
        self._nombre_transcripcion = nombre_transcripcion
        self._reloj = reloj
        self._bloqueo = RLock()
        self._intentos: dict[str, int] = {}

    @property
    def activos(self):
        return self.preventivo.activos

    @property
    def con_ia(self) -> bool:
        return self._interpretar is not None

    @property
    def con_transcripcion(self) -> bool:
        return self._transcribir is not None

    # --- Sincronización con la DMZ ---------------------------------------------
    def sincronizar(self) -> int:
        """Toma lo que mandó el personal, lo procesa y escribe las respuestas. Devuelve cuántos tomó."""
        with self._bloqueo:
            self._escribir_pendientes()
            entrantes = self.puerta.tomar_trabajos()
            vigentes = {e.id for e in entrantes}
            self._intentos = {i: n for i, n in self._intentos.items() if i in vigentes}
            fotos = _fotos_con_explicacion(entrantes)
            esperan = {f.id for f in fotos.values()}
            listos: list[str] = []
            for entrante in entrantes:
                if entrante.id in self.repo.conversaciones or self._ya_procesado(entrante.id):
                    listos.append(entrante.id)
                    continue
                if entrante.id in esperan:
                    continue  # se toma junto con el audio o el texto que la explica
                foto = fotos.get(entrante.id)
                if foto is not None and self._ya_procesado(foto.id):
                    foto = None  # la foto se tomó sola en una vuelta anterior: es una respuesta más
                try:
                    self._procesar(entrante, foto)
                except _ServicioCaido as exc:
                    # El audio sigue en la DMZ y se reintenta en las próximas vueltas (unos 10 minutos)
                    # antes de pedirle a la persona que lo escriba.
                    self._intentos[entrante.id] = self._intentos.get(entrante.id, 0) + 1
                    if self._intentos[entrante.id] in (1, INTENTOS_AUDIO):
                        _registro.warning("No se pudo transcribir el audio %s (intento %s): %s", entrante.id,
                                          self._intentos[entrante.id], exc.__cause__ or exc)
                    if self._intentos[entrante.id] < INTENTOS_AUDIO:
                        continue
                    self._intentos.pop(entrante.id, None)
                    self._responder_suelto(entrante, AUDIO_FALLO)
                except Exception:  # noqa: BLE001 - un mensaje con problemas no frena a los demás
                    _registro.exception("No se pudo procesar el mensaje de Mantenimiento %s.", entrante.id)
                    self._responder_suelto(entrante, ERROR_GENERAL)
                listos.append(entrante.id)
                if foto is not None:
                    listos.append(foto.id)
                self._intentos.pop(entrante.id, None)
            if listos:
                self.puerta.confirmar_trabajos(listos)
            self._escribir_pendientes()
            return len(entrantes)

    def _ya_procesado(self, mensaje_id: str) -> bool:
        """Una respuesta ya procesada queda anotada en su conversación."""
        return any(mensaje_id in c.get("mensajes_ids", ()) for c in self.repo.conversaciones.values())

    def _escribir_pendientes(self) -> None:
        for conversacion in list(self.repo.conversaciones.values()):
            pendientes = [s for s in conversacion.get("salientes", []) if not s.get("escrito")]
            if not pendientes:
                continue
            cambio = False
            for saliente in pendientes:
                try:
                    self.puerta.escribir(conversacion["id"], saliente["clave"], saliente["texto"],
                                         saliente.get("pregunta_dmz"), saliente.get("opciones") or None)
                except Exception:  # noqa: BLE001 - la DMZ no respondió: se reintenta en la próxima vuelta
                    _registro.warning("No se pudo escribir la respuesta de Mantenimiento %s.", saliente["clave"],
                                      exc_info=True)
                    break
                saliente["escrito"] = True
                cambio = True
            if cambio:
                self.repo.conversaciones[conversacion["id"]] = conversacion

    # --- Procesamiento --------------------------------------------------------
    def _auditar(self, accion: str, entrante: TrabajoEntrante, detalle: str = "") -> None:
        """Cada envío de un mensaje del personal a un servicio externo queda anotado."""
        self.repo.auditar({"momento": self._reloj(), "accion": accion, "mensaje_id": entrante.id,
                           "telefono": entrante.telefono, "nombre": entrante.nombre, "detalle": detalle})

    def _texto_de(self, entrante: TrabajoEntrante) -> str | None:
        """El texto del mensaje; el del audio sale de la transcripción. None: ya se le contestó."""
        if entrante.tipo != "audio":
            return entrante.texto.strip()
        if self._transcribir is None or entrante.archivo is None:
            self._responder_suelto(entrante, SIN_TRANSCRIPCION)
            return None
        self._auditar(f"ENVIO_AUDIO_MANTENIMIENTO_A_{self._nombre_transcripcion}_EXTERNA", entrante,
                      f"{entrante.archivo_tipo}, {len(entrante.archivo)} bytes")
        try:
            texto = self._transcribir(entrante.archivo, entrante.archivo_tipo)
        except ValueError:
            texto = ""  # el archivo no sirve: se le pide que lo mande de nuevo
        except (OSError, RuntimeError) as exc:
            raise _ServicioCaido from exc
        texto = " ".join(str(texto or "").split())[:1000]
        if not texto:
            self._responder_suelto(entrante, AUDIO_NO_ENTENDIDO)
            return None
        return texto

    def _codigos_de_foto(self, entrante: TrabajoEntrante) -> list[str]:
        if entrante.tipo != "foto" or entrante.archivo is None or self._leer_etiqueta is None:
            return []
        try:
            leidos = self._leer_etiqueta(entrante.archivo)
        except Exception:  # noqa: BLE001 - sin lectura, se pide el código por texto
            _registro.warning("No se pudo leer la etiqueta del mensaje %s.", entrante.id, exc_info=True)
            return []
        return [c for texto in leidos for c in codigos_en_texto(str(texto))]

    def _procesar(self, entrante: TrabajoEntrante, foto: TrabajoEntrante | None = None) -> None:
        """``foto``: la foto sin texto que mandó justo antes; va con este mensaje como un solo pedido."""
        texto = self._texto_de(entrante)
        if texto is None:
            return
        codigos = self._codigos_de_foto(entrante)
        if foto is not None:
            codigos = self._codigos_de_foto(foto) + codigos
            conversacion = {
                "id": entrante.id, "telefono": entrante.telefono, "nombre": entrante.nombre,
                "bodega": entrante.bodega, "recibido_en": foto.recibido_en, "origen": entrante.tipo,
                "textos": [texto] if texto else [], "codigos_foto": codigos, "borrador": {}, "pregunta": None,
                "opciones": [], "mapa": {}, "estado": "esperando", "hecho_id": None, "salientes": [],
                "mensajes_ids": [foto.id, entrante.id], "resumen": "", "actualizado_en": self._reloj(),
            }
            self._guardar_foto(conversacion, foto)
            self._interpretar_y_seguir(conversacion, entrante)
            return
        conversacion = self.repo.conversaciones.get(entrante.responde_a or "")
        if conversacion is not None and conversacion["telefono"] == entrante.telefono \
                and conversacion["estado"] == "esperando":
            conversacion.setdefault("mensajes_ids", []).append(entrante.id)
            self._responder(conversacion, texto, codigos, entrante)
            return
        conversacion = {
            "id": entrante.id, "telefono": entrante.telefono, "nombre": entrante.nombre,
            "bodega": entrante.bodega, "recibido_en": entrante.recibido_en, "origen": entrante.tipo,
            "textos": [texto] if texto else [], "codigos_foto": codigos, "borrador": {}, "pregunta": None,
            "opciones": [], "mapa": {}, "estado": "esperando", "hecho_id": None, "salientes": [],
            "mensajes_ids": [entrante.id], "resumen": "", "actualizado_en": self._reloj(),
        }
        self._guardar_foto(conversacion, entrante)
        if entrante.tipo == "foto" and not texto and not codigos:
            self._soltar_foto(conversacion)
            self._preguntar(conversacion, "dato_equipo",
                            "No pudimos leer el código en la foto. " + PEDIR_EQUIPO)
            return
        self._interpretar_y_seguir(conversacion, entrante)

    @staticmethod
    def _guardar_foto(conversacion: dict[str, Any], entrante: TrabajoEntrante) -> None:
        """La foto queda sólo mientras se conversa: si es una salida a taller va al remito; si es un
        trabajo hecho, queda guardada con el trabajo; si se cancela, se descarta (ver _soltar_foto)."""
        if entrante.tipo == "foto" and entrante.archivo:
            conversacion["foto"], conversacion["foto_tipo"] = entrante.archivo, entrante.archivo_tipo

    @staticmethod
    def _soltar_foto(conversacion: dict[str, Any]) -> None:
        conversacion.pop("foto", None)
        conversacion.pop("foto_tipo", None)

    def _responder_suelto(self, entrante: TrabajoEntrante, texto: str) -> None:
        """Mensaje que no abre una conversación (por ejemplo, el audio que no se pudo escuchar)."""
        base = self.repo.conversaciones.get(entrante.responde_a or "")
        if base is None or base["telefono"] != entrante.telefono:
            base = {"id": entrante.id, "telefono": entrante.telefono, "nombre": entrante.nombre,
                    "bodega": entrante.bodega, "recibido_en": entrante.recibido_en, "origen": entrante.tipo,
                    "textos": [], "codigos_foto": [], "borrador": {}, "pregunta": None, "opciones": [],
                    "mapa": {}, "estado": "sin_datos", "hecho_id": None, "salientes": [],
                    "mensajes_ids": [entrante.id], "resumen": "", "actualizado_en": self._reloj()}
        else:
            base.setdefault("mensajes_ids", []).append(entrante.id)
        pregunta = base.get("pregunta") if base["estado"] == "esperando" else None
        self._mandar(base, texto, _pregunta_dmz(pregunta, base.get("opciones")), base.get("opciones") if pregunta else [])

    # --- Catálogo para la IA y la búsqueda ---------------------------------------
    def _equipos(self) -> list[Activo]:
        return [a for a in self.activos.repo.activos.values() if a.estado is not EstadoActivo.DE_BAJA]

    def _bodega(self, activo: Activo) -> str:
        sector = self.activos.repo.sectores.get(activo.sector_id)
        return sector.bodega if sector else ""

    def catalogo(self, bodega: str | None = None) -> dict[str, Any]:
        """Equipos activos (primero los de la bodega de la persona) y el plan de cada tipo."""
        tipos = self.activos.repo.tipos
        equipos = sorted(self._equipos(), key=lambda a: (self._bodega(a) != (bodega or ""), a.codigo))
        usados = {a.tipo_id for a in equipos}
        return {
            "equipos": [{"codigo": a.codigo, "descripcion": a.descripcion,
                         "tipo": tipos[a.tipo_id].nombre if a.tipo_id in tipos else "",
                         "bodega": BODEGAS.get(self._bodega(a), "")} for a in equipos[:MAXIMO_EQUIPOS_IA]],
            "tipos": [{"tipo": tipos[t].nombre if t in tipos else "", "tareas": [
                {"id": tarea.id, "nombre": tarea.nombre, "pasos": list(tarea.pasos)}
                for tarea in self.preventivo.tareas(t)]} for t in sorted(usados)],
        }

    def buscar_equipos(self, texto: str, bodega: str | None = None) -> list[Activo]:
        """Equipos cuya descripción (o tipo, marca, modelo) tiene las palabras del texto."""
        palabras = [p for p in re.findall(r"\w+", normalizar(texto)) if len(p) >= 3]
        if not palabras:
            return []
        tipos = self.activos.repo.tipos
        puntajes = []
        for activo in self._equipos():
            campos = normalizar(" ".join([activo.descripcion, activo.marca, activo.modelo,
                                          tipos[activo.tipo_id].nombre if activo.tipo_id in tipos else ""]))
            puntos = sum(1 for p in palabras if p in campos)
            if puntos:
                puntajes.append((-puntos, self._bodega(activo) != (bodega or ""), activo.codigo, activo))
        if not puntajes:
            return []
        puntajes.sort(key=lambda x: x[:3])
        mejor = puntajes[0][0]
        return [x[3] for x in puntajes if x[0] == mejor]

    # --- Interpretación ------------------------------------------------------
    def _interpretar_y_seguir(self, conversacion: dict[str, Any], entrante: TrabajoEntrante) -> None:
        texto = "\n".join(conversacion["textos"])
        catalogo = self.catalogo(conversacion.get("bodega"))
        cruda = None
        if self._interpretar is not None and texto:
            self._auditar(f"ENVIO_MENSAJE_MANTENIMIENTO_A_IA_EXTERNA_{self._nombre_ia}", entrante,
                          f"{len(texto)} caracteres")
            try:
                cruda = self._interpretar(texto, catalogo)
            except Exception:  # noqa: BLE001 - sin IA se sigue con las reglas simples
                _registro.warning("La IA no pudo interpretar el mensaje %s.", entrante.id, exc_info=True)
        borrador = limpiar_interpretacion(cruda) if cruda is not None else interpretar_local(texto, catalogo)
        anterior = conversacion.get("borrador") or {}
        # Lo que ya eligió con los botones se mantiene si la corrección no dice otra cosa.
        for clave in ("codigo_elegido", "tarea_elegida", "intencion_confirmada", "intencion_elegida", "horas_dato",
                      "salida_codigos", "sin_codigo", "bodega_elegida", "destino_dato"):
            if anterior.get(clave):
                borrador[clave] = anterior[clave]
        if borrador.get("intencion_elegida"):
            borrador["intencion"] = borrador["intencion_elegida"]
        elif self._remitos is not None and (salidas.es_salida(texto) or borrador["intencion"] == "salida"):
            borrador["intencion"] = "salida"
        elif borrador["intencion"] == "salida":
            borrador["intencion"] = "falla"  # sin remitos, la salida va a la bandeja como antes
        validos = {a.codigo for a in self._equipos()}
        candidatos = [c for c in conversacion.get("codigos_foto", []) + codigos_en_texto(texto) if c in validos]
        if borrador.get("codigo_elegido") in validos:
            borrador["codigo"] = borrador["codigo_elegido"]
        elif candidatos:
            borrador["codigo"] = candidatos[0]
        elif borrador["codigo"] not in validos:
            borrador["codigo"] = ""
        conversacion["borrador"] = borrador
        self._seguir(conversacion)

    def _seguir(self, conversacion: dict[str, Any]) -> None:
        """Pregunta lo que falta o manda el resumen para confirmar."""
        b = conversacion["borrador"]
        texto = "\n".join(conversacion["textos"])
        if b.get("intencion") == "salida":
            if not b.get("intencion_confirmada") and _HECHO.search(texto):
                self._preguntar(conversacion, "intencion", "¿Es una salida a taller o un trabajo hecho?",
                                {ES_SALIDA: "salida", ES_TRABAJO: "registro"})
                return
            self._seguir_salida(conversacion)
            return
        # La foto queda hasta confirmar: se guarda con el trabajo hecho (Fase 2).
        if b.get("intencion") == "falla" and not b.get("intencion_confirmada"):
            self._preguntar(conversacion, "intencion", "Parece un aviso de falla, no un trabajo hecho. ¿Qué es?",
                            {ES_TRABAJO: "registro", ES_FALLA: "falla"})
            return
        activo = self.activos.repo.activos.get(b.get("codigo") or "")
        if activo is None or activo.estado is EstadoActivo.DE_BAJA:
            encontrados = self.buscar_equipos(b.get("equipo_texto") or texto, conversacion.get("bodega"))
            if len(encontrados) == 1:
                activo = encontrados[0]
                b["codigo"] = activo.codigo
            elif 1 < len(encontrados) <= MAXIMO_OPCIONES:
                self._preguntar(conversacion, "equipo", "¿En qué equipo trabajaste?",
                                {self._nombre_equipo(a): a.codigo for a in encontrados})
                return
            else:
                self._preguntar(conversacion, "dato_equipo", PEDIR_EQUIPO)
                return
        tareas = self.preventivo.tareas(activo.tipo_id)
        tarea = next((t for t in tareas if t.id == b.get("tarea_id")), None)
        con_lectura = b.get("horas") is not None and activo.usa_horometro
        if con_lectura and (b.get("tarea_elegida") == SOLO_LECTURA or (
                tarea is None and not b.get("tarea_elegida") and not b.get("otro") and not b.get("minutos")
                and not b.get("repuestos") and not _HECHO.search(texto))):
            # Sólo mandó lo que marca el contador: se anota la lectura, sin trabajo hecho.
            b["solo_lectura"] = True
            resumen = (f"{activo.descripcion} {activo.codigo} · lectura del {activo.nombre_medidor}: "
                       f"{_horas_texto(b['horas'])} {activo.unidad}")
            conversacion["resumen"] = resumen
            self._preguntar(conversacion, "confirmar", f"Entendimos esto:\n{resumen}\n\n¿Lo guardamos así?",
                            {CONFIRMAR: CONFIRMAR, CORREGIR: CORREGIR, CANCELAR: CANCELAR})
            return
        b.pop("solo_lectura", None)
        otro = b.get("tarea_elegida") == OTRO_TRABAJO or (b.get("otro") and not b.get("tarea_id"))
        if tarea is None and not otro and tareas:
            opciones = {t.nombre[:100]: t.id for t in tareas[:MAXIMO_OPCIONES - (2 if con_lectura else 1)]}
            opciones[OTRO_TRABAJO] = OTRO_TRABAJO
            if con_lectura:
                opciones[SOLO_LECTURA] = SOLO_LECTURA
            self._preguntar(conversacion, "tarea", f"¿Qué tarea hiciste en {activo.codigo}?", opciones)
            return
        if tarea is None:
            b["tarea_id"] = ""
            b["otro"] = b.get("otro") or texto[:200] or "Trabajo contado por WhatsApp"
        frecuencia = self.preventivo._frecuencia_de(activo, tarea)[0] if tarea else None
        if b.get("horas") is not None and not activo.usa_horometro:
            nota = (f"Horómetro o contador informado: {_horas_texto(b['horas'])} (el equipo no tiene contador "
                    "de uso cargado).")
            b["observaciones"] = " ".join(filter(None, [b.get("observaciones"), nota]))[:1000]
            b["horas"] = None
        if frecuencia is not None and frecuencia.medidor == activo.medidor and activo.usa_horometro \
                and b.get("horas") is None:
            cuantos = {"horas": "Cuántas horas", "ciclos": "Cuántos ciclos", "km": "Cuántos km"}[activo.medidor]
            self._preguntar(conversacion, "dato_horas",
                            f"¿{cuantos} marca el {activo.nombre_medidor} de {activo.codigo}? Mandá sólo el número.")
            return
        b["pasos_resultado"] = self._pasos(tarea, b) if tarea else []
        resumen = self._resumen(activo, tarea, b)
        conversacion["resumen"] = resumen
        self._preguntar(conversacion, "confirmar", f"Entendimos esto:\n{resumen}\n\n¿Lo guardamos así?",
                        {CONFIRMAR: CONFIRMAR, CORREGIR: CORREGIR, CANCELAR: CANCELAR})

    @staticmethod
    def _pasos(tarea, b: dict[str, Any]) -> list[dict[str, str]]:
        """Cada paso de la tarea: los que nombró con problema o sin hacer; el resto, bien."""
        dichos = {normalizar(p["paso"]): p for p in b.get("pasos", [])}
        resultado = []
        for paso in tarea.pasos:
            dicho = dichos.get(normalizar(paso))
            if dicho is None or b.get("todo_bien") and dicho["resultado"] == "ok":
                resultado.append({"paso": paso, "resultado": "ok", "nota": ""})
                continue
            nota = dicho.get("nota", "")
            if dicho["resultado"] == "problema" and not nota:
                nota = "Avisado por WhatsApp, sin detalle."
            resultado.append({"paso": paso, "resultado": dicho["resultado"], "nota": nota})
        return resultado

    def _nombre_equipo(self, activo: Activo) -> str:
        return f"{activo.codigo} · {activo.descripcion}"[:100]

    def _resumen(self, activo: Activo, tarea, b: dict[str, Any]) -> str:
        partes = [f"{activo.descripcion} {activo.codigo}", tarea.nombre if tarea else f"Otro trabajo: {b['otro']}"]
        pasos = b.get("pasos_resultado") or []
        if pasos:
            malos = [p for p in pasos if p["resultado"] != "ok"]
            if not malos:
                partes.append("todos los pasos bien")
            else:
                partes.append("; ".join(
                    f"{'con problema' if p['resultado'] == 'problema' else 'sin hacer'}: {p['paso']}"
                    + (f" ({p['nota']})" if p["nota"] and p["resultado"] == "problema" else "") for p in malos))
        for repuesto in b.get("repuestos", []):
            costo = f" (${_cantidad(repuesto['costo'])})" if repuesto.get("costo") else ""
            partes.append(f"repuesto: {_cantidad(repuesto['cantidad'])} {repuesto['descripcion']}{costo}")
        if b.get("minutos"):
            partes.append(f"{b['minutos']} min")
        if b.get("horas") is not None:
            partes.append(f"{activo.nombre_medidor} {_horas_texto(b['horas'])} {activo.unidad}")
        texto = " · ".join(partes)
        if b.get("observaciones"):
            texto += f"\nObservaciones: {b['observaciones']}"
        return texto

    # --- Salida a taller ---------------------------------------------------------
    def _menciones(self, texto: str) -> list[list[Activo]]:
        return salidas.menciones_de_equipos(texto, self.activos.repo.tipos, self.activos.repo.activos)

    def _seguir_salida(self, conversacion: dict[str, Any]) -> None:
        """Qué sale, de qué bodega, a dónde y para qué: pregunta lo que falta o manda el resumen."""
        assert self._remitos is not None
        b = conversacion["borrador"]
        textos = [t.removeprefix("Corrección: ") for t in conversacion["textos"]]
        vigentes = {a.codigo: a for a in self._equipos()}
        # 1) Qué sale: lo que nombra el último mensaje que nombra algo (la corrección manda); si no,
        # la etiqueta de la foto o lo que reconoció la IA.
        menciones = next((m for t in reversed(textos) if (m := self._menciones(t))), [])
        if not menciones:
            menciones = [[vigentes[c]] for c in dict.fromkeys(conversacion.get("codigos_foto", [])) if c in vigentes]
        if not menciones and b.get("codigo") in vigentes:
            menciones = [[vigentes[b["codigo"]]]]
        codigos = [c for c in b.get("salida_codigos", []) if c in vigentes]
        for mencion in menciones:
            candidatos = [a.codigo for a in mencion]
            if set(candidatos) & set(codigos):
                continue
            if len(mencion) == 1:
                codigos.append(mencion[0].codigo)
                continue
            self._preguntar(conversacion, "equipo_salida", "¿Qué equipo sale?",
                            {self._nombre_equipo(a): a.codigo for a in mencion[:MAXIMO_OPCIONES]})
            return
        herramienta = ""
        if not codigos:
            objeto = next((o for t in reversed(textos) if (o := salidas.objeto_de(t))), "")
            buscado = objeto or b.get("equipo_texto") or ""
            encontrados = self.buscar_equipos(buscado, conversacion.get("bodega")) if buscado else []
            if not b.get("sin_codigo") and 0 < len(encontrados) < MAXIMO_OPCIONES:
                opciones = {self._nombre_equipo(a): a.codigo for a in encontrados}
                opciones[SIN_CODIGO] = SIN_CODIGO
                self._preguntar(conversacion, "equipo_salida",
                                "¿Qué equipo sale? Si es una herramienta sin etiqueta, tocá «No tiene código».",
                                opciones)
                return
            herramienta = (objeto or b.get("equipo_texto") or (textos[0] if textos else ""))[:200] or "Ver la foto"
        # 2) De qué bodega sale: la del sector del equipo.
        bodegas = sorted({self._bodega(vigentes[c]) for c in codigos} - {""})
        nombrada = next((x for t in reversed(textos) if (x := salidas.bodega_en_texto(t))), "")
        bodega = b.get("bodega_elegida") if b.get("bodega_elegida") in BODEGAS else ""
        if not bodega and len(bodegas) == 1:
            bodega = bodegas[0]
        elif not bodega and bodegas:
            bodega = nombrada if nombrada in bodegas else ""
        elif not bodega:
            propia = conversacion.get("bodega")
            bodega = nombrada or (propia if propia in BODEGAS else "")
        if not bodega:
            self._preguntar(conversacion, "bodega_salida", "¿De qué bodega sale?",
                            {BODEGAS[x]: x for x in (bodegas or list(BODEGAS))})
            return
        # 3) A dónde va.
        destino = (b.get("destino_dato") or next((d for t in reversed(textos) if (d := salidas.destino_de(t))), "")
                   or salidas.formatear_destino(b.get("destino") or ""))
        if not destino:
            self._preguntar(conversacion, "dato_destino", "¿A qué taller o lugar va?")
            return
        # 4) Para qué: lo que sigue a «para…»; si no, lo que dijo.
        motivo = (next((m for t in reversed(textos) if (m := salidas.motivo_de(t))), "") or b.get("motivo")
                  or (textos[0] if textos else "") or "Salida a taller")[:300]
        datos = {"codigos": codigos, "herramienta": herramienta, "bodega": bodega, "destino": destino,
                 "motivo": motivo}
        try:
            self._remitos.validar_items(self._remitos.items_de_datos(datos))
        except (ValueError, LookupError) as exc:
            self._terminar_con_error(conversacion, f"No se puede armar la salida: {exc} "
                                                   "Avisale al Encargado de Mantenimiento.", exc)
            return
        b["salida"] = datos
        resumen = self._resumen_salida(datos)
        conversacion["resumen"] = resumen
        self._preguntar(conversacion, "confirmar", f"{resumen}. ¿Confirmás?",
                        {CONFIRMAR: CONFIRMAR, CORREGIR: CORREGIR, CANCELAR: CANCELAR})

    def _resumen_salida(self, datos: dict[str, Any]) -> str:
        """«Salida a taller: BOM-0003 · Bomba de remontaje · sale de Chimbas (Fermentación) → Taller
        Pérez · motivo: cambio de sello»."""
        equipos = [self.activos.repo.activos[c] for c in datos["codigos"]]
        partes = [f"{a.codigo} · {a.descripcion}" for a in equipos]
        if datos.get("herramienta"):
            partes.append(f"{datos['herramienta']} (sin código)")
        lugar = BODEGAS.get(datos["bodega"], datos["bodega"])
        sectores = {self.activos.repo.sectores[a.sector_id].nombre for a in equipos
                    if a.sector_id in self.activos.repo.sectores}
        if len(sectores) == 1:
            lugar += f" ({sectores.pop()})"
        return (f"Salida a taller: {' + '.join(partes)} · sale de {lugar} → {datos['destino']} · "
                f"motivo: {datos['motivo']}")

    def _guardar_salida(self, conversacion: dict[str, Any]) -> None:
        assert self._remitos is not None
        datos = conversacion["borrador"].get("salida") or {}
        nombre = " ".join(conversacion["nombre"].split()).title()
        texto = "\n".join(t.removeprefix("Corrección: ") for t in conversacion["textos"]) or "(audio sin texto)"
        try:
            remito = self._remitos.recibir_salida(
                f"wa-{conversacion['id']}", conversacion["telefono"], nombre, texto, conversacion["recibido_en"],
                datos, conversacion.get("foto"), conversacion.get("foto_tipo") or "")
        except (ValueError, LookupError) as exc:
            self._terminar_con_error(conversacion, f"No se pudo armar el remito: {exc} "
                                                   "Mandá la salida de nuevo, corregida.", exc)
            return
        self._soltar_foto(conversacion)
        if remito is not None:
            conversacion.update(estado="remito", remito_numero=remito.numero)
            self._mandar(conversacion, f"Listo, armamos el remito N.º {remito.numero}. "
                                       "Falta la firma del Encargado.", None, [])
        else:
            conversacion["estado"] = "derivado"
            self._mandar(conversacion, "Listo, se lo pasamos al Encargado de Mantenimiento para que arme el "
                                       "remito. Sin su firma no sale.", None, [])

    def _terminar_con_error(self, conversacion: dict[str, Any], texto: str, exc: Exception) -> None:
        conversacion["estado"] = "error"
        conversacion["error"] = str(exc)[:300]
        self._soltar_foto(conversacion)
        self._mandar(conversacion, texto, None, [])

    # --- Respuestas del empleado ------------------------------------------------
    def _responder(self, conversacion: dict[str, Any], texto: str, codigos: list[str],
                   entrante: TrabajoEntrante) -> None:
        pregunta = conversacion.get("pregunta")
        mapa = conversacion.get("mapa") or {}
        eleccion = next((o for o in mapa if o.casefold() == texto.strip().casefold()), None)
        b = conversacion.setdefault("borrador", {})
        if eleccion == CANCELAR:
            conversacion.update(estado="cancelado", pregunta=None)
            self._soltar_foto(conversacion)
            self.repo.conversaciones[conversacion["id"]] = conversacion
            return
        if pregunta == "confirmar" and eleccion == CONFIRMAR:
            if b.get("intencion") == "salida":
                self._guardar_salida(conversacion)
            elif b.get("solo_lectura"):
                self._guardar_lectura(conversacion)
            else:
                self._guardar(conversacion)
            return
        if pregunta == "intencion" and eleccion:
            if mapa[eleccion] == "falla":
                self._derivar_falla(conversacion)
                return
            b.update(intencion=mapa[eleccion], intencion_elegida=mapa[eleccion], intencion_confirmada=True)
        elif pregunta == "equipo_salida" and eleccion:
            if mapa[eleccion] == SIN_CODIGO:
                b["sin_codigo"] = True
            else:
                b["salida_codigos"] = [*b.get("salida_codigos", []), mapa[eleccion]]
        elif pregunta == "bodega_salida" and eleccion:
            b["bodega_elegida"] = mapa[eleccion]
        elif pregunta == "dato_destino" and salidas.formatear_destino(texto):
            b["destino_dato"] = salidas.formatear_destino(texto)
        elif pregunta == "equipo" and eleccion:
            b.update(codigo=mapa[eleccion], codigo_elegido=mapa[eleccion])
        elif pregunta == "tarea" and eleccion:
            if mapa[eleccion] in (OTRO_TRABAJO, SOLO_LECTURA):
                b.update(tarea_id="", tarea_elegida=mapa[eleccion])
            else:
                b.update(tarea_id=mapa[eleccion], tarea_elegida=mapa[eleccion], otro="")
        elif pregunta == "dato_equipo" and self._equipo_de_respuesta(texto, codigos, conversacion):
            pass
        elif pregunta == "dato_horas" and (horas := _numero(re.sub(r"horas|hs|h|ciclos|km", "", texto.lower()),
                                                            0, LECTURA_MAXIMA)) is not None:
            b.update(horas=horas, horas_dato=horas)
        else:
            # Cualquier otra cosa es una corrección: se vuelve a interpretar todo junto.
            if texto:
                conversacion["textos"].append(f"Corrección: {texto}")
            conversacion["codigos_foto"] = codigos + conversacion.get("codigos_foto", [])
            self._guardar_foto(conversacion, entrante)
            if codigos:
                b.pop("codigo_elegido", None)
            # Lo que nombra la corrección reemplaza lo que se había elegido con los botones.
            if codigos or self._menciones(texto):
                b.pop("salida_codigos", None)
                b.pop("sin_codigo", None)
            if salidas.destino_de(texto):
                b.pop("destino_dato", None)
            if salidas.bodega_en_texto(texto):
                b.pop("bodega_elegida", None)
            self._interpretar_y_seguir(conversacion, entrante)
            return
        self._seguir(conversacion)

    def _equipo_de_respuesta(self, texto: str, codigos: list[str], conversacion: dict[str, Any]) -> bool:
        validos = {a.codigo: a for a in self._equipos()}
        for codigo in codigos + codigos_en_texto(texto):
            if codigo in validos:
                conversacion["borrador"].update(codigo=codigo, codigo_elegido=codigo)
                return True
        encontrados = self.buscar_equipos(texto, conversacion.get("bodega")) if texto else []
        if len(encontrados) == 1:
            conversacion["borrador"].update(codigo=encontrados[0].codigo, codigo_elegido=encontrados[0].codigo)
            return True
        if encontrados:
            conversacion["borrador"].update(equipo_texto=texto[:120], codigo="")
            return True
        return False

    def _derivar_falla(self, conversacion: dict[str, Any]) -> None:
        texto = "\n".join(t.removeprefix("Corrección: ") for t in conversacion["textos"]) or "(audio sin texto)"
        if self._avisar_falla is not None:
            self._avisar_falla(f"wa-{conversacion['id']}", conversacion["telefono"], conversacion["nombre"],
                               texto[:1000], conversacion["recibido_en"])
        conversacion["estado"] = "derivado"
        self._soltar_foto(conversacion)
        self._mandar(conversacion, "Listo, se lo pasamos al Encargado de Mantenimiento como aviso de falla.", None, [])

    def _guardar(self, conversacion: dict[str, Any]) -> None:
        b = conversacion["borrador"]
        nombre = " ".join(conversacion["nombre"].split()).title()
        fecha = min(fecha_local(conversacion["recibido_en"]), self.preventivo.hoy())
        fotos = []
        if conversacion.get("foto"):
            try:
                tipo_de_foto(conversacion["foto"])
                fotos.append((conversacion["foto"], ""))
            except ValueError:
                _registro.info("La foto de la conversación %s no es una imagen válida: no se guarda.",
                               conversacion["id"])
        try:
            hecho = self.preventivo.registrar(
                b["codigo"], b.get("tarea_id") or None, fecha, nombre, f"WhatsApp ({nombre})",
                otro=b.get("otro") or "", minutos=b.get("minutos"), observaciones=b.get("observaciones") or "",
                horas=b.get("horas"),
                repuestos=[RepuestoCambiado(r["descripcion"], r["cantidad"], r.get("costo")) for r in
                           b.get("repuestos", [])],
                pasos_resultado=[PasoResultado(p["paso"], p["resultado"], p["nota"]) for p in
                                 b.get("pasos_resultado", [])],
                fotos=fotos, origen_fotos="whatsapp")
        except (ValueError, LookupError) as exc:
            conversacion["estado"] = "error"
            self._soltar_foto(conversacion)
            conversacion["error"] = str(exc)[:300]
            self._mandar(conversacion, f"No se pudo guardar: {exc} Mandá el trabajo de nuevo, corregido.", None, [])
            return
        self._soltar_foto(conversacion)  # ya quedó guardada con el trabajo
        conversacion.update(estado="registrado", hecho_id=hecho.id)
        self._mandar(conversacion, f"Listo, quedó registrado:\n{conversacion['resumen']}\nGracias.", None, [])

    def _guardar_lectura(self, conversacion: dict[str, Any]) -> None:
        b = conversacion["borrador"]
        nombre = " ".join(conversacion["nombre"].split()).title()
        self._soltar_foto(conversacion)
        try:
            self.activos.cargar_horas(b["codigo"], b["horas"], f"WhatsApp ({nombre})", "whatsapp")
        except (ValueError, LookupError) as exc:
            conversacion["estado"] = "error"
            conversacion["error"] = str(exc)[:300]
            self._mandar(conversacion, f"No se pudo guardar: {exc}", None, [])
            return
        conversacion["estado"] = "registrado"
        self._mandar(conversacion, f"Listo, quedó anotada la lectura:\n{conversacion['resumen']}\nGracias.", None, [])

    # --- Mensajes al empleado ------------------------------------------------------
    def _preguntar(self, conversacion: dict[str, Any], pregunta: str, texto: str,
                   mapa: dict[str, str] | None = None) -> None:
        conversacion["pregunta"] = pregunta
        conversacion["mapa"] = dict(mapa or {})
        conversacion["opciones"] = list(conversacion["mapa"])
        self._mandar(conversacion, texto, _pregunta_dmz(pregunta, conversacion["opciones"]), conversacion["opciones"])

    def _mandar(self, conversacion: dict[str, Any], texto: str, pregunta_dmz: str | None,
                opciones: list[str] | None) -> None:
        opciones = list(opciones or [])
        if pregunta_dmz is None:
            conversacion["pregunta"] = None
        salientes = conversacion.setdefault("salientes", [])
        salientes.append({"clave": f"mant:{conversacion['id']}:{len(salientes) + 1}", "texto": texto[:1500],
                          "pregunta_dmz": pregunta_dmz, "opciones": list(opciones), "escrito": False})
        conversacion["actualizado_en"] = self._reloj()
        self.repo.conversaciones[conversacion["id"]] = conversacion

    # --- Para Gestión --------------------------------------------------------------
    def listar(self, limite: int = 100) -> list[dict[str, Any]]:
        """Las conversaciones más recientes (sin audios ni fotos: nunca se guardan)."""
        filas = sorted(self.repo.conversaciones.values(), key=lambda c: c["recibido_en"], reverse=True)[:limite]
        return [{"id": c["id"], "nombre": c["nombre"], "recibido_en": c["recibido_en"], "origen": c["origen"],
                 "texto": "\n".join(c["textos"]), "estado": c["estado"], "pregunta": c.get("pregunta"),
                 "resumen": c.get("resumen", ""), "hecho_id": c.get("hecho_id"), "error": c.get("error", ""),
                 "remito_numero": c.get("remito_numero")}
                for c in filas]

    def auditoria(self, limite: int = 200) -> list[dict[str, Any]]:
        return sorted(self.repo.auditoria(), key=lambda a: a["momento"], reverse=True)[:limite]

    # --- Aviso de los lunes -----------------------------------------------------
    def armar_semanal(self, persona: dict[str, Any], hoy: date) -> tuple[str, list[str]] | None:
        """(texto completo, parámetros de la plantilla) o None si no hay nada para esa persona."""
        bodega = persona.get("bodega") or None
        if bodega not in BODEGAS:
            bodega = None
        filas = self.preventivo.vencimientos(bodega=bodega, hoy=hoy)
        domingo = hoy + timedelta(days=6 - hoy.weekday())
        vencidas = [f for f in filas if f["estado"] == EstadoVencimiento.VENCIDA.value]
        semana = [f for f in filas if f["estado"] != EstadoVencimiento.VENCIDA.value and f["proximo"]
                  and hoy <= f["proximo"] <= domingo]
        kits = [f for f in filas if f.get("preparar")]
        p = self.preventivo.parametros()
        lecturas = self.preventivo.lecturas_pendientes(hoy, bodega) if p.recordar_lecturas else []
        if not vencidas and not semana and not kits and not lecturas:
            return None
        nombre = (str(persona.get("nombre") or "").split(",")[-1].strip().split(" ")[0] or "").title() or "hola"

        def linea(f: dict[str, Any], vencida: bool) -> str:
            cuando = f"desde el {_fecha_texto(f['proximo'])}" if vencida and f["proximo"] else \
                f"el {_fecha_texto(f['proximo'])}" if f["proximo"] else ""
            return f"- {f['codigo']} {f['descripcion']} · {f['tarea']}" + (f" · {cuando}" if cuando else "")

        lugar = f" ({BODEGAS[bodega]})" if bodega else ""
        partes = [f"Hola, {nombre}. Mantenimiento de esta semana{lugar}:"]
        if vencidas:
            partes.append(f"VENCIDO ({len(vencidas)})\n" + "\n".join(linea(f, True) for f in vencidas[:15])
                          + (f"\n… y {len(vencidas) - 15} más" if len(vencidas) > 15 else ""))
        if semana:
            partes.append(f"VENCE ESTA SEMANA ({len(semana)})\n" + "\n".join(linea(f, False) for f in semana[:15])
                          + (f"\n… y {len(semana) - 15} más" if len(semana) > 15 else ""))
        if kits:
            partes.append(f"PREPARÁ EL KIT DE REPUESTOS ({len(kits)})\n" + "\n".join(
                f"- {f['codigo']} {f['descripcion']} · {f['tarea']} · va el {f['usado']} %" for f in kits[:10]))
        if lecturas:
            partes.append(f"CARGÁ LA LECTURA DEL CONTADOR ({len(lecturas)})\n" + "\n".join(
                self.preventivo.linea_lectura(f) for f in lecturas[:10])
                + "\nMandala por acá, por ejemplo «PRE-0001 contador 1.250.000».")
        partes.append("Cuando termines cada trabajo, contanos por este WhatsApp qué hiciste.")
        texto = "\n\n".join(partes)[:1500]
        cuentas = []
        if vencidas:
            cuentas.append(f"{len(vencidas)} vencido{'s' if len(vencidas) > 1 else ''}")
        if semana:
            cuentas.append(f"{len(semana)} para esta semana")
        if kits:
            cuentas.append(f"{len(kits)} para preparar repuestos")
        if lecturas:
            cuentas.append(f"{len(lecturas)} lecturas para cargar")
        detalle = ", ".join(f"{f['codigo']} {f['tarea']}" + (" (vencido)" if f in vencidas else "")
                            for f in (vencidas + semana)[:4])
        resumen = f"{' y '.join(cuentas)}: {detalle}"
        if len(vencidas) + len(semana) > 4:
            resumen += f" y {len(vencidas) + len(semana) - 4} más"
        if len(resumen) > 190:
            resumen = resumen[:189].rstrip() + "…"
        return texto, [nombre, resumen]

    def pendiente_semanal(self, ahora: datetime | None = None) -> str | None:
        """La clave del aviso de esta semana si ya corresponde mandarlo y no salió."""
        momento = (ahora or self._reloj()).astimezone(ZONA_LOCAL)
        p = self.preventivo.parametros()
        if not p.aviso_whatsapp or momento.weekday() != 0 or momento.hour < p.hora_whatsapp:
            return None
        anio, semana, _ = momento.date().isocalendar()
        clave = f"whatsapp:{anio}-W{semana:02d}"
        return None if clave in self.preventivo.repo.envios else clave

    def revisar_aviso_semanal(self, ahora: datetime | None = None, *, forzar: bool = False,
                              actor: str = "automático") -> EnvioAviso | None:
        """Los lunes, a partir de la hora de Parámetros: a cada persona de Mantenimiento lo vencido y lo
        que vence en la semana en su bodega. Uno por semana (la DMZ tampoco acepta dos por persona)."""
        with self._bloqueo:
            momento = (ahora or self._reloj()).astimezone(ZONA_LOCAL)
            clave = self.pendiente_semanal(momento)
            if clave is None and not forzar:
                return None
            anio, semana, _ = momento.date().isocalendar()
            semana_texto = f"{anio}-W{semana:02d}"
            enviados, fallas = [], 0
            for persona in self.puerta.personal_mantenimiento():
                armado = self.armar_semanal(persona, momento.date())
                if armado is None:
                    continue
                texto, parametros = armado
                try:
                    self.puerta.encolar_semanal(persona["telefono"], semana_texto, texto, parametros)
                except Exception:  # noqa: BLE001 - se reintenta en la próxima vuelta (la DMZ no repite)
                    _registro.warning("No se pudo encolar el aviso semanal para %s.", persona.get("nombre"),
                                      exc_info=True)
                    fallas += 1
                    continue
                enviados.append(str(persona.get("nombre") or persona["telefono"]))
            if fallas or clave is None:
                return None
            envio = EnvioAviso(clave, "whatsapp", self._reloj(), tuple(enviados),
                               f"Aviso semanal por WhatsApp a {len(enviados)} personas de Mantenimiento",
                               False, actor)
            self.preventivo.repo.envios[clave] = envio
            return envio


def _fotos_con_explicacion(entrantes: list[TrabajoEntrante]) -> dict[str, TrabajoEntrante]:
    """Mensaje → la foto sin texto a la que el bot lo enganchó (los dos llegan en la misma vuelta)."""
    por_id = {e.id: e for e in entrantes}
    fotos: dict[str, TrabajoEntrante] = {}
    for entrante in entrantes:
        foto = por_id.get(entrante.responde_a or "")
        if foto is not None and foto.tipo == "foto" and not foto.texto.strip() and foto.archivo \
                and foto.telefono == entrante.telefono and entrante.tipo in ("audio", "texto"):
            fotos[entrante.id] = foto
    return fotos


def _pregunta_dmz(pregunta: str | None, opciones: list[str] | None) -> str | None:
    """Cómo la ve el bot: el resumen para confirmar, elegir entre opciones o mandar un dato."""
    if pregunta is None:
        return None
    if pregunta == "confirmar":
        return "confirmar"
    return "elegir" if opciones else "dato"


class _ServicioCaido(Exception):
    """El servicio de transcripción no respondió: se reintenta más tarde."""
