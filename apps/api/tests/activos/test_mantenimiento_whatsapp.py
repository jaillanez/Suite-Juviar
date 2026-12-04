import json

"""Trabajo hecho por WhatsApp y aviso de los lunes al personal de Mantenimiento (infra/047), del lado
de Gestión. La IA, la transcripción y la lectura de la etiqueta son simuladas."""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from suite_juviar.modulos.activos.api.app import crear_router
from suite_juviar.modulos.activos.application import salidas
from suite_juviar.modulos.activos.application.preventivo import GestionarPreventivo
from suite_juviar.modulos.activos.application.remitos import GestionarRemitos
from suite_juviar.modulos.activos.application.servicios import GestionarActivos
from suite_juviar.modulos.activos.application.whatsapp import (
    AUDIO_FALLO,
    PEDIR_EQUIPO,
    SIN_TRANSCRIPCION,
    TrabajosPorWhatsapp,
    codigos_en_texto,
    interpretar_local,
    limpiar_interpretacion,
)
from suite_juviar.modulos.activos.domain.puertos import TrabajoEntrante
from suite_juviar.modulos.activos.infrastructure import transcripcion
from suite_juviar.modulos.activos.infrastructure.guardia_dmz import PuertaSinConfigurar
from suite_juviar.modulos.activos.infrastructure.sqlite import (
    ActivosSQLite,
    PreventivoSQLite,
    RemitosSQLite,
    TrabajosSQLite,
)

TELEFONO = "5492640000000"
ENCARGADO = {"X-Perfil-Simulado": "ENCARGADO_MANTENIMIENTO", "X-Actor-Simulado": "encargado"}
ADMIN = {"X-Perfil-Simulado": "SUPERADMIN", "X-Actor-Simulado": "admin"}


def _local(anio, mes, dia, hora=10) -> datetime:
    return datetime(anio, mes, dia, hora, tzinfo=UTC) + timedelta(hours=3)


class Reloj:
    def __init__(self, momento):
        self.momento = momento

    def __call__(self):
        return self.momento


class Puerta(PuertaSinConfigurar):
    """La base de la fila simulada: lo que manda el bot y lo que Gestión le escribe al empleado."""

    def __init__(self):
        self.entrantes: list[TrabajoEntrante] = []
        self.confirmados: list[str] = []
        self.escritos: list[tuple] = []
        self.semanales: list[tuple] = []
        self.personal = [{"telefono": TELEFONO, "nombre": "PEREZ, JUAN", "bodega": "chimbas"}]
        self.caida = False
        self._siguiente = 100

    def llega(self, texto="", tipo="texto", responde_a=None, archivo=None, archivo_tipo=""):
        self._siguiente += 1
        self.entrantes.append(TrabajoEntrante(str(self._siguiente), TELEFONO, "PEREZ, JUAN", "chimbas", tipo, texto,
                                              _local(2026, 11, 30, 9), archivo, archivo_tipo, responde_a))
        return str(self._siguiente)

    def tomar_trabajos(self):
        return [e for e in self.entrantes if e.id not in self.confirmados]

    def confirmar_trabajos(self, ids):
        self.confirmados += ids

    def escribir(self, registro_id, clave, texto, pregunta, opciones):
        if self.caida:
            raise OSError("sin conexión")
        if any(e[1] == clave for e in self.escritos):
            return False
        self.escritos.append((registro_id, clave, texto, pregunta, opciones))
        return True

    def personal_mantenimiento(self):
        return self.personal

    def encolar_semanal(self, telefono, semana, texto, parametros):
        if any(s[:2] == (telefono, semana) for s in self.semanales):
            return False
        self.semanales.append((telefono, semana, texto, parametros))
        return True

    @property
    def ultimo(self):
        return self.escritos[-1]


@pytest.fixture
def entorno(tmp_path):
    ruta = tmp_path / "m.sqlite3"
    activos = GestionarActivos(ActivosSQLite(ruta))
    reloj = Reloj(_local(2026, 11, 30))
    preventivo = GestionarPreventivo(PreventivoSQLite(ruta), activos, list, None, reloj)
    bombas = activos.guardar_tipo("Bombas", "BOM")
    prensas = activos.guardar_tipo("Prensas", "PRE")
    molienda = activos.guardar_sector("Molienda", "chimbas")
    bomba = activos.dar_de_alta(bombas.id, "Bomba centrífuga", molienda.id, "op",
                                fecha_instalacion=date(2026, 10, 1))
    activos.dar_de_alta(bombas.id, "Bomba de trasiego", molienda.id, "op", fecha_instalacion=date(2026, 10, 1))
    prensa = activos.dar_de_alta(prensas.id, "Prensa neumática", molienda.id, "op", usa_horometro=True,
                                 horas_actuales=1000, fecha_instalacion=date(2026, 10, 1))
    semanal = preventivo.guardar_tarea(bombas.id, "Revisión semanal", "dias", 7, ["Sello", "Ruidos", "Ajuste"], "enc")
    preventivo.guardar_tarea(bombas.id, "Limpieza de filtro", "dias", 30, [], "enc")
    service = preventivo.guardar_tarea(prensas.id, "Service", "horas", 250, ["Aceite"], "enc")
    puerta = Puerta()
    remitos = GestionarRemitos(RemitosSQLite(ruta), activos, puerta)
    ia = {"respuesta": None, "llamadas": []}

    def interpretar(texto, catalogo):
        ia["llamadas"].append((texto, catalogo))
        if isinstance(ia["respuesta"], Exception):
            raise ia["respuesta"]
        return ia["respuesta"]

    audios = {"texto": "BOM-1 revisión semanal todo bien 40 minutos", "error": None, "llamadas": 0}

    def transcribir(contenido, tipo):
        audios["llamadas"] += 1
        if audios["error"]:
            raise audios["error"]
        return audios["texto"]

    trabajos = TrabajosPorWhatsapp(preventivo, TrabajosSQLite(ruta), puerta, interpretar=interpretar,
                                   transcribir=transcribir, leer_etiqueta=lambda contenido: ["BOM-0001"],
                                   avisar_falla=remitos.recibir_aviso, remitos=remitos, reloj=reloj)
    return {"activos": activos, "preventivo": preventivo, "trabajos": trabajos, "puerta": puerta, "ia": ia,
            "audios": audios, "bomba": bomba, "prensa": prensa, "semanal": semanal, "service": service,
            "remitos": remitos, "reloj": reloj, "ruta": ruta}


def _ia(**datos):
    return {"intencion": "registro", **datos}


# --- Funciones puras ---------------------------------------------------------------------------

def test_codigos_escritos_de_cualquier_forma():
    assert codigos_en_texto("hice la bom 1 y la BOM-0002, también pre3") == ["BOM-0001", "BOM-0002", "PRE-0003"]


def test_destino_motivo_y_objeto_de_una_salida():
    casos = {
        "Bomba 3 sale a taller Pérez para cambio de sello": ("Taller Pérez", "cambio de sello", "Bomba 3"),
        "La bomba 3 va al taller de Gómez a cambiar el sello": ("Taller de Gómez", "cambiar el sello", "Bomba 3"),
        "Llevo la amoladora Bosch a Casa Pérez para arreglar": ("Casa Pérez", "arreglar", "Amoladora Bosch"),
        "Amoladora Bosch sale a la metalúrgica gómez porque no anda": ("Metalúrgica Gómez", "no anda",
                                                                       "Amoladora Bosch"),
        "motor eléctrico 1 sale mañana a Bobinados San Juan, para rebobinar": ("Bobinados San Juan", "rebobinar",
                                                                               "Motor eléctrico 1"),
        "compresor 2 al taller": ("", "", "Compresor 2"),
        "Se lleva la soldadora": ("", "", ""),
    }
    for texto, (destino, motivo, objeto) in casos.items():
        assert (salidas.destino_de(texto), salidas.motivo_de(texto), salidas.objeto_de(texto)) == (
            destino, motivo, objeto), texto
    assert salidas.formatear_destino("al taller de gómez") == "Taller de Gómez"


def test_equipos_por_codigo_o_por_tipo_y_numero(entorno):
    activos = entorno["activos"]
    lavalle = activos.guardar_sector("Sala de máquinas", "lavalle")
    for nombre, prefijo in (("Compresores", "COM"), ("Motor eléctrico", "MOT"), ("Motor a explosión", "MEX")):
        tipo = activos.guardar_tipo(nombre, prefijo)
        activos.dar_de_alta(tipo.id, nombre, lavalle.id, "op")
        activos.dar_de_alta(tipo.id, nombre, lavalle.id, "op")

    def codigos(texto):
        return [[a.codigo for a in m] for m in
                salidas.menciones_de_equipos(texto, activos.repo.tipos, activos.repo.activos)]

    for texto in ("bomba 2", "la bomba 2", "Bombas 2", "bom 2", "BOM-2", "BOM-0002", "bom2", "la bomba nro 2"):
        assert codigos(texto) == [["BOM-0002"]], texto
    assert codigos("compresor 2") == [["COM-0002"]] and codigos("compresores 1") == [["COM-0001"]]
    assert codigos("motor eléctrico 1") == [["MOT-0001"]] and codigos("motores electricos 2") == [["MOT-0002"]]
    assert codigos("motor 1") == [["MEX-0001", "MOT-0001"]]  # dos candidatos: se pregunta
    assert codigos("bomba 9") == [] and codigos("taller 2") == [] and codigos("40 minutos") == []
    assert codigos("bom 1 y la prensa 1") == [["BOM-0001"], ["PRE-0001"]]


def test_la_salida_de_la_ia_se_limpia_con_lista_blanca_y_rangos():
    limpio = limpiar_interpretacion({
        "intencion": "borrar todo", "codigo": "bom-1", "minutos": 99_999, "horas": -5,
        "repuestos": [{"descripcion": "junta", "cantidad": "2", "costo": "1.500"}, {"cantidad": 3}, "x"],
        "pasos": [{"paso": "Sello", "resultado": "problema", "nota": "gotea"}, {"paso": "Ruidos", "resultado": "raro"}],
        "otra_cosa": "no", "observaciones": ["no", "texto"], "todo_bien": "si",
    })
    assert limpio["intencion"] == "registro" and limpio["codigo"] == "BOM-0001"
    assert limpio["minutos"] is None and limpio["horas"] is None and limpio["todo_bien"] is False
    assert limpio["repuestos"] == [{"descripcion": "junta", "cantidad": 2.0, "costo": 1500.0}]
    assert limpio["pasos"] == [{"paso": "Sello", "resultado": "problema", "nota": "gotea"}]
    assert limpio["observaciones"] == "" and "otra_cosa" not in limpio


def test_sin_ia_reglas_simples(entorno):
    catalogo = entorno["trabajos"].catalogo()
    b = interpretar_local("bom 1 revisión semanal, todo bien, 40 minutos", catalogo)
    assert b["codigo"] == "BOM-0001" and b["tarea_id"] == entorno["semanal"].id
    assert b["todo_bien"] and b["minutos"] == 40 and b["intencion"] == "registro"
    b = interpretar_local("service de la PRE-3, horómetro 1.250, 1 hora y media", catalogo)
    assert b["horas"] == 1250 and b["minutos"] == 60
    assert interpretar_local("la bomba pierde agua", catalogo)["intencion"] == "falla"


# --- Trabajo hecho completo -----------------------------------------------------------------------

def test_texto_completo_resumen_confirmar_y_registra(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(codigo="BOM-1", tarea_id=entorno["semanal"].id, todo_bien=True, minutos=40,
                          repuestos=[{"descripcion": "junta", "cantidad": 1}])
    primero = puerta.llega("BOM-1 revisión semanal todo bien, cambié 1 junta, 40 minutos")
    t.sincronizar()
    registro_id, _, texto, pregunta, opciones = puerta.ultimo
    assert registro_id == primero and pregunta == "confirmar" and opciones == ["Confirmar", "Corregir", "Cancelar"]
    assert ("Bomba centrífuga BOM-0001 · Revisión semanal · todos los pasos bien · repuesto: 1 junta · 40 min"
            in texto)
    assert puerta.confirmados == [primero]
    # La IA recibió el texto y el catálogo; quedó en la auditoría.
    assert "BOM-1" in ia["llamadas"][0][0] and ia["llamadas"][0][1]["equipos"][0]["codigo"] == "BOM-0001"
    assert [a["accion"] for a in t.auditoria()] == ["ENVIO_MENSAJE_MANTENIMIENTO_A_IA_EXTERNA_DEEPSEEK"]

    puerta.llega("Confirmar", responde_a=primero)
    t.sincronizar()
    (hecho,) = entorno["preventivo"].hechos()
    assert hecho["codigo"] == "BOM-0001" and hecho["tarea_nombre"] == "Revisión semanal"
    assert hecho["hecho_por"] == "Perez, Juan" and hecho["cargado_por"] == "WhatsApp (Perez, Juan)"
    assert hecho["por_whatsapp"] and hecho["minutos"] == 40 and hecho["cumplimiento"] == 100
    assert list(hecho["repuestos"]) == [{"descripcion": "junta", "cantidad": 1, "costo": None}]
    assert hecho["fecha"] == date(2026, 11, 30)
    assert puerta.ultimo[2].startswith("Listo, quedó registrado") and puerta.ultimo[3] is None
    assert t.listar()[0]["estado"] == "registrado"


def test_paso_con_problema_va_con_su_nota(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(codigo="BOM-0001", tarea_id=entorno["semanal"].id,
                          pasos=[{"paso": "sello", "resultado": "problema", "nota": "gotea un poco"},
                                 {"paso": "Ajuste", "resultado": "no_hecho"}])
    primero = puerta.llega("revisión semanal de la bom 1, el sello gotea un poco, no hice el ajuste")
    t.sincronizar()
    assert "con problema: Sello (gotea un poco); sin hacer: Ajuste" in puerta.ultimo[2]
    puerta.llega("op:Confirmar".removeprefix("op:"), responde_a=primero)
    t.sincronizar()
    (hecho,) = entorno["preventivo"].hechos()
    assert hecho["con_problemas"] and hecho["cumplimiento"] == 33
    assert [p["resultado"] for p in hecho["pasos_resultado"]] == ["problema", "ok", "no_hecho"]


def test_equipo_ambiguo_se_pregunta_con_botones(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(equipo_texto="la bomba", tarea_id=entorno["semanal"].id, todo_bien=True)
    primero = puerta.llega("revisé la bomba, todo bien")
    t.sincronizar()
    _, _, texto, pregunta, opciones = puerta.ultimo
    assert pregunta == "elegir" and texto == "¿En qué equipo trabajaste?"
    assert opciones == ["BOM-0001 · Bomba centrífuga", "BOM-0002 · Bomba de trasiego"]
    puerta.llega("BOM-0002 · Bomba de trasiego", responde_a=primero)
    t.sincronizar()
    assert puerta.ultimo[3] == "confirmar" and "Bomba de trasiego BOM-0002 · Revisión semanal" in puerta.ultimo[2]


def test_sin_equipo_pide_el_codigo_y_la_tarea(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(todo_bien=True)
    primero = puerta.llega("terminé, todo bien")
    t.sincronizar()
    assert puerta.ultimo[2] == PEDIR_EQUIPO and puerta.ultimo[3] == "dato"
    puerta.llega("es la bom1", responde_a=primero)
    t.sincronizar()
    _, _, texto, pregunta, opciones = puerta.ultimo
    assert pregunta == "elegir" and texto == "¿Qué tarea hiciste en BOM-0001?"
    assert opciones == ["Limpieza de filtro", "Revisión semanal", "Otro trabajo"]
    assert len(ia["llamadas"]) == 1  # elegir de una lista no vuelve a pasar por la IA
    puerta.llega("Limpieza de filtro", responde_a=primero)
    t.sincronizar()
    assert puerta.ultimo[3] == "confirmar" and "BOM-0001 · Limpieza de filtro" in puerta.ultimo[2]


def test_otro_trabajo_fuera_del_plan(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(codigo="BOM-0001", otro="Cambio de manguera de descarga", minutos=30)
    primero = puerta.llega("le cambié la manguera de descarga a la bom 1, 30 min")
    t.sincronizar()
    assert "Otro trabajo: Cambio de manguera de descarga · 30 min" in puerta.ultimo[2]
    puerta.llega("Confirmar", responde_a=primero)
    t.sincronizar()
    (hecho,) = entorno["preventivo"].hechos()
    assert hecho["fuera_del_plan"] and hecho["tarea_nombre"] == "Cambio de manguera de descarga"


def test_tarea_por_horas_pide_el_horometro(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(codigo="PRE-0001", tarea_id=entorno["service"].id, todo_bien=True)
    primero = puerta.llega("service de la prensa 1 todo bien")
    t.sincronizar()
    assert puerta.ultimo[3] == "dato" and "horómetro de PRE-0001" in puerta.ultimo[2]
    puerta.llega("1.250 horas", responde_a=primero)
    t.sincronizar()
    assert "horómetro 1.250 h" in puerta.ultimo[2]
    puerta.llega("Confirmar", responde_a=primero)
    t.sincronizar()
    assert entorno["activos"].obtener("PRE-0001").horas_actuales == 1250


def test_horometro_en_un_equipo_sin_horometro_va_a_observaciones(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(codigo="BOM-0001", tarea_id=entorno["semanal"].id, horas=300)
    puerta.llega("revisión semanal bom 1, horómetro 300")
    t.sincronizar()
    assert "Observaciones: Horómetro o contador informado: 300 " in puerta.ultimo[2]


def test_corregir_vuelve_a_interpretar_todo_junto(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(codigo="BOM-0001", tarea_id=entorno["semanal"].id, minutos=40)
    primero = puerta.llega("bom 1 revisión semanal 40 min")
    t.sincronizar()
    ia["respuesta"] = _ia(codigo="BOM-0001", tarea_id=entorno["semanal"].id, minutos=50)
    puerta.llega("no, fueron 50 minutos", responde_a=primero)
    t.sincronizar()
    assert ia["llamadas"][-1][0] == "bom 1 revisión semanal 40 min\nCorrección: no, fueron 50 minutos"
    assert "· 50 min" in puerta.ultimo[2] and puerta.ultimo[3] == "confirmar"
    assert puerta.ultimo[1] == f"mant:{primero}:2"


def test_cancelar_no_registra(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(codigo="BOM-0001", tarea_id=entorno["semanal"].id)
    primero = puerta.llega("bom 1 revisión semanal")
    t.sincronizar()
    puerta.llega("Cancelar", responde_a=primero)
    t.sincronizar()
    assert entorno["preventivo"].hechos() == [] and t.listar()[0]["estado"] == "cancelado"
    assert len(puerta.escritos) == 1  # el bot ya le contestó «no se guardó nada»


def test_falla_se_pregunta_y_va_a_la_bandeja_del_encargado(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = {"intencion": "falla", "codigo": "BOM-0001"}
    primero = puerta.llega("la bom 1 pierde agua por el sello")
    t.sincronizar()
    assert puerta.ultimo[4] == ["Es un trabajo hecho", "Es una falla"]
    puerta.llega("Es una falla", responde_a=primero)
    t.sincronizar()
    (mensaje,) = entorno["remitos"].mensajes()
    assert mensaje["texto"] == "la bom 1 pierde agua por el sello" and mensaje["id"] == f"wa-{primero}"
    assert "Encargado" in puerta.ultimo[2] and entorno["preventivo"].hechos() == []


def test_si_la_ia_falla_sigue_con_las_reglas_simples(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = RuntimeError("sin red")
    puerta.llega("bom 1 revisión semanal, todo bien, 40 minutos")
    t.sincronizar()
    assert "Bomba centrífuga BOM-0001 · Revisión semanal · todos los pasos bien · 40 min" in puerta.ultimo[2]


# --- Audio y foto ------------------------------------------------------------------------------

def test_audio_se_transcribe_y_se_audita(entorno):
    t, puerta, ia, audios = entorno["trabajos"], entorno["puerta"], entorno["ia"], entorno["audios"]
    ia["respuesta"] = _ia(codigo="BOM-1", tarea_id=entorno["semanal"].id, todo_bien=True, minutos=40)
    puerta.llega(tipo="audio", archivo=b"OggS" + b"0" * 500, archivo_tipo="audio/ogg")
    t.sincronizar()
    assert audios["llamadas"] == 1 and ia["llamadas"][0][0] == audios["texto"]
    assert puerta.ultimo[3] == "confirmar"
    acciones = [a["accion"] for a in t.auditoria()]
    assert sorted(acciones) == ["ENVIO_AUDIO_MANTENIMIENTO_A_TRANSCRIPCION_EXTERNA",
                                "ENVIO_MENSAJE_MANTENIMIENTO_A_IA_EXTERNA_DEEPSEEK"]
    # El audio no queda guardado en Gestión: sólo el texto.
    assert "OggS" not in repr(dict(t.repo.conversaciones))


def test_audio_sin_clave_de_transcripcion_pide_texto(entorno):
    t, puerta = entorno["trabajos"], entorno["puerta"]
    t._transcribir = None
    primero = puerta.llega(tipo="audio", archivo=b"OggS" + b"0" * 500, archivo_tipo="audio/ogg")
    t.sincronizar()
    assert puerta.ultimo[2] == SIN_TRANSCRIPCION and puerta.confirmados == [primero]
    assert t.auditoria() == []


def test_audio_con_el_servicio_caido_se_reintenta_y_despues_avisa(entorno):
    t, puerta, audios = entorno["trabajos"], entorno["puerta"], entorno["audios"]
    audios["error"] = RuntimeError("caído")
    primero = puerta.llega(tipo="audio", archivo=b"OggS" + b"0" * 500, archivo_tipo="audio/ogg")
    from suite_juviar.modulos.activos.application.whatsapp import INTENTOS_AUDIO

    for _ in range(INTENTOS_AUDIO - 1):
        t.sincronizar()
    assert puerta.confirmados == [] and puerta.escritos == []  # sigue en la DMZ para reintentar
    t.sincronizar()
    assert puerta.confirmados == [primero] and puerta.ultimo[2] == AUDIO_FALLO


def test_foto_de_la_etiqueta_identifica_el_equipo(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(tarea_id=entorno["semanal"].id, todo_bien=True)
    puerta.llega("revisión semanal, todo bien", tipo="foto", archivo=b"\xff\xd8\xff" + b"0" * 2000,
                 archivo_tipo="image/jpeg")
    t.sincronizar()
    assert "Bomba centrífuga BOM-0001 · Revisión semanal" in puerta.ultimo[2]


def test_foto_ilegible_pide_el_codigo(entorno):
    t, puerta = entorno["trabajos"], entorno["puerta"]
    t._leer_etiqueta = lambda contenido: []
    puerta.llega("", tipo="foto", archivo=b"\xff\xd8\xff" + b"0" * 2000, archivo_tipo="image/jpeg")
    t.sincronizar()
    assert puerta.ultimo[3] == "dato" and "No pudimos leer el código" in puerta.ultimo[2]


# --- Salida a taller -------------------------------------------------------------------------------

FOTO = b"\xff\xd8\xff" + b"0" * 2000
EXACTO = "Bomba 3 sale a taller Pérez para cambio de sello"
RESUMEN = ("Salida a taller: BOM-0003 · Bomba de remontaje · sale de Chimbas (Fermentación) → Taller Pérez · "
           "motivo: cambio de sello. ¿Confirmás?")


def _bomba_de_remontaje(entorno):
    activos = entorno["activos"]
    bombas = next(t for t in activos.repo.tipos.values() if t.prefijo == "BOM")
    fermentacion = activos.guardar_sector("Fermentación", "chimbas")
    return activos.dar_de_alta(bombas.id, "Bomba de remontaje", fermentacion.id, "op")


def test_salida_a_taller_se_confirma_y_queda_identificada_para_el_encargado(entorno):
    t, puerta, remitos = entorno["trabajos"], entorno["puerta"], entorno["remitos"]
    assert _bomba_de_remontaje(entorno).codigo == "BOM-0003"
    primero = puerta.llega(EXACTO, tipo="foto", archivo=FOTO, archivo_tipo="image/jpeg")
    t.sincronizar()
    _, _, texto, pregunta, opciones = puerta.ultimo
    assert texto == RESUMEN and pregunta == "confirmar" and opciones == ["Confirmar", "Corregir", "Cancelar"]
    assert remitos.mensajes() == [] and remitos.listar() == []  # nada se arma antes de confirmar
    puerta.llega("Confirmar", responde_a=primero)
    t.sincronizar()
    assert "se lo pasamos al Encargado" in puerta.ultimo[2] and puerta.ultimo[3] is None
    # Modo revisión (el de siempre): queda en «Mensajes de WhatsApp», ya identificado.
    (mensaje,) = remitos.mensajes()
    assert mensaje["pendiente"] and mensaje["con_foto"] and mensaje["texto"] == EXACTO
    assert mensaje["identificado"] == "BOM-0003 · Chimbas → Taller Pérez"
    armado = remitos.armar_desde_mensaje(mensaje["id"], "encargado")
    assert [(i.codigo, i.descripcion) for i in armado.items] == [("BOM-0003", "Bomba de remontaje")]
    assert (armado.bodega, armado.destino, armado.motivo) == ("chimbas", "Taller Pérez", "cambio de sello")
    assert armado.foto == FOTO and armado.origen == "whatsapp"
    armado.validar_completo()
    assert "foto" not in t.repo.conversaciones[primero]  # la foto quedó en el remito, no en la conversación


def test_foto_sola_y_despues_audio_son_un_solo_pedido_y_la_foto_va_al_remito(entorno):
    t, puerta, remitos, audios = entorno["trabajos"], entorno["puerta"], entorno["remitos"], entorno["audios"]
    _bomba_de_remontaje(entorno)
    remitos.guardar_parametros(None, "directo", "admin")
    t._leer_etiqueta = lambda contenido: []  # la foto es del equipo, no de la etiqueta
    audios["texto"] = EXACTO
    foto = puerta.llega("", tipo="foto", archivo=FOTO, archivo_tipo="image/jpeg")
    audio = puerta.llega("", tipo="audio", responde_a=foto, archivo=b"OggS" + b"0" * 500, archivo_tipo="audio/ogg")
    t.sincronizar()
    assert puerta.escritos == [(audio, f"mant:{audio}:1", RESUMEN, "confirmar", ["Confirmar", "Corregir", "Cancelar"])]
    assert sorted(puerta.confirmados) == sorted([foto, audio])
    assert t.repo.conversaciones[audio]["mensajes_ids"] == [foto, audio] and foto not in t.repo.conversaciones
    puerta.llega("Confirmar", responde_a=audio)
    t.sincronizar()
    (remito,) = remitos.listar()
    assert remito["con_foto"] and [i["codigo"] for i in remito["items"]] == ["BOM-0003"]


def test_foto_de_la_etiqueta_y_despues_texto_identifica_el_equipo(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(tarea_id=entorno["semanal"].id, todo_bien=True)
    foto = puerta.llega("", tipo="foto", archivo=FOTO, archivo_tipo="image/jpeg")
    puerta.llega("revisión semanal, todo bien", responde_a=foto)
    t.sincronizar()
    assert len(puerta.escritos) == 1 and "Bomba centrífuga BOM-0001 · Revisión semanal" in puerta.ultimo[2]


def test_foto_que_espera_un_audio_caido_queda_en_la_dmz(entorno):
    t, puerta, audios = entorno["trabajos"], entorno["puerta"], entorno["audios"]
    audios["error"] = RuntimeError("servicio caído")
    foto = puerta.llega("", tipo="foto", archivo=FOTO, archivo_tipo="image/jpeg")
    puerta.llega("", tipo="audio", responde_a=foto, archivo=b"OggS" + b"0" * 500, archivo_tipo="audio/ogg")
    t.sincronizar()
    assert puerta.confirmados == [] and puerta.escritos == []
    audios["error"] = None
    t.sincronizar()
    assert len(puerta.confirmados) == 2 and len(puerta.escritos) == 1


def test_salida_a_taller_en_modo_directo_arma_el_borrador_al_confirmar(entorno):
    t, puerta, remitos = entorno["trabajos"], entorno["puerta"], entorno["remitos"]
    _bomba_de_remontaje(entorno)
    remitos.guardar_parametros(None, "directo", "admin")
    primero = puerta.llega(EXACTO, tipo="foto", archivo=FOTO, archivo_tipo="image/jpeg")
    t.sincronizar()
    assert puerta.ultimo[2] == RESUMEN and remitos.listar() == []
    puerta.llega("Confirmar", responde_a=primero)
    t.sincronizar()
    (remito,) = remitos.listar()
    assert puerta.ultimo[2] == f"Listo, armamos el remito N.º {remito['numero']}. Falta la firma del Encargado."
    assert remito["estado"] == "BORRADOR" and remito["bodega"] == "chimbas" and remito["destino"] == "Taller Pérez"
    assert remito["motivo"] == "cambio de sello" and remito["con_foto"]
    assert [i["codigo"] for i in remito["items"]] == ["BOM-0003"]
    assert remitos.mensajes()[0]["remito_numero"] == remito["numero"]
    assert t.listar()[0]["estado"] == "remito" and t.listar()[0]["remito_numero"] == remito["numero"]


def test_salida_cancelada_no_arma_nada(entorno):
    t, puerta, remitos = entorno["trabajos"], entorno["puerta"], entorno["remitos"]
    _bomba_de_remontaje(entorno)
    primero = puerta.llega(EXACTO, tipo="foto", archivo=FOTO, archivo_tipo="image/jpeg")
    t.sincronizar()
    puerta.llega("Cancelar", responde_a=primero)
    t.sincronizar()
    assert remitos.mensajes() == [] and remitos.listar() == []
    assert t.listar()[0]["estado"] == "cancelado" and "foto" not in t.repo.conversaciones[primero]


def test_salida_con_varios_candidatos_pregunta_el_equipo(entorno):
    t, puerta, activos = entorno["trabajos"], entorno["puerta"], entorno["activos"]
    lavalle = activos.guardar_sector("Sala de máquinas", "lavalle")
    for nombre, prefijo in (("Motor eléctrico", "MOT"), ("Motor a explosión", "MEX")):
        tipo = activos.guardar_tipo(nombre, prefijo)
        activos.dar_de_alta(tipo.id, nombre, lavalle.id, "op")
    primero = puerta.llega("el motor 1 sale al taller de Gómez para rebobinar")
    t.sincronizar()
    _, _, texto, pregunta, opciones = puerta.ultimo
    assert texto == "¿Qué equipo sale?" and pregunta == "elegir"
    assert opciones == ["MEX-0001 · Motor a explosión", "MOT-0001 · Motor eléctrico"]
    puerta.llega("MOT-0001 · Motor eléctrico", responde_a=primero)
    t.sincronizar()
    assert puerta.ultimo[2] == ("Salida a taller: MOT-0001 · Motor eléctrico · sale de Lavalle (Sala de máquinas) "
                                "→ Taller de Gómez · motivo: rebobinar. ¿Confirmás?")
    # El nombre completo del tipo no deja dudas: «motor eléctrico 1» es MOT-0001.
    otro = puerta.llega("motor eléctrico 1 sale a taller Gómez")
    t.sincronizar()
    assert puerta.ultimo[0] == otro and "MOT-0001 · Motor eléctrico" in puerta.ultimo[2]


def test_salida_de_equipos_de_dos_bodegas_pregunta_de_cual_sale(entorno):
    t, puerta, activos = entorno["trabajos"], entorno["puerta"], entorno["activos"]
    lavalle = activos.guardar_sector("Sala de máquinas", "lavalle")
    compresores = activos.guardar_tipo("Compresores", "COM")
    activos.dar_de_alta(compresores.id, "Compresor de aire", lavalle.id, "op")
    primero = puerta.llega("bom 1 y el compresor 1 salen a taller Gómez")
    t.sincronizar()
    _, _, texto, pregunta, opciones = puerta.ultimo
    assert texto == "¿De qué bodega sale?" and pregunta == "elegir" and opciones == ["Chimbas", "Lavalle"]
    puerta.llega("Lavalle", responde_a=primero)
    t.sincronizar()
    assert puerta.ultimo[2].startswith("Salida a taller: BOM-0001 · Bomba centrífuga + COM-0001 · Compresor de "
                                       "aire · sale de Lavalle → Taller Gómez")


def test_salida_sin_destino_pregunta_a_donde_va(entorno):
    t, puerta = entorno["trabajos"], entorno["puerta"]
    primero = puerta.llega("la bom 1 sale al taller")
    t.sincronizar()
    assert puerta.ultimo[2] == "¿A qué taller o lugar va?" and puerta.ultimo[3] == "dato"
    puerta.llega("al taller de Gómez", responde_a=primero)
    t.sincronizar()
    assert "→ Taller de Gómez · motivo: la bom 1 sale al taller. ¿Confirmás?" in puerta.ultimo[2]


def test_herramienta_sin_codigo_tambien_se_confirma(entorno):
    t, puerta, remitos = entorno["trabajos"], entorno["puerta"], entorno["remitos"]
    remitos.guardar_parametros(None, "directo", "admin")
    primero = puerta.llega("La amoladora Bosch sale a taller Gómez para cambiar carbones")
    t.sincronizar()
    assert puerta.ultimo[2] == ("Salida a taller: Amoladora Bosch (sin código) · sale de Chimbas → Taller Gómez · "
                                "motivo: cambiar carbones. ¿Confirmás?")
    puerta.llega("Confirmar", responde_a=primero)
    t.sincronizar()
    (remito,) = remitos.listar()
    assert [(i["codigo"], i["descripcion"]) for i in remito["items"]] == [(None, "Amoladora Bosch")]


def test_salida_por_descripcion_ofrece_el_equipo_o_sin_codigo(entorno):
    t, puerta = entorno["trabajos"], entorno["puerta"]
    primero = puerta.llega("La bomba de trasiego sale a taller Gómez")
    t.sincronizar()
    _, _, texto, _, opciones = puerta.ultimo
    assert texto.startswith("¿Qué equipo sale?")
    assert opciones == ["BOM-0002 · Bomba de trasiego", "No tiene código"]
    puerta.llega("BOM-0002 · Bomba de trasiego", responde_a=primero)
    t.sincronizar()
    assert puerta.ultimo[2].startswith("Salida a taller: BOM-0002 · Bomba de trasiego · sale de Chimbas (Molienda)")


def test_salida_que_tambien_parece_trabajo_hecho_pregunta_que_es(entorno):
    t, puerta = entorno["trabajos"], entorno["puerta"]
    primero = puerta.llega("revisé la bom 1 y sale a taller Gómez para cambio de sello")
    t.sincronizar()
    assert puerta.ultimo[4] == ["Es una salida a taller", "Es un trabajo hecho"]
    puerta.llega("Es una salida a taller", responde_a=primero)
    t.sincronizar()
    assert puerta.ultimo[2].startswith("Salida a taller: BOM-0001 · Bomba centrífuga")


def test_salida_de_un_equipo_que_ya_esta_en_un_remito_avisa(entorno):
    t, puerta, remitos = entorno["trabajos"], entorno["puerta"], entorno["remitos"]
    remitos.crear("chimbas", "Taller X", "x", [{"codigo": "BOM-0001"}], "enc")
    puerta.llega("bom 1 sale a taller Gómez")
    t.sincronizar()
    assert "BOM-0001 ya está en el remito N.º 1" in puerta.ultimo[2] and puerta.ultimo[3] is None
    assert t.listar()[0]["estado"] == "error"


# --- Robustez -----------------------------------------------------------------------------------

def test_si_la_dmz_no_responde_el_mensaje_sale_despues_y_una_sola_vez(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(codigo="BOM-0001", tarea_id=entorno["semanal"].id)
    puerta.caida = True
    puerta.llega("bom 1 revisión semanal")
    t.sincronizar()
    assert puerta.escritos == []
    puerta.caida = False
    t.sincronizar()
    t.sincronizar()
    assert len(puerta.escritos) == 1 and len(ia["llamadas"]) == 1


def test_lo_que_ya_se_proceso_no_se_procesa_dos_veces(entorno):
    t, puerta, ia = entorno["trabajos"], entorno["puerta"], entorno["ia"]
    ia["respuesta"] = _ia(codigo="BOM-0001", tarea_id=entorno["semanal"].id)
    puerta.llega("bom 1 revisión semanal")
    t.sincronizar()
    puerta.confirmados.clear()  # como si la confirmación no hubiera llegado a la DMZ
    t.sincronizar()
    assert len(ia["llamadas"]) == 1 and len(puerta.escritos) == 1


# --- Aviso de los lunes ---------------------------------------------------------------------------

def test_aviso_de_los_lunes_una_vez_por_semana_y_solo_si_esta_prendido(entorno):
    t, puerta, preventivo = entorno["trabajos"], entorno["puerta"], entorno["preventivo"]
    lunes = _local(2026, 11, 30, 8)
    assert t.revisar_aviso_semanal(lunes) is None and puerta.semanales == []  # apagado
    preventivo.guardar_parametros("enc", aviso_whatsapp=True, hora_whatsapp=9)
    assert t.revisar_aviso_semanal(lunes) is None  # todavía no son las 9
    assert t.revisar_aviso_semanal(_local(2026, 12, 1, 10)) is None  # martes: no
    envio = t.revisar_aviso_semanal(_local(2026, 11, 30, 9))
    assert envio is not None and envio.clave == "whatsapp:2026-W49"
    ((telefono, semana, texto, parametros),) = puerta.semanales
    assert telefono == TELEFONO and semana == "2026-W49"
    assert texto.startswith("Hola, Juan. Mantenimiento de esta semana (Chimbas):") and "VENCIDO (" in texto
    assert parametros[0] == "Juan" and "vencido" in parametros[1] and len(parametros[1]) <= 190
    assert "\n" not in parametros[1]
    assert t.revisar_aviso_semanal(_local(2026, 11, 30, 11)) is None and len(puerta.semanales) == 1


def test_aviso_de_los_lunes_por_bodega_y_sin_nada_no_sale(entorno):
    t, puerta, preventivo, activos = entorno["trabajos"], entorno["puerta"], entorno["preventivo"], entorno["activos"]
    preventivo.guardar_parametros("enc", aviso_whatsapp=True)
    persona = {"telefono": TELEFONO, "nombre": "PEREZ, JUAN", "bodega": "lavalle"}
    puerta.personal = [persona]
    assert t.armar_semanal(persona, date(2026, 11, 30)) is None  # en Lavalle no hay equipos: no sale nada
    lavalle = activos.guardar_sector("Bodega", "lavalle")
    activos.trasladar("BOM-0001", lavalle.id, "op")
    t.revisar_aviso_semanal(_local(2026, 11, 30, 11))
    ((_, _, texto, _),) = puerta.semanales
    assert "BOM-0001" in texto and "BOM-0002" not in texto and "(Lavalle)" in texto


# --- API ------------------------------------------------------------------------------------------

def test_api_parametros_de_whatsapp_y_listado(tmp_path, monkeypatch):
    monkeypatch.delenv("SJ_IA_TRANSCRIPCION_API_KEY", raising=False)
    app = FastAPI()
    app.include_router(crear_router("prueba", str(tmp_path / "m.sqlite3"), enviar_correo=None,
                                    listar_usuarios=list, interpretar=None, leer_etiqueta=None),
                       prefix="/activos")
    cliente = TestClient(app)
    datos = cliente.get("/activos/parametros-preventivo", headers=ENCARGADO).json()
    assert datos["aviso_whatsapp"] is False and datos["hora_whatsapp"] == 7
    assert datos["whatsapp_ia"] is False and datos["whatsapp_transcripcion"] is False
    guardado = cliente.put("/activos/parametros-preventivo", headers=ADMIN,
                           json={"aviso_whatsapp": True, "hora_whatsapp": 8}).json()
    assert guardado["aviso_whatsapp"] is True and guardado["hora_whatsapp"] == 8
    assert cliente.put("/activos/parametros-preventivo", headers=ADMIN, json={"hora_whatsapp": 24}).status_code == 422
    assert cliente.get("/activos/preventivo/whatsapp", headers=ENCARGADO).json() == []
    assert cliente.get("/activos/preventivo/whatsapp/auditoria", headers=ENCARGADO).status_code == 403
    assert cliente.get("/activos/preventivo/whatsapp/auditoria", headers=ADMIN).json() == []


# --- Transcripción (servicio externo simulado) ------------------------------------------------------

def test_transcripcion_arma_el_pedido_compatible_con_openai(monkeypatch):
    pedidos = []

    class Respuesta:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, _=None):
            return b'{"text": " BOM-1 revision semanal "}'

    def abrir(pedido, timeout):
        pedidos.append(pedido)
        return Respuesta()

    monkeypatch.setenv("SJ_IA_TRANSCRIPCION_API_KEY", "clave-secreta")
    monkeypatch.setenv("SJ_IA_TRANSCRIPCION_URL", "https://api.groq.com/openai/v1/")
    monkeypatch.setenv("SJ_IA_TRANSCRIPCION_MODELO", "whisper-large-v3-turbo")
    monkeypatch.setattr(transcripcion.urllib.request, "urlopen", abrir)
    assert transcripcion.transcribir(b"OggS" + b"0" * 100, "audio/ogg") == " BOM-1 revision semanal "
    (pedido,) = pedidos
    assert pedido.full_url == "https://api.groq.com/openai/v1/audio/transcriptions"
    assert pedido.get_header("Authorization") == "Bearer clave-secreta"
    cuerpo = pedido.data
    assert b'name="model"\r\n\r\nwhisper-large-v3-turbo' in cuerpo and b'name="language"\r\n\r\nes' in cuerpo
    assert b'filename="audio.ogg"' in cuerpo and b"Content-Type: audio/ogg" in cuerpo
    with pytest.raises(ValueError):
        transcripcion.transcribir(b"0" * 10, "audio/wav")
    monkeypatch.setenv("SJ_IA_TRANSCRIPCION_URL", "http://inseguro")
    with pytest.raises(RuntimeError, match="https"):
        transcripcion.transcribir(b"OggS" + b"0" * 100, "audio/ogg")
    monkeypatch.delenv("SJ_IA_TRANSCRIPCION_API_KEY")
    assert not transcripcion.disponible()


def test_la_transcripcion_se_identifica_para_que_groq_no_la_rechace(monkeypatch):
    """Groq (detrás de Cloudflare) rechaza con 403 a «Python-urllib»: hay que mandar User-Agent propio."""
    from suite_juviar.modulos.activos.infrastructure import transcripcion

    enviados = []

    class Respuesta:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, _n):
            return b'{"text": "bomba uno revision semanal todo bien"}'

    def abrir(solicitud, timeout):
        enviados.append(dict(solicitud.header_items()))
        return Respuesta()

    monkeypatch.setenv("SJ_IA_TRANSCRIPCION_API_KEY", "clave-de-prueba")
    monkeypatch.setattr(transcripcion.urllib.request, "urlopen", abrir)
    assert transcripcion.transcribir(b"OggS" + b"\0" * 100, "audio/ogg") == "bomba uno revision semanal todo bien"
    assert enviados[0]["User-agent"].startswith("SuiteJuviar")


def test_audio_va_primero_a_deepseek_y_si_falla_a_groq(monkeypatch):
    from suite_juviar.modulos.activos.infrastructure import transcripcion

    pedidos = []

    class Respuesta:
        def __init__(self, texto):
            self.texto = texto

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, _n):
            return json.dumps({"text": self.texto}).encode()

    falla_deepseek = {"si": False}

    def abrir(solicitud, timeout):
        pedidos.append(solicitud.full_url)
        if "deepseek" in solicitud.full_url:
            if falla_deepseek["si"]:
                raise transcripcion.urllib.error.HTTPError(solicitud.full_url, 503, "ocupado", {}, None)
            return Respuesta("desde deepseek")
        return Respuesta("desde groq")

    monkeypatch.setattr(transcripcion.urllib.request, "urlopen", abrir)
    monkeypatch.setenv("SJ_IA_DEEPSEEK_API_KEY", "clave-ds")
    monkeypatch.setenv("SJ_IA_TRANSCRIPCION_API_KEY", "clave-groq")
    monkeypatch.setenv("SJ_IA_TRANSCRIPCION_URL", "https://api.groq.com/openai/v1")
    audio = b"OggS" + b"\0" * 100
    assert transcripcion.transcribir(audio, "audio/ogg") == "desde deepseek"
    assert pedidos == [transcripcion.DEEPSEEK_ASR]
    falla_deepseek["si"] = True
    assert transcripcion.transcribir(audio, "audio/ogg") == "desde groq"
    # Un mp3 no lo acepta DeepSeek: va directo al respaldo.
    pedidos.clear()
    assert transcripcion.transcribir(b"ID3" + b"\0" * 100, "audio/mpeg") == "desde groq"
    assert pedidos == ["https://api.groq.com/openai/v1/audio/transcriptions"]
    # Sin respaldo y con DeepSeek caído: error para reintentar más tarde.
    monkeypatch.delenv("SJ_IA_TRANSCRIPCION_API_KEY")
    with pytest.raises(RuntimeError, match="503"):
        transcripcion.transcribir(audio, "audio/ogg")


def test_audio_rechazado_por_los_dos_no_se_reintenta(monkeypatch):
    from suite_juviar.modulos.activos.infrastructure import transcripcion

    def abrir(solicitud, timeout):
        assert timeout <= 45
        raise transcripcion.urllib.error.HTTPError(solicitud.full_url, 400, "formato", {}, None)

    monkeypatch.setattr(transcripcion.urllib.request, "urlopen", abrir)
    monkeypatch.setenv("SJ_IA_DEEPSEEK_API_KEY", "clave-ds")
    monkeypatch.setenv("SJ_IA_TRANSCRIPCION_API_KEY", "clave-groq")
    with pytest.raises(transcripcion.AudioRechazado):
        transcripcion.transcribir(b"OggS" + b"\0" * 100, "audio/ogg")
