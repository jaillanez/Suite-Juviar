"""Trabajo hecho por WhatsApp del personal de Mantenimiento, del lado del bot (infra/047)."""

from datetime import date

from consulta_publica.bot.dialogo import Estado
from consulta_publica.bot.mantenimiento import (
    AUDIO_NO_ADMITIDO,
    CANCELADO,
    GUARDANDO,
    INTENCIONES,
    PEDIR_CORRECCION_TRABAJO,
    PREGUNTA_FOTO,
    PREGUNTA_INTENCION,
    RECIBIDA_RESPUESTA,
    RECIBIDO_AUDIO,
    RECIBIDO_CON_FOTO,
    RECIBIDO_TRABAJO,
    REPETIR_MENSAJE,
    clasificar,
    opcion_elegida,
    tipo_audio,
)
from consulta_publica.bot.meta import extraer_mensajes
from consulta_publica.bot.repositorio import Pendiente, Personal
from consulta_publica.bot.worker import (
    AUDIO_SOLO_TEXTO,
    enviar_avisos_personal,
    procesar_una_vez,
)

TELEFONO = "5492640000000"
OGG = b"OggS" + b"\x00" * 3000
JPG = b"\xff\xd8\xff\xe0" + b"0" * 5000


def _payload(mensaje: dict) -> dict:
    return {"entry": [{"changes": [{"value": {"metadata": {"phone_number_id": "N1"},
                                              "messages": [{"id": "wamid.1", "from": TELEFONO, **mensaje}]}}]}]}


# --- meta.py: audios ------------------------------------------------------------------------

def test_nota_de_voz_trae_id_y_tipo_sin_codecs():
    [m] = extraer_mensajes(_payload({"type": "audio", "audio": {
        "id": "MEDIA.7", "mime_type": "audio/ogg; codecs=opus", "voice": True}}))
    assert (m.tipo, m.media_id, m.media_tipo, m.texto) == ("audio", "MEDIA.7", "audio/ogg", None)


def test_audio_de_tipo_raro_no_se_baja():
    [m] = extraer_mensajes(_payload({"type": "audio", "audio": {"id": "MEDIA.7", "mime_type": "audio/x-wav"}}))
    assert m.media_id is None


def test_tipo_del_audio_por_sus_bytes():
    assert tipo_audio(OGG) == "audio/ogg"
    assert tipo_audio(b"ID3" + b"0" * 10) == "audio/mpeg"
    assert tipo_audio(b"\x00\x00\x00\x20ftypM4A ") == "audio/mp4"
    assert tipo_audio(b"#!AMR\n") == "audio/amr"
    assert tipo_audio(b"\xff\xf1\x50\x80") == "audio/aac"
    assert tipo_audio(b"%PDF-1.4") is None and tipo_audio(JPG) is None


# --- Clasificación ---------------------------------------------------------------------------

def test_clasificar_mensajes_de_mantenimiento():
    casos = {
        ("BOM-1 revisión semanal, todo bien, 40 minutos", "text"): "trabajo",
        ("hice el mantenimiento de la bomba 3", "text"): "trabajo",
        ("cambié la junta de la prensa", "text"): "trabajo",
        ("BOM-0003 sale a taller Pérez", "text"): "salida",
        ("Bomba 3 sale a taller Pérez para cambio de sello", "text"): "salida",
        ("la bomba 2 pierde agua", "text"): "falla",
        ("hola", "text"): "saludo",
        ("la bomba 2 pierde agua, le cambié la junta", "text"): "dudoso",
        ("BOM-0003", "text"): "dudoso",
        ("", "image"): "dudoso",
        ("", "audio"): "trabajo",
        # La lectura del contador de uso sola también va a Gestión (Fase 2).
        ("PRE-0001 contador 1.250.000", "text"): "trabajo",
        ("BOM-1 horómetro 1250", "text"): "trabajo",
        ("autoelevador 2 marca 45000 km", "text"): "trabajo",
    }
    for (texto, tipo), esperado in casos.items():
        pendiente = Pendiente(1, TELEFONO, texto, 0, tipo, "MEDIA.1" if tipo != "text" else None)
        assert clasificar(pendiente) == esperado, texto


def test_opcion_elegida_por_boton_numero_o_texto():
    opciones = ["Confirmar", "Corregir", "Cancelar"]
    assert opcion_elegida("op:Corregir", opciones) == "Corregir"
    assert opcion_elegida("1", opciones) == "Confirmar"
    assert opcion_elegida("cancelar", opciones) == "Cancelar"
    assert opcion_elegida("9", opciones) is None and opcion_elegida("dale", opciones) is None


# --- Fakes ----------------------------------------------------------------------------------

class Salida:
    def __init__(self, archivo=None):
        self.textos, self.botones, self.archivo, self.maximos = [], [], archivo, []

    def enviar_texto(self, telefono, texto):
        self.textos.append(texto)
        return "wamid-texto"

    def enviar_opciones(self, telefono, texto, opciones, desde=0):
        self.botones.append((texto, list(opciones)))
        return "wamid-botones"

    def descargar_media(self, media_id, maximo=3_000_000):
        self.maximos.append(maximo)
        if self.archivo is None:
            raise OSError("sin red")
        return self.archivo, "audio/ogg"


class Consultas:
    def entregas(self, *_):
        return []


class Bot:
    def __init__(self, pendiente, mantenimiento=True, pregunta=None, intencion=None):
        self.pendiente, self.es_mantenimiento, self.pregunta = pendiente, mantenimiento, pregunta
        self.intencion_guardada, self.original = None, intencion
        self.trabajos, self.correcciones, self.rrhh, self.mantenimiento, self.cierres = [], [], [], [], []

    def tomar(self):
        return [self.pendiente]

    def respuestas_ultima_hora(self, _):
        return 0

    def personal(self, _):
        return Personal("PEREZ, JUAN", "ENAV", "personal", self.es_mantenimiento, "chimbas")

    def limpiar_archivos(self):
        return 0

    def registrar_trabajo(self, telefono, tipo, texto, archivo, archivo_tipo, responde_a=None):
        self.trabajos.append((tipo, texto, archivo, archivo_tipo, responde_a))
        return 40

    def pregunta_mantenimiento(self, _):
        return self.pregunta

    def pedir_correccion_mantenimiento(self, registro_id, telefono):
        self.correcciones.append(registro_id)
        return True

    def guardar_pregunta_intencion(self, telefono, entrada_id):
        self.intencion_guardada = entrada_id

    def tomar_pregunta_intencion(self, _):
        original, self.original = self.original, None
        return original

    def foto_esperando(self, _, minutos):
        assert minutos == 5
        es_foto = self.original is not None and self.original.tipo == "image"
        return self.original if es_foto else None

    def registrar_rrhh(self, telefono, tipo, texto, archivo, archivo_tipo, nombre):
        self.rrhh.append((tipo, texto))
        return 11

    def registrar_mantenimiento(self, telefono, texto, foto, tipo):
        self.mantenimiento.append(texto)
        return 7

    def confirmacion_pendiente(self, _):
        return None

    def cuentas(self, _):
        raise AssertionError("el personal no entra al menú de productores")

    def estado_y_caducidad(self, _):
        return Estado(), False

    def cerrar(self, *args, **kwargs):
        self.cierres.append((args, kwargs))

    def reintentar(self, *_):
        raise AssertionError("no debería reintentar")


def _procesar(monkeypatch, bot, salida):
    monkeypatch.setenv("BOT_PUBLIC_BASE_URL", "https://juviar-bot.duckdns.org")
    monkeypatch.setattr("consulta_publica.bot.transporte.fecha_hoy", lambda: date(2026, 11, 30))
    procesar_una_vez(bot, Consultas(), salida)
    return salida


# --- Trabajo hecho ---------------------------------------------------------------------------

def test_trabajo_por_texto_queda_para_gestion(monkeypatch):
    bot = Bot(Pendiente(1, TELEFONO, "BOM-1 revisión semanal, todo bien, 40 minutos", 0))
    salida = _procesar(monkeypatch, bot, Salida())
    assert bot.trabajos == [("texto", "BOM-1 revisión semanal, todo bien, 40 minutos", None, None, None)]
    assert salida.textos == [RECIBIDO_TRABAJO] and bot.cierres[0][0][1] == "respondido"


def test_audio_se_baja_con_su_tope_y_se_valida(monkeypatch):
    bot = Bot(Pendiente(1, TELEFONO, None, 0, "audio", "MEDIA.7", None, "audio/ogg"))
    salida = _procesar(monkeypatch, bot, Salida(OGG))
    assert bot.trabajos == [("audio", "", OGG, "audio/ogg", None)] and salida.textos == [RECIBIDO_AUDIO]
    assert salida.maximos == [5_000_000]
    bot = Bot(Pendiente(1, TELEFONO, None, 0, "audio", "MEDIA.7", None, "audio/ogg"))
    salida = _procesar(monkeypatch, bot, Salida(b"MZ" + b"0" * 3000))  # no es un audio
    assert bot.trabajos == [] and salida.textos == [AUDIO_NO_ADMITIDO]


def test_foto_de_la_etiqueta_con_texto(monkeypatch):
    bot = Bot(Pendiente(1, TELEFONO, "hice la revisión semanal", 0, "image", "MEDIA.1", None, "image/jpeg"))
    _procesar(monkeypatch, bot, Salida(JPG))
    assert bot.trabajos[0][:2] == ("foto", "hice la revisión semanal") and bot.trabajos[0][3] == "image/jpeg"


def test_salida_a_taller_queda_para_gestion_que_la_hace_confirmar(monkeypatch):
    bot = Bot(Pendiente(1, TELEFONO, "Bomba 3 sale a taller Pérez para cambio de sello", 0))
    salida = _procesar(monkeypatch, bot, Salida())
    assert bot.trabajos == [("texto", "Bomba 3 sale a taller Pérez para cambio de sello", None, None, None)]
    assert not bot.mantenimiento and salida.textos == [RECIBIDO_TRABAJO]


def test_salida_a_taller_con_foto_lleva_la_foto(monkeypatch):
    class SalidaFoto(Salida):
        def descargar_media(self, media_id, maximo=3_000_000):
            return JPG, "image/jpeg"

    bot = Bot(Pendiente(1, TELEFONO, "Bomba 3 sale a taller Pérez para cambio de sello", 0, "image", "MEDIA.1",
                        None, "image/jpeg"))
    _procesar(monkeypatch, bot, SalidaFoto())
    assert bot.trabajos == [("foto", "Bomba 3 sale a taller Pérez para cambio de sello", JPG, "image/jpeg", None)]


def test_aviso_de_falla_sin_palabras_de_taller_tambien_va_al_encargado(monkeypatch):
    bot = Bot(Pendiente(1, TELEFONO, "la bomba 2 pierde agua", 0))
    _procesar(monkeypatch, bot, Salida())
    assert bot.mantenimiento == ["la bomba 2 pierde agua"] and not bot.trabajos


def test_certificado_sigue_a_rrhh_aunque_haya_una_pregunta_abierta(monkeypatch):
    bot = Bot(Pendiente(1, TELEFONO, "EPP: guantes talle 9", 0),
              pregunta={"id": 40, "pregunta": "confirmar", "opciones": ["Confirmar", "Corregir", "Cancelar"]})
    _procesar(monkeypatch, bot, Salida())
    assert bot.rrhh == [("epp", "EPP: guantes talle 9")] and not bot.trabajos


def test_quien_no_es_de_mantenimiento_sigue_como_antes(monkeypatch):
    bot = Bot(Pendiente(1, TELEFONO, "cambié la junta de la bomba", 0), mantenimiento=False)
    salida = _procesar(monkeypatch, bot, Salida())
    assert not bot.trabajos and salida.textos[0].startswith("Hola, Juan")
    bot = Bot(Pendiente(1, TELEFONO, None, 0, "audio", "MEDIA.7", None, "audio/ogg"), mantenimiento=False)
    salida = _procesar(monkeypatch, bot, Salida(OGG))
    assert salida.textos == [AUDIO_SOLO_TEXTO] and not bot.trabajos


def test_el_saludo_de_mantenimiento_explica_el_trabajo_hecho(monkeypatch):
    bot = Bot(Pendiente(1, TELEFONO, "hola", 0))
    salida = _procesar(monkeypatch, bot, Salida())
    assert "Trabajo hecho" in salida.textos[0] and "Salida a taller o falla" in salida.textos[0]


# --- Si no está claro, pregunta con botones --------------------------------------------------

def test_mensaje_dudoso_pregunta_y_retoma_con_la_respuesta(monkeypatch):
    original = Pendiente(5, TELEFONO, "la bomba 2 pierde agua, le cambié la junta", 0)
    bot = Bot(original)
    salida = _procesar(monkeypatch, bot, Salida())
    assert salida.botones == [(PREGUNTA_INTENCION, INTENCIONES)] and bot.intencion_guardada == 5
    assert not bot.trabajos and not bot.mantenimiento
    bot.pendiente, bot.original = Pendiente(6, TELEFONO, "op:Trabajo hecho", 0), original
    salida = _procesar(monkeypatch, bot, Salida())
    assert bot.trabajos == [("texto", original.texto, None, None, None)] and salida.textos == [RECIBIDO_TRABAJO]


def test_dudoso_que_era_una_falla_va_al_encargado(monkeypatch):
    original = Pendiente(5, TELEFONO, "BOM-0003", 0)
    bot = Bot(Pendiente(6, TELEFONO, "op:Falla o salida", 0), intencion=original)
    _procesar(monkeypatch, bot, Salida())
    assert bot.mantenimiento == ["BOM-0003"] and not bot.trabajos


def test_dudoso_que_era_una_salida_a_taller_se_confirma_con_gestion(monkeypatch):
    original = Pendiente(5, TELEFONO, "revisé la bomba 3 y sale a taller Pérez", 0)
    bot = Bot(Pendiente(6, TELEFONO, "op:Falla o salida", 0), intencion=original)
    _procesar(monkeypatch, bot, Salida())
    assert bot.trabajos == [("texto", original.texto, None, None, None)] and not bot.mantenimiento


def test_foto_dudosa_que_era_un_certificado(monkeypatch):
    original = Pendiente(5, TELEFONO, None, 0, "image", "MEDIA.1", None, "image/jpeg")
    bot = Bot(Pendiente(6, TELEFONO, "op:Certificado o EPP", 0), intencion=original)
    _procesar(monkeypatch, bot, Salida(JPG))
    assert bot.rrhh == [("certificado", "")]


# --- Foto sin texto y después un audio o un texto ------------------------------------------------

class SalidaPorMedio(Salida):
    def descargar_media(self, media_id, maximo=3_000_000):
        self.maximos.append(maximo)
        return {"FOTO": (JPG, "image/jpeg"), "AUDIO": (OGG, "audio/ogg")}[media_id]


FOTO = Pendiente(5, TELEFONO, None, 0, "image", "FOTO", None, "image/jpeg")


def test_foto_sola_pregunta_y_ofrece_explicarla_con_audio(monkeypatch):
    bot = Bot(FOTO)
    salida = _procesar(monkeypatch, bot, SalidaPorMedio())
    assert salida.botones == [(PREGUNTA_FOTO, INTENCIONES)] and bot.intencion_guardada == 5 and not bot.trabajos


def test_foto_y_despues_audio_van_juntos(monkeypatch):
    bot = Bot(Pendiente(6, TELEFONO, None, 0, "audio", "AUDIO", None, "audio/ogg"), intencion=FOTO)
    salida = _procesar(monkeypatch, bot, SalidaPorMedio())
    assert bot.trabajos == [("foto", "", JPG, "image/jpeg", None), ("audio", "", OGG, "audio/ogg", 40)]
    assert salida.textos == [RECIBIDO_CON_FOTO] and bot.original is None


def test_foto_y_despues_texto_van_juntos(monkeypatch):
    bot = Bot(Pendiente(6, TELEFONO, "la bomba 3 sale al taller Pérez", 0), intencion=FOTO)
    salida = _procesar(monkeypatch, bot, SalidaPorMedio())
    assert bot.trabajos == [("foto", "", JPG, "image/jpeg", None),
                            ("texto", "la bomba 3 sale al taller Pérez", None, None, 40)]
    assert salida.textos == [RECIBIDO_CON_FOTO]


def test_foto_y_despues_un_boton_sigue_como_antes(monkeypatch):
    bot = Bot(Pendiente(6, TELEFONO, "op:Trabajo hecho", 0), intencion=FOTO)
    _procesar(monkeypatch, bot, SalidaPorMedio())
    assert bot.trabajos == [("foto", "", JPG, "image/jpeg", None)]


def test_foto_y_despues_un_saludo_no_se_juntan(monkeypatch):
    bot = Bot(Pendiente(6, TELEFONO, "hola", 0), intencion=FOTO)
    _procesar(monkeypatch, bot, SalidaPorMedio())
    assert not bot.trabajos and bot.original is FOTO


def test_respuesta_sin_mensaje_guardado_pide_repetirlo(monkeypatch):
    bot = Bot(Pendiente(6, TELEFONO, "op:Trabajo hecho", 0))
    salida = _procesar(monkeypatch, bot, Salida())
    assert salida.textos == [REPETIR_MENSAJE]


# --- Respuestas a lo que pregunta Gestión -----------------------------------------------------

CONFIRMAR = {"id": 40, "pregunta": "confirmar", "opciones": ["Confirmar", "Corregir", "Cancelar"]}


def test_confirmar_queda_como_respuesta(monkeypatch):
    bot = Bot(Pendiente(1, TELEFONO, "op:Confirmar", 0), pregunta=CONFIRMAR)
    salida = _procesar(monkeypatch, bot, Salida())
    assert bot.trabajos == [("texto", "Confirmar", None, None, 40)] and salida.textos == [GUARDANDO]


def test_corregir_pide_el_mensaje_corregido(monkeypatch):
    bot = Bot(Pendiente(1, TELEFONO, "2", 0), pregunta=CONFIRMAR)
    salida = _procesar(monkeypatch, bot, Salida())
    assert bot.correcciones == [40] and not bot.trabajos and salida.textos == [PEDIR_CORRECCION_TRABAJO]


def test_cancelar(monkeypatch):
    bot = Bot(Pendiente(1, TELEFONO, "op:Cancelar", 0), pregunta=CONFIRMAR)
    salida = _procesar(monkeypatch, bot, Salida())
    assert bot.trabajos == [("texto", "Cancelar", None, None, 40)] and salida.textos == [CANCELADO]


def test_correccion_por_audio_va_enganchada(monkeypatch):
    bot = Bot(Pendiente(1, TELEFONO, None, 0, "audio", "MEDIA.7", None, "audio/ogg"),
              pregunta={"id": 40, "pregunta": "correccion", "opciones": None})
    salida = _procesar(monkeypatch, bot, Salida(OGG))
    assert bot.trabajos == [("audio", "", OGG, "audio/ogg", 40)] and salida.textos == [RECIBIDA_RESPUESTA]


def test_eleccion_de_equipo_por_numero(monkeypatch):
    pregunta = {"id": 41, "pregunta": "elegir", "opciones": ["BOM-0001 · Bomba", "BOM-0002 · Bomba"]}
    bot = Bot(Pendiente(1, TELEFONO, "2", 0), pregunta=pregunta)
    _procesar(monkeypatch, bot, Salida())
    assert bot.trabajos == [("texto", "BOM-0002 · Bomba", None, None, 41)]


# --- Cola de mensajes al personal -------------------------------------------------------------

class BotConCola:
    def __init__(self):
        self.marcas = []

    def tomar_avisos_personal(self):
        return [
            {"id": 1, "telefono": TELEFONO, "tipo": "mantenimiento", "recorrido": None,
             "texto": "Entendimos esto: …", "opciones": ["Confirmar", "Corregir", "Cancelar"],
             "plantilla": None, "parametros": None},
            {"id": 2, "telefono": TELEFONO, "tipo": "semanal", "recorrido": None,
             "texto": "Hola, Juan. Mantenimiento de esta semana…", "opciones": None,
             "plantilla": "mantenimiento_semanal", "parametros": ["Juan", "2 vencidos"]},
        ]

    def marcar_aviso_personal(self, id_, wamid, error, nota=None):
        self.marcas.append((id_, wamid, error, nota))


class SalidaMeta(Salida):
    def __init__(self):
        super().__init__()
        self.plantillas = []

    def enviar_plantilla(self, telefono, nombre, idioma, parametros):
        self.plantillas.append((nombre, idioma, parametros))
        return "wamid-plantilla"


def test_mensajes_de_mantenimiento_salen_con_botones_y_el_semanal_con_plantilla():
    bot, salida = BotConCola(), SalidaMeta()
    assert enviar_avisos_personal(bot, salida) == 2
    assert salida.botones == [("Entendimos esto: …", ["Confirmar", "Corregir", "Cancelar"])]
    assert salida.plantillas == [("mantenimiento_semanal", "es_AR", ["Juan", "2 vencidos"])]
    assert [m[:3] for m in bot.marcas] == [(1, "wamid-botones", None), (2, "wamid-plantilla", None)]


def test_sin_botones_las_opciones_van_numeradas():
    class SoloTexto:
        def __init__(self):
            self.textos = []

        def enviar_texto(self, telefono, texto):
            self.textos.append(texto)
            return "w"

    bot, salida = BotConCola(), SoloTexto()
    enviar_avisos_personal(bot, salida)
    assert salida.textos[0].endswith("1 — Confirmar\n2 — Corregir\n3 — Cancelar")
