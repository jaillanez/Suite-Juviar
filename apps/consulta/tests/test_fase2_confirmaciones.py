"""Fase 2 de la fila (infra/051): «Confirmo» / «No puedo» por WhatsApp y oferta con la orgánica cerrada."""
from datetime import date

from consulta_publica.bot.dialogo import OFERTA_VARIEDAD, OFERTA_VINEDO, Cuenta, Estado, responder
from consulta_publica.bot.meta import extraer_mensajes
from consulta_publica.bot.meta_cloud import ErrorPlantilla
from consulta_publica.bot.plantillas import (
    CATALOGO,
    COSECHA_ORGANICA_CERRADA,
    TURNO_REPROGRAMADO_LLUVIA,
)
from consulta_publica.bot.repositorio import Pendiente
from consulta_publica.bot.turnos import Borrador
from consulta_publica.bot.worker import (
    atender_confirmacion,
    enviar_avisos,
    respuesta_confirmacion,
    texto_confirmacion,
)

PRODUCTOR = "5492640000001"


class Salida:
    def __init__(self, con_plantilla=True, rechazada=False):
        self.textos, self.opciones, self.plantillas = [], [], []
        self.rechazada = rechazada
        if con_plantilla:
            self.enviar_plantilla = self._plantilla

    def enviar_texto(self, telefono, texto):
        self.textos.append((telefono, texto))
        return "wamid.t"

    def enviar_opciones(self, telefono, texto, opciones, desde=0):
        self.opciones.append((telefono, texto, list(opciones)))
        return "wamid.o"

    def _plantilla(self, telefono, nombre, idioma, parametros, boton_url=None, documento=None, respuestas=None):
        if self.rechazada:
            raise ErrorPlantilla("no aprobada", 132001)
        self.plantillas.append((telefono, nombre, parametros, respuestas))
        return "wamid.p"


class Bot:
    def __init__(self, pendientes=(), avisos=()):
        self._pendientes = list(pendientes)
        self._avisos = list(avisos)
        self.respuestas, self.cerrados, self.marcados = [], [], []

    def confirmaciones_pendientes(self, telefono):
        return self._pendientes if telefono == PRODUCTOR else []

    def responder_confirmacion(self, telefono, id_, confirma):
        self.respuestas.append((telefono, id_, confirma))
        motivo = next((p["motivo"] for p in self._pendientes if p["id"] == id_), "lluvia")
        return {"estado": "confirmado" if confirma else "no_puede", "motivo": motivo,
                "detalle": "Por lluvia, del lunes 02/03 al martes 03/03"}

    def cerrar(self, id_, estado, respuesta=None, wamid_salida=None, error=None):
        self.cerrados.append((id_, estado, respuesta))

    def reintentar(self, *a):
        raise AssertionError("no debería reintentar")

    def tomar_avisos(self, lote=10):
        filas, self._avisos = self._avisos, []
        return filas

    def marcar_aviso(self, *a):
        self.marcados.append(a)


LLUVIA = {"id": 41, "sede": "chimbas", "motivo": "lluvia", "detalle": "Por lluvia, del lunes 02/03 al martes 03/03",
          "productor": "PRODUCTOR DE PRUEBA"}
CIERRE = {"id": 42, "sede": "chimbas", "motivo": "cierre_organica", "detalle": "Recibir su uva como convencional",
          "productor": "PRODUCTOR DE PRUEBA"}


def pendiente(texto, telefono=PRODUCTOR):
    return Pendiente(1, telefono, texto, 0)


# --- Plantillas con botones de respuesta rápida --------------------------------------------

def test_las_plantillas_de_lluvia_y_cierre_llevan_confirmo_y_no_puedo():
    for plantilla in (TURNO_REPROGRAMADO_LLUVIA, COSECHA_ORGANICA_CERRADA):
        botones = [c for c in plantilla.para_registrar()["components"] if c["type"] == "BUTTONS"]
        assert botones == [{"type": "BUTTONS", "buttons": [{"type": "QUICK_REPLY", "text": "Confirmo"},
                                                           {"type": "QUICK_REPLY", "text": "No puedo"}]}]
    assert not CATALOGO["turno_suspendido_lluvia"].respuestas and not CATALOGO["reprogramacion_anulada"].respuestas
    texto = TURNO_REPROGRAMADO_LLUVIA.texto(["Pérez Juan", "Chimbas", "lunes 02/03", "martes 03/03"])
    assert "del lunes 02/03 al martes 03/03" in texto and "«Confirmo»" in texto


def test_el_boton_de_la_plantilla_vuelve_con_su_dato():
    def mensaje(boton):
        return {"entry": [{"changes": [{"value": {"messages": [
            {"id": "wamid.X", "from": PRODUCTOR, "type": "button", "button": boton}]}}]}]}
    [m] = extraer_mensajes(mensaje({"text": "Confirmo", "payload": "cf:41:si"}))
    assert m.texto == "cf:41:si"
    [m] = extraer_mensajes(mensaje({"text": "Confirmo", "payload": "otra cosa"}))
    assert m.texto == "Confirmo"  # un dato que no es nuestro no se usa


# --- La respuesta del productor -------------------------------------------------------------

def test_reconoce_las_respuestas():
    assert respuesta_confirmacion("cf:41:si") == (41, True)
    assert respuesta_confirmacion("cf:41:no") == (41, False)
    assert respuesta_confirmacion("Confirmo") == (None, True)
    assert respuesta_confirmacion("op:No puedo") == (None, False)
    assert respuesta_confirmacion("no puedo!") == (None, False)
    assert respuesta_confirmacion("Sí, confirmo") == (None, True)
    assert respuesta_confirmacion("hola") is None
    assert respuesta_confirmacion("cf:41:tal vez") is None


def test_el_boton_responde_a_su_aviso():
    bot, salida = Bot([CIERRE, LLUVIA]), Salida()
    assert atender_confirmacion(bot, salida, pendiente("cf:41:si")) is True
    assert bot.respuestas == [(PRODUCTOR, 41, True)]
    assert "Quedó confirmado" in salida.textos[0][1] and "martes 03/03" in salida.textos[0][1]
    assert bot.cerrados[0][1] == "respondido"


def test_escrito_a_mano_responde_al_ultimo_aviso():
    bot, salida = Bot([CIERRE, LLUVIA]), Salida()
    assert atender_confirmacion(bot, salida, pendiente("No puedo")) is True
    assert bot.respuestas == [(PRODUCTOR, 42, False)] and "no estás de acuerdo" in salida.textos[0][1]


def test_sin_aviso_pendiente_sigue_el_dialogo():
    bot = Bot()
    assert atender_confirmacion(bot, Salida(), pendiente("confirmo")) is False
    assert atender_confirmacion(Bot([LLUVIA]), Salida(), pendiente("hola")) is False


def test_textos_de_la_respuesta():
    assert "otro día" in texto_confirmacion({"estado": "no_puede", "motivo": "lluvia"})
    assert "convencional" in texto_confirmacion({"estado": "confirmado", "motivo": "cierre_organica"})
    assert "ya no está vigente" in texto_confirmacion({"estado": "anulada"})
    assert "ya no está vigente" in texto_confirmacion({"estado": "inexistente"})


# --- El aviso con los botones ---------------------------------------------------------------

AVISO = {"id": 9, "telefono": PRODUCTOR, "texto": "Hola. Por la lluvia… Respondé «Confirmo» o «No puedo».",
         "plantilla": "turno_reprogramado_lluvia",
         "parametros": ["PRODUCTOR DE PRUEBA", "Chimbas", "lunes 02/03", "martes 03/03"], "confirmacion_id": 41}


def test_el_aviso_sale_con_la_plantilla_y_el_dato_de_cada_boton():
    bot, salida = Bot(avisos=[AVISO]), Salida()
    assert enviar_avisos(bot, salida) == 1
    assert salida.plantillas == [(PRODUCTOR, "turno_reprogramado_lluvia", AVISO["parametros"], ["cf:41:si", "cf:41:no"])]
    assert bot.marcados == [(9, "wamid.p", None)]


def test_sin_plantilla_aprobada_sale_el_texto_con_los_dos_botones():
    bot, salida = Bot(avisos=[AVISO]), Salida(rechazada=True)
    assert enviar_avisos(bot, salida) == 1
    assert salida.opciones == [(PRODUCTOR, AVISO["texto"], ["Confirmo", "No puedo"])]
    assert "rechazada" in bot.marcados[0][3]


def test_el_aviso_sin_botones_sale_como_siempre():
    suspendido = {**AVISO, "plantilla": "turno_suspendido_lluvia",
                  "parametros": ["PRODUCTOR DE PRUEBA", "Chimbas", "lunes 02/03"]}
    bot, salida = Bot(avisos=[suspendido]), Salida()
    enviar_avisos(bot, salida)
    assert salida.plantillas == [(PRODUCTOR, "turno_suspendido_lluvia", suspendido["parametros"], None)]


# --- Oferta con la cosecha orgánica cerrada ------------------------------------------------

HOY = date(2026, 11, 16)
JUAN = Cuenta("20-1", "G03436", "QUIROGA JUAN CARLOS.", frozenset({"ver_informes", "pedir_turnos"}))


class Turnos:
    def __init__(self, cerrada):
        self.cerrada = cerrada

    def tiene_organico(self, clientecuit, fecha):
        return True

    def organica_cerrada(self, sede):
        assert sede is None  # la planta la elige la bodega (infra/052)
        return self.cerrada

    def variedades(self, clientecuit):
        return ["Cereza"]


def _elegir_sede(turnos):
    return responder("No sé el número", [JUAN], Estado(OFERTA_VINEDO, JUAN.clientecuit, None, Borrador()), HOY,
                     puede_ver_informes=True, puede_pedir_turnos=True, turnos=turnos, hoy_turnos=HOY)


def test_con_la_organica_cerrada_no_pregunta_y_va_como_convencional():
    respuesta = _elegir_sede(Turnos(cerrada=True))
    assert respuesta.estado.paso == OFERTA_VARIEDAD and respuesta.estado.turno.organica is False
    assert "ya cerró la cosecha orgánica" in respuesta.texto and "convencional" in respuesta.texto


def test_con_la_organica_abierta_pregunta_como_siempre():
    respuesta = _elegir_sede(Turnos(cerrada=False))
    assert "¿Esta uva es orgánica?" in respuesta.texto
