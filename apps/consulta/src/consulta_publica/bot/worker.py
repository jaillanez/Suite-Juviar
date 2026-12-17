"""Worker permanente que responde por Chattigo desde la cola durable."""

from __future__ import annotations

import logging
import os
import re
import signal
import time
from datetime import UTC, datetime

import psycopg
from consulta_publica.lectura.repositorio_descargas import RepositorioDescargasPg

from . import mantenimiento as trabajo
from . import transporte
from .archivos import nombre_reporte, preparar
from .chattigo import ErrorChattigo
from .conversacion import ZONA
from .conversacion import intencion as intencion_legacy
from .conversacion import responder as responder_legacy
from .contactos import mostrar_celular
from .dialogo import (
    CADUCADO,
    COMPROBANTE,
    DESVINCULAR,
    ESTADISTICAS,
    INVITAR,
    REPORTE,
    VINCULAR,
    pregunta_invitacion,
    respuesta_invitacion,
    responder,
)
from .estadisticas import formatear_kg, resumir
from .graficos import generar as generar_grafico
from .plantillas import (
    AVISO_CARTELERA,
    COMPROBANTE_DESCARGA,
    CONFIRMO,
    INVITACION_CONTACTO,
    LEIDO,
    LLEGADA_MICRO,
    MANTENIMIENTO_SEMANAL,
    NO_PUEDO,
    OTRO_HORARIO,
    armar,
)
from .reporte_pdf import Comprobante, generar_comprobante, nombre_comprobante
from .reporte_pdf import generar as generar_reporte
from .turnos import NOMBRE_SEDE
from .repositorio import RepositorioBot

log = logging.getLogger("bot.worker")
MAX_INTENTOS = 5
_seguir = True
TIPOS_PERSONAL = {"personal": "Personal", "mando_medio": "Mando medio"}


def saludo_personal(persona) -> str:
    """Saludo al personal con lo que puede hacer por el bot."""
    nombre = persona.nombre.split(",")[-1].strip().split(" ")[0].title() or persona.nombre
    tipo = TIPOS_PERSONAL.get(persona.tipo, persona.tipo)
    ayuda = AYUDA_PERSONAL
    if getattr(persona, "mantenimiento", False):
        ayuda = AYUDA_PERSONAL.replace("• Mantenimiento: ", f"• {trabajo.AYUDA_TRABAJO}\n• Salida a taller o falla: ")
    return f"Hola, {nombre} ({tipo}, {persona.empresa}).\n{ayuda}"


PALABRAS_MANTENIMIENTO = ("salida", "sale ", "mantenimiento", "taller", "remito")
# RRHH (infra/042): el certificado médico y el pedido de EPP se reconocen por estas palabras.
PALABRAS_CERTIFICADO = re.compile(r"\b(certificados?|m[eé]dic[oa]s?|reposo|licencias?)\b", re.IGNORECASE)
PALABRAS_EPP = re.compile(
    r"\b(epp|guantes?|botin(es)?|botín|calzado|cascos?|ropa|anteojos?|protector(es)?)\b", re.IGNORECASE)
TIPOS_FOTO = {"image/jpeg", "image/png", "image/webp"}
MINIMO_ARCHIVO, MAXIMO_ARCHIVO = 200, 5_000_000  # certificados y CV (los mismos topes que infra/042)
EXTENSIONES = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
AYUDA_MANTENIMIENTO = ("Para registrar una salida de Mantenimiento mandá una foto con un texto, "
                       "por ejemplo: «BOM-0003 sale a Taller Pérez para bobinar».")
AYUDA_PERSONAL = ("Por este WhatsApp podés mandar:\n"
                  f"• Mantenimiento: {AYUDA_MANTENIMIENTO}\n"
                  "• Certificado médico: la foto o el PDF con la palabra «certificado».\n"
                  "• Pedido de EPP: lo que necesitás con la palabra «EPP» (podés sumar una foto), "
                  "por ejemplo: «EPP: guantes talle 9».")
PEDIR_PALABRA = ("Recibimos el archivo, pero no sabemos para qué es. Mandalo de nuevo con una palabra "
                 "que lo indique: «mantenimiento», «certificado» (médico) o «EPP».")
PEDIR_CERTIFICADO = "Para el certificado médico mandá la foto o el PDF con la palabra «certificado»."
FORMATO_NO_ADMITIDO = "Ese archivo no se puede recibir: mandá un PDF o una foto (JPG o PNG)."
CV_RECIBIDO = "Recibimos tu CV. Gracias por postularte: lo revisa Recursos Humanos."
CONFIRMADO = "Gracias, quedó confirmado. RRHH revisa el certificado."
PEDIR_CORRECCION = "Escribí en un mensaje los días correctos (o lo que esté mal) y se lo pasamos a RRHH."
CORRECCION_RECIBIDA = "Gracias, le pasamos tu corrección a RRHH, que revisa el certificado."
AUDIO_SOLO_TEXTO = "Por ahora no podemos escuchar audios por acá: escribí el mensaje, por favor."


# Texto del aviso del micro: el mismo de la plantilla llegada_micro (por Meta sale la plantilla con
# el recorrido como parámetro; este texto es para el simulador, Chattigo o si Meta la rechaza).
def texto_aviso_micro(recorrido: str) -> str:
    return LLEGADA_MICRO.texto([recorrido])


def _con_archivo(pendiente) -> bool:
    """Foto o documento (un audio no cuenta: sólo lo usa Mantenimiento, infra/047)."""
    if trabajo.es_audio(pendiente):
        return False
    return getattr(pendiente, "tipo", "text") in {"image", "document"} or bool(getattr(pendiente, "media_id", None))


def destino_personal(pendiente) -> str:
    """certificado, epp, mantenimiento, sin_palabra (mandó un archivo sin decir para qué), audio o saludo."""
    texto = pendiente.texto or ""
    if trabajo.es_audio(pendiente):
        return "audio"
    if PALABRAS_CERTIFICADO.search(texto):
        return "certificado"
    if PALABRAS_EPP.search(texto):
        return "epp"
    if any(p in texto.casefold() for p in PALABRAS_MANTENIMIENTO):
        return "mantenimiento"
    return "sin_palabra" if _con_archivo(pendiente) else "saludo"


def es_para_mantenimiento(pendiente) -> bool:
    return destino_personal(pendiente) == "mantenimiento"


def tipo_real(contenido: bytes) -> str | None:
    """Tipo del archivo por sus primeros bytes, no por lo que dice el mensaje."""
    if contenido.startswith(b"%PDF-"):
        return "application/pdf"
    if contenido.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if contenido[:4] == b"RIFF" and contenido[8:12] == b"WEBP":
        return "image/webp"
    return None


def bajar_archivo(salida, pendiente) -> tuple[bytes | None, str | None, str]:
    """(contenido, tipo, aviso). Sólo PDF, JPG, PNG o WEBP de hasta 5 MB."""
    if not getattr(pendiente, "media_id", None):
        return None, None, FORMATO_NO_ADMITIDO if _con_archivo(pendiente) else ""
    try:
        contenido, _ = salida.descargar_media(pendiente.media_id, maximo=MAXIMO_ARCHIVO)
    except (ErrorChattigo, transporte.ErrorTransporte, AttributeError, OSError) as exc:
        log.warning("no se pudo bajar el archivo de %s: %s", pendiente.id, exc)
        return None, None, "El archivo no se pudo bajar (puede ser muy grande): mandalo de nuevo."
    tipo = tipo_real(contenido)
    if tipo is None or not MINIMO_ARCHIVO <= len(contenido) <= MAXIMO_ARCHIVO:
        return None, None, FORMATO_NO_ADMITIDO
    return contenido, tipo, ""


def _nombre_archivo(pendiente, tipo: str, base: str) -> str:
    return (getattr(pendiente, "media_nombre", None) or f"{base}.{EXTENSIONES[tipo]}")[:120]


def registrar_rrhh(bot, salida, pendiente, tipo: str) -> str:
    """Certificado médico o pedido de EPP: queda pendiente de revisión en la bandeja de RRHH."""
    texto = (pendiente.texto or "").strip()
    archivo, archivo_tipo, aviso = (None, None, "")
    if _con_archivo(pendiente):
        archivo, archivo_tipo, aviso = bajar_archivo(salida, pendiente)
    if tipo == "certificado" and archivo is None:
        return f"{aviso}\n{PEDIR_CERTIFICADO}".strip()
    nombre = _nombre_archivo(pendiente, archivo_tipo, tipo) if archivo_tipo else None
    try:
        numero = bot.registrar_rrhh(pendiente.telefono, tipo, texto, archivo, archivo_tipo, nombre)
    except ValueError as exc:
        return f"No se pudo registrar: {exc}."
    if tipo == "certificado":
        return (f"Listo, recibimos tu certificado médico (N.º {numero}). Queda para revisión de RRHH; "
                "en unos minutos te escribimos para confirmar los datos.")
    aviso = f"\n{aviso}" if aviso else ""
    return f"Listo, tu pedido de EPP quedó registrado (N.º {numero}). Lo revisa RRHH.{aviso}"


def registrar_cv(bot, salida, pendiente) -> str:
    """Un número que no es productor ni personal manda un archivo: es un CV para Selección."""
    contenido, tipo, aviso = bajar_archivo(salida, pendiente)
    if contenido is None or tipo is None:
        return aviso
    try:
        bot.registrar_cv(pendiente.telefono, _nombre_archivo(pendiente, tipo, "cv-whatsapp"), contenido, tipo)
    except ValueError as exc:
        return f"No se pudo recibir el CV: {exc}."
    return CV_RECIBIDO


def _si_o_no(texto: str) -> str | None:
    palabras = re.sub(r"[^\w]+", " ", texto.casefold()).split()
    if not palabras or len(palabras) > 4:
        return None
    if palabras[0] in {"1", "si", "sí"}:
        return "si"
    if palabras[0] in {"2", "no"}:
        return "no"
    return None


def responder_confirmacion(bot, pendiente) -> str | None:
    """Respuesta del empleado a lo que se leyó de su certificado. None: no era una respuesta."""
    texto = (pendiente.texto or "").strip()
    if not hasattr(bot, "confirmacion_pendiente") or _con_archivo(pendiente) or not texto:
        return None
    estado = bot.confirmacion_pendiente(pendiente.telefono)
    if estado == "esperando":
        respuesta = _si_o_no(texto)
        nuevo = bot.responder_certificado(pendiente.telefono, respuesta) if respuesta else None
        return {"confirmado": CONFIRMADO, "corrigiendo": PEDIR_CORRECCION}.get(nuevo or "")
    if estado == "corrigiendo":
        nuevo = bot.responder_certificado(pendiente.telefono, "correccion", texto)
        return CORRECCION_RECIBIDA if nuevo == "no_coincide" else None
    return None


def derivar_personal(bot, salida, destino: str, pendiente) -> tuple[str, bool]:
    """(texto, registró algo) de los caminos de siempre: RRHH o el mensaje para el Encargado."""
    if destino in {"certificado", "epp"} and hasattr(bot, "registrar_rrhh"):
        return registrar_rrhh(bot, salida, pendiente, destino), True
    if destino == "mantenimiento" and hasattr(bot, "registrar_mantenimiento"):
        return registrar_mantenimiento(bot, salida, pendiente), True
    return PEDIR_PALABRA, False


def respuesta_personal(bot, salida, pendiente, persona) -> tuple[str, bool, list[str]]:
    """(texto, registró algo, botones). Lo que se registró no se reintenta: quedaría dos veces."""
    confirmacion = responder_confirmacion(bot, pendiente)
    if confirmacion is not None:
        return confirmacion, True, []
    lectura = atender_lectura(bot, pendiente, persona)
    if lectura is not None:
        return lectura, True, []
    if getattr(persona, "mantenimiento", False) and hasattr(bot, "registrar_trabajo"):
        # Personal de Mantenimiento: el trabajo hecho por WhatsApp (infra/047).
        contestacion = trabajo.atender(bot, salida, pendiente,
                                       lambda destino, mensaje: derivar_personal(bot, salida, destino, mensaje))
        if contestacion is not None:
            return contestacion.texto, contestacion.registro, contestacion.opciones
    destino = destino_personal(pendiente)
    if destino in {"certificado", "epp", "mantenimiento"}:
        texto, registro = derivar_personal(bot, salida, destino, pendiente)
        return texto, registro, []
    if destino == "sin_palabra":
        return PEDIR_PALABRA, False, []
    if destino == "audio":
        return AUDIO_SOLO_TEXTO, False, []
    return saludo_personal(persona), False, []


# --- «Leído» de un aviso de la cartelera (infra/056) ---------------------------------------

_DATO_LECTURA = re.compile(r"lc:(\d{1,18})")
_LEIDO = {"leido", "lei", "ya lo lei", "lo lei", "visto", "leido gracias"}
LECTURA_CONFIRMADA = "Gracias, quedó registrado que leíste el aviso «{titulo}»."
LECTURA_YA_ESTABA = "Ya estaba registrado que leíste el aviso «{titulo}». Gracias."
LECTURA_VENCIDA = "El aviso «{titulo}» ya no está vigente."
SIN_AVISOS_PENDIENTES = "No tenés avisos de la cartelera pendientes de confirmar."


def respuesta_lectura(texto: str | None) -> tuple[bool, int | None] | None:
    """(es un «1» suelto, número del mensaje) si el texto confirma la lectura de un aviso. El botón
    de la plantilla trae el número del mensaje; escrito a mano (o el botón del texto que sale
    cuando Meta todavía no aprobó la plantilla) confirma el último aviso sin leer."""
    crudo = (texto or "").strip()
    dato = _DATO_LECTURA.fullmatch(crudo)
    if dato:
        return False, int(dato.group(1))
    if crudo == "1":
        return True, None
    limpio = " ".join(re.sub(r"[^\w ]+", " ", crudo.removeprefix("op:").casefold()).split())
    limpio = limpio.replace("í", "i")
    return (False, None) if limpio in _LEIDO else None


def atender_lectura(bot, pendiente, persona) -> str | None:
    """Texto para contestar si el mensaje confirma la lectura de un aviso; None si no era eso. Un
    «1» suelto sólo cuenta si hay un aviso sin leer y no hay una pregunta de Mantenimiento abierta."""
    if not hasattr(bot, "confirmar_lectura_cartelera") or _con_archivo(pendiente):
        return None
    respuesta = respuesta_lectura(pendiente.texto)
    if respuesta is None:
        return None
    suelto, aviso = respuesta
    if suelto and getattr(persona, "mantenimiento", False) and hasattr(bot, "pregunta_mantenimiento") \
            and bot.pregunta_mantenimiento(pendiente.telefono):
        return None
    try:
        resultado = bot.confirmar_lectura_cartelera(pendiente.telefono, aviso)
    except psycopg.errors.UndefinedFunction:  # base sin infra/056: sigue el camino de siempre
        return None
    if resultado is None:
        return None if suelto else SIN_AVISOS_PENDIENTES
    plantilla = {"leido": LECTURA_CONFIRMADA, "ya_leido": LECTURA_YA_ESTABA}.get(resultado["estado"], LECTURA_VENCIDA)
    return plantilla.format(titulo=resultado["titulo"])


def registrar_mantenimiento(bot, salida, pendiente) -> str:
    """Foto y texto del personal: quedan para el Encargado de Mantenimiento en Gestión."""
    foto, tipo, aviso = None, None, ""
    media_id = getattr(pendiente, "media_id", None)
    if media_id:
        try:
            contenido, tipo_recibido = salida.descargar_media(media_id)
            if tipo_recibido in TIPOS_FOTO and 1000 <= len(contenido) <= 3_000_000:
                foto, tipo = contenido, tipo_recibido
            else:
                aviso = "\nLa foto no se pudo guardar (formato o tamaño): mandala de nuevo."
        except (ErrorChattigo, transporte.ErrorTransporte, AttributeError, OSError) as exc:
            log.warning("no se pudo bajar la foto de %s: %s", pendiente.id, exc)
            aviso = "\nLa foto no se pudo bajar: mandala de nuevo."
    texto = (pendiente.texto or "").strip()
    if not foto and not texto:
        return AYUDA_MANTENIMIENTO + aviso
    try:
        numero = bot.registrar_mantenimiento(pendiente.telefono, texto, foto, tipo)
    except ValueError as exc:
        return f"No se pudo registrar: {exc}."
    return f"Listo, quedó registrado para Mantenimiento (N.º {numero}). El Encargado lo revisa en Gestión.{aviso}"


def _max_respuestas_hora() -> int:
    valor = int(os.environ.get("BOT_MAX_RESPUESTAS_HORA", "20"))
    if valor < 1:
        raise RuntimeError("BOT_MAX_RESPUESTAS_HORA debe ser mayor que cero")
    return valor


def _parar(*_: object) -> None:
    global _seguir
    _seguir = False


def procesar_una_vez(bot: RepositorioBot, consultas, salida, maximo_hora: int = 20) -> int:
    pendientes = bot.tomar()
    hoy = transporte.fecha_hoy()
    # Conserva el contrato anterior durante despliegues escalonados y para los
    # adaptadores que todavía exponen ``productores`` en vez de sesiones.
    if not hasattr(bot, "cuentas"):
        return _procesar_legacy(bot, consultas, salida, pendientes, hoy, maximo_hora)
    base_archivos = os.environ.get("BOT_PUBLIC_BASE_URL", "").strip()
    if not base_archivos.startswith("https://"):
        raise RuntimeError("BOT_PUBLIC_BASE_URL tiene que ser HTTPS")
    bot.limpiar_archivos()
    for pendiente in pendientes:
        if bot.respuestas_ultima_hora(pendiente.telefono) >= maximo_hora:
            bot.cerrar(pendiente.id, "ignorado", error="tope de respuestas por hora")
            continue
        # El personal de la empresa no entra al menú de productores (un celular es de uno o
        # de otro, nunca de los dos: infra/034).
        persona = bot.personal(pendiente.telefono) if hasattr(bot, "personal") else None
        if persona is not None:
            try:
                texto, registro, opciones = respuesta_personal(bot, salida, pendiente, persona)
            except (psycopg.Error, OSError) as exc:  # no quedó nada registrado: se puede reintentar
                bot.reintentar(pendiente.id, str(exc), MAX_INTENTOS)
                log.warning("no se pudo registrar el mensaje del personal (intento %s): %s",
                            pendiente.intentos + 1, exc)
                continue
            try:
                texto, wamid = enviar_con_opciones(salida, pendiente.telefono, texto, opciones)
            except (ErrorChattigo, transporte.ErrorTransporte, psycopg.Error, RuntimeError,
                    ValueError, OSError) as exc:
                if registro:
                    # Ya quedó registrado: reintentar lo registraría dos veces. Se cierra sin respuesta.
                    bot.cerrar(pendiente.id, "error", respuesta=texto, error=f"registrado; falló la respuesta: {exc}")
                else:
                    bot.reintentar(pendiente.id, str(exc), MAX_INTENTOS)
                log.warning("envío falló (intento %s): %s", pendiente.intentos + 1, exc)
                continue
            bot.cerrar(pendiente.id, "respondido", respuesta=texto, wamid_salida=wamid)
            continue
        if not _con_archivo(pendiente) and atender_confirmacion(bot, salida, pendiente):
            continue
        if not _con_archivo(pendiente) and atender_invitacion(bot, salida, pendiente):
            continue
        # Postulantes de Selección: «Confirmo» / «Necesito otro horario» / BAJA (infra/061).
        if atender_seleccion(bot, salida, pendiente):
            continue
        cuentas = bot.cuentas(pendiente.telefono)
        # Un número sin alta puede estar vinculado a una cuenta por cuenta, CUIT o patente.
        vinculada = bot.vinculo(pendiente.telefono) if not cuentas and hasattr(bot, "vinculo") else None
        if not cuentas and _con_archivo(pendiente) and hasattr(bot, "registrar_cv"):
            # Ni productor ni personal: el archivo es un CV para Selección (infra/042).
            try:
                texto = registrar_cv(bot, salida, pendiente)
            except (psycopg.Error, OSError) as exc:  # no quedó nada registrado: se puede reintentar
                bot.reintentar(pendiente.id, str(exc), MAX_INTENTOS)
                log.warning("no se pudo registrar el CV (intento %s): %s", pendiente.intentos + 1, exc)
                continue
            try:
                wamid = salida.enviar_texto(pendiente.telefono, texto)
            except (ErrorChattigo, transporte.ErrorTransporte, psycopg.Error, RuntimeError,
                    ValueError, OSError) as exc:
                # Ya quedó registrado: reintentar lo registraría dos veces.
                bot.cerrar(pendiente.id, "error", respuesta=texto, error=f"registrado; falló la respuesta: {exc}")
                continue
            bot.cerrar(pendiente.id, "respondido", respuesta=texto, wamid_salida=wamid)
            continue
        abierta = vinculada is not None
        if abierta:
            # Sólo consulta: estadísticas, informe y comprobantes (nada de turnos ni contactos).
            cuentas, permisos = [vinculada], {"ver_informes"}
        else:
            permisos = bot.permisos(pendiente.telefono) if cuentas else set()
        estado, caducada = bot.estado_y_caducidad(pendiente.telefono)
        # Quien todavía se está identificando no pierde lo que escribió porque pasó un rato.
        caducada = caducada and bool(cuentas)
        try:
            identificar, candidatas = None, []
            if not cuentas and hasattr(bot, "identificador"):
                identificar = bot.identificador(pendiente.telefono)
                candidatas = bot.cuentas_por_cuit(estado.candidatas) if estado.candidatas else []
            # El pedido de turno lee y reserva en la base desde el diálogo: si la base
            # falla a mitad de camino, el mensaje se reintenta como cualquier envío.
            respuesta = responder(
                "hola" if caducada else pendiente.texto,
                cuentas,
                estado,
                hoy,
                puede_ver_informes="ver_informes" in permisos,
                puede_administrar="administrar_contactos" in permisos,
                puede_pedir_turnos="pedir_turnos" in permisos,
                turnos=(bot.turnos(pendiente.telefono)
                        if hasattr(bot, "turnos") and cuentas and not abierta else None),
                # Los turnos van siempre con la fecha real, aunque haya BOT_FECHA_SIMULADA.
                hoy_turnos=datetime.now(ZONA).date(),
                sesion_abierta=abierta,
                identificar=identificar,
                candidatas=candidatas,
                contactos=(bot.contactos(pendiente.telefono)
                           if hasattr(bot, "contactos") and cuentas and not abierta else None),
            )
            if caducada:
                respuesta.texto = f"{CADUCADO}\n\n{respuesta.texto}"
        except Exception as exc:  # noqa: BLE001 - un mensaje con problemas no frena a los demás
            bot.reintentar(pendiente.id, str(exc), MAX_INTENTOS)
            log.warning("diálogo falló (intento %s): %s", pendiente.intentos + 1, exc)
            continue
        # A partir de acá el diálogo ya pudo haber reservado un turno: nunca se reintenta el
        # mensaje (eso lo reservaría de nuevo). Si no se guarda la sesión, se sigue igual.
        try:
            bot.guardar_estado(pendiente.telefono, respuesta.estado)
        except (psycopg.Error, OSError) as exc:
            log.warning("no se pudo guardar la sesión de %s: %s", pendiente.id, exc)
        try:
            texto, wamid = ejecutar(bot, consultas, salida, pendiente.telefono, respuesta,
                                    base_archivos, abierta)
        except (
            ErrorChattigo,
            transporte.ErrorTransporte,
            psycopg.Error,
            RuntimeError,
            ValueError,
            OSError,
        ) as exc:
            bot.reintentar(pendiente.id, str(exc), MAX_INTENTOS)
            log.warning("envío falló (intento %s): %s", pendiente.intentos + 1, exc)
            continue
        bot.cerrar(pendiente.id, "respondido", respuesta=texto, wamid_salida=wamid)
    return (len(pendientes) + enviar_avisos(bot, salida) + enviar_avisos_personal(bot, salida)
            + enviar_comprobantes_automaticos(bot, salida, base_archivos))


# --- «Confirmo» / «No puedo» después de la lluvia o del cierre de la orgánica (infra/051) ----

_DATO_CONFIRMACION = re.compile(r"cf:(\d{1,18}):(si|no)")
_CONFIRMA = {"confirmo", "confirmar", "si confirmo", "confirmado"}
_NO_PUEDE = {"no puedo", "no puedo ir", "no voy a poder", "no podemos"}


def respuesta_confirmacion(texto: str | None) -> tuple[int | None, bool] | None:
    """(confirmación, confirma) si el mensaje es la respuesta a un aviso con «Confirmo» / «No puedo».
    El botón de la plantilla trae a qué aviso responde; escrito a mano (o con los botones que salen
    cuando Meta todavía no aprobó la plantilla) responde al último aviso sin contestar."""
    crudo = (texto or "").strip()
    dato = _DATO_CONFIRMACION.fullmatch(crudo)
    if dato:
        return int(dato.group(1)), dato.group(2) == "si"
    limpio = " ".join(re.sub(r"[^\w ]+", " ", crudo.removeprefix("op:").casefold()).split())
    limpio = limpio.replace("í", "i")
    if limpio in _CONFIRMA:
        return None, True
    if limpio in _NO_PUEDE:
        return None, False
    return None


def texto_confirmacion(resultado: dict) -> str:
    estado, motivo = resultado.get("estado"), resultado.get("motivo")
    if estado == "confirmado":
        if motivo == "cierre_organica":
            return "¡Gracias! Quedó anotado: tu uva se recibe como convencional, en los mismos días."
        detalle = (resultado.get("detalle") or "").strip()
        return f"¡Gracias! Quedó confirmado. {detalle}.\nLo ves en «Mis turnos»." if detalle else (
            "¡Gracias! Quedó confirmado. Lo ves en «Mis turnos».")
    if estado == "no_puede":
        if motivo == "cierre_organica":
            return "Listo, le avisamos a la bodega que no estás de acuerdo. Te van a escribir."
        return "Listo, le avisamos a la bodega que no podés. Te van a escribir para darte otro día."
    return "Ese aviso ya no está vigente. Escribí «hola» para ver el menú."


def atender_confirmacion(bot, salida, pendiente) -> bool:
    """Si el mensaje contesta un aviso con «Confirmo» / «No puedo», lo anota. True si lo atendió."""
    if not hasattr(bot, "confirmaciones_pendientes"):
        return False
    respuesta = respuesta_confirmacion(pendiente.texto)
    if respuesta is None:
        return False
    confirmacion, confirma = respuesta
    try:
        if confirmacion is None:
            pendientes = bot.confirmaciones_pendientes(pendiente.telefono)
            if not pendientes:
                return False  # «confirmo» sin aviso pendiente: sigue el diálogo de siempre
            confirmacion = pendientes[0]["id"]
        resultado = bot.responder_confirmacion(pendiente.telefono, confirmacion, confirma)
    except (psycopg.Error, ValueError, OSError) as exc:
        bot.reintentar(pendiente.id, str(exc), MAX_INTENTOS)
        log.warning("confirmación (intento %s): %s", pendiente.intentos + 1, exc.__class__.__name__)
        return True
    texto = texto_confirmacion(resultado)
    try:
        wamid = salida.enviar_texto(pendiente.telefono, texto)
    except (ErrorChattigo, transporte.ErrorTransporte, RuntimeError, ValueError, OSError) as exc:
        # Ya quedó anotado: reintentar lo contestaría dos veces. Se cierra sin respuesta.
        bot.cerrar(pendiente.id, "error", respuesta=texto, error=f"registrado; falló la respuesta: {exc}")
        return True
    bot.cerrar(pendiente.id, "respondido", respuesta=texto, wamid_salida=wamid)
    return True


def enviar_confirmacion(salida, aviso: dict, plantilla, valores: list[str]) -> tuple[str, str | None]:
    """(wamid, nota). Plantilla con los botones «Confirmo» / «No puedo», cada uno con el número del
    aviso. Si Meta no acepta la plantilla, sale el texto con los mismos dos botones (dentro de 24 h)."""
    datos = [f"cf:{aviso['confirmacion_id']}:si", f"cf:{aviso['confirmacion_id']}:no"]
    try:
        return salida.enviar_plantilla(aviso["telefono"], plantilla.nombre, plantilla.idioma, valores,
                                       respuestas=datos), None
    except ErrorChattigo as exc:
        codigo = getattr(exc, "codigo", None)
        log.warning("plantilla %s no salió (%s): sale como texto con botones", plantilla.nombre, codigo)
        _, wamid = enviar_con_opciones(salida, aviso["telefono"], aviso["texto"], [CONFIRMO, NO_PUEDO])
        return wamid, f"plantilla {plantilla.nombre} rechazada ({codigo}); salió como texto"


# --- «Mis contactos»: la respuesta de quien fue invitado (infra/050) -----------------------

def atender_invitacion(bot, salida, pendiente) -> bool:
    """Si este celular tiene una invitación sin contestar, el mensaje es la respuesta (o se le
    pregunta). True si lo atendió (el mensaje queda cerrado)."""
    if not hasattr(bot, "invitaciones"):
        return False
    try:
        invitaciones = bot.invitaciones(pendiente.telefono)
    except psycopg.Error as exc:  # no frena el resto del bot
        log.warning("no se pudieron leer las invitaciones: %s", exc.__class__.__name__)
        return False
    if not invitaciones:
        return False
    invitacion = invitaciones[0]
    acepta = respuesta_invitacion(pendiente.texto)
    try:
        if acepta is None:
            respuesta = pregunta_invitacion(invitacion.productor)
            texto, wamid = enviar_respuesta(salida, pendiente.telefono, respuesta)
            bot.cerrar(pendiente.id, "respondido", respuesta=texto, wamid_salida=wamid)
            return True
        estado, invito = bot.responder_invitacion(pendiente.telefono, invitacion.id, acepta)
    except (psycopg.Error, ValueError, OSError) as exc:
        bot.reintentar(pendiente.id, str(exc), MAX_INTENTOS)
        log.warning("invitación (intento %s): %s", pendiente.intentos + 1, exc)
        return True
    except (ErrorChattigo, transporte.ErrorTransporte, RuntimeError) as exc:
        bot.reintentar(pendiente.id, str(exc), MAX_INTENTOS)
        return True
    nombre = invitacion.productor.strip().rstrip(".")
    if estado == "aceptada":
        texto = (f"¡Listo! Quedaste como contacto de {nombre}. Te van a llegar los avisos de turnos y los "
                 "comprobantes de descarga. Escribí «hola» para ver el menú.")
        aviso_admin = f"El celular {mostrar_celular(pendiente.telefono)} aceptó: ya es contacto de {nombre}."
    elif estado == "rechazada":
        texto = "Listo, no te agregamos. Si fue un error, pedile que te invite de nuevo."
        aviso_admin = f"El celular {mostrar_celular(pendiente.telefono)} no aceptó ser contacto de {nombre}."
    else:
        texto, aviso_admin = "Esa invitación ya no está vigente. Pedile que te invite de nuevo.", None
    try:
        wamid = salida.enviar_texto(pendiente.telefono, texto)
    except (ErrorChattigo, transporte.ErrorTransporte, RuntimeError, ValueError, OSError) as exc:
        # Ya quedó registrado: reintentar lo contestaría dos veces. Se cierra sin respuesta.
        bot.cerrar(pendiente.id, "error", respuesta=texto, error=f"registrado; falló la respuesta: {exc}")
        return True
    bot.cerrar(pendiente.id, "respondido", respuesta=texto, wamid_salida=wamid)
    if aviso_admin and invito:
        try:  # quien invitó suele estar dentro de las 24 h; si no le llega, igual lo ve en el menú
            salida.enviar_texto(invito, aviso_admin)
        except (ErrorChattigo, transporte.ErrorTransporte, RuntimeError, ValueError, OSError) as exc:
            log.warning("no se pudo avisar a quien invitó: %s", exc)
    return True


def invitar(salida, telefono: str, productor: str) -> None:
    """Mensaje al celular invitado. Si no sale, quien invitó ya sabe que puede pedirle que escriba."""
    texto = INVITACION_CONTACTO.texto([productor.strip().rstrip(".")])
    try:
        _, nota = enviar_aviso(salida, telefono, texto, INVITACION_CONTACTO.nombre,
                               [productor.strip().rstrip(".")])
        if nota:
            log.info("invitación: %s", nota)
    except (ErrorChattigo, transporte.ErrorTransporte, RuntimeError, ValueError, OSError) as exc:
        log.warning("no salió la invitación: %s", exc)


# --- Comprobante DDJJ automático (infra/050) -------------------------------------------------

def comprobante_automatico_activo() -> bool:
    return os.environ.get("BOT_COMPROBANTE_AUTOMATICO", "1").strip() != "0"


def _fecha_corta(fecha) -> str:
    return f"{fecha:%d/%m/%Y}" if fecha else ""


def enviar_documento_aviso(salida, telefono: str, url: str, nombre: str, texto: str,
                           parametros: list[str]) -> tuple[str, str | None]:
    """(wamid, nota). Por Meta, la plantilla comprobante_descarga con el PDF arriba; si Meta no
    la acepta (todavía no está aprobada) sale el PDF con su texto, que llega dentro de las 24 h."""
    armada = armar(COMPROBANTE_DESCARGA.nombre, parametros) if hasattr(salida, "enviar_plantilla") else None
    if armada is not None:
        plantilla, valores = armada
        try:
            return salida.enviar_plantilla(telefono, plantilla.nombre, plantilla.idioma, valores,
                                           documento=(url, nombre)), None
        except ErrorChattigo as exc:
            codigo = getattr(exc, "codigo", None)
            log.warning("plantilla %s no salió (%s): sale el PDF solo", plantilla.nombre, codigo)
            nota = f"plantilla {plantilla.nombre} rechazada ({codigo}); salió el PDF solo"
            return salida.enviar_documento(telefono, url, nombre, texto), nota
    return salida.enviar_documento(telefono, url, nombre, texto), None


def _brix(bot, sede: str, ciu: str) -> float | None:
    """°Brix de báscula de esa descarga (infra/052). Sin el dato, el comprobante sale igual."""
    if not hasattr(bot, "brix"):
        return None
    try:
        return bot.brix(sede, ciu)
    except psycopg.Error as exc:
        log.warning("no se pudo leer el °Brix de %s/%s: %s", sede, ciu, exc.__class__.__name__)
        return None


def enviar_comprobantes_automaticos(bot, salida, base_archivos: str) -> int:
    """Cuando aparece una descarga nueva, el comprobante le llega solo a cada celular del productor
    con «ver informes», una vez por CIU (la base lo anota y no lo repite). Devuelve cuántos salieron."""
    if not comprobante_automatico_activo() or not hasattr(bot, "tomar_comprobantes"):
        return 0
    try:
        filas = bot.tomar_comprobantes()
    except psycopg.Error as exc:  # base sin infra/050 todavía: no frena las respuestas
        log.warning("no se pudieron leer los comprobantes: %s", exc.__class__.__name__)
        return 0
    enviados = 0
    for fila in filas:
        wamid, nota, error = None, None, None
        try:
            comprobante = Comprobante(
                ciu=fila["ciu"], fecha=fila["fecha"], sede=fila["sede"] or "", cuenta=fila["codigo"],
                titular=fila["titular"], variedad=fila["variedad"], neto=fila["neto"],
                azucar=float(fila["azucar"]) if fila["azucar"] is not None else None,
                brix=_brix(bot, fila["sede"], fila["ciu"]),
            )
            nombre = nombre_comprobante(comprobante)
            archivo = preparar(generar_comprobante(comprobante), "pdf", nombre, datetime.now(UTC))
            bot.guardar_archivo(archivo, fila["telefono"])
            bodega = NOMBRE_SEDE.get(fila["sede"], (fila["sede"] or "").replace("-", " ").title())
            texto = (f"DDJJ – Comprobante de Ingreso de Uva\nCIU {comprobante.ciu} · {bodega} · "
                     f"{formatear_kg(comprobante.neto)}")
            parametros = [comprobante.titular.strip().rstrip(".") or comprobante.cuenta, comprobante.ciu.lstrip("0") or "0",
                          _fecha_corta(comprobante.fecha), bodega, formatear_kg(comprobante.neto)]
            wamid, nota = enviar_documento_aviso(salida, fila["telefono"], archivo.url(base_archivos), nombre,
                                                 texto, parametros)
            enviados += 1
        except (ErrorChattigo, transporte.ErrorTransporte, psycopg.Error, RuntimeError, ValueError,
                OSError) as exc:
            error = str(exc) or exc.__class__.__name__
            log.warning("comprobante %s/%s no salió: %s", fila["sede"], fila["ciu"], error)
        try:
            bot.marcar_comprobante(fila["sede"], fila["ciu"], fila["telefono"], wamid, error, nota)
        except psycopg.Error as exc:
            log.warning("no se pudo marcar el comprobante %s/%s: %s", fila["sede"], fila["ciu"],
                        exc.__class__.__name__)
        if error is None:
            try:
                _registrar(bot, fila["clientecuit"], "whatsapp:comprobante_automatico", 1, None)
            except psycopg.Error:
                pass
    return enviados


def enviar_con_opciones(salida, telefono: str, texto: str, opciones: list[str] | None) -> tuple[str, str]:
    """(texto que queda en la cola, wamid). Por Meta, las opciones van como botones; en el
    simulador y por Chattigo, numeradas en el texto."""
    if not opciones:
        return texto, salida.enviar_texto(telefono, texto)
    numerado = texto + "\n\n" + "\n".join(f"{i} — {o}" for i, o in enumerate(opciones, start=1))
    if hasattr(salida, "enviar_opciones"):
        return numerado, salida.enviar_opciones(telefono, texto, list(opciones))
    return numerado, salida.enviar_texto(telefono, numerado)


def enviar_respuesta(salida, telefono: str, respuesta) -> tuple[str, str]:
    """(texto que queda en la cola, wamid). Por Meta, las opciones van como botones o lista;
    en el simulador y por Chattigo, como texto numerado (el diálogo entiende las dos)."""
    texto = respuesta.con_botones()
    if respuesta.opciones and hasattr(salida, "enviar_opciones"):
        return texto, salida.enviar_opciones(telefono, respuesta.texto, respuesta.opciones, respuesta.desde)
    return texto, salida.enviar_texto(telefono, texto)


def _registrar(bot, clientecuit: str, recurso: str, filas: int, telefono: str | None) -> None:
    """Las consultas de un número vinculado sin alta quedan en la bitácora con el teléfono."""
    if telefono is None:
        bot.registrar_consulta(clientecuit, recurso, filas)
    else:
        bot.registrar_consulta(clientecuit, recurso, filas, telefono)


def enviar_comprobante(bot, consultas, salida, telefono: str, cuenta, ciu: str | None, base_archivos: str,
                       telefono_bitacora: str | None, avisar_si_falta: bool = True) -> tuple[str | None, str | None]:
    """DDJJ – Comprobante de Ingreso de Uva de una descarga de la cuenta activa: la del CIU pedido
    o la última. (texto, wamid); (None, None) si no hay y no hace falta avisar."""
    comprobante = consultas.comprobante(cuenta.clientecuit, ciu, cuenta.titular, cuenta.codigo)
    if comprobante is None:
        if not avisar_si_falta:
            return None, None
        texto = (f"No encontré el comprobante N.º {ciu} en la cuenta {cuenta.codigo}.\n"
                 "Revisá el número; sólo se ven las descargas de esta cuenta." if ciu
                 else f"Todavía no hay descargas en la cuenta {cuenta.codigo}.")
        return texto, salida.enviar_texto(telefono, texto)
    nombre = nombre_comprobante(comprobante)
    archivo = preparar(generar_comprobante(comprobante), "pdf", nombre, datetime.now(UTC))
    bot.guardar_archivo(archivo, telefono)
    texto = (f"DDJJ – Comprobante de Ingreso de Uva\nCIU {comprobante.ciu} · "
             f"{formatear_kg(comprobante.neto)}\nPara otro comprobante, escribí su número de CIU.")
    wamid = salida.enviar_documento(telefono, archivo.url(base_archivos), nombre, texto)
    _registrar(bot, cuenta.clientecuit, "whatsapp:comprobante", 1, telefono_bitacora)
    return texto, wamid


def ejecutar(bot, consultas, salida, telefono: str, respuesta, base_archivos: str,
             abierta: bool = False) -> tuple[str, str]:
    """Hace lo que pidió el diálogo y responde. (texto que queda en la cola, wamid)."""
    bitacora = telefono if abierta or respuesta.accion == VINCULAR else None
    if respuesta.accion == VINCULAR:
        # Como el bot anterior: al identificarse llega el comprobante de la última descarga.
        bot.vincular(telefono, respuesta.cuenta)
        _registrar(bot, respuesta.cuenta.clientecuit, "whatsapp:vincular", 1, telefono)
        if hasattr(consultas, "comprobante"):
            enviar_comprobante(bot, consultas, salida, telefono, respuesta.cuenta, None, base_archivos,
                               telefono, avisar_si_falta=False)
        return enviar_respuesta(salida, telefono, respuesta)
    if respuesta.accion == DESVINCULAR:
        bot.desvincular(telefono)
        return enviar_respuesta(salida, telefono, respuesta)
    if respuesta.accion == INVITAR and respuesta.invitado:
        invitar(salida, respuesta.invitado, respuesta.productor or "Un productor")
        return enviar_respuesta(salida, telefono, respuesta)
    if respuesta.accion == COMPROBANTE:
        texto, wamid = enviar_comprobante(bot, consultas, salida, telefono, respuesta.cuenta, respuesta.ciu,
                                          base_archivos, bitacora)
        return texto or "", wamid or ""
    if respuesta.accion not in {ESTADISTICAS, REPORTE}:
        return enviar_respuesta(salida, telefono, respuesta)
    entregas = consultas.entregas(
        respuesta.cuenta.clientecuit,
        respuesta.periodo.desde,
        respuesta.periodo.hasta,
    )
    if not entregas:
        texto = "No hay entregas en ese período."
        return texto, salida.enviar_texto(telefono, texto)
    resumen = resumir(entregas)
    ahora = datetime.now(UTC)
    if respuesta.accion == ESTADISTICAS:
        contenido = generar_grafico(
            resumen,
            respuesta.cuenta.titular,
            respuesta.cuenta.codigo,
            respuesta.periodo.etiqueta,
        )
        archivo = preparar(contenido, "png", "estadisticas.png", ahora)
        bot.guardar_archivo(archivo, telefono)
        texto = (
            f"Estadísticas de cosecha - {respuesta.periodo.etiqueta}\n"
            f"Total: {resumen.total_kg:,} kg"
        ).replace(",", ".")
        wamid = salida.enviar_imagen(telefono, archivo.url(base_archivos), texto)
    else:
        nombre = nombre_reporte(
            respuesta.cuenta.codigo,
            respuesta.periodo.desde,
            respuesta.periodo.hasta,
        )
        contenido = generar_reporte(
            entregas,
            resumen,
            respuesta.cuenta.titular,
            respuesta.cuenta.codigo,
            respuesta.periodo.etiqueta,
        )
        archivo = preparar(contenido, "pdf", nombre, ahora)
        bot.guardar_archivo(archivo, telefono)
        texto = (
            f"Detalle de cosecha - {respuesta.cuenta.titular.strip().rstrip('.')}\n"
            f"Total: {resumen.total_kg:,} kg ({resumen.entregas} entregas)"
        ).replace(",", ".")
        wamid = salida.enviar_documento(telefono, archivo.url(base_archivos), nombre, texto)
    _registrar(bot, respuesta.cuenta.clientecuit, f"whatsapp:{respuesta.accion}", len(entregas), bitacora)
    return texto, wamid


def enviar_avisos(bot, salida) -> int:
    """Avisos que dejó la bodega al asignar o postergar días (infra/038) y el de mosto virgen
    (infra/040). Desde infra/043 traen la plantilla de Meta y sus parámetros.

    Devuelve cuántos salieron: los que fallan esperan 10 minutos y no cuentan como trabajo
    hecho, así el ciclo principal no se queda girando sin pausa."""
    if not hasattr(bot, "tomar_avisos"):
        return 0

    def enviar(aviso: dict) -> tuple[str, str | None]:
        # Lluvia y cierre de la orgánica (infra/051): con los botones «Confirmo» / «No puedo».
        armada = armar(aviso.get("plantilla"), aviso.get("parametros"))
        if aviso.get("confirmacion_id") and armada and armada[0].respuestas:
            if hasattr(salida, "enviar_plantilla"):
                return enviar_confirmacion(salida, aviso, *armada)
            return enviar_con_opciones(salida, aviso["telefono"], aviso["texto"], [CONFIRMO, NO_PUEDO])[1], None
        return enviar_aviso(salida, aviso["telefono"], aviso["texto"], aviso.get("plantilla"), aviso.get("parametros"))

    return _enviar_cola(bot.tomar_avisos, bot.marcar_aviso, salida, lambda aviso: aviso["texto"],
                        lambda aviso: (aviso.get("plantilla"), aviso.get("parametros")), enviar)


def enviar_avisos_personal(bot, salida) -> int:
    """Mensajes al personal (infra/042 y 047): llegó el micro de su recorrido, lo que se leyó de su
    certificado para que lo confirme, lo que entendió Gestión del trabajo hecho (con botones) y el
    aviso de los lunes de Mantenimiento (con plantilla). Se manejan igual que los avisos de la
    bodega. Los que contestan lo que mandó el empleado (dentro de las 24 h) no llevan plantilla."""
    if not hasattr(bot, "tomar_avisos_personal"):
        return 0

    def texto(aviso: dict) -> str:
        return texto_aviso_micro(aviso["recorrido"]) if aviso["tipo"] == "micro" else aviso["texto"]

    def plantilla(aviso: dict) -> tuple[str | None, list | None]:
        if aviso["tipo"] == "micro":
            return LLEGADA_MICRO.nombre, [aviso["recorrido"]]
        if aviso["tipo"] == "semanal":
            return aviso.get("plantilla") or MANTENIMIENTO_SEMANAL.nombre, aviso.get("parametros")
        if aviso["tipo"] in {"clave", "ot"}:  # enlace de la clave (infra/048) y OT nueva (infra/054)
            return aviso.get("plantilla"), aviso.get("parametros")
        if aviso["tipo"] == "cartelera":  # aviso de la cartelera (infra/056)
            return aviso.get("plantilla") or AVISO_CARTELERA.nombre, aviso.get("parametros")
        if aviso["tipo"] == "seleccion":  # avisos a postulantes de Selección (infra/061)
            return aviso.get("plantilla"), aviso.get("parametros")
        return None, None

    def enviar(aviso: dict) -> tuple[str, str | None]:
        if aviso["tipo"] == "cartelera":
            return enviar_cartelera(salida, aviso)
        if aviso["tipo"] == "seleccion":
            return enviar_seleccion(salida, aviso)
        opciones = [str(o) for o in aviso.get("opciones") or [] if str(o).strip()]
        if opciones:
            return enviar_con_opciones(salida, aviso["telefono"], aviso["texto"], opciones[:10])[1], None
        return enviar_aviso(salida, aviso["telefono"], texto(aviso), *plantilla(aviso))

    return _enviar_cola(bot.tomar_avisos_personal, bot.marcar_aviso_personal, salida, texto, plantilla, enviar,
                        ocultar=_codigos_del_aviso)


def enviar_cartelera(salida, aviso: dict) -> tuple[str, str | None]:
    """(wamid, nota). Por Meta, la plantilla aviso_cartelera con el botón «Leído» (con el número de
    este mensaje) y el enlace personal. Si Meta no la acepta, sale el texto (con el enlace) y el
    botón «Leído»; en el simulador y por Chattigo, el texto solo (se contesta «Leído» o «1»)."""
    texto = aviso["texto"]
    armada = armar(AVISO_CARTELERA.nombre, aviso.get("parametros")) if hasattr(salida, "enviar_plantilla") else None
    if armada is None:
        if hasattr(salida, "enviar_opciones"):
            return enviar_con_opciones(salida, aviso["telefono"], texto, [LEIDO])[1], None
        return salida.enviar_texto(aviso["telefono"], texto), None
    plantilla, valores = armada
    try:
        return salida.enviar_plantilla(aviso["telefono"], plantilla.nombre, plantilla.idioma, valores[:-1],
                                       boton_url=valores[-1], respuestas=[f"lc:{aviso['id']}"]), None
    except ErrorChattigo as exc:
        codigo = getattr(exc, "codigo", None)
        log.warning("plantilla %s no salió (%s): sale como texto con el botón «Leído»", plantilla.nombre, codigo)
        _, wamid = enviar_con_opciones(salida, aviso["telefono"], texto, [LEIDO])
        return wamid, f"plantilla {plantilla.nombre} rechazada ({codigo}); salió como texto"


def enviar_seleccion(salida, aviso: dict) -> tuple[str, str | None]:
    """(wamid, nota). La citación y el recordatorio de una entrevista llevan «Confirmo» / «Necesito
    otro horario», cada botón con el número de este mensaje; los demás avisos salen como siempre.
    Si Meta no acepta la plantilla, sale el texto (con los mismos botones si corresponde)."""
    armada = armar(aviso.get("plantilla"), aviso.get("parametros")) if hasattr(salida, "enviar_plantilla") else None
    if armada is None or not armada[0].respuestas:
        if armada is None and aviso.get("plantilla") in _CON_RESPUESTA_SELECCION and hasattr(salida, "enviar_opciones"):
            return enviar_con_opciones(salida, aviso["telefono"], aviso["texto"], [CONFIRMO, OTRO_HORARIO])[1], None
        return enviar_aviso(salida, aviso["telefono"], aviso["texto"], aviso.get("plantilla"), aviso.get("parametros"))
    plantilla, valores = armada
    try:
        return salida.enviar_plantilla(aviso["telefono"], plantilla.nombre, plantilla.idioma, valores,
                                       respuestas=[f"se:{aviso['id']}:si", f"se:{aviso['id']}:otro"]), None
    except ErrorChattigo as exc:
        codigo = getattr(exc, "codigo", None)
        log.warning("plantilla %s no salió (%s): sale como texto con botones", plantilla.nombre, codigo)
        _, wamid = enviar_con_opciones(salida, aviso["telefono"], aviso["texto"], [CONFIRMO, OTRO_HORARIO])
        return wamid, f"plantilla {plantilla.nombre} rechazada ({codigo}); salió como texto"


_CON_RESPUESTA_SELECCION = {"seleccion_entrevista_citada", "seleccion_entrevista_recordatorio"}


# --- Respuestas de los postulantes de Selección (infra/061) ---------------------------------

_DATO_SELECCION = re.compile(r"se:(\d{1,18}):(si|otro)")
_OTRO_HORARIO = {"necesito otro horario", "otro horario", "no puedo ir", "no puedo", "cambiar horario"}
_BAJA = {"baja", "dar de baja", "no quiero recibir mas mensajes", "no quiero mas mensajes"}
SELECCION_CONFIRMADA = "¡Gracias! Quedó confirmada tu asistencia a la entrevista."
SELECCION_OTRO_HORARIO = "Listo, le avisamos a Recursos Humanos que necesitás otro horario. Te van a escribir."
SELECCION_BAJA = "Listo, no te vamos a mandar más mensajes de búsquedas de personal."


def respuesta_seleccion(texto: str | None) -> tuple[int | None, str] | None:
    """(número del mensaje, 'confirma' | 'otro_horario' | 'baja') o None si no es una respuesta."""
    crudo = (texto or "").strip()
    dato = _DATO_SELECCION.fullmatch(crudo)
    if dato:
        return int(dato.group(1)), "confirma" if dato.group(2) == "si" else "otro_horario"
    limpio = " ".join(re.sub(r"[^\w ]+", " ", crudo.removeprefix("op:").casefold()).split())
    limpio = limpio.replace("í", "i").replace("á", "a")
    if limpio in _BAJA:
        return None, "baja"
    if limpio in _CONFIRMA:
        return None, "confirma"
    if limpio in _OTRO_HORARIO:
        return None, "otro_horario"
    return None


def atender_seleccion(bot, salida, pendiente) -> bool:
    """Confirmo / Necesito otro horario / BAJA de un postulante. True si lo atendió (el mensaje queda
    cerrado); False si no era para Selección (sigue el camino de siempre)."""
    if not hasattr(bot, "responder_seleccion") or _con_archivo(pendiente):
        return False
    respuesta = respuesta_seleccion(pendiente.texto)
    if respuesta is None:
        return False
    aviso, tipo = respuesta
    try:
        if tipo == "baja":
            if not bot.baja_seleccion(pendiente.telefono):
                return False
            texto = SELECCION_BAJA
        else:
            if bot.responder_seleccion(pendiente.telefono, aviso, tipo) is None:
                return False
            texto = SELECCION_CONFIRMADA if tipo == "confirma" else SELECCION_OTRO_HORARIO
    except psycopg.errors.UndefinedFunction:  # base sin infra/061: sigue el camino de siempre
        return False
    except (psycopg.Error, OSError) as exc:
        bot.reintentar(pendiente.id, str(exc), MAX_INTENTOS)
        log.warning("respuesta de selección (intento %s): %s", pendiente.intentos + 1, exc.__class__.__name__)
        return True
    try:
        wamid = salida.enviar_texto(pendiente.telefono, texto)
    except (ErrorChattigo, transporte.ErrorTransporte, RuntimeError, ValueError, OSError) as exc:
        bot.cerrar(pendiente.id, "error", respuesta=texto, error=f"registrado; falló la respuesta: {exc}")
        return True
    bot.cerrar(pendiente.id, "respondido", respuesta=texto, wamid_salida=wamid)
    return True


def _codigos_del_aviso(aviso: dict) -> list[str]:
    """Lo que no puede ir a los registros ni a la cola: el código del enlace para elegir la clave,
    el del enlace personal de la cartelera y el del enlace de evaluación de Selección."""
    if aviso.get("tipo") not in {"clave", "cartelera"} and aviso.get("plantilla") != "seleccion_evaluacion_entrevista":
        return []
    parametros = aviso.get("parametros") or []
    return [str(parametros[-1])] if parametros and len(str(parametros[-1])) >= 20 else []


def _sin_codigos(texto: str, codigos: list[str]) -> str:
    for codigo in codigos:
        texto = texto.replace(codigo, "[código]")
    return texto


def enviar_aviso(salida, telefono: str, texto: str, nombre: str | None, parametros) -> tuple[str, str | None]:
    """(wamid, nota). Por Meta, con plantilla si el aviso la trae; si Meta no la acepta (todavía
    no está aprobada, por ejemplo) sale el texto y la nota lo deja anotado. En el simulador y por
    Chattigo, siempre el texto, como antes."""
    armada = armar(nombre, parametros) if hasattr(salida, "enviar_plantilla") else None
    if armada is None:
        return salida.enviar_texto(telefono, texto), None
    plantilla, valores = armada
    try:
        if plantilla.boton:  # el último parámetro es el final del enlace del botón
            return salida.enviar_plantilla(telefono, plantilla.nombre, plantilla.idioma, valores[:-1],
                                           boton_url=valores[-1]), None
        return salida.enviar_plantilla(telefono, plantilla.nombre, plantilla.idioma, valores), None
    except ErrorChattigo as exc:
        # Cualquier rechazo de la plantilla (no aprobada, parámetros, códigos que Meta cambie):
        # el aviso sale igual como texto, que llega si la persona escribió en las últimas 24 h.
        codigo = getattr(exc, "codigo", None)
        log.warning("plantilla %s no salió (%s): sale como texto", plantilla.nombre, codigo)
        nota = f"plantilla {plantilla.nombre} rechazada ({codigo}); salió como texto"
        return salida.enviar_texto(telefono, texto), nota


def _enviar_cola(tomar, marcar, salida, texto_de, plantilla_de, enviar_de=None, ocultar=None) -> int:
    try:
        avisos = tomar()
    except psycopg.Error as exc:  # base sin la migración todavía: no frena las respuestas
        log.warning("no se pudieron leer los avisos: %s", exc.__class__.__name__)
        return 0
    enviados = 0
    for aviso in avisos:
        nota = None
        try:
            if enviar_de is not None:
                wamid, nota = enviar_de(aviso)
            else:
                wamid, nota = enviar_aviso(salida, aviso["telefono"], texto_de(aviso), *plantilla_de(aviso))
            error = None
            enviados += 1
        except (ErrorChattigo, transporte.ErrorTransporte, RuntimeError, ValueError, OSError) as exc:
            # El error de Meta puede repetir lo que se mandó: el código del enlace no va al registro.
            wamid, error = None, _sin_codigos(str(exc), ocultar(aviso) if ocultar else [])
            log.warning("aviso %s no salió: %s", aviso["id"], error)
        # Si ya salió y no se puede anotar, se insiste: si no, se reenviaría al vencer la reserva.
        # Una falla sin anotar no hace falta reintentarla: igual espera la reserva.
        intentos = 3 if error is None else 1
        for intento in range(intentos):
            try:
                if nota:
                    marcar(aviso["id"], wamid, error, nota)
                else:
                    marcar(aviso["id"], wamid, error)
                break
            except psycopg.Error as exc:
                log.warning("no se pudo marcar el aviso %s (intento %s): %s",
                            aviso["id"], intento + 1, exc.__class__.__name__)
                if intento + 1 < intentos and _seguir:
                    time.sleep(0.5 * (intento + 1))
    return enviados


def _procesar_legacy(bot, consultas, salida, pendientes, hoy, maximo_hora: int) -> int:
    for pendiente in pendientes:
        if bot.respuestas_ultima_hora(pendiente.telefono) >= maximo_hora:
            bot.cerrar(pendiente.id, "ignorado", error="tope de respuestas por hora")
            continue
        productores = bot.productores(pendiente.telefono)
        texto = responder_legacy(pendiente.texto, productores, consultas, hoy)
        try:
            wamid = salida.enviar_texto(pendiente.telefono, texto)
        except (ErrorChattigo, transporte.ErrorTransporte) as exc:
            bot.reintentar(pendiente.id, str(exc), MAX_INTENTOS)
            continue
        bot.cerrar(pendiente.id, "respondido", respuesta=texto, wamid_salida=wamid)
        for clientecuit in productores:
            bot.registrar_consulta(
                clientecuit, f"whatsapp:{intencion_legacy(pendiente.texto)}", 0
            )
    return len(pendientes)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    signal.signal(signal.SIGTERM, _parar)
    signal.signal(signal.SIGINT, _parar)
    dsn = os.environ["BOT_DSN"]
    bot = RepositorioBot(dsn)
    consultas = RepositorioDescargasPg(dsn)
    salida = transporte.desde_entorno()
    transporte.fecha_hoy()
    log.info("transporte: %s", transporte.modo())
    maximo_hora = _max_respuestas_hora()
    while _seguir:
        try:
            if procesar_una_vez(bot, consultas, salida, maximo_hora) == 0:
                time.sleep(1.5)
        except Exception:
            log.exception("ciclo falló; se reintenta en 10 s")
            time.sleep(10)


if __name__ == "__main__":
    main()
