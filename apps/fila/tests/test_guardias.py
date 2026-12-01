from datetime import UTC, datetime, timedelta

import pytest

from fila_app.guardias import (
    HORAS_SESION,
    ClaveInvalida,
    Sesion,
    hashear,
    nuevo_token,
    vencimiento,
    verificar,
)

AHORA = datetime(2026, 3, 3, 8, 0, tzinfo=UTC)


def test_la_clave_correcta_entra():
    assert verificar("portonchimbas", hashear("portonchimbas"))


@pytest.mark.parametrize("intento", ["otra-clave", "", " portonchimbas", "PORTONCHIMBAS"])
def test_la_clave_incorrecta_no_entra(intento):
    assert not verificar(intento, hashear("portonchimbas"))


def test_clave_corta():
    with pytest.raises(ClaveInvalida):
        hashear("123")


def test_sesion_actor_vencimiento_y_sede():
    sesion = Sesion("mgomez", "chimbas", vencimiento(AHORA))
    assert sesion.actor == "guardia:mgomez"
    assert sesion.vigente(AHORA + timedelta(hours=HORAS_SESION - 1))
    assert not sesion.vigente(AHORA + timedelta(hours=HORAS_SESION, seconds=1))
    assert sesion.puede_operar("chimbas") and not sesion.puede_operar("lavalle")


def test_tokens_unicos():
    assert len({nuevo_token() for _ in range(500)}) == 500


def test_el_usuario_de_guardia_no_distingue_mayusculas():
    from fila_app.modelos import IngresoGuardia

    assert IngresoGuardia(usuario=" Guardia1 ", clave="Abc").usuario == "guardia1"
    assert IngresoGuardia(usuario="GUARDIA1", clave="Abc").clave == "Abc"  # la clave queda como se escribió


def test_con_la_clave_provisoria_la_sesion_solo_sirve_para_cambiarla(monkeypatch):
    import pytest
    from fastapi import HTTPException

    from fila_app import main

    provisoria = Sesion("mgomez", "chimbas", vencimiento(AHORA), debe_cambiar_clave=True)
    monkeypatch.setattr(main, "autenticar_guardia_para_cambio", lambda token: provisoria)
    with pytest.raises(HTTPException) as error:
        main.autenticar_guardia("token")
    assert error.value.status_code == 403 and "clave nueva" in error.value.detail
    lista = Sesion("mgomez", "chimbas", vencimiento(AHORA))
    monkeypatch.setattr(main, "autenticar_guardia_para_cambio", lambda token: lista)
    assert main.autenticar_guardia("token") is lista
