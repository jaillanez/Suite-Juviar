"""«Correr turno por lluvia» en el bot (infra/059): el diálogo, sin base. Datos ficticios."""

from datetime import date

from consulta_publica.bot.dialogo import (
    LLUVIA_CANCELADO,
    LLUVIA_CONFIRMAR,
    LLUVIA_NO_HABILITADO,
    LLUVIA_TURNO,
    MENU,
    Cuenta,
    Estado,
    responder,
)
from consulta_publica.bot.turnos import (
    EstadoLluvia,
    OfertaRechazada,
    TurnoCorrido,
    TurnoParaLluvia,
    texto_corridos,
)

HOY = date(2027, 2, 8)  # lunes
MARTES, MIERCOLES, JUEVES = date(2027, 2, 9), date(2027, 2, 10), date(2027, 2, 11)
CUIT = "20000000001"
CUENTA = Cuenta(CUIT, "P001", "PRODUCTOR PRUEBA", frozenset({"ver_informes", "pedir_turnos"}))
OTRA = Cuenta("20000000002", "P002", "OTRA PRUEBA", frozenset({"ver_informes"}))


class LluviaFalsa:
    def __init__(self, turnos=(), estado=None, rechazo=None, corridos=None):
        self.lista = list(turnos)
        self.estado = estado or EstadoLluvia(True, 0, 3, True, 10, 6)
        self.rechazo = rechazo
        self.corridos = corridos
        self.pedidos = []

    # Lo mínimo de ``Turnos`` para el menú.
    def ofertas(self, cuits):
        return []

    def proximos(self, cuits, desde):
        return []

    def estado_lluvia(self, cuit):
        return self.estado

    def turnos_lluvia(self, cuits):
        return [t for t in self.lista if t.clientecuit in cuits]

    def correr_por_lluvia(self, pedido, cuit, turnos):
        self.pedidos.append((pedido, cuit, list(turnos)))
        if self.rechazo:
            raise OfertaRechazada(self.rechazo)
        if self.corridos is not None:
            return self.corridos
        return [TurnoCorrido(t, "chimbas", MARTES, MIERCOLES) for t in turnos]


def turno(id_, fecha=MARTES, sede="chimbas", camiones=2, cuit=CUIT):
    return TurnoParaLluvia(id_, sede, fecha, cuit, camiones, 10_000)


def hablar(texto, falso, estado=None, cuentas=(CUENTA,)):
    return responder(texto, list(cuentas), estado or Estado(MENU, CUIT), HOY, puede_pedir_turnos=True,
                     turnos=falso, hoy_turnos=HOY)


def test_aparece_en_el_menu_y_se_entiende_escrito():
    falso = LluviaFalsa([turno(1), turno(2, JUEVES, "lavalle", 1)])
    menu = hablar("hola", falso)
    assert "Correr turno por lluvia" in menu.opciones
    r = hablar("quiero correr por la lluvia", falso)
    assert r.estado.paso == LLUVIA_TURNO
    assert r.opciones == ["Mañana 09/02 — Chimbas (2 camiones)", "Jue 11/02 — Lavalle (1 camión)", "Todos"]


def test_un_turno_se_confirma_y_se_corre():
    falso = LluviaFalsa([turno(7)])
    r = hablar("Correr turno por lluvia", falso)
    assert r.estado.paso == LLUVIA_CONFIRMAR and r.opciones == ["Sí, correr", "No"]
    assert "¿Corro por lluvia tu turno de Chimbas del martes 09/02 (2 camiones)?" in r.texto
    assert "los próximos 6 días hábiles" in r.texto
    assert r.estado.candidatas == (f"{CUIT}:7",)
    r2 = hablar("Sí, correr", falso, r.estado)
    assert falso.pedidos == [(r.estado.pedido, CUIT, [7])]
    assert r2.estado.paso == MENU
    assert "Listo. Por la lluvia pasé tu turno de Chimbas del martes 09/02 al miércoles 10/02." in r2.texto
    assert "La bodega ya está avisada" in r2.texto


def test_elegir_todos_y_contestar_no():
    falso = LluviaFalsa([turno(1), turno(2, JUEVES)])
    r = hablar("Correr turno por lluvia", falso)
    r = hablar("3", falso, r.estado)  # «Todos»
    assert r.estado.candidatas == (f"{CUIT}:1", f"{CUIT}:2")
    assert "¿Corro por lluvia estos 2 turnos?" in r.texto
    r = hablar("No", falso, r.estado)
    assert r.estado.paso == MENU and LLUVIA_CANCELADO in r.texto and falso.pedidos == []


def test_respuesta_que_no_se_entiende_repite_la_pregunta():
    falso = LluviaFalsa([turno(1)])
    r = hablar("Correr turno por lluvia", falso)
    r2 = hablar("quizás", falso, r.estado)
    assert r2.estado == r.estado and "Respondé «Sí, correr» o «No»" in r2.texto and not falso.pedidos


def test_sin_lugar_queda_para_reasignar():
    falso = LluviaFalsa([turno(1)], corridos=[TurnoCorrido(1, "chimbas", MARTES, None, 1)])
    r = hablar("Correr turno por lluvia", falso)
    r = hablar("1", falso, r.estado)
    assert "no hay lugar para:\n• Chimbas, martes 09/02" in r.texto
    assert "la bodega te va a contactar" in r.texto
    assert "número de orden que tenías" in r.texto


def test_limites_de_parametros():
    assert LLUVIA_NO_HABILITADO in hablar("Correr turno por lluvia",
                                          LluviaFalsa([turno(1)], EstadoLluvia(False, 0, 3, True, 10, 6))).texto
    r = hablar("Correr turno por lluvia", LluviaFalsa([turno(1)], EstadoLluvia(True, 3, 3, True, 10, 6)))
    assert "Ya usaste los 3 pedidos por lluvia de esta temporada" in r.texto
    r = hablar("Correr turno por lluvia", LluviaFalsa([], EstadoLluvia(True, 0, 3, True, 9, 6)))
    assert "de mañana en adelante (el de hoy, hasta las 09:00)" in r.texto


def test_lo_que_rechaza_la_base_se_explica():
    falso = LluviaFalsa([turno(1)], rechazo="ese turno ya no se puede correr: ya pasó la hora")
    r = hablar("Correr turno por lluvia", falso)
    r = hablar("si", falso, r.estado)
    assert "No pude correr el turno: Ese turno ya no se puede correr: ya pasó la hora." in r.texto


def test_solo_corre_turnos_de_cuentas_propias():
    # Un estado armado con un CUIT ajeno no llega a la base.
    falso = LluviaFalsa([turno(1)])
    estado = Estado(LLUVIA_CONFIRMAR, CUIT, "1c3f5a4e-0000-4000-8000-000000000000", None, ("29999999999:5",))
    r = hablar("Sí, correr", falso, estado)
    assert falso.pedidos == [] and "ya no se pueden correr" in r.texto


def test_cuenta_sin_permiso_de_turnos_no_ve_la_opcion():
    falso = LluviaFalsa([turno(1, cuit=OTRA.clientecuit)])
    r = responder("hola", [OTRA], Estado(MENU, OTRA.clientecuit), HOY, puede_pedir_turnos=True,
                  turnos=falso, hoy_turnos=HOY)
    assert "Correr turno por lluvia" not in r.opciones


def test_texto_de_varios_corridos():
    texto = texto_corridos([TurnoCorrido(1, "chimbas", MARTES, MIERCOLES),
                            TurnoCorrido(2, "media-agua", MARTES, JUEVES)], 6)
    assert texto.startswith("Listo. Por la lluvia pasé tus turnos:\n• Chimbas: del martes 09/02 al miércoles 10/02\n"
                            "• Media Agua: del martes 09/02 al jueves 11/02")
