"""«Mis contactos» del bot (infra/050): invitar y quitar desde WhatsApp, y la respuesta del invitado."""
from datetime import date

import pytest
from consulta_publica.bot.contactos import (
    ContactoRechazado,
    ContactoVinculado,
    Invitacion,
    mostrar_celular,
    normalizar_celular,
)
from consulta_publica.bot.dialogo import (
    CONTACTO_CONFIRMAR,
    CONTACTO_NUMERO,
    CONTACTO_QUITAR,
    CONTACTO_QUITAR_CONFIRMAR,
    CONTACTOS,
    INVITAR,
    MENU,
    Cuenta,
    Estado,
    respuesta_invitacion,
    responder,
)

HOY = date(2026, 3, 17)
ADMIN = frozenset({"ver_informes", "pedir_turnos", "administrar_contactos"})
CUENTA = Cuenta("20000000001", "G00001", "PRODUCTOR DE PRUEBA S.A.", ADMIN)
CHOFER = "5492640000002"


class Falsos:
    def __init__(self, rechazo: str | None = None):
        self.invitados, self.quitados, self.rechazo = [], [], rechazo
        self.lista = [ContactoVinculado("5492640000001", ADMIN),
                      ContactoVinculado("5492640000003", frozenset({"ver_informes"})),
                      ContactoVinculado("5492640000004", frozenset({"ver_informes"}), invitado=True)]

    def listar(self, cuit):
        return self.lista

    def invitar(self, cuit, telefono):
        if self.rechazo:
            raise ContactoRechazado(self.rechazo)
        self.invitados.append((cuit, telefono))
        return Invitacion(7, cuit, "PRODUCTOR DE PRUEBA S.A.")

    def quitar(self, cuit, telefono):
        self.quitados.append((cuit, telefono))
        return "quitado"


def r(texto, estado, contactos, cuenta=CUENTA, administra=True):
    return responder(texto, [cuenta], estado, HOY, puede_administrar=administra, contactos=contactos)


@pytest.mark.parametrize("escrito", ["264 400 0002", "0264 15 4000002", "+54 9 264 400-0002", "5492644000002"])
def test_celular_como_lo_escribe_la_gente(escrito):
    assert normalizar_celular(escrito) == "5492644000002"
    assert mostrar_celular("5492644000002") == "+54 9 264 4000002"


def test_celular_invalido():
    assert normalizar_celular("123") is None and normalizar_celular("") is None


def test_menu_lista_los_celulares_y_las_invitaciones():
    respuesta = r("Mis contactos", Estado(MENU, CUENTA.clientecuit), Falsos())
    assert respuesta.estado.paso == CONTACTOS
    assert "administra los contactos" in respuesta.texto and "falta que acepte" in respuesta.texto
    assert respuesta.opciones == ["Agregar un celular", "Quitar un celular", "Volver"]


def test_invitar_pide_numero_confirma_y_avisa_al_invitado():
    falsos = Falsos()
    paso = r("1", Estado(CONTACTOS, CUENTA.clientecuit), falsos)
    assert paso.estado.paso == CONTACTO_NUMERO
    paso = r("264 400 0002", paso.estado, falsos)
    assert paso.estado.paso == CONTACTO_CONFIRMAR and paso.estado.pedido == "5492644000002"
    assert "tiene que contestar «Sí»" in paso.texto
    final = r("1", paso.estado, falsos)
    assert falsos.invitados == [(CUENTA.clientecuit, "5492644000002")]
    assert final.accion == INVITAR and final.invitado == "5492644000002"
    assert final.estado.paso == MENU and "cuando conteste «Sí»" in final.texto


def test_cancelar_no_invita():
    falsos = Falsos()
    final = r("2", Estado(CONTACTO_CONFIRMAR, CUENTA.clientecuit, CHOFER), falsos)
    assert falsos.invitados == [] and final.accion is None


def test_numero_que_no_es_celular_se_vuelve_a_pedir():
    paso = r("12", Estado(CONTACTO_NUMERO, CUENTA.clientecuit), Falsos())
    assert paso.estado.paso == CONTACTO_NUMERO and "no parece un celular" in paso.texto


def test_la_base_rechaza_con_un_motivo_claro():
    final = r("si", Estado(CONTACTO_CONFIRMAR, CUENTA.clientecuit, CHOFER), Falsos("ya_es_contacto"))
    assert final.accion is None and "ya es contacto" in final.texto


def test_quitar_no_ofrece_a_quien_administra():
    falsos = Falsos()
    paso = r("2", Estado(CONTACTOS, CUENTA.clientecuit), falsos)
    assert paso.estado.paso == CONTACTO_QUITAR
    assert paso.opciones == ["+54 9 264 0000003", "+54 9 264 0000004"]
    paso = r("1", paso.estado, falsos)
    assert paso.estado.paso == CONTACTO_QUITAR_CONFIRMAR and paso.estado.pedido == "5492640000003"
    final = r("Sí, quitar", paso.estado, falsos)
    assert falsos.quitados == [(CUENTA.clientecuit, "5492640000003")] and "quité" in final.texto


def test_sin_administrar_esa_cuenta_no_entra():
    cuenta = Cuenta("20000000001", "G00001", "PRODUCTOR", frozenset({"ver_informes"}))
    respuesta = r("Mis contactos", Estado(MENU, cuenta.clientecuit), Falsos(), cuenta=cuenta)
    assert respuesta.estado.paso == MENU and "Sólo quien administra" in respuesta.texto
    # Aunque el estado guardado diga otra cosa, no se puede seguir invitando.
    respuesta = r("si", Estado(CONTACTO_CONFIRMAR, cuenta.clientecuit, CHOFER), Falsos(), cuenta=cuenta)
    assert respuesta.accion is None


@pytest.mark.parametrize("texto,esperado", [
    ("Sí", True), ("si", True), ("op:Sí, acepto", True), ("1", True), ("acepto", True),
    ("No", False), ("op:No, gracias", False), ("2", False), ("hola", None), ("quién sos", None),
])
def test_respuesta_del_invitado(texto, esperado):
    assert respuesta_invitacion(texto) is esperado
