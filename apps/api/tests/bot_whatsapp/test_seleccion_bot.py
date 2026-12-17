"""Avisos de Selección a postulantes por WhatsApp (infra/061): plantillas con «Confirmo» /
«Necesito otro horario», texto de respaldo, respuestas y BAJA."""

from types import SimpleNamespace

from consulta_publica.bot.meta_cloud import ErrorPlantilla
from consulta_publica.bot.plantillas import CATALOGO
from consulta_publica.bot.worker import (
    SELECCION_BAJA,
    SELECCION_OTRO_HORARIO,
    atender_seleccion,
    enviar_avisos_personal,
    respuesta_seleccion,
)

TELEFONO = "5492640000007"  # inventado
CODIGO = "Xk3v9QwErTy7uIoPaSdFgHjKlZxCvBnM1234567890a"


def aviso(plantilla, parametros, id_=51):
    return {"id": id_, "telefono": TELEFONO, "tipo": "seleccion", "recorrido": None, "opciones": None,
            "texto": "Hola, Postulante Prueba. Te citamos a una entrevista. Respondé «Confirmo» o «Necesito otro horario».",
            "plantilla": plantilla, "parametros": parametros}


class Bot:
    def __init__(self, avisos=(), responde=True, baja=True):
        self.avisos, self.marcas, self.respuestas, self.bajas = list(avisos), [], [], []
        self.responde, self.baja = responde, baja
        self.cerrados = []

    def tomar_avisos_personal(self):
        return self.avisos

    def marcar_aviso_personal(self, id_, wamid, error, nota=None):
        self.marcas.append((id_, wamid, error, nota))

    def responder_seleccion(self, telefono, aviso, respuesta):
        self.respuestas.append((telefono, aviso, respuesta))
        return {"estado": "registrado"} if self.responde else None

    def baja_seleccion(self, telefono):
        self.bajas.append(telefono)
        return self.baja

    def cerrar(self, id_, estado, respuesta=None, error=None, wamid_salida=None):
        self.cerrados.append((id_, estado, respuesta))

    def reintentar(self, *args):
        raise AssertionError("no debería reintentar")


class Meta:
    def __init__(self, rechaza=False):
        self.rechaza, self.plantillas, self.opciones, self.textos = rechaza, [], [], []

    def enviar_plantilla(self, telefono, nombre, idioma, parametros, boton_url=None, respuestas=None):
        if self.rechaza:
            raise ErrorPlantilla("plantilla no aprobada", 132001)
        self.plantillas.append((nombre, parametros, boton_url, respuestas))
        return "wamid-plantilla"

    def enviar_opciones(self, telefono, texto, opciones, desde=0):
        self.opciones.append((texto, opciones))
        return "wamid-opciones"

    def enviar_texto(self, telefono, texto):
        self.textos.append(texto)
        return "wamid-texto"


def test_las_plantillas_de_seleccion_estan_en_el_catalogo():
    nombres = {"seleccion_postulacion_recibida", "seleccion_entrevista_citada", "seleccion_entrevista_recordatorio",
               "seleccion_no_seleccionado", "seleccion_evaluacion_entrevista"}
    assert nombres <= set(CATALOGO)
    assert CATALOGO["seleccion_entrevista_citada"].respuestas == ("Confirmo", "Necesito otro horario")
    assert all(len(r) <= 25 for n in nombres for r in CATALOGO[n].respuestas)
    assert CATALOGO["seleccion_evaluacion_entrevista"].parametros_esperados == 4


def test_citacion_sale_con_botones_que_traen_el_numero_del_mensaje():
    meta, bot = Meta(), Bot([aviso("seleccion_entrevista_citada", ["Postulante Prueba", "Operario", "lunes 02/03 a las 09:30",
                                                                   "Oficina"])])
    assert enviar_avisos_personal(bot, meta) == 1
    nombre, _, _, respuestas = meta.plantillas[0]
    assert nombre == "seleccion_entrevista_citada" and respuestas == ["se:51:si", "se:51:otro"]
    assert bot.marcas == [(51, "wamid-plantilla", None, None)]


def test_sin_plantilla_aprobada_sale_el_texto_con_los_mismos_botones():
    meta, bot = Meta(rechaza=True), Bot([aviso("seleccion_entrevista_citada", ["Postulante Prueba", "Operario", "lunes", "Planta"])])
    enviar_avisos_personal(bot, meta)
    assert meta.opciones[0][1] == ["Confirmo", "Necesito otro horario"]
    assert "rechazada" in bot.marcas[0][3]


def test_el_enlace_de_evaluacion_no_queda_en_el_registro_si_falla():
    class Falla(Meta):
        def enviar_plantilla(self, *a, **k):
            raise RuntimeError(f"error con {CODIGO}")

    bot = Bot([aviso("seleccion_evaluacion_entrevista", ["Jefe", "Postulante Prueba", "Operario", CODIGO])])
    enviar_avisos_personal(bot, Falla())
    assert CODIGO not in str(bot.marcas[0])


def test_respuestas_del_postulante():
    assert respuesta_seleccion("se:51:si") == (51, "confirma")
    assert respuesta_seleccion("se:51:otro") == (51, "otro_horario")
    assert respuesta_seleccion("op:Necesito otro horario") == (None, "otro_horario")
    assert respuesta_seleccion("BAJA") == (None, "baja")
    assert respuesta_seleccion("hola") is None


def test_atender_otro_horario_y_baja():
    pendiente = SimpleNamespace(id=1, telefono=TELEFONO, texto="se:51:otro", intentos=0)
    bot, meta = Bot(), Meta()
    assert atender_seleccion(bot, meta, pendiente)
    assert bot.respuestas == [(TELEFONO, 51, "otro_horario")] and meta.textos == [SELECCION_OTRO_HORARIO]
    baja = SimpleNamespace(id=2, telefono=TELEFONO, texto="baja", intentos=0)
    assert atender_seleccion(bot, meta, baja) and meta.textos[-1] == SELECCION_BAJA
    # Un celular que nunca recibió avisos de Selección sigue el camino de siempre.
    assert not atender_seleccion(Bot(responde=False, baja=False), meta, baja)
