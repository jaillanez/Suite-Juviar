"""Diálogo del bot. Función pura: no sabe de WhatsApp ni de bases.

Reproduce el recorrido que el productor ya conoce —cuenta, estadísticas o
reporte, período— y agrega la gestión de contactos y la oferta de uva de la temporada.
Guarda dónde quedó cada teléfono para que "Últimos 3 meses" se entienda después
de "Ver estadísticas".

Las ofertas y los turnos se leen y se guardan a través de ``Turnos`` (inyectado): el
diálogo no sabe de SQL. El bot no da días ni elige la planta: la bodega los asigna desde
Gestión. La oferta lleva el viñedo del censo; con el turno ya dado, el productor pide su número
de orden (su lugar en la fila, infra/052). Si llueve, el productor puede pedir que le corran
por lluvia los turnos que todavía no entraron: la base los pasa al próximo día con lugar
(infra/059).

Un número que la bodega no dio de alta puede consultar como en el bot anterior: escribe el
Número de CUENTA, el CUIT o la Patente del camión y queda vinculado a esa cuenta hasta que
escribe «Salir» (infra/044). Con ese vínculo ve estadísticas, el informe y los comprobantes;
ofrecer uva, turnos y contactos siguen siendo sólo para los números dados de alta. La búsqueda
pasa por ``Identificador`` (inyectado), que es quien cuenta los intentos.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Protocol
from uuid import UUID, uuid4, uuid5

from .contactos import (
    TAREA_ADMINISTRAR,
    ContactoRechazado,
    Contactos,
    ContactoVinculado,
    mostrar_celular,
    normalizar_celular,
    que_puede,
)
from .contactos import motivo_en_palabras as motivo_contacto
from .periodos import Periodo, cosecha_de, interpretar
from .turnos import (
    KG_MAX_OFERTA,
    KG_MIN_OFERTA,
    NOMBRE_SEDE,
    VARIEDADES_MOSTRADAS,
    Borrador,
    EstadoLluvia,
    OfertaRechazada,
    TurnoParaLluvia,
    Turnos,
    cuando_se_puede_correr,
    dia_corto,
    dia_largo,
    hora_y_dia,
    kilos_escritos,
    miles,
    motivo_en_palabras,
    texto_corridos,
    vinedo_escrito,
)

MENU, PERIODO, CUENTA = "menu", "periodo", "cuenta"
ESTADISTICAS, REPORTE, CONTACTOS = "estadisticas", "reporte", "contactos"
OFRECER_UVA, MIS_TURNOS, CAMBIAR_CUENTA = "ofrecer_uva", "mis_turnos", "cambiar_cuenta"
OFERTA_CUENTA, OFERTA_SEDE, OFERTA_VARIEDAD = "oferta_cuenta", "oferta_sede", "oferta_variedad"
OFERTA_KG, OFERTA_ORGANICA, OFERTA_CONFIRMAR = "oferta_kg", "oferta_organica", "oferta_confirmar"
# Fase 3 (infra/052). OFERTA_SEDE queda sólo para las sesiones de antes: la planta la elige la
# bodega. El turno elegido y el pedido del número viajan en Estado.pedido («turno:uuid») y los
# turnos mostrados, en Estado.candidatas.
OFERTA_VINEDO = "oferta_vinedo"
PEDIR_NUMERO, NUMERO_TURNO, NUMERO_CAMIONES = "pedir_numero", "numero_turno", "numero_camiones"
# Correr turnos por lluvia (infra/059). Los turnos mostrados viajan en Estado.candidatas; al
# confirmar, «cuit:turno» de cada elegido, y el pedido (uuid) en Estado.pedido.
CORRER_LLUVIA, LLUVIA_TURNO, LLUVIA_CONFIRMAR = "correr_lluvia", "lluvia_turno", "lluvia_confirmar"
TODOS_LOS_TURNOS, SI_CORRER, NO_CORRER = "Todos", "Sí, correr", "No"
LLUVIA_NO_HABILITADO = ("Ahora la bodega no está tomando pedidos por lluvia por acá. Si necesitás correr un "
                        "turno, llamá a la bodega.")
LLUVIA_CANCELADO = "Listo, no corrí ningún turno."
NO_SE_VINEDO = "No sé el número"
VINEDOS_MOSTRADOS = 9
CAMIONES_POR_NUMERO = 10
TAREA_TURNOS = "pedir_turnos"
COMPROBANTE, SALIR = "comprobante", "salir"
IDENTIFICAR, ELEGIR_VINCULO = "identificar", "elegir_vinculo"
VINCULAR, DESVINCULAR = "vincular", "desvincular"
# «Mis contactos» (infra/050). El celular en curso viaja en Estado.pedido y los que se pueden
# quitar, en Estado.candidatas (en ese orden se muestran).
CONTACTO_NUMERO, CONTACTO_CONFIRMAR = "contacto_numero", "contacto_confirmar"
CONTACTO_QUITAR, CONTACTO_QUITAR_CONFIRMAR = "contacto_quitar", "contacto_quitar_confirmar"
PASOS_CONTACTOS = {CONTACTOS, CONTACTO_NUMERO, CONTACTO_CONFIRMAR, CONTACTO_QUITAR, CONTACTO_QUITAR_CONFIRMAR}
INVITAR = "invitar"
AGREGAR_CELULAR, QUITAR_CELULAR, VOLVER = "Agregar un celular", "Quitar un celular", "Volver"
SOLO_ADMINISTRA = "Sólo quien administra los contactos puede agregarlos o quitarlos."

NO_REGISTRADO = (
    "Este número no está registrado para consultar entregas.\n"
    "Pedile a la bodega que lo dé de alta, o a alguien que ya esté registrado "
    "que te invite.\n"
    "Para postularte a un trabajo, mandá tu CV en PDF o una foto."
)
SIN_PERMISO_INFORMES = (
    "Este número puede ofrecer uva y ver sus turnos, pero no ver entregas.\n"
    "Si necesitás los informes, pedíselo a quien administra los contactos."
)
CADUCADO = "Pasó un rato desde tu última consulta. Empecemos de nuevo."
PEDIR_DATO = (
    "Para consultar tus descargas, escribí tu *Número de CUENTA*, *CUIT* o *Patente de camión*.\n"
    "Para postularte a un trabajo, mandá tu CV en PDF o una foto."
)
DESVINCULADA = (
    "Tu cuenta fue desvinculada. La próxima vez que escribas te vamos a pedir de nuevo "
    "el número de cuenta."
)
DEMASIADOS_INTENTOS = (
    "Hubo demasiados intentos sin encontrar la cuenta. Probá de nuevo en una hora, "
    "o pedile a la bodega que dé de alta este número."
)
CUIT_INVALIDO = "Ese CUIT no es válido: revisá los 11 números."
_DESCRIPCION_DATO = {"cuenta": "la cuenta", "cuit": "el CUIT", "patente": "la patente"}
MINUTOS_SESION = 30

_ETIQUETAS = {
    ESTADISTICAS: "Ver estadísticas",
    REPORTE: "Descargar reporte",
    COMPROBANTE: "Comprobante de descarga",
    OFRECER_UVA: "Ofrecer uva",
    MIS_TURNOS: "Mis turnos",
    PEDIR_NUMERO: "Pedir número de orden",
    CORRER_LLUVIA: "Correr turno por lluvia",
    CONTACTOS: "Mis contactos",
    CAMBIAR_CUENTA: "Cambiar de cuenta",
    SALIR: "Salir",
}
_SALUDOS = {"volver", "menu", "menú", "0", "hola", "buenas", "buen dia", "buenas tardes"}
ULTIMA_DESCARGA = "Última descarga"
_SI = {"si", "s", "dale", "ok", "confirmar", "confirmo"}
_NO = {"no", "n", "cancelar", "cancelo"}


@dataclass(frozen=True)
class Cuenta:
    clientecuit: str
    codigo: str
    titular: str
    tareas: frozenset[str] = frozenset()

    def como_opcion(self) -> str:
        return f"{self.titular.strip().rstrip('.')} ({self.codigo})"

    def como_opcion_vinculo(self) -> str:
        """Como en el bot anterior: «G03436 — ENAV S.A.»."""
        return f"{self.codigo} — {self.titular.strip().rstrip('.')}"


class IdentificacionBloqueada(Exception):
    """El teléfono pasó el tope de intentos sin resultado de la última hora."""


class Identificador(Protocol):
    def buscar(self, por: str, dato: str) -> list[Cuenta]: ...


@dataclass(frozen=True)
class Estado:
    paso: str = MENU
    cuenta: str | None = None      # clientecuit elegido
    pedido: str | None = None      # estadisticas | reporte
    turno: Borrador | None = None  # oferta de uva en curso
    candidatas: tuple[str, ...] = ()  # clientecuit entre los que elige quien no está dado de alta


@dataclass
class Respuesta:
    texto: str
    opciones: list[str] = field(default_factory=list)
    estado: Estado = field(default_factory=Estado)
    accion: str | None = None              # estadisticas | reporte | contactos
    periodo: Periodo | None = None
    cuenta: Cuenta | None = None
    ciu: str | None = None                 # comprobante pedido (None: el de la última descarga)
    desde: int = 0                         # «Ver más…» de una lista de Meta: desde qué opción
    invitado: str | None = None            # celular al que hay que mandarle la invitación
    productor: str | None = None           # nombre del productor para el mensaje al invitado

    def con_botones(self) -> str:
        if not self.opciones:
            return self.texto
        lineas = "\n".join(f"{i} — {o}" for i, o in enumerate(self.opciones, start=1))
        return f"{self.texto}\n\n{lineas}"


@dataclass(frozen=True)
class _Contexto:
    cuentas: list[Cuenta]
    cuentas_turno: list[Cuenta]
    informes: bool
    administrar: bool
    turnos: Turnos | None
    hoy_turnos: date
    abierta: bool = False  # vínculo por cuenta, CUIT o patente (sin alta de la bodega)
    contactos: Contactos | None = None

    def menu(self) -> list[str]:
        if self.abierta:
            return [ESTADISTICAS, REPORTE, COMPROBANTE, CAMBIAR_CUENTA, SALIR]
        claves = [ESTADISTICAS, REPORTE, COMPROBANTE] if self.informes else []
        if self.cuentas_turno:
            claves += [OFRECER_UVA, MIS_TURNOS]
            if hasattr(self.turnos, "turnos_para_numero"):
                claves.append(PEDIR_NUMERO)
            if hasattr(self.turnos, "turnos_lluvia"):
                claves.append(CORRER_LLUVIA)
        claves.append(CONTACTOS)
        if len(self.cuentas) > 1:
            claves.append(CAMBIAR_CUENTA)
        return claves


def _sin_prefijo(texto: str | None) -> str | None:
    """Los botones de Meta vuelven con su id (``op:<opción>``): se toma la opción completa,
    que no depende del título recortado del botón."""
    if texto and texto.startswith("op:"):
        return texto[3:]
    return texto


def _pagina(texto: str | None) -> int | None:
    coincide = re.fullmatch(r"pag:(\d{1,3})", texto or "")
    return int(coincide.group(1)) if coincide else None


def _normalizar(texto: str | None) -> str:
    limpio = unicodedata.normalize("NFKD", (texto or "").strip().lower())
    return "".join(c for c in limpio if not unicodedata.combining(c))


def _nombre(cuenta: Cuenta) -> str:
    return cuenta.titular.strip().rstrip(".")


def _menu(cuenta: Cuenta, ctx: _Contexto, aviso: str = "") -> Respuesta:
    encabezado = f"{_nombre(cuenta)} — Cuenta {cuenta.codigo}\n¿Qué querés consultar?"
    return Respuesta(
        texto=f"{aviso}\n\n{encabezado}" if aviso else encabezado,
        opciones=[_ETIQUETAS[c] for c in ctx.menu()],
        estado=Estado(MENU, cuenta.clientecuit),
    )


def _pedir_cuenta(cuentas: list[Cuenta]) -> Respuesta:
    return Respuesta(
        texto="Tenés más de una cuenta. ¿Cuál querés consultar?",
        opciones=[c.como_opcion() for c in cuentas],
        estado=Estado(CUENTA),
    )


def _pedir_periodo(estado: Estado, hoy: date, aviso: str = "") -> Respuesta:
    texto = "¿De qué período?" if not aviso else aviso + "\n¿De qué período?"
    return Respuesta(
        texto=texto + '\nTambién podés escribirlo: "marzo 2026", "este año", "últimos 6 meses".',
        opciones=[f"Cosecha {cosecha_de(hoy)}", "Últimos 3 meses"],
        estado=Estado(PERIODO, estado.cuenta, estado.pedido),
    )


def responder(
    texto: str | None,
    cuentas: list[Cuenta],
    estado: Estado,
    hoy: date,
    puede_ver_informes: bool = True,
    puede_administrar: bool = False,
    puede_pedir_turnos: bool = False,
    turnos: Turnos | None = None,
    hoy_turnos: date | None = None,
    sesion_abierta: bool = False,
    identificar: Identificador | None = None,
    candidatas: list[Cuenta] | None = None,
    contactos: Contactos | None = None,
) -> Respuesta:
    """``hoy`` es la fecha de las estadísticas (puede estar simulada);
    ``hoy_turnos`` es la fecha real de San Juan, la única que vale para ofertas y turnos.

    ``sesion_abierta``: ``cuentas`` es la única cuenta vinculada por cuenta, CUIT o patente.
    ``identificar``: un número sin cuentas puede vincularse; sin él, sigue «no registrado».
    ``candidatas``: las cuentas de ``estado.candidatas``, ya leídas.
    ``contactos``: «Mis contactos» de quien administra (sin él, el menú sólo avisa)."""
    pagina = _pagina(texto)
    if pagina is not None:
        # «Ver más…» de una lista: se repite la misma pregunta desde esa opción.
        respuesta = responder(
            None, cuentas, estado, hoy, puede_ver_informes, puede_administrar, puede_pedir_turnos,
            turnos, hoy_turnos, sesion_abierta, identificar, candidatas, contactos,
        )
        respuesta.desde = pagina if pagina < len(respuesta.opciones) else 0
        return respuesta
    texto = _sin_prefijo(texto)
    if not cuentas:
        if identificar is None:
            return Respuesta(NO_REGISTRADO)
        return _identificacion(texto, estado, identificar, candidatas or [], hoy)
    if sesion_abierta:
        # El vínculo abierto sólo consulta: nunca ofrece uva, ve turnos ni administra contactos.
        cuentas = cuentas[:1]
        puede_ver_informes, puede_administrar, puede_pedir_turnos = True, False, False
    cuentas_turno = (
        [c for c in cuentas if TAREA_TURNOS in c.tareas]
        if puede_pedir_turnos and turnos is not None
        else []
    )
    if not puede_ver_informes:
        if not cuentas_turno:
            return Respuesta(SIN_PERMISO_INFORMES)
        cuentas = cuentas_turno
    ctx = _Contexto(
        cuentas, cuentas_turno, puede_ver_informes, puede_administrar, turnos,
        hoy_turnos or hoy, sesion_abierta, None if sesion_abierta else contactos,
    )

    t = _normalizar(texto)
    elegida = next((c for c in cuentas if c.clientecuit == estado.cuenta), None)

    # Volver o empezar de nuevo, desde cualquier paso.
    if t in _SALUDOS:
        if elegida or len(cuentas) == 1:
            return _menu(elegida or cuentas[0], ctx)
        return _pedir_cuenta(cuentas)
    if ctx.abierta and t in {"salir", "desvincular", "cerrar sesion"}:
        return Respuesta(DESVINCULADA, estado=Estado(IDENTIFICAR), accion=DESVINCULAR)

    if estado.paso == OFERTA_CUENTA and cuentas_turno:
        indice = _opcion_elegida(t, [c.como_opcion() for c in cuentas_turno])
        if indice is None:
            return _pedir_cuenta_oferta(cuentas_turno)
        return _empezar_oferta(cuentas_turno[indice], ctx)

    if estado.paso == CUENTA or elegida is None:
        if len(cuentas) == 1:
            elegida = cuentas[0]
        else:
            indice = _opcion_elegida(t, [c.como_opcion() for c in cuentas])
            if indice is None:
                return _pedir_cuenta(cuentas)
            elegida = cuentas[indice]
            return _menu(elegida, ctx)

    # Una sesión del pedido de turno por día (anterior a las ofertas) vuelve al menú.
    if estado.paso.startswith("turno_"):
        return _menu(elegida, ctx)
    if estado.paso.startswith("oferta_"):
        if elegida not in cuentas_turno or ctx.turnos is None:
            return _menu(elegida, ctx)
        if t in {"cancelar", "salir"}:
            return _menu(elegida, ctx, "Listo, no envié ninguna oferta.")
        if estado.turno is None:
            return _empezar_oferta(elegida, ctx)
        return _paso_oferta(texto, t, elegida, estado.paso, estado.turno, ctx)

    if estado.paso in {NUMERO_TURNO, NUMERO_CAMIONES}:
        if elegida not in cuentas_turno or not hasattr(ctx.turnos, "turnos_para_numero"):
            return _menu(elegida, ctx)
        if t in {"cancelar", "salir"}:
            return _menu(elegida, ctx, "Listo, no pedí ningún número.")
        return _paso_numero(t, elegida, estado, ctx)

    if estado.paso in {LLUVIA_TURNO, LLUVIA_CONFIRMAR}:
        if elegida not in cuentas_turno or not hasattr(ctx.turnos, "turnos_lluvia"):
            return _menu(elegida, ctx)
        if t in {"cancelar", "salir"}:
            return _menu(elegida, ctx, LLUVIA_CANCELADO)
        return _paso_lluvia(t, elegida, estado, ctx)

    if estado.paso in PASOS_CONTACTOS:
        if not _administra(elegida, ctx):
            return _menu(elegida, ctx)
        return _paso_contactos(texto, t, elegida, estado, ctx)

    if estado.paso == PERIODO and estado.pedido and ctx.informes:
        periodo = interpretar(texto, hoy)
        if periodo is None:
            indice = _opcion_elegida(t, [f"Cosecha {cosecha_de(hoy)}", "Últimos 3 meses"])
            if indice is None:
                return _pedir_periodo(estado, hoy, "No entendí el período." if t else "")
            periodo = interpretar("ultima cosecha" if indice == 0 else "ultimos 3 meses", hoy)
        return Respuesta(
            texto="Preparando…",
            estado=Estado(MENU, elegida.clientecuit),
            accion=estado.pedido,
            periodo=periodo,
            cuenta=elegida,
        )

    if estado.paso == COMPROBANTE and ctx.informes:
        return _paso_comprobante(texto, t, elegida, ctx)

    claves = ctx.menu()
    indice = _opcion_elegida(t, [_ETIQUETAS[c] for c in claves])
    clave = claves[indice] if indice is not None else _clave_por_palabras(t)

    if clave is None and ctx.informes and (ciu := _ciu_escrito(texto)):
        return _pedir_comprobante(elegida, ciu)
    if clave in {ESTADISTICAS, REPORTE, COMPROBANTE} and not ctx.informes:
        return _menu(elegida, ctx, SIN_PERMISO_INFORMES)
    if clave == COMPROBANTE:
        return _preguntar_comprobante(elegida)
    if ctx.abierta and clave == SALIR:
        return Respuesta(DESVINCULADA, estado=Estado(IDENTIFICAR), accion=DESVINCULAR)
    if ctx.abierta and clave == CAMBIAR_CUENTA:
        return Respuesta(
            f"Listo, desvinculé la cuenta {elegida.codigo}.\n{PEDIR_DATO}",
            estado=Estado(IDENTIFICAR), accion=DESVINCULAR,
        )
    if clave == ESTADISTICAS:
        return _pedir_periodo(Estado(PERIODO, elegida.clientecuit, ESTADISTICAS), hoy)
    if clave == REPORTE:
        return _pedir_periodo(Estado(PERIODO, elegida.clientecuit, REPORTE), hoy)
    if clave == OFRECER_UVA and cuentas_turno:
        return _iniciar_oferta(elegida, ctx)
    if clave == MIS_TURNOS and cuentas_turno:
        return _mis_turnos(elegida, ctx)
    if clave == PEDIR_NUMERO and cuentas_turno and hasattr(ctx.turnos, "turnos_para_numero"):
        return _turnos_para_numero(elegida, ctx)
    if clave == CORRER_LLUVIA and cuentas_turno and hasattr(ctx.turnos, "turnos_lluvia"):
        return _turnos_para_lluvia(elegida, ctx)
    if clave == CONTACTOS and not ctx.abierta:
        if not _administra(elegida, ctx):
            return _menu(elegida, ctx, SOLO_ADMINISTRA)
        return _mis_contactos(elegida, ctx)
    if clave == CAMBIAR_CUENTA and len(cuentas) > 1:
        return _pedir_cuenta(cuentas)
    return _menu(elegida, ctx)


def _clave_por_palabras(t: str) -> str | None:
    if "estadistica" in t:
        return ESTADISTICAS
    if "comprobante" in t or "ddjj" in t:
        return COMPROBANTE
    if "reporte" in t or "pdf" in t or "informe" in t:
        return REPORTE
    if "numero" in t or "orden" in t:
        return PEDIR_NUMERO
    if "lluvia" in t or "llueve" in t or "correr" in t:
        return CORRER_LLUVIA
    if "turno" in t:
        return MIS_TURNOS
    if "ofrecer" in t or "oferta" in t:
        return OFRECER_UVA
    if "contacto" in t:
        return CONTACTOS
    return None


def _opcion_elegida(texto: str, opciones: list[str]) -> int | None:
    """Acepta el número del botón o el texto de la opción."""
    if texto.isdigit():
        indice = int(texto) - 1
        return indice if 0 <= indice < len(opciones) else None
    for i, opcion in enumerate(opciones):
        if _normalizar(opcion) == texto:
            return i
    return None


# --- Comprobante DDJJ --------------------------------------------------------------


def _ciu_escrito(texto: str | None) -> str | None:
    """Número de CIU escrito a mano: «17377», «CIU 0000017377», «N° 17377». Un CUIT (11
    números) no es un CIU; tampoco los números cortos del menú."""
    limpio = _normalizar(texto)
    for _ in range(2):
        limpio = re.sub(r"^(ciu|comprobante|ddjj|nro|numero|n[°º.o]?|#)[\s:.°º]*", "", limpio)
    return limpio if re.fullmatch(r"\d{4,10}", limpio) else None


def _preguntar_comprobante(cuenta: Cuenta, aviso: str = "") -> Respuesta:
    return Respuesta(
        texto=_con_aviso(aviso, "Escribí el número de CIU del comprobante que necesitás, "
                                f"o elegí «{ULTIMA_DESCARGA}»."),
        opciones=[ULTIMA_DESCARGA, "Volver"],
        estado=Estado(COMPROBANTE, cuenta.clientecuit),
    )


def _pedir_comprobante(cuenta: Cuenta, ciu: str | None) -> Respuesta:
    return Respuesta(
        texto="Preparando…",
        estado=Estado(MENU, cuenta.clientecuit),
        accion=COMPROBANTE,
        cuenta=cuenta,
        ciu=ciu,
    )


def _paso_comprobante(texto: str | None, t: str, cuenta: Cuenta, ctx: _Contexto) -> Respuesta:
    indice = _opcion_elegida(t, [ULTIMA_DESCARGA, "Volver"])
    if indice == 0 or t in {"ultima", "la ultima", "ultimo"}:
        return _pedir_comprobante(cuenta, None)
    if indice == 1:
        return _menu(cuenta, ctx)
    ciu = _ciu_escrito(texto)
    if ciu:
        return _pedir_comprobante(cuenta, ciu)
    return _preguntar_comprobante(cuenta, "No entendí el número de CIU." if t else "")


# --- Acceso sin alta: cuenta, CUIT o patente ------------------------------------------


def cuit_valido(cuit: str) -> bool:
    if not re.fullmatch(r"\d{11}", cuit):
        return False
    suma = sum(int(d) * p for d, p in zip(cuit[:10], (5, 4, 3, 2, 7, 6, 5, 4, 3, 2), strict=True))
    verificador = 11 - suma % 11
    verificador = {11: 0, 10: 9}.get(verificador, verificador)
    return verificador == int(cuit[10])


def dato_de_cuenta(texto: str | None) -> tuple[str, str] | None:
    """(«cuenta» | «cuit» | «patente», dato normalizado) o None si no parece ninguno."""
    limpio = re.sub(r"[\s.\-/]", "", (texto or "").upper())
    limpio = re.sub(r"^(CUIT|CUENTA|PATENTE|DOMINIO)[:Nº°]*", "", limpio)
    if re.fullmatch(r"[A-Z]\d{5}", limpio):
        return "cuenta", limpio
    if re.fullmatch(r"\d{11}", limpio):
        return "cuit", limpio
    if (re.fullmatch(r"[A-Z0-9]{5,10}", limpio) and re.search(r"[A-Z]", limpio)
            and re.search(r"\d", limpio)):
        return "patente", limpio
    return None


def _pedir_vinculo(candidatas: list[Cuenta], texto: str) -> Respuesta:
    return Respuesta(
        texto=texto,
        opciones=[c.como_opcion_vinculo() for c in candidatas],
        estado=Estado(ELEGIR_VINCULO, candidatas=tuple(c.clientecuit for c in candidatas)),
    )


def _vincular(cuenta: Cuenta, hoy: date) -> Respuesta:
    ctx = _Contexto([cuenta], [], True, False, None, hoy, abierta=True)
    respuesta = _menu(cuenta, ctx, f"Listo, este número quedó vinculado a la cuenta {cuenta.codigo} "
                                   "hasta que escribas «Salir».")
    respuesta.accion = VINCULAR
    respuesta.cuenta = cuenta
    return respuesta


def _identificacion(
    texto: str | None, estado: Estado, identificar: Identificador, candidatas: list[Cuenta],
    hoy: date,
) -> Respuesta:
    t = _normalizar(texto)
    if estado.paso == ELEGIR_VINCULO and candidatas:
        indice = _opcion_elegida(t, [c.como_opcion_vinculo() for c in candidatas])
        if indice is not None:
            return _vincular(candidatas[indice], hoy)
        if dato_de_cuenta(texto) is None:
            return _pedir_vinculo(
                candidatas, _con_aviso("No entendí cuál." if t else "", "¿Con qué cuenta querés operar?"))
    dato = dato_de_cuenta(texto)
    if dato is None:
        aviso = "No reconocí ese dato." if t and t not in _SALUDOS and estado.paso == IDENTIFICAR else ""
        return Respuesta(_con_aviso(aviso, PEDIR_DATO), estado=Estado(IDENTIFICAR))
    por, valor = dato
    if por == "cuit" and not cuit_valido(valor):
        return Respuesta(f"{CUIT_INVALIDO}\n{PEDIR_DATO}", estado=Estado(IDENTIFICAR))
    try:
        encontradas = identificar.buscar(por, valor)
    except IdentificacionBloqueada:
        return Respuesta(DEMASIADOS_INTENTOS, estado=Estado(IDENTIFICAR))
    if not encontradas:
        return Respuesta(
            f"No encontré ninguna cuenta con {_DESCRIPCION_DATO[por]} *{valor}*.\n{PEDIR_DATO}",
            estado=Estado(IDENTIFICAR),
        )
    if len(encontradas) == 1:
        return _vincular(encontradas[0], hoy)
    quien = _DESCRIPCION_DATO[por]
    asociado = {"patente": "entregó para", "cuit": "está asociado a"}.get(por, "corresponde a")
    return _pedir_vinculo(
        encontradas,
        f"{quien[0].upper()}{quien[1:]} *{valor}* {asociado} *{len(encontradas)} cuentas*.\n"
        "¿Con cuál querés operar?",
    )


# --- Ofrecer uva ------------------------------------------------------------------


def _con_aviso(aviso: str, texto: str) -> str:
    return f"{aviso}\n{texto}" if aviso else texto


def _estado_oferta(cuenta: Cuenta, paso: str, borrador: Borrador) -> Estado:
    return Estado(paso, cuenta.clientecuit, None, borrador)


def _iniciar_oferta(elegida: Cuenta, ctx: _Contexto) -> Respuesta:
    # La cuenta del menú ya la eligió; sólo se pregunta si esa no puede ofrecer.
    if elegida in ctx.cuentas_turno:
        return _empezar_oferta(elegida, ctx)
    if len(ctx.cuentas_turno) == 1:
        return _empezar_oferta(ctx.cuentas_turno[0], ctx)
    return _pedir_cuenta_oferta(ctx.cuentas_turno)


def _pedir_cuenta_oferta(cuentas_turno: list[Cuenta]) -> Respuesta:
    if not cuentas_turno:
        return Respuesta(texto="Este número no tiene permiso para ofrecer uva.")
    return Respuesta(
        texto="¿Para qué cuenta es la oferta?",
        opciones=[c.como_opcion() for c in cuentas_turno],
        estado=Estado(OFERTA_CUENTA, cuentas_turno[0].clientecuit),
    )


def _empezar_oferta(cuenta: Cuenta, ctx: _Contexto) -> Respuesta:
    """La planta y el destino los elige la bodega (infra/052): la oferta empieza por el viñedo."""
    return _pedir_vinedo(cuenta, Borrador(), ctx, inicio=True)


def _vinedos(cuenta: Cuenta, ctx: _Contexto) -> list[tuple[str, int]]:
    leer = getattr(ctx.turnos, "vinedos", None)
    return list(leer(cuenta.clientecuit))[:VINEDOS_MOSTRADOS] if leer else []


def _pedir_vinedo(cuenta: Cuenta, borrador: Borrador, ctx: _Contexto, aviso: str = "",
                  inicio: bool = False) -> Respuesta:
    vinedos = _vinedos(cuenta, ctx)
    texto = (f"Oferta de uva de {_nombre(cuenta)} ({cuenta.codigo}) para toda la temporada.\n"
             if inicio else "")
    if vinedos:
        texto += ("¿De qué viñedo es la uva? Estos son los tuyos en el censo de la temporada.\n"
                  "Si es otro, escribí el número. Para otro viñedo, hacé otra oferta.")
    else:
        texto += ("¿De qué viñedo es la uva? Escribí el número de viñedo (el de la inscripción "
                  "en el INV).")
    return Respuesta(
        texto=_con_aviso(aviso, texto),
        opciones=[f"Viñedo {v} (hasta {miles(kg)} kg)" for v, kg in vinedos] + [NO_SE_VINEDO],
        estado=_estado_oferta(cuenta, OFERTA_VINEDO,
                              replace(borrador, vinedos=tuple(v for v, _ in vinedos))),
    )


def _lineas(borrador: Borrador) -> str:
    return "\n".join(f"• {v}: {miles(kg)} kg" for v, kg in borrador.lineas)


def _pedir_variedad(cuenta: Cuenta, borrador: Borrador, ctx: _Contexto, aviso: str = "") -> Respuesta:
    assert ctx.turnos is not None
    ya = {_normalizar(v) for v, _ in borrador.lineas}
    opciones = [v for v in ctx.turnos.variedades(cuenta.clientecuit)
                if _normalizar(v) not in ya][:VARIEDADES_MOSTRADAS]
    if borrador.lineas:
        texto = (f"Anotado hasta ahora:\n{_lineas(borrador)}\n"
                 "¿Ofrecés otra variedad? Si no, elegí «Listo, no hay más».")
        extra = ["Listo, no hay más"]
    else:
        texto = "¿Qué variedad ofrecés? Después te pregunto por las otras."
        extra = []
    texto += "\nSi no está en la lista, escribí el nombre."
    return Respuesta(
        texto=_con_aviso(aviso, texto),
        opciones=opciones + extra,
        estado=_estado_oferta(cuenta, OFERTA_VARIEDAD,
                              replace(borrador, variedad=None, opciones=tuple(opciones))),
    )


def _pedir_kg(cuenta: Cuenta, borrador: Borrador, aviso: str = "") -> Respuesta:
    texto = (f"¿Cuántos kilos de {borrador.variedad} ofrecés para toda la temporada?\n"
             'Escribilo en kilos o en toneladas, por ejemplo "80.000" o "80 t".')
    return Respuesta(texto=_con_aviso(aviso, texto), estado=_estado_oferta(cuenta, OFERTA_KG, borrador))


def _pedir_organica(cuenta: Cuenta, borrador: Borrador, aviso: str = "") -> Respuesta:
    return Respuesta(
        texto=_con_aviso(aviso, "¿Esta uva es orgánica?"),
        opciones=["Sí, orgánica", "No"],
        estado=_estado_oferta(cuenta, OFERTA_ORGANICA, borrador),
    )


def _resumen(cuenta: Cuenta, borrador: Borrador, aviso: str = "") -> Respuesta:
    assert borrador.lineas
    texto = (
        "Revisá tu oferta:\n"
        f"Cuenta: {_nombre(cuenta)} ({cuenta.codigo})\n"
        f"Viñedo: {borrador.vinedo or 'sin indicar'}\n"
        f"{_lineas(borrador)}\n"
        f"Total: {miles(borrador.total)} kg\n"
        + (f"Uva orgánica: {'sí' if borrador.organica else 'no'}\n" if borrador.organica is not None else "")
        + "La bodega la revisa, elige la planta y te avisa por acá qué días te toca entregar.\n¿La envío?"
    )
    return Respuesta(
        texto=_con_aviso(aviso, texto),
        opciones=["Sí, enviar la oferta", "No, cancelar"],
        estado=_estado_oferta(cuenta, OFERTA_CONFIRMAR, borrador),
    )


def _despues_del_vinedo(cuenta: Cuenta, borrador: Borrador, ctx: _Contexto) -> Respuesta:
    """Orgánica se pregunta antes de las variedades, y sólo a quien tiene certificado. Si la bodega
    ya cerró la cosecha orgánica (infra/051) en todas las plantas que la reciben, no se pregunta:
    la oferta va como convencional. La planta la elige la bodega después."""
    assert ctx.turnos is not None
    if ctx.turnos.tiene_organico(cuenta.clientecuit, ctx.hoy_turnos):
        cerrada = getattr(ctx.turnos, "organica_cerrada", None)
        if cerrada is not None and cerrada(borrador.sede):
            donde = f"La bodega {NOMBRE_SEDE.get(borrador.sede, borrador.sede)}" if borrador.sede else "La bodega"
            aviso = (f"{donde} ya cerró la cosecha orgánica: "
                     "esta oferta se toma como uva convencional.")
            return _pedir_variedad(cuenta, replace(borrador, organica=False), ctx, aviso)
        return _pedir_organica(cuenta, borrador)
    return _pedir_variedad(cuenta, replace(borrador, organica=None), ctx)


def _variedad_escrita(texto: str | None) -> str | None:
    limpio = " ".join((texto or "").split())
    if not 2 <= len(limpio) <= 60 or not any(c.isalpha() for c in limpio):
        return None
    return limpio[0].upper() + limpio[1:]


def _paso_oferta(
    texto: str | None, t: str, cuenta: Cuenta, paso: str, borrador: Borrador, ctx: _Contexto
) -> Respuesta:
    assert ctx.turnos is not None
    if paso == OFERTA_SEDE:
        # Sesión de antes de la fase 3: ya no se elige la planta.
        return _pedir_vinedo(cuenta, Borrador(pedido=borrador.pedido), ctx, inicio=True)

    if paso == OFERTA_VINEDO:
        opciones = [f"Viñedo {v}" for v in borrador.vinedos]
        indice = _opcion_elegida(t, [*opciones, _normalizar(NO_SE_VINEDO)])
        if indice is None:
            indice = next((i for i, o in enumerate(opciones) if t.startswith(_normalizar(o) + " ")), None)
        if indice is not None and indice < len(opciones):
            vinedo: str | None = borrador.vinedos[indice]
        elif indice == len(opciones) or t in {"no se", "no lo se", "no"}:
            vinedo = None
        else:
            vinedo = vinedo_escrito(texto)
            if vinedo is None:
                return _pedir_vinedo(cuenta, borrador, ctx, "No entendí el número de viñedo.")
        return _despues_del_vinedo(cuenta, replace(borrador, vinedo=vinedo, vinedos=()), ctx)

    if paso == OFERTA_VARIEDAD:
        opciones = list(borrador.opciones) + (["Listo, no hay más"] if borrador.lineas else [])
        indice = _opcion_elegida(t, opciones)
        if t in {"listo", "no", "ninguna"} or (borrador.lineas and indice == len(opciones) - 1):
            if not borrador.lineas:
                return _pedir_variedad(cuenta, borrador, ctx, "Todavía no anotaste ninguna variedad.")
            return _resumen(cuenta, borrador)
        variedad = opciones[indice] if indice is not None else _variedad_escrita(texto)
        if variedad is None:
            return _pedir_variedad(cuenta, borrador, ctx, "No entendí la variedad." if t else "")
        return _pedir_kg(cuenta, replace(borrador, variedad=variedad))

    if paso == OFERTA_KG and borrador.variedad:
        kilos = kilos_escritos(texto)
        if kilos is None or not KG_MIN_OFERTA <= kilos <= KG_MAX_OFERTA:
            return _pedir_kg(cuenta, borrador,
                             f"No me cerró ese valor: tiene que ser de {miles(KG_MIN_OFERTA)} kg en adelante.")
        otras = tuple(linea for linea in borrador.lineas
                      if _normalizar(linea[0]) != _normalizar(borrador.variedad))
        return _pedir_variedad(cuenta, replace(borrador, lineas=otras + ((borrador.variedad, kilos),)), ctx)

    if paso == OFERTA_ORGANICA:
        indice = _opcion_elegida(t, ["Sí, orgánica", "No"])
        if indice == 0 or t in _SI or t == "organica":
            return _pedir_variedad(cuenta, replace(borrador, organica=True), ctx)
        if indice == 1 or t in _NO or t.startswith("no "):
            return _pedir_variedad(cuenta, replace(borrador, organica=False), ctx)
        return _pedir_organica(cuenta, borrador, "Respondé 1 (sí) o 2 (no).")

    if paso == OFERTA_CONFIRMAR and borrador.lineas:
        indice = _opcion_elegida(t, ["Sí, enviar la oferta", "No, cancelar"])
        if indice == 1 or t in _NO:
            return _menu(cuenta, ctx, "Listo, no envié ninguna oferta.")
        if indice != 0 and t not in _SI:
            return _resumen(cuenta, borrador, "Respondé 1 para enviar la oferta o 2 para cancelar.")
        return _enviar(cuenta, borrador, ctx)

    return _menu(cuenta, ctx)


def _enviar(cuenta: Cuenta, borrador: Borrador, ctx: _Contexto) -> Respuesta:
    assert ctx.turnos is not None
    try:
        # El mismo pedido y variedad no se duplican: si se reintenta, la base devuelve la misma.
        # La planta va vacía: la elige la bodega (infra/052).
        for variedad, kg in borrador.lineas:
            ctx.turnos.ofrecer(borrador.pedido, cuenta.clientecuit, cuenta.codigo, None,
                               variedad, kg, bool(borrador.organica), borrador.vinedo)
    except OfertaRechazada as exc:
        return _menu(cuenta, ctx, f"No pude enviar la oferta: {motivo_en_palabras(str(exc))}")
    aviso = (
        f"¡Listo! Tu oferta de {miles(borrador.total)} kg quedó enviada.\n"
        "La bodega elige la planta y te va a avisar por acá los días. "
        'Mientras tanto la ves en "Mis turnos".'
    )
    return _menu(cuenta, ctx, aviso)


_ESTADO_OFERTA = {
    "pendiente": "esperando que la bodega asigne los días",
    "asignada": "con días asignados",
}


def _mis_turnos(elegida: Cuenta, ctx: _Contexto) -> Respuesta:
    assert ctx.turnos is not None
    hoy = ctx.hoy_turnos
    cuits = [c.clientecuit for c in ctx.cuentas_turno]
    varias = len(ctx.cuentas_turno) > 1
    ofertas = ctx.turnos.ofertas(cuits)
    proximos = ctx.turnos.proximos(cuits, hoy)
    if not ofertas and not proximos:
        return _menu(elegida, ctx, "No tenés ofertas ni turnos de hoy en adelante.")
    partes = []
    if ofertas:
        lineas = []
        for o in ofertas:
            if o.estado == "detenida":
                estado = ("postergada por falta de grado"
                          + (f" hasta el {dia_largo(o.detenida_hasta)}" if o.detenida_hasta else ""))
            else:
                estado = _ESTADO_OFERTA.get(o.estado, o.estado)
            donde = f" en {NOMBRE_SEDE.get(o.sede, o.sede)}" if o.sede else ""
            linea = f"• {o.variedad}, {miles(o.kg)} kg{donde}: {estado}"
            if varias and o.codigo:
                linea += f" — {o.codigo}"
            lineas.append(linea)
        partes.append("Tus ofertas:\n" + "\n".join(lineas))
    if proximos:
        lineas = []
        for turno in proximos:
            camiones = "camión" if turno.camiones == 1 else "camiones"
            linea = (
                f"• {dia_corto(turno.fecha, hoy)} — {NOMBRE_SEDE.get(turno.sede, turno.sede)} — "
                f"{turno.camiones} {camiones} de {miles(turno.kg_por_camion)} kg"
            )
            if turno.organica:
                linea += ", orgánica"
            if turno.camiones_usados:
                linea += f" (ya llegaron {turno.camiones_usados})"
            if varias and turno.codigo:
                linea += f" — {turno.codigo}"
            lineas.append(linea)
        partes.append("Tus próximos días:\n" + "\n".join(lineas))
    leer_numeros = getattr(ctx.turnos, "numeros", None)
    numeros = leer_numeros(cuits) if leer_numeros else []
    if numeros:
        lineas = [f"• N.º {n.numero} — {NOMBRE_SEDE.get(n.sede, n.sede)} — turno: {dia_corto(n.fecha, hoy)}, "
                  f"vale hasta {hora_y_dia(n.vence_en, hoy)}" for n in numeros]
        partes.append("Tus números de orden:\n" + "\n".join(lineas))
    return _menu(elegida, ctx, "\n\n".join(partes))


# --- Número de orden (infra/052) -----------------------------------------------------------


def _turno_opcion(turno, hoy: date) -> str:
    camiones = "camión" if turno.libres == 1 else "camiones"
    return f"{dia_corto(turno.fecha, hoy)} — {NOMBRE_SEDE.get(turno.sede, turno.sede)} ({turno.libres} {camiones})"


def _turnos_para_numero(elegida: Cuenta, ctx: _Contexto, aviso: str = "") -> Respuesta:
    assert ctx.turnos is not None
    cuits = [c.clientecuit for c in ctx.cuentas_turno]
    turnos = list(ctx.turnos.turnos_para_numero(cuits))[:VINEDOS_MOSTRADOS]
    if not turnos:
        return _menu(elegida, ctx, _con_aviso(
            aviso, "Ahora no tenés turnos para pedir número de orden. El número se pide cuando ya "
                   "tenés el turno asignado y falta poco para el día (la bodega fija cuánto antes)."))
    if len(turnos) == 1 and turnos[0].libres == 1:
        return _pedir_numero(elegida, ctx, turnos[0], 1, str(uuid4()))
    hoy = ctx.hoy_turnos
    texto = ("El número de orden es tu lugar en la fila de la planta: los camiones entran por número.\n"
             "¿Para qué turno lo pedís?")
    return Respuesta(
        texto=_con_aviso(aviso, texto),
        opciones=[_turno_opcion(x, hoy) for x in turnos],
        estado=Estado(NUMERO_TURNO, elegida.clientecuit, None, None, tuple(str(x.turno_id) for x in turnos)),
    )


def _pedir_camiones(elegida: Cuenta, turno, aviso: str = "") -> Respuesta:
    maximo = min(turno.libres, CAMIONES_POR_NUMERO)
    return Respuesta(
        texto=_con_aviso(aviso, "¿Para cuántos camiones? Cada camión lleva su número."),
        opciones=[str(n) for n in range(1, maximo + 1)],
        estado=Estado(NUMERO_CAMIONES, elegida.clientecuit, f"{turno.turno_id}:{uuid4()}", None,
                      (str(turno.turno_id),)),
    )


def _paso_numero(t: str, elegida: Cuenta, estado: Estado, ctx: _Contexto) -> Respuesta:
    assert ctx.turnos is not None
    cuits = [c.clientecuit for c in ctx.cuentas_turno]
    turnos = {str(x.turno_id): x for x in ctx.turnos.turnos_para_numero(cuits)}
    if estado.paso == NUMERO_TURNO:
        ids = [i for i in estado.candidatas if i in turnos]
        indice = _opcion_elegida(t, [_turno_opcion(turnos[i], ctx.hoy_turnos) for i in ids])
        if indice is None:
            return _turnos_para_numero(elegida, ctx, "No entendí el turno.")
        turno = turnos[ids[indice]]
        if turno.libres == 1:
            return _pedir_numero(elegida, ctx, turno, 1, str(uuid4()))
        return _pedir_camiones(elegida, turno)
    turno_id, _, pedido = (estado.pedido or "").partition(":")
    turno = turnos.get(turno_id)
    if turno is None or not pedido:
        return _turnos_para_numero(elegida, ctx, "Ese turno ya no está para pedir número.")
    camiones = int(t) if t.isdigit() else 0
    if not 1 <= camiones <= min(turno.libres, CAMIONES_POR_NUMERO):
        return _pedir_camiones(elegida, turno, "Elegí cuántos camiones de la lista.")
    return _pedir_numero(elegida, ctx, turno, camiones, pedido)


def _pedir_numero(elegida: Cuenta, ctx: _Contexto, turno, camiones: int, pedido: str) -> Respuesta:
    assert ctx.turnos is not None
    try:
        numeros = ctx.turnos.pedir_numero(pedido, turno.clientecuit, turno.turno_id, camiones)
    except OfertaRechazada as exc:
        return _menu(elegida, ctx, f"No pude darte el número: {motivo_en_palabras(str(exc))}")
    if not numeros:
        return _menu(elegida, ctx, "No pude darte el número. Probá de nuevo en un rato.")
    hoy = ctx.hoy_turnos
    planta = NOMBRE_SEDE.get(turno.sede, turno.sede)
    lista = ", ".join(str(n.numero) for n in numeros)
    titulo = f"Tu número de orden en {planta} es el {lista}." if len(numeros) == 1 else (
        f"Tus números de orden en {planta} son: {lista}.")
    aviso = (f"{titulo}\nEs tu lugar en la fila para tu turno ({dia_corto(turno.fecha, hoy)}) y vale hasta "
             f"{hora_y_dia(numeros[0].vence_en, hoy)}. Cuando llegues, la guardia te ubica en la fila "
             "con ese número. Lo ves también en «Mis turnos».")
    return _menu(elegida, ctx, aviso)


# --- Correr turnos por lluvia (infra/059) ------------------------------------------------------


def _estados_lluvia(ctx: _Contexto) -> dict[str, EstadoLluvia]:
    assert ctx.turnos is not None
    estados = {}
    for c in ctx.cuentas_turno:
        e = ctx.turnos.estado_lluvia(c.clientecuit)
        if e is not None:
            estados[c.clientecuit] = e
    return estados


def _turno_lluvia_opcion(turno: TurnoParaLluvia, hoy: date) -> str:
    camiones = "camión" if turno.camiones == 1 else "camiones"
    return f"{dia_corto(turno.fecha, hoy)} — {NOMBRE_SEDE.get(turno.sede, turno.sede)} ({turno.camiones} {camiones})"


def _opciones_lluvia(turnos: list[TurnoParaLluvia], hoy: date) -> list[str]:
    opciones = [_turno_lluvia_opcion(x, hoy) for x in turnos]
    return opciones + [TODOS_LOS_TURNOS] if len(turnos) > 1 else opciones


def _turnos_para_lluvia(elegida: Cuenta, ctx: _Contexto, aviso: str = "") -> Respuesta:
    assert ctx.turnos is not None
    estados = _estados_lluvia(ctx)
    habilitadas = [c for c, e in estados.items() if e.habilitado]
    if not habilitadas:
        return _menu(elegida, ctx, _con_aviso(aviso, LLUVIA_NO_HABILITADO))
    con_pedidos = [c for c in habilitadas if estados[c].quedan > 0]
    if not con_pedidos:
        maximo = max(estados[c].maximo for c in habilitadas)
        return _menu(elegida, ctx, _con_aviso(aviso, (
            f"Ya usaste los {maximo} pedidos por lluvia de esta temporada. Si necesitás correr otro turno, "
            "llamá a la bodega.") if maximo else LLUVIA_NO_HABILITADO))
    turnos = list(ctx.turnos.turnos_lluvia(con_pedidos))[:VINEDOS_MOSTRADOS]
    if not turnos:
        return _menu(elegida, ctx, _con_aviso(aviso, (
            "Ahora no tenés turnos para correr por lluvia. Se pueden correr los turnos que todavía no "
            f"entraron, {cuando_se_puede_correr(estados[con_pedidos[0]])}.")))
    if len(turnos) == 1:
        return _confirmar_lluvia(elegida, ctx, turnos, estados, aviso)
    texto = ("¿Qué turno querés correr por lluvia? Pasa al próximo día con lugar en la misma planta "
             "(sin domingos).")
    return Respuesta(
        texto=_con_aviso(aviso, texto),
        opciones=_opciones_lluvia(turnos, ctx.hoy_turnos),
        estado=Estado(LLUVIA_TURNO, elegida.clientecuit, None, None, tuple(str(x.turno_id) for x in turnos)),
    )


def _confirmar_lluvia(elegida: Cuenta, ctx: _Contexto, turnos: list[TurnoParaLluvia],
                      estados: dict[str, EstadoLluvia], aviso: str = "") -> Respuesta:
    hoy = ctx.hoy_turnos
    estado = estados.get(turnos[0].clientecuit)
    dias = estado.dias_busqueda if estado else 6
    en_dias = "el próximo día hábil" if dias == 1 else f"los próximos {dias} días hábiles"
    if len(turnos) == 1:
        x = turnos[0]
        camiones = "camión" if x.camiones == 1 else "camiones"
        pregunta = (f"¿Corro por lluvia tu turno de {NOMBRE_SEDE.get(x.sede, x.sede)} del {dia_largo(x.fecha)} "
                    f"({x.camiones} {camiones})? Pasa al próximo día con lugar en esa planta.")
    else:
        lineas = "\n".join(f"• {_turno_lluvia_opcion(x, hoy)}" for x in turnos)
        pregunta = (f"¿Corro por lluvia estos {len(turnos)} turnos?\n{lineas}\n"
                    "Cada uno pasa al próximo día con lugar en su planta.")
    texto = (f"{pregunta}\nSi en {en_dias} no hay lugar, queda suspendido y la bodega te contacta "
             "para darte un día nuevo.")
    return Respuesta(
        texto=_con_aviso(aviso, texto),
        opciones=[SI_CORRER, NO_CORRER],
        estado=Estado(LLUVIA_CONFIRMAR, elegida.clientecuit, str(uuid4()), None,
                      tuple(f"{x.clientecuit}:{x.turno_id}" for x in turnos)),
    )


def _paso_lluvia(t: str, elegida: Cuenta, estado: Estado, ctx: _Contexto) -> Respuesta:
    assert ctx.turnos is not None
    if estado.paso == LLUVIA_TURNO:
        cuits = [c.clientecuit for c in ctx.cuentas_turno]
        turnos = {str(x.turno_id): x for x in ctx.turnos.turnos_lluvia(cuits)}
        ids = [i for i in estado.candidatas if i in turnos]
        if not ids:
            return _turnos_para_lluvia(elegida, ctx, "Esos turnos ya no se pueden correr.")
        opciones = _opciones_lluvia([turnos[i] for i in ids], ctx.hoy_turnos)
        indice = _opcion_elegida(t, opciones)
        if indice is None:
            return _turnos_para_lluvia(elegida, ctx, "No entendí el turno.")
        elegidos = ids if opciones[indice] == TODOS_LOS_TURNOS else [ids[indice]]
        return _confirmar_lluvia(elegida, ctx, [turnos[i] for i in elegidos], _estados_lluvia(ctx))
    # LLUVIA_CONFIRMAR
    respuesta = _opcion_elegida(t, [SI_CORRER, NO_CORRER])
    if t in _NO or respuesta == 1:
        return _menu(elegida, ctx, LLUVIA_CANCELADO)
    if not (t in _SI or respuesta == 0):
        return Respuesta(texto=f"Respondé «{SI_CORRER}» o «{NO_CORRER}».", opciones=[SI_CORRER, NO_CORRER],
                         estado=estado)
    return _correr_lluvia(elegida, estado, ctx)


def _correr_lluvia(elegida: Cuenta, estado: Estado, ctx: _Contexto) -> Respuesta:
    assert ctx.turnos is not None
    propias = {c.clientecuit for c in ctx.cuentas_turno}
    por_cuit: dict[str, list[int]] = {}
    for dato in estado.candidatas:
        cuit, _, turno = dato.partition(":")
        if cuit in propias and turno.isdigit():
            por_cuit.setdefault(cuit, []).append(int(turno))
    if not por_cuit or not estado.pedido:
        return _turnos_para_lluvia(elegida, ctx, "Esos turnos ya no se pueden correr.")
    corridos, problemas = [], []
    for cuit, ids in por_cuit.items():
        # Un pedido por cuenta; reintentar el mismo mensaje da lo mismo (la base lo reconoce).
        pedido = estado.pedido if len(por_cuit) == 1 else str(uuid5(UUID(estado.pedido), cuit))
        try:
            corridos += ctx.turnos.correr_por_lluvia(pedido, cuit, ids)
        except OfertaRechazada as exc:
            problemas.append(motivo_en_palabras(str(exc)))
    estados = _estados_lluvia(ctx)
    partes = []
    if corridos:
        dias = next((e.dias_busqueda for c, e in estados.items() if c in por_cuit), 6)
        partes.append(texto_corridos(corridos, dias))
    if problemas:
        partes.append("No pude correr " + ("algunos turnos" if corridos else "el turno") + ": "
                      + " ".join(dict.fromkeys(problemas)))
    e = estados.get(next(iter(por_cuit)))
    if corridos and len(por_cuit) == 1 and e is not None and e.maximo:
        partes.append("Ya no te quedan pedidos por lluvia esta temporada." if e.quedan == 0 else (
            f"Te {'queda' if e.quedan == 1 else 'quedan'} {e.quedan} "
            f"{'pedido' if e.quedan == 1 else 'pedidos'} por lluvia esta temporada."))
    return _menu(elegida, ctx, "\n\n".join(partes))


# --- Mis contactos (infra/050) ---------------------------------------------------------


def _administra(cuenta: Cuenta, ctx: _Contexto) -> bool:
    """Administra los contactos de esta cuenta (no alcanza con administrar los de otra)."""
    return (ctx.administrar and ctx.contactos is not None and not ctx.abierta
            and (not cuenta.tareas or TAREA_ADMINISTRAR in cuenta.tareas))


def _se_pueden_quitar(contactos: list[ContactoVinculado]) -> list[ContactoVinculado]:
    return [c for c in contactos if c.invitado or not c.administra]


def _mis_contactos(cuenta: Cuenta, ctx: _Contexto, aviso: str = "") -> Respuesta:
    assert ctx.contactos is not None
    contactos = ctx.contactos.listar(cuenta.clientecuit)
    lineas = "\n".join(f"• {mostrar_celular(c.telefono)} — {que_puede(c)}" for c in contactos)
    texto = (f"Celulares de {_nombre(cuenta)} en este WhatsApp:\n{lineas or '• Ninguno'}\n\n"
             "Podés sumar a un chofer o a un contratista: va a recibir los avisos de turnos y los "
             "comprobantes de descarga, y va a poder ver los informes.")
    opciones = [AGREGAR_CELULAR] + ([QUITAR_CELULAR] if _se_pueden_quitar(contactos) else []) + [VOLVER]
    return Respuesta(texto=_con_aviso(aviso, texto), opciones=opciones,
                     estado=Estado(CONTACTOS, cuenta.clientecuit))


def _pedir_celular(cuenta: Cuenta, aviso: str = "") -> Respuesta:
    return Respuesta(
        texto=_con_aviso(aviso, "Escribí el celular que querés sumar, con el código de área y sin el 0 "
                                "ni el 15. Por ejemplo: 264 412 3456."),
        opciones=[VOLVER],
        estado=Estado(CONTACTO_NUMERO, cuenta.clientecuit),
    )


def _paso_contactos(texto: str | None, t: str, cuenta: Cuenta, estado: Estado, ctx: _Contexto) -> Respuesta:
    assert ctx.contactos is not None
    if t in {"cancelar", "salir", "no, cancelar"} or (t == _normalizar(VOLVER)):
        return _mis_contactos(cuenta, ctx) if estado.paso != CONTACTOS else _menu(cuenta, ctx)

    if estado.paso == CONTACTOS:
        contactos = ctx.contactos.listar(cuenta.clientecuit)
        opciones = [AGREGAR_CELULAR] + ([QUITAR_CELULAR] if _se_pueden_quitar(contactos) else []) + [VOLVER]
        indice = _opcion_elegida(t, opciones)
        elegido = opciones[indice] if indice is not None else (
            AGREGAR_CELULAR if ("agregar" in t or "sumar" in t) else QUITAR_CELULAR if "quitar" in t else None)
        if elegido == AGREGAR_CELULAR:
            return _pedir_celular(cuenta)
        if elegido == QUITAR_CELULAR and _se_pueden_quitar(contactos):
            return _pedir_cual_quitar(cuenta, _se_pueden_quitar(contactos))
        if elegido == VOLVER:
            return _menu(cuenta, ctx)
        return _mis_contactos(cuenta, ctx, "No entendí qué querés hacer." if t else "")

    if estado.paso == CONTACTO_NUMERO:
        celular = normalizar_celular(texto)
        if celular is None:
            return _pedir_celular(cuenta, "Ese número no parece un celular." if t else "")
        return Respuesta(
            texto=(f"¿Sumo el celular {mostrar_celular(celular)} como contacto de {_nombre(cuenta)}?\n"
                   "Le va a llegar un mensaje por WhatsApp y tiene que contestar «Sí» para quedar agregado."),
            opciones=["Sí, invitar", "No, cancelar"],
            estado=Estado(CONTACTO_CONFIRMAR, cuenta.clientecuit, celular),
        )

    if estado.paso == CONTACTO_CONFIRMAR and estado.pedido:
        indice = _opcion_elegida(t, ["Sí, invitar", "No, cancelar"])
        if indice == 1 or t in _NO:
            return _mis_contactos(cuenta, ctx, "Listo, no invité a nadie.")
        if indice != 0 and t not in _SI:
            return Respuesta(
                texto=f"Respondé 1 para invitar al {mostrar_celular(estado.pedido)} o 2 para cancelar.",
                opciones=["Sí, invitar", "No, cancelar"], estado=estado)
        try:
            invitacion = ctx.contactos.invitar(cuenta.clientecuit, estado.pedido)
        except ContactoRechazado as exc:
            return _mis_contactos(cuenta, ctx, f"No pude invitarlo: {motivo_contacto(str(exc))}")
        respuesta = _menu(cuenta, ctx, (
            f"Listo. Le mandamos un mensaje al {mostrar_celular(estado.pedido)}: cuando conteste «Sí» "
            "queda agregado. Si no le llega, pedile que escriba «hola» a este WhatsApp."))
        respuesta.accion = INVITAR
        respuesta.invitado = estado.pedido
        respuesta.productor = invitacion.productor
        return respuesta

    if estado.paso == CONTACTO_QUITAR and estado.candidatas:
        celulares = list(estado.candidatas)
        indice = _opcion_elegida(t, [mostrar_celular(c) for c in celulares])
        if indice is None and (escrito := normalizar_celular(texto)) in celulares:
            indice = celulares.index(escrito)
        if indice is None:
            return _mis_contactos(cuenta, ctx, "No entendí cuál.")
        celular = celulares[indice]
        return Respuesta(
            texto=(f"¿Quitás el celular {mostrar_celular(celular)} de {_nombre(cuenta)}?\n"
                   "Deja de recibir los avisos y los comprobantes, y de ver los informes."),
            opciones=["Sí, quitar", "No, cancelar"],
            estado=Estado(CONTACTO_QUITAR_CONFIRMAR, cuenta.clientecuit, celular),
        )

    if estado.paso == CONTACTO_QUITAR_CONFIRMAR and estado.pedido:
        indice = _opcion_elegida(t, ["Sí, quitar", "No, cancelar"])
        if indice != 0 and t not in _SI:
            return _mis_contactos(cuenta, ctx, "Listo, no quité a nadie.")
        try:
            resultado = ctx.contactos.quitar(cuenta.clientecuit, estado.pedido)
        except ContactoRechazado as exc:
            return _mis_contactos(cuenta, ctx, f"No pude quitarlo: {motivo_contacto(str(exc))}")
        hecho = ("Listo, anulé la invitación" if resultado == "invitacion_anulada" else "Listo, quité el celular")
        return _mis_contactos(cuenta, ctx, f"{hecho} {mostrar_celular(estado.pedido)}.")

    return _mis_contactos(cuenta, ctx)


def _pedir_cual_quitar(cuenta: Cuenta, contactos: list[ContactoVinculado]) -> Respuesta:
    return Respuesta(
        texto="¿Qué celular querés quitar?",
        opciones=[mostrar_celular(c.telefono) for c in contactos],
        estado=Estado(CONTACTO_QUITAR, cuenta.clientecuit, candidatas=tuple(c.telefono for c in contactos)),
    )


# --- Respuesta de quien fue invitado ------------------------------------------------------

ACEPTAR_INVITACION, RECHAZAR_INVITACION = "Sí, acepto", "No, gracias"


def pregunta_invitacion(productor: str, aviso: str = "") -> Respuesta:
    return Respuesta(
        texto=_con_aviso(aviso, (
            f"{productor.strip().rstrip('.')} te invitó a este WhatsApp de la bodega como contacto suyo: "
            "vas a recibir los avisos de turnos y los comprobantes de descarga, y vas a poder ver sus "
            "informes.\n¿Aceptás?")),
        opciones=[ACEPTAR_INVITACION, RECHAZAR_INVITACION],
    )


def respuesta_invitacion(texto: str | None) -> bool | None:
    """True si acepta, False si no, None si escribió otra cosa (se le vuelve a preguntar)."""
    t = _normalizar(_sin_prefijo(texto))
    indice = _opcion_elegida(t, [ACEPTAR_INVITACION, RECHAZAR_INVITACION])
    if indice is not None:
        return indice == 0
    primera = re.sub(r"[^\w]+", " ", t).split()[:1]
    if t in _SI or primera in (["si"], ["acepto"]):
        return True
    if t in _NO or primera == ["no"]:
        return False
    return None
