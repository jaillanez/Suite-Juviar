"""Reglas de la cartelera del personal: avisos, a quién le llegan, por dónde y qué se le manda.

Todo se guarda como diccionarios simples (como el padrón): un dato nuevo no rompe lo guardado antes.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import date

WHATSAPP, MAIL, SIN_CONTACTO = "whatsapp", "mail", "sin_contacto"

# Estado de cada persona de un aviso.
POR_ENVIAR = "por_enviar"  # todavía no salió (espera el tope por hora o el primer día del aviso)
EN_COLA = "en_cola"  # el WhatsApp está en la cola del bot
ENVIADO = "enviado"
ERROR = "error"
CANCELADO = "cancelado"  # el aviso se dio de baja antes de que saliera
ESTADOS = {POR_ENVIAR: "Por enviar", EN_COLA: "En la cola del WhatsApp", ENVIADO: "Enviado",
           ERROR: "No salió", CANCELADO: "No se mandó (aviso dado de baja)", SIN_CONTACTO: "Sin celular ni mail"}
CANALES = {WHATSAPP: "WhatsApp", MAIL: "Mail", SIN_CONTACTO: "Sin contacto"}

TIPOS_ADJUNTO = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
MINIMO_ADJUNTO = 100
MAXIMO_ADJUNTO_MB = 10  # lo más que acepta la base de la DMZ (infra/056)

PARAMETROS_POR_DEFECTO: dict[str, object] = {
    # Si la persona tiene celular y mail: por dónde le llega.
    "canal_preferido": WHATSAPP,
    # Cuántos avisos salen por hora como máximo (los demás esperan a la hora siguiente).
    "tope_whatsapp_hora": 200,
    "tope_mail_hora": 60,
    "adjunto_max_mb": 5,
    "remitente": "Recursos Humanos",
    # Vigencia que propone la pantalla al cargar un aviso: desde hoy y estos días más.
    "dias_vigencia": 7,
    # Página pública del enlace personal (la fila, en la DMZ).
    "url_enlace": "https://bot.juviar-enav.com.ar/cartelera",
}
LIMITES = {"tope_whatsapp_hora": (1, 2000), "tope_mail_hora": (1, 500), "adjunto_max_mb": (1, MAXIMO_ADJUNTO_MB),
           "dias_vigencia": (0, 365)}


def parametros_completos(guardado: Mapping[str, object] | None) -> dict[str, object]:
    guardado = guardado or {}
    return {clave: guardado.get(clave, defecto) for clave, defecto in PARAMETROS_POR_DEFECTO.items()} | {
        "actualizado_por": guardado.get("actualizado_por"), "actualizado_en": guardado.get("actualizado_en")}


def validar_parametros(datos: Mapping[str, object]) -> dict[str, object]:
    limpios: dict[str, object] = {}
    canal = str(datos.get("canal_preferido") or "")
    if canal not in {WHATSAPP, MAIL}:
        raise ValueError("Elegí por dónde va primero: WhatsApp o mail.")
    limpios["canal_preferido"] = canal
    for clave, (minimo, maximo) in LIMITES.items():
        try:
            valor = int(datos.get(clave))  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ValueError("Revisá los números de la cartelera.") from exc
        if not minimo <= valor <= maximo:
            raise ValueError(f"El valor tiene que estar entre {minimo} y {maximo}.")
        limpios[clave] = valor
    remitente = " ".join(str(datos.get("remitente") or "").split())
    if not 2 <= len(remitente) <= 60:
        raise ValueError("El nombre con el que firman los avisos tiene que tener entre 2 y 60 letras.")
    limpios["remitente"] = remitente
    url = str(datos.get("url_enlace") or "").strip().rstrip("/")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d{2,5})?(/[A-Za-z0-9._~/-]*)?", url) or len(url) > 200:
        raise ValueError("La dirección del enlace tiene que empezar con https://.")
    limpios["url_enlace"] = url
    return limpios


def tipo_real(contenido: bytes) -> str | None:
    """Tipo del adjunto por sus primeros bytes, no por el nombre ni por lo que diga el navegador."""
    if contenido.startswith(b"%PDF-"):
        return "application/pdf"
    if contenido.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if contenido[:4] == b"RIFF" and contenido[8:12] == b"WEBP":
        return "image/webp"
    return None


def validar_adjunto(nombre: str, contenido: bytes, maximo_mb: int) -> tuple[str, str]:
    """(nombre limpio, tipo). ValueError si no es un PDF o una imagen, o si es muy grande."""
    if len(contenido) > maximo_mb * 1024 * 1024:
        raise ValueError(f"El adjunto pesa más de {maximo_mb} MB. Achicalo o mandá un enlace en el texto.")
    tipo = tipo_real(contenido)
    if len(contenido) < MINIMO_ADJUNTO or tipo is None:
        raise ValueError("El adjunto tiene que ser un PDF o una imagen (JPG, PNG o WEBP).")
    base = re.sub(r"[^\w .()-]", "", unicodedata.normalize("NFC", nombre or ""), flags=re.UNICODE).strip()
    base = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", base)[:100] or "adjunto"
    return f"{base}.{TIPOS_ADJUNTO[tipo]}", tipo


def validar_aviso(titulo: str, texto: str, desde: date, hasta: date, hoy: date) -> tuple[str, str]:
    titulo = " ".join((titulo or "").split())
    texto = (texto or "").strip()
    if not 3 <= len(titulo) <= 120:
        raise ValueError("El título tiene que tener entre 3 y 120 letras.")
    if not 1 <= len(texto) <= 4000:
        raise ValueError("Escribí el texto del aviso (hasta 4000 letras).")
    if hasta < desde:
        raise ValueError("La vigencia termina antes de empezar.")
    if hasta < hoy:
        raise ValueError("La vigencia ya terminó: elegí una fecha de hoy en adelante.")
    if (hasta - desde).days > 366:
        raise ValueError("La vigencia no puede pasar de un año.")
    return titulo, texto


# --- A quién le llega ------------------------------------------------------------------------

def comparable(valor: object) -> str:
    """Sin tildes, en minúscula y con un espacio entre palabras (para comparar sectores y puestos)."""
    texto = unicodedata.normalize("NFKD", str(valor or "")).encode("ascii", "ignore").decode()
    return " ".join(texto.casefold().split())


def clave_persona(empresa: str, legajo: str) -> str:
    return f"{empresa}:{legajo}"


def validar_criterios(datos: Mapping[str, object]) -> dict[str, object]:
    def lista(clave: str, maximo: int = 200) -> list[str]:
        valores = datos.get(clave) or []
        if not isinstance(valores, list | tuple) or len(valores) > maximo:
            raise ValueError("Hay demasiados elementos elegidos.")
        return sorted({" ".join(str(v).split())[:120] for v in valores if str(v).strip()})

    criterios = {"todos": bool(datos.get("todos")), "empresas": lista("empresas"), "sectores": lista("sectores"),
                 "puestos": lista("puestos"), "personas": lista("personas", 2000)}
    if not criterios["todos"] and not any(criterios[c] for c in ("empresas", "sectores", "puestos", "personas")):
        raise ValueError("Elegí a quién le llega: todos, o por empresa, sector, puesto o personas sueltas.")
    for persona in criterios["personas"]:  # type: ignore[union-attr]
        if not re.fullmatch(r"[A-Z]{2,20}:[0-9A-Za-z-]{1,20}", persona):
            raise ValueError("Hay una persona elegida que no es válida.")
    return criterios


def elegir(personas: Iterable[Mapping[str, object]], criterios: Mapping[str, object]) -> list[dict[str, object]]:
    """Todos; o los que cumplen a la vez cada filtro que se usó (empresa, sector y puesto: dentro de
    cada uno vale cualquiera de los elegidos), más las personas sueltas."""
    empresas = {str(e).upper() for e in criterios.get("empresas") or []}  # type: ignore[union-attr]
    sectores = {comparable(s) for s in criterios.get("sectores") or []}  # type: ignore[union-attr]
    puestos = {comparable(p) for p in criterios.get("puestos") or []}  # type: ignore[union-attr]
    sueltas = set(criterios.get("personas") or [])  # type: ignore[arg-type]
    hay_filtro = bool(empresas or sectores or puestos)
    elegidas: dict[str, dict[str, object]] = {}
    for persona in personas:
        clave = clave_persona(str(persona["empresa"]), str(persona["legajo"]))
        por_filtro = hay_filtro and (not empresas or str(persona["empresa"]).upper() in empresas) \
            and (not sectores or comparable(persona.get("sector")) in sectores) \
            and (not puestos or comparable(persona.get("puesto")) in puestos)
        if criterios.get("todos") or por_filtro or clave in sueltas:
            elegidas[clave] = dict(persona)
    return sorted(elegidas.values(), key=lambda p: (str(p.get("nombre")), str(p["legajo"])))


def canal_para(preferido: str, telefono: str | None, correo: str | None) -> str:
    """WhatsApp a quien tiene celular registrado y mail a quien tiene mail y no celular (o al revés,
    si en Parámetros va primero el mail)."""
    orden = (WHATSAPP, MAIL) if preferido != MAIL else (MAIL, WHATSAPP)
    for canal in orden:
        if canal == WHATSAPP and telefono:
            return WHATSAPP
        if canal == MAIL and correo:
            return MAIL
    return SIN_CONTACTO


# --- Lo que se manda ---------------------------------------------------------------------------

def enlace(url_base: str, token: str) -> str:
    return f"{url_base.rstrip('/')}?t={token}"


def texto_whatsapp(remitente: str, titulo: str, texto: str, url: str, pide_confirmacion: bool) -> str:
    """Lo que sale si Meta todavía no aprobó la plantilla aviso_cartelera (o en el simulador)."""
    resumen = texto if len(texto) <= 700 else texto[:700].rsplit(" ", 1)[0] + "…"
    partes = [f"Aviso de {remitente}: {titulo}.", "", resumen, "", f"Aviso completo: {url}"]
    if pide_confirmacion:
        partes += ["", "Para confirmar que lo leíste, tocá «Leído» o respondé «Leído» (o 1)."]
    return "\n".join(partes)[:1500]


def parametros_whatsapp(remitente: str, titulo: str, token: str) -> list[str]:
    """[remitente, título, código]: el código es el final del enlace del botón «Ver aviso»."""
    return [remitente, titulo, token]


def asunto_mail(remitente: str, titulo: str) -> str:
    return f"Aviso de {remitente}: {titulo}"


def cuerpo_mail(nombre: str, remitente: str, titulo: str, texto: str, url: str, pide_confirmacion: bool,
                hasta: date, con_adjunto: bool) -> str:
    saludo = nombre.split(",")[-1].strip().split(" ")[0].title() if nombre else ""
    lineas = [f"Hola {saludo}," if saludo else "Hola,", "", f"{titulo}", "", texto, ""]
    if con_adjunto:
        lineas.append("El aviso tiene un archivo adjunto: lo ves en el enlace de abajo.")
    lineas.append(f"Aviso completo: {url}")
    if pide_confirmacion:
        lineas += ["", "Por favor, entrá al enlace y tocá «Ya lo leí» para confirmar que lo leíste."]
    lineas += ["", f"El enlace es personal y sirve hasta el {hasta:%d/%m/%Y}.", "", remitente]
    return "\n".join(lineas)


# --- Resumen y exportación ----------------------------------------------------------------------

def resumen(destinatarios: Iterable[Mapping[str, object]], pide_confirmacion: bool) -> dict[str, int | bool]:
    lista = list(destinatarios)
    con_contacto = [d for d in lista if d.get("canal") != SIN_CONTACTO]
    whatsapp = [d for d in con_contacto if d.get("canal") == WHATSAPP]
    leidos = sum(1 for d in con_contacto if d.get("leido_en"))
    return {
        "destinatarios": len(lista),
        "por_whatsapp": len(whatsapp),
        "por_mail": sum(1 for d in con_contacto if d.get("canal") == MAIL),
        "sin_contacto": len(lista) - len(con_contacto),
        "enviados": sum(1 for d in con_contacto if d.get("estado") == ENVIADO),
        "en_espera": sum(1 for d in con_contacto if d.get("estado") in {POR_ENVIAR, EN_COLA}),
        "errores": sum(1 for d in con_contacto if d.get("estado") == ERROR),
        # Sólo WhatsApp informa la entrega (y sólo por Meta).
        "entregados": sum(1 for d in whatsapp if d.get("entregado_en")),
        "leidos": leidos,
        "pendientes": len(con_contacto) - leidos if pide_confirmacion else 0,
    }


def celda_csv(valor: object) -> object:
    """Un texto que empieza con = + - @ se abriría como fórmula en Excel: se lo marca como texto."""
    if not isinstance(valor, str):
        return valor
    limpio = valor.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    if limpio.lstrip("  ﻿")[:1] in ("=", "+", "-", "@"):
        return "'" + limpio
    return limpio


def celular_oculto(telefono: str | None) -> str:
    return f"…{telefono[-4:]}" if telefono else ""
