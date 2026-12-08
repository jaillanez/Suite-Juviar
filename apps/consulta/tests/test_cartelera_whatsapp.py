"""Cartelera del personal por WhatsApp (infra/056): plantilla con «Leído» y «Ver aviso», texto de
respaldo, «Leído» / «1» del empleado y el aviso de entrega de Meta."""

import json

import httpx
from consulta_publica.bot.meta import extraer_entregas, extraer_mensajes
from consulta_publica.bot.meta_cloud import ClienteMeta, ConfigMeta, ErrorPlantilla
from consulta_publica.bot.plantillas import AVISO_CARTELERA, CATALOGO, armar
from consulta_publica.bot.repositorio import Personal
from consulta_publica.bot.worker import (
    SIN_AVISOS_PENDIENTES,
    atender_lectura,
    enviar_avisos_personal,
    respuesta_lectura,
    respuesta_personal,
)

TELEFONO = "5492640000009"
CODIGO = "Xk3v9QwErTy7uIoPaSdFgHjKlZxCvBnM1234567890a"
TEXTO = f"Aviso de Recursos Humanos: Horario.\n\nTexto.\n\nAviso completo: https://x/cartelera?t={CODIGO}"


def _aviso():
    return {"id": 41, "telefono": TELEFONO, "tipo": "cartelera", "recorrido": None, "texto": TEXTO, "opciones": None,
            "plantilla": "aviso_cartelera", "parametros": ["Recursos Humanos", "Horario", CODIGO]}


class Bot:
    def __init__(self, avisos=(), lectura=None, pregunta=None):
        self.avisos, self.marcas, self.lecturas = list(avisos), [], []
        self.lectura, self.pregunta = lectura, pregunta

    def tomar_avisos_personal(self):
        return self.avisos

    def marcar_aviso_personal(self, id_, wamid, error, nota=None):
        self.marcas.append((id_, wamid, error, nota))

    def confirmar_lectura_cartelera(self, telefono, aviso):
        self.lecturas.append((telefono, aviso))
        return self.lectura

    def pregunta_mantenimiento(self, telefono):
        return self.pregunta


class Meta:
    def __init__(self, rechaza=False):
        self.rechaza, self.plantillas, self.opciones = rechaza, [], []

    def enviar_plantilla(self, telefono, nombre, idioma, parametros, boton_url=None, respuestas=None):
        if self.rechaza:
            raise ErrorPlantilla("plantilla no aprobada", 132001)
        self.plantillas.append((nombre, parametros, boton_url, respuestas))
        return "wamid-plantilla"

    def enviar_opciones(self, telefono, texto, opciones, desde=0):
        self.opciones.append((texto, opciones))
        return "wamid-opciones"

    def enviar_texto(self, telefono, texto):
        raise AssertionError("no debería salir texto solo")


class Simulador:
    def __init__(self):
        self.textos = []

    def enviar_texto(self, telefono, texto):
        self.textos.append(texto)
        return "wamid-sim"


class Pendiente:
    def __init__(self, texto, tipo="text"):
        self.id, self.telefono, self.texto, self.intentos, self.tipo, self.media_id = 1, TELEFONO, texto, 0, tipo, None


def test_la_plantilla_lleva_leido_y_el_enlace_en_ese_orden():
    assert AVISO_CARTELERA.nombre in CATALOGO and AVISO_CARTELERA.parametros_esperados == 3
    assert AVISO_CARTELERA.texto(["Recursos Humanos", "Horario"]).startswith("Aviso de Recursos Humanos: Horario.")
    [_, botones] = AVISO_CARTELERA.para_registrar()["components"]
    assert [b["type"] for b in botones["buttons"]] == ["QUICK_REPLY", "URL"]
    assert botones["buttons"][0]["text"] == "Leído" and "{{1}}" not in botones["buttons"][1]["example"][0]
    assert armar("aviso_cartelera", ["Recursos Humanos", "Horario"]) is None


def test_por_meta_sale_la_plantilla_con_el_numero_del_mensaje_en_leido():
    bot, meta = Bot([_aviso()]), Meta()
    assert enviar_avisos_personal(bot, meta) == 1
    assert meta.plantillas == [("aviso_cartelera", ["Recursos Humanos", "Horario"], CODIGO, ["lc:41"])]
    assert bot.marcas == [(41, "wamid-plantilla", None, None)]


def test_sin_plantilla_aprobada_sale_el_texto_con_el_boton_leido():
    bot, meta = Bot([_aviso()]), Meta(rechaza=True)
    assert enviar_avisos_personal(bot, meta) == 1
    assert meta.opciones == [(TEXTO, ["Leído"])]
    assert "rechazada" in bot.marcas[0][3]


def test_en_el_simulador_sale_el_texto():
    bot, salida = Bot([_aviso()]), Simulador()
    assert enviar_avisos_personal(bot, salida) == 1
    assert salida.textos == [TEXTO]


def test_el_boton_de_enlace_va_despues_de_las_respuestas():
    pedidos = []

    def manejar(pedido):
        pedidos.append(json.loads(pedido.content))
        return httpx.Response(200, json={"messages": [{"id": "wamid.X"}]})

    cliente = ClienteMeta(ConfigMeta("TOKEN", "123"), httpx.Client(transport=httpx.MockTransport(manejar)))
    cliente.enviar_plantilla(TELEFONO, "aviso_cartelera", "es_AR", ["RRHH", "Horario"], boton_url=CODIGO,
                             respuestas=["lc:41"])
    botones = [c for c in pedidos[0]["template"]["components"] if c["type"] == "button"]
    assert [(b["sub_type"], b["index"]) for b in botones] == [("quick_reply", "0"), ("url", "1")]


def test_que_se_entiende_como_leido():
    assert respuesta_lectura("lc:41") == (False, 41)
    assert respuesta_lectura("Leído") == (False, None)
    assert respuesta_lectura("op:Leído") == (False, None)
    assert respuesta_lectura("ya lo leí!") == (False, None)
    assert respuesta_lectura(" 1 ") == (True, None)
    assert respuesta_lectura("hola") is None and respuesta_lectura("12") is None


def test_leido_confirma_y_contesta():
    persona = Personal("PRUEBA, ANA", "ENAV", "personal")
    bot = Bot(lectura={"estado": "leido", "titulo": "Horario"})
    texto, registro, _ = respuesta_personal(bot, Simulador(), Pendiente("lc:41"), persona)
    assert "Horario" in texto and registro and bot.lecturas == [(TELEFONO, 41)]
    # «Leído» sin nada pendiente: se le dice; un «1» suelto sigue el camino de siempre.
    assert atender_lectura(Bot(), Pendiente("Leído"), persona) == SIN_AVISOS_PENDIENTES
    assert atender_lectura(Bot(), Pendiente("1"), persona) is None
    # Con una pregunta de Mantenimiento abierta, el «1» es para Mantenimiento.
    tecnico = Personal("PRUEBA, BETO", "ENAV", "personal", mantenimiento=True)
    bot = Bot(lectura={"estado": "leido", "titulo": "Horario"}, pregunta={"id": 3})
    assert atender_lectura(bot, Pendiente("1"), tecnico) is None and not bot.lecturas


def test_meta_trae_el_boton_leido_y_los_avisos_de_entrega():
    payload = {"entry": [{"changes": [{"value": {
        "metadata": {"phone_number_id": "123"},
        "messages": [{"id": "wamid.IN", "from": TELEFONO, "type": "button", "timestamp": "1765000000",
                      "button": {"payload": "lc:41", "text": "Leído"}}],
        "statuses": [{"id": "wamid.OUT", "status": "delivered", "timestamp": "1765000000"},
                     {"id": "wamid.OUT2", "status": "sent"},
                     {"id": "wamid.OUT3", "status": "read"}],
    }}]}]}
    [mensaje] = extraer_mensajes(payload, "123")
    assert mensaje.texto == "lc:41"
    assert [e.wamid for e in extraer_entregas(payload, "123")] == ["wamid.OUT", "wamid.OUT3"]
    assert extraer_entregas(payload, "999") == []
