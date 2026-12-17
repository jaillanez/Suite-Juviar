"""Plantillas de WhatsApp para los mensajes que inicia la empresa.

Meta sólo entrega un mensaje que inicia la empresa fuera de la ventana de 24 h (desde el último
mensaje de la persona) si es una plantilla aprobada. Acá están todas: el worker las manda por
Meta con los parámetros que deja la base (infra/043) y ``registrar_plantillas`` las envía a
revisión. Si Meta todavía no aprobó una, el worker manda el texto de siempre.

Reglas de Meta que cumplen los textos: las variables son ``{{1}}``, ``{{2}}``… en orden, ninguna
al principio ni al final del cuerpo, y cada una con su ejemplo. Los parámetros no pueden tener
saltos de línea ni más de cuatro espacios seguidos (``parametros_limpios``).

Algunas llevan un botón con un enlace (``BotonUrl``): la dirección queda fija en Meta y sólo
cambia el final (``{{1}}`` del botón), que viaja como último parámetro del aviso.

Otras llevan botones de respuesta rápida (``respuestas``, infra/051): «Confirmo» / «No puedo». El
texto de cada botón queda fijo en Meta; al mandarla, el worker le pone a cada botón un dato propio
(``cf:<confirmación>:si`` / ``:no``) que vuelve en el webhook cuando la persona lo toca.

Una lleva los dos (``aviso_cartelera``, infra/056): primero el botón «Leído» y después el enlace.

Otras llevan un PDF arriba (``documento``): el archivo se manda en cada envío. Para registrarlas
Meta pide un PDF de ejemplo ya subido (``header_handle``), así que ``registrar_plantillas`` no las
crea solas: se cargan a mano en el Administrador de WhatsApp con el mismo nombre y texto.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

IDIOMA = "es_AR"
CATEGORIA = "UTILITY"
MAXIMO_PARAMETRO = 200


@dataclass(frozen=True)
class BotonUrl:
    texto: str  # lo que dice el botón (hasta 25 letras)
    url: str  # dirección fija con ``{{1}}`` al final: ahí va el último parámetro del aviso
    ejemplo: str  # un final de ejemplo, para la revisión de Meta


@dataclass(frozen=True)
class Plantilla:
    nombre: str
    cuerpo: str
    ejemplos: tuple[str, ...]
    descripcion: str  # para quién y cuándo sale (sólo para nosotros; Meta no lo ve)
    categoria: str = CATEGORIA
    idioma: str = IDIOMA
    boton: BotonUrl | None = None
    documento: bool = False  # lleva un PDF arriba del texto (se manda en cada envío)
    respuestas: tuple[str, ...] = ()  # botones de respuesta rápida (hasta 3, de hasta 25 letras)

    @property
    def variables(self) -> int:
        return len(set(re.findall(r"\{\{(\d+)\}\}", self.cuerpo)))

    def texto(self, parametros: list[str] | tuple[str, ...]) -> str:
        """El mensaje como lo ve la persona (para las pruebas y para revisar los textos)."""
        return re.sub(r"\{\{(\d+)\}\}", lambda m: parametros[int(m.group(1)) - 1], self.cuerpo)

    @property
    def parametros_esperados(self) -> int:
        """Los del cuerpo y, si tiene botón con enlace, uno más (el final del enlace)."""
        return self.variables + (1 if self.boton else 0)

    def para_registrar(self, ejemplo_documento: str | None = None) -> dict:
        """Cuerpo de ``POST /{cuenta}/message_templates``. Con ``documento``, Meta pide el
        ``header_handle`` de un PDF de ejemplo ya subido (``ejemplo_documento``)."""
        componentes: list[dict] = []
        if self.documento:
            if not ejemplo_documento:
                raise ValueError(f"{self.nombre} lleva un PDF: hace falta un PDF de ejemplo subido a Meta")
            componentes.append({"type": "HEADER", "format": "DOCUMENT",
                                "example": {"header_handle": [ejemplo_documento]}})
        componentes.append(
            {"type": "BODY", "text": self.cuerpo, "example": {"body_text": [list(self.ejemplos)]}})
        # Con los dos tipos de botón, Meta pide primero las respuestas rápidas y después el enlace.
        botones: list[dict] = [{"type": "QUICK_REPLY", "text": texto} for texto in self.respuestas]
        if self.boton:
            botones.append({
                "type": "URL", "text": self.boton.texto, "url": self.boton.url,
                "example": [self.boton.url.replace("{{1}}", self.boton.ejemplo)],
            })
        if botones:
            componentes.append({"type": "BUTTONS", "buttons": botones})
        return {
            "name": self.nombre,
            "language": self.idioma,
            "category": self.categoria,
            "components": componentes,
        }


TURNOS_ASIGNADOS = Plantilla(
    nombre="turnos_asignados",
    cuerpo=("Hola, {{1}}. La bodega {{2}} te asignó los días para tu {{3}}: del {{4}} al {{5}} "
            "(sin domingos), {{6}} en total. El detalle de cada día está en «Mis turnos» de este WhatsApp."),
    ejemplos=("Pérez Juan", "Chimbas", "Syrah", "lunes 02/03", "sábado 07/03", "12 camiones"),
    descripcion="Al productor, cuando la bodega le asigna los días de una oferta (infra/038).",
)

OFERTA_POSTERGADA = Plantilla(
    nombre="oferta_postergada",
    cuerpo=("Hola, {{1}}. La bodega {{2}} postergó tu {{3}} porque todavía le falta grado. "
            "Te vamos a asignar días nuevos a partir del {{4}}. Los vas a ver en «Mis turnos»."),
    ejemplos=("Pérez Juan", "Chimbas", "Syrah", "lunes 16/03"),
    descripcion="Al productor, cuando la bodega detiene una oferta por falta de grado (infra/038).",
)

MOSTO_VIRGEN_DEMORADO = Plantilla(
    nombre="mosto_virgen_demorado",
    cuerpo=("URGENTE mosto virgen: el camión {{1}} ({{2}}, compra N.º {{3}}) lleva {{4}} h en {{5}} "
            "sin descargarse. Hay que descargarlo o pasarlo al concentrador."),
    ejemplos=("AB123CD", "Viñedos del Sur", "4512", "6.5", "Chimbas"),
    descripcion="Al personal elegido en Parámetros de Mosto, cuando un camión pasa las horas límite (infra/040).",
)

LLEGADA_MICRO = Plantilla(
    nombre="llegada_micro",
    cuerpo="Llegó el micro de personal del recorrido «{{1}}».",
    ejemplos=("Rawson",),
    descripcion="Al personal del recorrido, cuando la guardia toca «Llegó el micro» (infra/042).",
)

MANTENIMIENTO_SEMANAL = Plantilla(
    nombre="mantenimiento_semanal",
    cuerpo=("Hola, {{1}}. Mantenimiento de esta semana: {{2}}. Cuando termines cada trabajo, "
            "contanos por este WhatsApp qué hiciste."),
    ejemplos=("Juan", "2 vencidos y 3 para esta semana: BOM-0001 Bomba centrífuga, Revisión semanal (vencido)"),
    descripcion=("Los lunes, a cada persona de Mantenimiento cargada en «Personal en el bot»: lo vencido y "
                 "lo que vence en la semana en su bodega (infra/047). Se prende en Parámetros de preventivo."),
)

# Enlace para elegir la clave (infra/048). No lleva la clave: lleva un código de un solo uso que
# vence a las 24 horas. {{1}}: a qué le dieron acceso; {{2}}: con qué usuario entra.
# Sin «clave», «código» ni «acceso»: Meta rechazó esas versiones como si fueran de autenticación
# (INCORRECT_CATEGORY). Se presentan como aviso de configuración (UTILITY).
_CUERPO_ENLACE_GESTION = ("Hola. Ya está lista tu cuenta de {{1}}, usuario {{2}}. Tocá el botón para terminar "
                          "de configurarla. El enlace vence en 24 horas.")
_CUERPO_ENLACE_GUARDIA = ("Hola. Ya está lista {{1}} para el puesto {{2}}. Tocá el botón para terminar de "
                          "configurarla. El enlace vence en 24 horas.")
_EJEMPLO_CODIGO = "Xk3v9QwErTy7uIoPaSdFgHjKlZxCvBnM1234567890a"

ENLACE_CLAVE_GESTION = Plantilla(
    nombre="enlace_clave_gestion",
    cuerpo=_CUERPO_ENLACE_GESTION,
    ejemplos=("Gestión de Suite Juviar", "ana.perez@enav.com.ar"),
    descripcion=("A un usuario de Gestión con celular cargado, cuando RRHH o Sistemas lo da de alta o le "
                 "restablece la contraseña y elige mandarle el enlace por WhatsApp (infra/048)."),
    boton=BotonUrl("Configurar", "https://juviar-enav.com.ar/restablecer/?t={{1}}", _EJEMPLO_CODIGO),
)

ENLACE_CLAVE_GUARDIA = Plantilla(
    nombre="enlace_clave_guardia",
    cuerpo=_CUERPO_ENLACE_GUARDIA,
    ejemplos=("la consola de guardia de Chimbas", "porton.chimbas"),
    descripcion=("Al celular de una tablet de guardia, cuando la bodega la da de alta o le pide clave nueva "
                 "y elige mandar el enlace por WhatsApp (infra/048)."),
    boton=BotonUrl("Configurar", "https://bot.juviar-enav.com.ar/guardia/clave?t={{1}}", _EJEMPLO_CODIGO),
)

# Fase 1 de la fila (infra/050). Todavía NO están enviadas a Meta: hasta que se aprueben, el
# aviso sale como texto (llega si la persona escribió en las últimas 24 h).
INVITACION_CONTACTO = Plantilla(
    nombre="invitacion_contacto",
    cuerpo=("Hola. {{1}} te sumó como contacto suyo en este WhatsApp de la bodega: vas a recibir los "
            "avisos de turnos y los comprobantes de descarga. Si estás de acuerdo, respondé «Sí» a este mensaje."),
    ejemplos=("Pérez Juan",),
    descripcion=("Al celular de un chofer o contratista, cuando quien administra los contactos de un "
                 "productor lo invita desde «Mis contactos» del bot. Queda agregado sólo si contesta «Sí»."),
)

CAMION_LLAMADO = Plantilla(
    nombre="camion_llamado",
    cuerpo="Pasá a báscula: el camión {{1}} ya puede entrar en {{2}}. Acercate al portón.",
    ejemplos=("AB123CD", "Chimbas"),
    descripcion=("Al celular que dejó el chofer en el portón, cuando la guardia (o Báscula) llama a su "
                 "camión. No sale pasados 20 minutos ni si el camión ya no está llamado."),
)

COMPROBANTE_DESCARGA = Plantilla(
    nombre="comprobante_descarga",
    cuerpo=("Hola, {{1}}. Te mandamos el comprobante de la descarga CIU {{2}} del {{3}} en {{4}}: "
            "{{5}} netos. También lo podés pedir desde el menú de este WhatsApp."),
    ejemplos=("Pérez Juan", "17377", "10/02/2026", "Chimbas", "12.340 kg"),
    descripcion=("A los celulares con «ver informes» de un productor, una sola vez por descarga, cuando la "
                 "descarga aparece en el sistema. Lleva el PDF del Comprobante de Ingreso de Uva."),
    documento=True,
)

# Fase 2 de la fila (infra/051). Todavía NO están enviadas a Meta: hasta que se aprueben, el aviso
# sale como texto con los botones «Confirmo» / «No puedo» (llega si la persona escribió en las
# últimas 24 h). Las dos primeras llevan los botones de respuesta rápida.
CONFIRMO, NO_PUEDO = "Confirmo", "No puedo"

TURNO_REPROGRAMADO_LLUVIA = Plantilla(
    nombre="turno_reprogramado_lluvia",
    cuerpo=("Hola, {{1}}. Por la lluvia, la bodega {{2}} pasó tus camiones del {{3}} al {{4}}. "
            "¿Podés venir? Tocá «Confirmo» o «No puedo»."),
    ejemplos=("Pérez Juan", "Chimbas", "lunes 02/03", "martes 03/03 y miércoles 04/03"),
    descripcion=("A los celulares del productor que piden turnos o ven informes, cuando la bodega usa "
                 "«Día de lluvia» y su turno pasa a otro día. Lo que contesta queda en Gestión."),
    respuestas=(CONFIRMO, NO_PUEDO),
)

COSECHA_ORGANICA_CERRADA = Plantilla(
    nombre="cosecha_organica_cerrada",
    cuerpo=("Hola, {{1}}. La bodega {{2}} cerró la cosecha de uva orgánica: desde ahora tu uva se "
            "recibe como convencional, en los mismos días. ¿Estás de acuerdo? Tocá «Confirmo» o «No puedo»."),
    ejemplos=("Pérez Juan", "Chimbas"),
    descripcion=("A los celulares del productor que piden turnos o ven informes, cuando la bodega cierra la "
                 "cosecha orgánica y tenía turnos u ofertas orgánicos. Lo que contesta queda en Gestión."),
    respuestas=(CONFIRMO, NO_PUEDO),
)

TURNO_SUSPENDIDO_LLUVIA = Plantilla(
    nombre="turno_suspendido_lluvia",
    cuerpo=("Hola, {{1}}. Por la lluvia, la bodega {{2}} suspendió tus camiones del {{3}} y en los "
            "próximos días no hay lugar. La bodega te va a avisar el día nuevo."),
    ejemplos=("Pérez Juan", "Chimbas", "lunes 02/03"),
    descripcion=("Al productor, cuando su turno del día de lluvia no entra en ningún día con cupo: queda en "
                 "Gestión «Para reasignar»."),
)

REPROGRAMACION_ANULADA = Plantilla(
    nombre="reprogramacion_anulada",
    cuerpo=("Hola, {{1}}. La bodega {{2}} dejó sin efecto el cambio por lluvia: tus camiones vuelven "
            "al {{3}}. Lo ves en «Mis turnos»."),
    ejemplos=("Pérez Juan", "Chimbas", "lunes 02/03"),
    descripcion=("Al productor que ya había recibido el aviso de lluvia, cuando la bodega deshace la "
                 "reprogramación."),
)

# Órdenes de trabajo internas de Mantenimiento (infra/054). Todavía NO está enviada a Meta: hasta que
# se apruebe, el aviso sale como texto (llega si la persona escribió en las últimas 24 h).
ORDEN_TRABAJO_NUEVA = Plantilla(
    nombre="orden_trabajo_nueva",
    cuerpo=("Orden de trabajo nueva {{1}} para {{2}}: {{3}}. La pidió {{4}}. Entrá a Gestión → Equipos y "
            "activos → Órdenes de trabajo para aprobarla o rechazarla."),
    ejemplos=("OT-0012", "BOM-0001 Bomba centrífuga", "pierde aceite por el sello", "operario de turno"),
    descripcion=("Al jefe de Mantenimiento (los celulares elegidos en Parámetros → Órdenes de trabajo), "
                 "cuando alguien pide una orden de trabajo y el aviso está puesto por WhatsApp."),
)

# Cartelera del personal (infra/056). Todavía NO está enviada a Meta: hasta que se apruebe, el aviso
# sale como texto con el enlace y el botón «Leído» (llega si la persona escribió en las últimas 24 h).
# Lleva los dos botones: «Leído» (respuesta rápida, vuelve con el número del mensaje) y «Ver aviso»
# (el enlace personal, que muestra el aviso completo con su adjunto).
LEIDO = "Leído"

AVISO_CARTELERA = Plantilla(
    nombre="aviso_cartelera",
    cuerpo=("Aviso de {{1}}: {{2}}. Tocá «Ver aviso» para leerlo completo y «Leído» para confirmar "
            "que lo leíste."),
    ejemplos=("Recursos Humanos", "Cambio de horario del comedor desde el lunes"),
    descripcion=("A cada persona del personal con celular en «Personal en el bot», cuando RRHH publica un "
                 "aviso en la cartelera de Gestión. Uno por persona (no hay grupos)."),
    boton=BotonUrl("Ver aviso", "https://bot.juviar-enav.com.ar/cartelera?t={{1}}", _EJEMPLO_CODIGO),
    respuestas=(LEIDO,),
)

# Selección de personal (infra/061). Todavía NO están enviadas a Meta: hasta que se aprueben, el
# aviso sale como texto (llega si la persona escribió en las últimas 24 h). La citación y el
# recordatorio llevan los botones «Confirmo» / «Necesito otro horario»; el postulante puede
# responder BAJA para no recibir más mensajes de Selección.
OTRO_HORARIO = "Necesito otro horario"

SELECCION_POSTULACION_RECIBIDA = Plantilla(
    nombre="seleccion_postulacion_recibida",
    cuerpo=("Hola, {{1}}. Recibimos tu postulación para {{2}}. Si avanzás en la búsqueda te vamos a "
            "escribir por este medio. Si no querés recibir más mensajes, respondé BAJA."),
    ejemplos=("Ana", "Operario de bodega"),
    descripcion="Al postulante, cuando se postula por el link o QR de una búsqueda de Selección.",
)

SELECCION_ENTREVISTA_CITADA = Plantilla(
    nombre="seleccion_entrevista_citada",
    cuerpo=("Hola, {{1}}. Te citamos a una entrevista para {{2}} el {{3}} en {{4}}. ¿Podés venir? "
            "Tocá «Confirmo» o «Necesito otro horario»."),
    ejemplos=("Ana", "Operario de bodega", "lunes 02/03 a las 09:30", "Oficina de RRHH"),
    descripcion=("Al postulante, cuando RRHH agenda (o reprograma) una entrevista en Gestión. Lo que "
                 "contesta queda en la agenda de entrevistas."),
    respuestas=(CONFIRMO, OTRO_HORARIO),
)

SELECCION_ENTREVISTA_RECORDATORIO = Plantilla(
    nombre="seleccion_entrevista_recordatorio",
    cuerpo=("Hola, {{1}}. Te recordamos la entrevista para {{2}} mañana {{3}} en {{4}}. Si no podés "
            "venir, tocá «Necesito otro horario»."),
    ejemplos=("Ana", "Operario de bodega", "lunes 02/03 a las 09:30", "Oficina de RRHH"),
    descripcion="Al postulante, el día anterior a la entrevista (hora en Parámetros de Selección).",
    respuestas=(CONFIRMO, OTRO_HORARIO),
)

SELECCION_NO_SELECCIONADO = Plantilla(
    nombre="seleccion_no_seleccionado",
    cuerpo=("Hola, {{1}}. Gracias por postularte para {{2}}. En esta oportunidad seguimos con otros "
            "perfiles. Te vamos a tener en cuenta para próximas búsquedas."),
    ejemplos=("Ana", "Operario de bodega"),
    descripcion="Al postulante, cuando RRHH lo pasa a «Descartado» en una búsqueda.",
)

SELECCION_EVALUACION_ENTREVISTA = Plantilla(
    nombre="seleccion_evaluacion_entrevista",
    cuerpo=("Hola, {{1}}. Te pedimos tu evaluación de la entrevista a {{2}} para {{3}}. Tocá el botón "
            "para completarla; el enlace vence en unos días."),
    ejemplos=("Jefe de bodega", "Ana Gómez", "Operario de bodega"),
    descripcion="A quien entrevistó, cuando RRHH le manda el enlace personal para evaluar la entrevista.",
    boton=BotonUrl("Evaluar", "https://juviar-enav.com.ar/evaluacion/?t={{1}}", _EJEMPLO_CODIGO),
)

CATALOGO: dict[str, Plantilla] = {
    p.nombre: p for p in (TURNOS_ASIGNADOS, OFERTA_POSTERGADA, MOSTO_VIRGEN_DEMORADO, LLEGADA_MICRO,
                          MANTENIMIENTO_SEMANAL, ENLACE_CLAVE_GESTION, ENLACE_CLAVE_GUARDIA,
                          INVITACION_CONTACTO, CAMION_LLAMADO, COMPROBANTE_DESCARGA,
                          TURNO_REPROGRAMADO_LLUVIA, COSECHA_ORGANICA_CERRADA, TURNO_SUSPENDIDO_LLUVIA,
                          REPROGRAMACION_ANULADA, ORDEN_TRABAJO_NUEVA, AVISO_CARTELERA,
                          SELECCION_POSTULACION_RECIBIDA, SELECCION_ENTREVISTA_CITADA,
                          SELECCION_ENTREVISTA_RECORDATORIO, SELECCION_NO_SELECCIONADO,
                          SELECCION_EVALUACION_ENTREVISTA)
}


def parametros_limpios(parametros) -> list[str]:
    """Texto de cada parámetro como lo acepta Meta: sin saltos de línea ni espacios de más."""
    return [re.sub(r"\s+", " ", str(p)).strip()[:MAXIMO_PARAMETRO] for p in parametros]


def armar(nombre: str | None, parametros) -> tuple[Plantilla, list[str]] | None:
    """La plantilla y sus parámetros listos, o None si no hay plantilla o los datos no cierran
    (entonces el aviso sale como texto)."""
    plantilla = CATALOGO.get(nombre or "")
    if plantilla is None or not isinstance(parametros, list | tuple):
        return None
    limpios = parametros_limpios(parametros)
    if len(limpios) != plantilla.parametros_esperados or not all(limpios):
        return None
    return plantilla, limpios
