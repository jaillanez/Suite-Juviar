from datetime import date

import pytest
from consulta_publica.bot.dialogo import (
    MENU,
    OFERTA_CONFIRMAR,
    OFERTA_CUENTA,
    OFERTA_KG,
    OFERTA_ORGANICA,
    OFERTA_SEDE,
    OFERTA_VARIEDAD,
    OFERTA_VINEDO,
    SIN_PERMISO_INFORMES,
    Cuenta,
    Estado,
    responder,
)
from consulta_publica.bot.turnos import (
    Borrador,
    OfertaRechazada,
    OfertaVigente,
    TurnoVigente,
    kilos_escritos,
    motivo_en_palabras,
)

ESTADISTICAS_FECHA = date(2026, 3, 17)        # BOT_FECHA_SIMULADA
HOY = date(2026, 11, 16)                      # fecha real (lunes)
TODO = frozenset({"ver_informes", "pedir_turnos", "administrar_contactos"})
JUAN = Cuenta("20-1", "G03436", "QUIROGA JUAN CARLOS.", TODO)
FINCA = Cuenta("30-7", "F001", "FINCA LOS ALAMOS SA", frozenset({"pedir_turnos"}))
SOLO_INFORMES = Cuenta("20-9", "H09870", "BARASSI ANGELA MARIA", frozenset({"ver_informes"}))


class TurnosFalsos:
    def __init__(self, organico=False, variedades=("Cereza", "Malbec", "Pedro Gimenez"),
                 rechazo=None, ofertas=(), proximos=()):
        self.organico = organico
        self.lista_variedades = list(variedades)
        self.rechazo = rechazo
        self.lista_ofertas = list(ofertas)
        self.lista_proximos = list(proximos)
        self.enviadas = []
        self.consultas = []

    def tiene_organico(self, clientecuit, fecha):
        assert fecha == HOY
        return self.organico

    def variedades(self, clientecuit):
        return self.lista_variedades

    def ofrecer(self, pedido, clientecuit, codigo, sede, variedad, kg, organica, vinedo=None):
        self.enviadas.append((pedido, clientecuit, codigo, sede, variedad, kg, organica, vinedo))
        if self.rechazo:
            raise OfertaRechazada(self.rechazo)
        return OfertaVigente(len(self.enviadas), sede, clientecuit, codigo, variedad, kg, "pendiente")

    def ofertas(self, clientecuits):
        self.consultas.append(("ofertas", clientecuits))
        return self.lista_ofertas

    def proximos(self, clientecuits, desde):
        self.consultas.append(("proximos", clientecuits, desde))
        return self.lista_proximos


def r(texto, estado=None, cuentas=(JUAN,), turnos=None, informes=True, **kw):
    return responder(
        texto,
        list(cuentas),
        estado or Estado(MENU, cuentas[0].clientecuit),
        ESTADISTICAS_FECHA,
        puede_ver_informes=informes,
        puede_pedir_turnos=True,
        turnos=turnos if turnos is not None else TurnosFalsos(),
        hoy_turnos=HOY,
        **kw,
    )


def en_paso(paso, cuenta=JUAN, **borrador):
    return Estado(paso, cuenta.clientecuit, None, Borrador(**borrador))


# --- Menú ---------------------------------------------------------------------------


def test_menu_muestra_ofrecer_uva_y_mis_turnos():
    respuesta = r("hola")
    assert respuesta.opciones == [
        "Ver estadísticas", "Descargar reporte", "Comprobante de descarga", "Ofrecer uva",
        "Mis turnos", "Mis contactos",
    ]


def test_sin_tarea_pedir_turnos_no_hay_oferta():
    respuesta = r("hola", cuentas=(SOLO_INFORMES,))
    assert "Ofrecer uva" not in respuesta.opciones
    assert r("ofrecer", cuentas=(SOLO_INFORMES,)).estado.paso == MENU


def test_sin_repositorio_de_turnos_el_menu_queda_como_antes():
    respuesta = responder("hola", [JUAN], Estado(), ESTADISTICAS_FECHA, puede_pedir_turnos=True)
    assert "Ofrecer uva" not in respuesta.opciones


def test_numero_que_solo_ofrece_ve_su_menu():
    respuesta = r("hola", cuentas=(FINCA,), informes=False)
    assert respuesta.opciones == ["Ofrecer uva", "Mis turnos", "Mis contactos"]
    pide_informe = r("ver estadisticas", cuentas=(FINCA,), informes=False)
    assert pide_informe.estado.paso == MENU and SIN_PERMISO_INFORMES in pide_informe.texto


def test_sin_ningun_permiso_sigue_el_aviso():
    assert r("hola", cuentas=(SOLO_INFORMES,), informes=False).texto == SIN_PERMISO_INFORMES


def test_una_sesion_del_pedido_por_dia_vuelve_al_menu():
    respuesta = r("3", estado=Estado("turno_dia", "20-1"))
    assert respuesta.estado.paso == MENU


# --- Cuenta y viñedo (la planta la elige la bodega, infra/052) -------------------------


def test_ofrecer_con_la_cuenta_del_menu_va_directo_al_vinedo():
    respuesta = r("4")
    assert respuesta.estado.paso == OFERTA_VINEDO and respuesta.estado.cuenta == "20-1"
    assert respuesta.opciones == ["No sé el número"]
    assert "QUIROGA JUAN CARLOS (G03436)" in respuesta.texto and "toda la temporada" in respuesta.texto
    assert "número de viñedo" in respuesta.texto and "bodega vas a entregar" not in respuesta.texto


def test_varias_cuentas_que_no_pueden_ofrecer_desde_el_menu_pregunta_cual():
    otra = Cuenta("30-8", "F002", "VIÑAS DEL SUR", frozenset({"pedir_turnos"}))
    cuentas = (SOLO_INFORMES, FINCA, otra)
    respuesta = r("ofrecer uva", cuentas=cuentas)
    assert respuesta.estado.paso == OFERTA_CUENTA
    assert respuesta.opciones == ["FINCA LOS ALAMOS SA (F001)", "VIÑAS DEL SUR (F002)"]
    elegida = r("2", estado=respuesta.estado, cuentas=cuentas)
    assert elegida.estado.paso == OFERTA_VINEDO and elegida.estado.cuenta == "30-8"


def test_una_sola_cuenta_habilitada_se_usa_sin_preguntar():
    respuesta = r("ofrecer uva", cuentas=(SOLO_INFORMES, FINCA))
    assert respuesta.estado.paso == OFERTA_VINEDO and respuesta.estado.cuenta == "30-7"


class TurnosConCenso(TurnosFalsos):
    def vinedos(self, clientecuit):
        return [("A123", 120_000), ("4567", 30_000)]


def test_elige_el_vinedo_del_censo():
    turnos = TurnosConCenso()
    respuesta = r("4", turnos=turnos)
    assert respuesta.opciones == ["Viñedo A123 (hasta 120.000 kg)", "Viñedo 4567 (hasta 30.000 kg)", "No sé el número"]
    elegido = r("2", estado=respuesta.estado, turnos=turnos)
    assert elegido.estado.paso == OFERTA_VARIEDAD and elegido.estado.turno.vinedo == "4567"
    assert elegido.estado.turno.sede is None


@pytest.mark.parametrize(("texto", "vinedo"), [("a-0123", "A0123"), ("00-123", "123"), ("N.º 98.765", "N98765"), ("No sé el número", None)])
def test_vinedo_escrito_o_sin_saber(texto, vinedo):
    respuesta = r(texto, estado=en_paso(OFERTA_VINEDO), turnos=TurnosConCenso())
    assert respuesta.estado.paso == OFERTA_VARIEDAD and respuesta.estado.turno.vinedo == vinedo


def test_vinedo_que_no_se_entiende():
    respuesta = r("el de arriba", estado=en_paso(OFERTA_VINEDO))
    assert respuesta.estado.paso == OFERTA_VINEDO and "No entendí el número de viñedo" in respuesta.texto


def test_una_sesion_de_antes_que_elegia_bodega_pasa_al_vinedo():
    respuesta = r("Chimbas", estado=en_paso(OFERTA_SEDE, pedido="p-viejo"))
    assert respuesta.estado.paso == OFERTA_VINEDO and respuesta.estado.turno.pedido == "p-viejo"


# --- Variedades y kilos ----------------------------------------------------------------


def test_muestra_las_variedades_que_entrego_y_deja_escribir_otra():
    respuesta = r("1", estado=en_paso(OFERTA_VINEDO))
    assert respuesta.opciones == ["Cereza", "Malbec", "Pedro Gimenez"]
    assert "escribí el nombre" in respuesta.texto
    escrita = r("torrontés riojano", estado=respuesta.estado)
    assert escrita.estado.paso == OFERTA_KG and escrita.estado.turno.variedad == "Torrontés riojano"


def test_pide_los_kilos_de_toda_la_temporada():
    respuesta = r("2", estado=en_paso(OFERTA_VARIEDAD, sede="chimbas", opciones=("Cereza", "Malbec")))
    assert respuesta.estado.paso == OFERTA_KG and "Malbec" in respuesta.texto
    assert "toda la temporada" in respuesta.texto


@pytest.mark.parametrize("texto", ["mucho", "500", "999"])
def test_kilos_invalidos(texto):
    respuesta = r(texto, estado=en_paso(OFERTA_KG, sede="chimbas", variedad="Malbec"))
    assert respuesta.estado.paso == OFERTA_KG and "No me cerró" in respuesta.texto


def test_varias_variedades_y_listo():
    estado = en_paso(OFERTA_KG, sede="chimbas", variedad="Cereza")
    primera = r("80 t", estado=estado)
    assert primera.estado.paso == OFERTA_VARIEDAD
    assert primera.estado.turno.lineas == (("Cereza", 80_000),)
    # Ya no ofrece la que anotó, y aparece la opción para terminar.
    assert primera.opciones == ["Malbec", "Pedro Gimenez", "Listo, no hay más"]
    malbec = r("1", estado=primera.estado)
    segunda = r("40.000", estado=malbec.estado)
    assert segunda.estado.turno.lineas == (("Cereza", 80_000), ("Malbec", 40_000))
    listo = r("2", estado=segunda.estado)
    assert listo.estado.paso == OFERTA_CONFIRMAR
    assert "• Cereza: 80.000 kg" in listo.texto and "Total: 120.000 kg" in listo.texto
    assert "orgánica" not in listo.texto


def test_corregir_los_kilos_de_una_variedad_no_la_duplica():
    estado = en_paso(OFERTA_KG, sede="chimbas", variedad="cereza", lineas=(("Cereza", 80_000),))
    respuesta = r("70000", estado=estado)
    assert respuesta.estado.turno.lineas == (("cereza", 70_000),)


def test_listo_sin_ninguna_variedad_vuelve_a_preguntar():
    respuesta = r("listo", estado=en_paso(OFERTA_VARIEDAD, sede="chimbas"))
    assert respuesta.estado.paso == OFERTA_VARIEDAD and "Todavía no anotaste" in respuesta.texto


def test_con_certificado_pregunta_si_es_organica_antes_de_las_variedades():
    turnos = TurnosFalsos(organico=True)
    respuesta = r("1", estado=en_paso(OFERTA_VINEDO), turnos=turnos)
    assert respuesta.estado.paso == OFERTA_ORGANICA
    si = r("1", estado=respuesta.estado, turnos=turnos)
    assert si.estado.paso == OFERTA_VARIEDAD and si.estado.turno.organica is True
    kg = r("cereza", estado=si.estado, turnos=turnos)
    vuelta = r("80000", estado=kg.estado, turnos=turnos)
    listo = r("listo", estado=vuelta.estado, turnos=turnos)
    assert listo.estado.paso == OFERTA_CONFIRMAR and "Uva orgánica: sí" in listo.texto


def test_interpretar_kilos():
    assert kilos_escritos("80.000") == 80_000
    assert kilos_escritos("80 t") == 80_000
    assert kilos_escritos("12,5 toneladas") == 12_500
    assert kilos_escritos("400000 kg") == 400_000
    assert kilos_escritos("mucho") is None


# --- Confirmar ------------------------------------------------------------------------


def _listo(**extra):
    datos = {"pedido": "p-1", "vinedo": "A123", "lineas": (("Cereza", 80_000), ("Malbec", 40_000))}
    return en_paso(OFERTA_CONFIRMAR, **{**datos, **extra})


def test_confirmar_envia_cada_variedad_con_el_mismo_pedido():
    turnos = TurnosFalsos()
    respuesta = r("1", estado=_listo(), turnos=turnos)
    # Sin planta: la elige la bodega. Con el viñedo del censo.
    assert turnos.enviadas == [
        ("p-1", "20-1", "G03436", None, "Cereza", 80_000, False, "A123"),
        ("p-1", "20-1", "G03436", None, "Malbec", 40_000, False, "A123"),
    ]
    assert respuesta.estado.paso == MENU
    assert "oferta de 120.000 kg quedó enviada" in respuesta.texto and "elige la planta" in respuesta.texto


def test_el_resumen_muestra_el_vinedo_y_no_la_bodega():
    respuesta = r("listo", estado=en_paso(OFERTA_VARIEDAD, vinedo="A123", lineas=(("Cereza", 80_000),)))
    assert "Viñedo: A123" in respuesta.texto and "Bodega:" not in respuesta.texto


def test_cancelar_no_envia():
    turnos = TurnosFalsos()
    respuesta = r("2", estado=_listo(), turnos=turnos)
    assert turnos.enviadas == [] and "no envié ninguna oferta" in respuesta.texto


def test_cancelar_desde_cualquier_paso():
    respuesta = r("cancelar", estado=en_paso(OFERTA_KG, sede="chimbas", variedad="Malbec"))
    assert respuesta.estado.paso == MENU and "no envié" in respuesta.texto


def test_regla_de_la_base_se_explica():
    turnos = TurnosFalsos(rechazo="este número no puede ofrecer uva para esa cuenta")
    respuesta = r("1", estado=_listo(), turnos=turnos)
    assert "No pude enviar la oferta: Este número no puede ofrecer uva para esa cuenta." in respuesta.texto


def test_motivo_en_palabras():
    assert motivo_en_palabras("el productor no está en la lista") == "El productor no está en la lista."
    assert motivo_en_palabras("entre 1000000 kg") == "Entre 1.000.000 kg."


def test_estado_del_borrador_ida_y_vuelta():
    borrador = Borrador("p-9", None, (("Cereza", 80_000),), "Malbec", ("Malbec",), True, "A123", ("A123",))
    assert Borrador.desde_dict(borrador.a_dict()) == borrador
    assert Borrador.desde_dict(None) is None
    # El borrador del pedido por día que haya quedado guardado se descarta.
    assert Borrador.desde_dict({"sede": "chimbas", "fecha": "2026-11-05", "camiones": 2}) is None
    assert Borrador().pedido != Borrador().pedido


# --- Mis turnos ----------------------------------------------------------------------------


def test_mis_turnos_muestra_ofertas_y_dias():
    turnos = TurnosFalsos(
        ofertas=[
            OfertaVigente(1, "chimbas", "20-1", "G03436", "Cereza", 80_000, "pendiente"),
            OfertaVigente(2, "chimbas", "20-1", "G03436", "Malbec", 40_000, "detenida", date(2026, 12, 1)),
        ],
        proximos=[TurnoVigente(7, "chimbas", HOY, "20-1", "G03436", 3, 1, 11_000, False)],
    )
    respuesta = r("5", turnos=turnos)
    assert respuesta.estado.paso == MENU
    assert "• Cereza, 80.000 kg en Chimbas: esperando que la bodega asigne los días" in respuesta.texto
    assert "• Malbec, 40.000 kg en Chimbas: postergada por falta de grado hasta el martes 01/12" in respuesta.texto
    assert "• Hoy 16/11 — Chimbas — 3 camiones de 11.000 kg (ya llegaron 1)" in respuesta.texto


def test_mis_turnos_vacio():
    assert "No tenés ofertas ni turnos" in r("mis turnos").texto


def test_mis_turnos_solo_de_cuentas_habilitadas():
    turnos = TurnosFalsos()
    r("mis turnos", cuentas=(JUAN, SOLO_INFORMES, FINCA), turnos=turnos)
    assert turnos.consultas == [("ofertas", ["20-1", "30-7"]), ("proximos", ["20-1", "30-7"], HOY)]


def test_paso_de_cuenta_sin_cuentas_habilitadas_no_rompe():
    cuenta = Cuenta("20-1", "G00001", "PRODUCTOR", frozenset({"ver_informes"}))
    respuesta = responder("1", [cuenta], Estado(OFERTA_CUENTA, "20-1"), date(2026, 10, 29),
                          puede_ver_informes=True, puede_pedir_turnos=False)
    assert respuesta.texto


# --- Número de orden (infra/052) -----------------------------------------------------------

from datetime import datetime  # noqa: E402

from consulta_publica.bot.dialogo import NUMERO_CAMIONES, NUMERO_TURNO  # noqa: E402
from consulta_publica.bot.turnos import ZONA, NumeroOrden, TurnoParaNumero  # noqa: E402

VENCE = datetime(2026, 11, 17, 8, 30, tzinfo=ZONA)


class TurnosConNumero(TurnosFalsos):
    def __init__(self, para_numero=(), numeros=(), rechazo_numero=None, **kw):
        super().__init__(**kw)
        self.para_numero = list(para_numero)
        self.lista_numeros = list(numeros)
        self.rechazo_numero = rechazo_numero
        self.pedidos = []

    def turnos_para_numero(self, clientecuits):
        return self.para_numero

    def pedir_numero(self, pedido, clientecuit, turno_id, camiones):
        self.pedidos.append((pedido, clientecuit, turno_id, camiones))
        if self.rechazo_numero:
            raise OfertaRechazada(self.rechazo_numero)
        return [NumeroOrden("chimbas", 14 + i, clientecuit, HOY, VENCE) for i in range(camiones)]

    def numeros(self, clientecuits):
        return self.lista_numeros


def test_el_menu_ofrece_pedir_numero_si_el_repositorio_lo_tiene():
    assert r("hola", turnos=TurnosConNumero()).opciones[-2:] == ["Pedir número de orden", "Mis contactos"]
    assert "Pedir número de orden" not in r("hola").opciones


def test_sin_turnos_en_la_ventana_explica_y_vuelve_al_menu():
    respuesta = r("pedir numero", turnos=TurnosConNumero())
    assert respuesta.estado.paso == MENU and "no tenés turnos para pedir número" in respuesta.texto


def test_un_solo_turno_de_un_camion_da_el_numero_enseguida():
    turnos = TurnosConNumero([TurnoParaNumero(7, "chimbas", HOY, "20-1", 1, VENCE)])
    respuesta = r("Pedir número de orden", turnos=turnos)
    assert len(turnos.pedidos) == 1 and turnos.pedidos[0][1:] == ("20-1", 7, 1)
    assert respuesta.estado.paso == MENU
    assert "Tu número de orden en Chimbas es el 14" in respuesta.texto
    assert "vale hasta mañana a las 08:30" in respuesta.texto


def test_elige_turno_y_camiones_y_el_pedido_no_cambia_entre_mensajes():
    turnos = TurnosConNumero([TurnoParaNumero(7, "chimbas", HOY, "20-1", 1, VENCE),
                              TurnoParaNumero(9, "lavalle", date(2026, 11, 17), "20-1", 3, VENCE)])
    lista = r("pedir numero", turnos=turnos)
    assert lista.estado.paso == NUMERO_TURNO
    assert lista.opciones == ["Hoy 16/11 — Chimbas (1 camión)", "Mañana 17/11 — Lavalle (3 camiones)"]
    camiones = r("2", estado=lista.estado, turnos=turnos)
    assert camiones.estado.paso == NUMERO_CAMIONES and camiones.opciones == ["1", "2", "3"]
    pedido = camiones.estado.pedido.split(":")[1]
    listo = r("2", estado=camiones.estado, turnos=turnos)
    assert turnos.pedidos == [(pedido, "20-1", 9, 2)]
    assert "Tus números de orden en Lavalle son: 14, 15." in listo.texto
    assert "para tu turno (Mañana 17/11)" in listo.texto


def test_camiones_fuera_de_rango_vuelve_a_preguntar():
    turnos = TurnosConNumero([TurnoParaNumero(9, "lavalle", HOY, "20-1", 2, VENCE)])
    estado = Estado(NUMERO_CAMIONES, "20-1", "9:pedido-1", None, ("9",))
    respuesta = r("5", estado=estado, turnos=turnos)
    assert respuesta.estado.paso == NUMERO_CAMIONES and turnos.pedidos == []


def test_regla_de_la_base_al_pedir_numero():
    turnos = TurnosConNumero([TurnoParaNumero(7, "chimbas", HOY, "20-1", 1, VENCE)],
                             rechazo_numero="ese turno no está dentro de la ventana para pedir número")
    respuesta = r("pedir numero", turnos=turnos)
    assert "No pude darte el número: Ese turno no está dentro de la ventana" in respuesta.texto


def test_mis_turnos_muestra_los_numeros_vigentes():
    turnos = TurnosConNumero(numeros=[NumeroOrden("chimbas", 14, "20-1", HOY, VENCE)],
                             ofertas=[OfertaVigente(1, None, "20-1", "G03436", "Cereza", 80_000, "pendiente")])
    respuesta = r("mis turnos", turnos=turnos)
    assert "• Cereza, 80.000 kg: esperando" in respuesta.texto
    assert "• N.º 14 — Chimbas — turno: Hoy 16/11, vale hasta mañana a las 08:30" in respuesta.texto
