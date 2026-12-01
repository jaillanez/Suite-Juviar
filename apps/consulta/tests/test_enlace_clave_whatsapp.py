"""Enlace por WhatsApp para elegir la clave (infra/048): plantilla con botón, texto de respaldo y
el código fuera de los registros."""

import logging

from consulta_publica.bot.meta_cloud import ErrorMeta, ErrorPlantilla
from consulta_publica.bot.plantillas import (
    CATALOGO,
    ENLACE_CLAVE_GESTION,
    ENLACE_CLAVE_GUARDIA,
    armar,
)
from consulta_publica.bot.worker import enviar_avisos_personal

TELEFONO = "5492644567890"
CODIGO = "Xk3v9QwErTy7uIoPaSdFgHjKlZxCvBnM1234567890a"
TEXTO = f"Hola. Te dieron acceso a la consola de guardia de Chimbas con el usuario porton.chimbas. https://bot.juviar-enav.com.ar/guardia/clave#{CODIGO}"


def _aviso(plantilla="enlace_clave_guardia"):
    return {"id": 7, "telefono": TELEFONO, "tipo": "clave", "recorrido": None, "texto": TEXTO, "opciones": None,
            "plantilla": plantilla, "parametros": ["la consola de guardia de Chimbas", "porton.chimbas", CODIGO]}


class Bot:
    def __init__(self, avisos):
        self.avisos, self.marcas = avisos, []

    def tomar_avisos_personal(self):
        return self.avisos

    def marcar_aviso_personal(self, id_, wamid, error, nota=None):
        self.marcas.append((id_, wamid, error, nota))


class Meta:
    def __init__(self, rechaza_plantilla=False, falla_texto=False):
        self.rechaza_plantilla, self.falla_texto = rechaza_plantilla, falla_texto
        self.plantillas, self.textos = [], []

    def enviar_plantilla(self, telefono, nombre, idioma, parametros, boton_url=None):
        if self.rechaza_plantilla:
            raise ErrorPlantilla("plantilla no aprobada", 132001)
        self.plantillas.append((nombre, idioma, parametros, boton_url))
        return "wamid-plantilla"

    def enviar_texto(self, telefono, texto):
        if self.falla_texto:
            raise ErrorMeta(f"POST /messages: HTTP 400 {{\"body\": \"{texto}\"}}")
        self.textos.append(texto)
        return "wamid-texto"


def test_las_plantillas_de_enlace_tienen_boton_con_el_codigo_al_final():
    for plantilla in (ENLACE_CLAVE_GESTION, ENLACE_CLAVE_GUARDIA):
        assert plantilla.nombre in CATALOGO and plantilla.categoria == "UTILITY" and plantilla.idioma == "es_AR"
        assert plantilla.variables == 2 and plantilla.parametros_esperados == 3
        assert "configurarla" in plantilla.cuerpo and "24 horas" in plantilla.cuerpo
        # Meta rechazó estas palabras como si fuera de autenticación (INCORRECT_CATEGORY).
        assert not {"clave", "código", "contraseña", "acceso"} & set(plantilla.cuerpo.lower().replace(".", " ").split())
        assert "clave" not in plantilla.boton.texto.lower()
        assert not plantilla.cuerpo.startswith("{{") and not plantilla.cuerpo.endswith("}}")
        assert plantilla.boton.url.endswith("{{1}}") and plantilla.boton.url.startswith("https://")
        assert len(plantilla.boton.texto) <= 25
        registro = plantilla.para_registrar()
        boton = registro["components"][1]["buttons"][0]
        assert boton["type"] == "URL" and "{{1}}" not in boton["example"][0]
    assert ENLACE_CLAVE_GESTION.boton.url == "https://juviar-enav.com.ar/restablecer/?t={{1}}"
    assert ENLACE_CLAVE_GUARDIA.boton.url == "https://bot.juviar-enav.com.ar/guardia/clave?t={{1}}"


def test_armar_pide_el_codigo_ademas_de_las_variables_del_cuerpo():
    assert armar("enlace_clave_guardia", ["la consola", "porton.chimbas"]) is None
    assert armar("enlace_clave_guardia", ["la consola", "porton.chimbas", CODIGO])[1][-1] == CODIGO


def test_el_enlace_sale_con_la_plantilla_y_el_codigo_en_el_boton():
    bot, meta = Bot([_aviso()]), Meta()
    assert enviar_avisos_personal(bot, meta) == 1
    assert meta.plantillas == [("enlace_clave_guardia", "es_AR",
                                ["la consola de guardia de Chimbas", "porton.chimbas"], CODIGO)]
    assert bot.marcas == [(7, "wamid-plantilla", None, None)]


def test_sin_plantilla_aprobada_sale_el_texto_con_el_enlace():
    bot, meta = Bot([_aviso()]), Meta(rechaza_plantilla=True)
    assert enviar_avisos_personal(bot, meta) == 1
    assert meta.textos == [TEXTO]
    assert bot.marcas[0][:3] == (7, "wamid-texto", None) and "salió como texto" in bot.marcas[0][3]


def test_el_codigo_no_va_al_registro_ni_a_la_cola_si_falla(caplog):
    bot, meta = Bot([_aviso()]), Meta(rechaza_plantilla=True, falla_texto=True)
    with caplog.at_level(logging.DEBUG):
        assert enviar_avisos_personal(bot, meta) == 0
    (id_, wamid, error, _), = bot.marcas
    assert id_ == 7 and wamid is None and CODIGO not in error and "[código]" in error
    assert CODIGO not in caplog.text


def test_por_chattigo_o_simulador_sale_el_texto():
    class SoloTexto:
        def __init__(self):
            self.textos = []

        def enviar_texto(self, telefono, texto):
            self.textos.append(texto)
            return "w"

    bot, salida = Bot([_aviso("enlace_clave_gestion")]), SoloTexto()
    assert enviar_avisos_personal(bot, salida) == 1
    assert salida.textos == [TEXTO]


def test_meta_recibe_el_codigo_como_parametro_del_boton():
    import json

    import httpx
    from consulta_publica.bot.meta_cloud import ClienteMeta, ConfigMeta

    pedidos = []

    def responder(pedido):
        pedidos.append(json.loads(pedido.content))
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})

    cliente = ClienteMeta(ConfigMeta(token="t", numero_id="1"), httpx.Client(transport=httpx.MockTransport(responder)))
    assert cliente.enviar_plantilla(TELEFONO, "enlace_clave_guardia", "es_AR", ["a", "b"], boton_url=CODIGO) == "wamid.1"
    componentes = pedidos[0]["template"]["components"]
    assert componentes[0] == {"type": "body", "parameters": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}
    assert componentes[1] == {"type": "button", "sub_type": "url", "index": "0",
                              "parameters": [{"type": "text", "text": CODIGO}]}


def test_actualizar_manda_el_texto_nuevo_solo_si_meta_lo_permite():
    from consulta_publica.bot.registrar_plantillas import registrar

    class Cliente:
        def __init__(self):
            self.editadas, self.creadas = [], []

        def plantillas(self, nombre):
            estados = {"enlace_clave_guardia": "REJECTED", "enlace_clave_gestion": "PENDING"}
            return [{"id": "123", "name": nombre, "language": "es_AR", "status": estados.get(nombre, "APPROVED")}]

        def editar_plantilla(self, plantilla_id, cuerpo):
            self.editadas.append((plantilla_id, cuerpo["components"][0]["text"]))
            return {"success": True}

        def crear_plantilla(self, cuerpo):
            self.creadas.append(cuerpo)
            return {}

    cliente, salida = Cliente(), []
    fallas = registrar(cliente, salida=salida.append,
                       actualizar=frozenset({"enlace_clave_guardia", "enlace_clave_gestion"}))
    assert fallas == 0 and not cliente.creadas
    assert cliente.editadas == [("123", ENLACE_CLAVE_GUARDIA.cuerpo)]
    assert "enlace_clave_gestion: PENDING; Meta no deja cambiarla en este estado" in salida
