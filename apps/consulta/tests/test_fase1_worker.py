"""Worker del bot, Fase 1 (infra/050): respuesta a la invitación y comprobante automático."""
from datetime import datetime

from consulta_publica.bot.contactos import Invitacion
from consulta_publica.bot.meta_cloud import ErrorPlantilla
from consulta_publica.bot.repositorio import Pendiente
from consulta_publica.bot.worker import (
    atender_invitacion,
    enviar_comprobantes_automaticos,
    invitar,
)

INVITADO, ADMIN = "5492640000002", "5492640000001"


class Salida:
    def __init__(self, con_plantilla=False, plantilla_rechazada=False):
        self.textos, self.documentos, self.plantillas = [], [], []
        self.plantilla_rechazada = plantilla_rechazada
        if con_plantilla:
            self.enviar_plantilla = self._plantilla

    def enviar_texto(self, telefono, texto):
        self.textos.append((telefono, texto))
        return "wamid.t"

    def enviar_opciones(self, telefono, texto, opciones, desde=0):
        self.textos.append((telefono, texto + " | " + " / ".join(opciones)))
        return "wamid.o"

    def enviar_documento(self, telefono, url, nombre, epigrafe=None):
        self.documentos.append((telefono, url, nombre, epigrafe))
        return "wamid.d"

    def _plantilla(self, telefono, nombre, idioma, parametros, boton_url=None, documento=None):
        if self.plantilla_rechazada:
            raise ErrorPlantilla("no aprobada", 132001)
        self.plantillas.append((telefono, nombre, parametros, documento))
        return "wamid.p"


class Bot:
    def __init__(self, invitaciones=(), comprobantes=()):
        self._invitaciones = list(invitaciones)
        self.respuestas, self.cerrados, self.archivos, self.marcados = [], [], [], []
        self._comprobantes = list(comprobantes)

    def invitaciones(self, telefono):
        return self._invitaciones if telefono == INVITADO else []

    def responder_invitacion(self, telefono, id_, acepta):
        self.respuestas.append((telefono, id_, acepta))
        return ("aceptada" if acepta else "rechazada"), ADMIN

    def cerrar(self, id_, estado, respuesta=None, wamid_salida=None, error=None):
        self.cerrados.append((id_, estado, respuesta))

    def reintentar(self, *a):
        raise AssertionError("no debería reintentar")

    def tomar_comprobantes(self, lote=10):
        filas, self._comprobantes = self._comprobantes, []
        return filas

    def guardar_archivo(self, archivo, telefono):
        self.archivos.append((archivo.nombre, telefono))

    def marcar_comprobante(self, *a):
        self.marcados.append(a)

    def registrar_consulta(self, *a):
        pass


def pendiente(texto, telefono=INVITADO):
    return Pendiente(1, telefono, texto, 0)


INVITACION = Invitacion(7, "20000000001", "PRODUCTOR DE PRUEBA S.A.")


def test_sin_invitacion_sigue_el_camino_de_siempre():
    assert atender_invitacion(Bot(), Salida(), pendiente("hola", ADMIN)) is False


def test_el_invitado_que_escribe_otra_cosa_recibe_la_pregunta():
    bot, salida = Bot([INVITACION]), Salida()
    assert atender_invitacion(bot, salida, pendiente("hola")) is True
    assert bot.respuestas == [] and "te invitó" in salida.textos[0][1] and "Sí, acepto" in salida.textos[0][1]


def test_acepta_y_se_avisa_a_quien_invito():
    bot, salida = Bot([INVITACION]), Salida()
    assert atender_invitacion(bot, salida, pendiente("Sí")) is True
    assert bot.respuestas == [(INVITADO, 7, True)]
    assert "Quedaste como contacto" in salida.textos[0][1]
    assert salida.textos[1][0] == ADMIN and "aceptó" in salida.textos[1][1]


def test_no_acepta():
    bot, salida = Bot([INVITACION]), Salida()
    atender_invitacion(bot, salida, pendiente("no"))
    assert bot.respuestas == [(INVITADO, 7, False)] and "no te agregamos" in salida.textos[0][1]


def test_la_invitacion_sale_con_plantilla_y_si_meta_no_la_aprobo_como_texto():
    salida = Salida(con_plantilla=True)
    invitar(salida, INVITADO, "PRODUCTOR DE PRUEBA S.A.")
    assert salida.plantillas[0][1] == "invitacion_contacto"
    salida = Salida(con_plantilla=True, plantilla_rechazada=True)
    invitar(salida, INVITADO, "PRODUCTOR DE PRUEBA S.A.")
    assert "te sumó como contacto" in salida.textos[0][1]


FILA = {"sede": "chimbas", "ciu": "0000017377", "telefono": ADMIN, "clientecuit": "20000000001",
        "codigo": "G00001", "titular": "PRODUCTOR DE PRUEBA S.A.", "fecha": datetime(2026, 2, 10, 9, 30),
        "neto": 12340, "variedad": "Syrah", "azucar": 220}


def test_comprobante_automatico_por_meta_con_plantilla_y_pdf():
    bot, salida = Bot(comprobantes=[FILA]), Salida(con_plantilla=True)
    assert enviar_comprobantes_automaticos(bot, salida, "https://bot.ejemplo") == 1
    telefono, nombre, parametros, documento = salida.plantillas[0]
    assert (telefono, nombre) == (ADMIN, "comprobante_descarga")
    assert parametros == ["PRODUCTOR DE PRUEBA S.A", "17377", "10/02/2026", "Chimbas", "12.340 kg"]
    assert documento[0].startswith("https://bot.ejemplo") and documento[1] == "DDJJ_CIU_0000017377_20260210.pdf"
    assert bot.marcados == [("chimbas", "0000017377", ADMIN, "wamid.p", None, None)]


def test_comprobante_automatico_sin_plantilla_aprobada_sale_el_pdf_con_nota():
    bot, salida = Bot(comprobantes=[FILA]), Salida(con_plantilla=True, plantilla_rechazada=True)
    enviar_comprobantes_automaticos(bot, salida, "https://bot.ejemplo")
    assert salida.documentos and "CIU 0000017377" in salida.documentos[0][3]
    assert bot.marcados[0][3] == "wamid.d" and "rechazada" in bot.marcados[0][5]


def test_comprobante_automatico_se_apaga(monkeypatch):
    monkeypatch.setenv("BOT_COMPROBANTE_AUTOMATICO", "0")
    bot = Bot(comprobantes=[FILA])
    assert enviar_comprobantes_automaticos(bot, Salida(), "https://bot.ejemplo") == 0 and not bot.marcados
