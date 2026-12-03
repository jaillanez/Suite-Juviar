"""infra/050 contra PostgreSQL: «Mis contactos» del bot, aviso de camión llamado y comprobante automático.

Requiere una base con las migraciones aplicadas hasta 050 (DMZ y, para traer los contactos a
Suite, también las tablas terceros.*) y un usuario administrador:
FASE1_TEST_DSN_ADMIN=postgresql://postgres@127.0.0.1:55443/dmz
Cada corrida usa un productor y celulares nuevos (ficticios).
"""

import os
import random
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import psycopg
import pytest
from consulta_publica.bot.contactos import ContactoRechazado
from consulta_publica.bot.repositorio import ContactosBot, RepositorioBot
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

DSN = os.environ.get("FASE1_TEST_DSN_ADMIN")
pytestmark = pytest.mark.skipif(not DSN, reason="sin FASE1_TEST_DSN_ADMIN")
ADMIN_TAREAS = "{ver_informes,pedir_turnos,administrar_contactos}"


def _admin(sql: str, *parametros):
    with psycopg.connect(DSN, autocommit=True) as cn:
        cursor = cn.execute(sql, parametros)
        return cursor.fetchall() if cursor.description else None


def _bot_dsn() -> str:
    return make_conninfo(DSN, options="-c role=consulta_bot")


def _celular() -> str:
    return f"549264{random.randrange(10**6, 10**7)}"


@pytest.fixture()
def productor():
    cuit = f"20{random.randrange(10**8, 10**9)}"
    admin = _celular()
    _admin("INSERT INTO fila.productor (clientecuit, razonsocial, busqueda, codigos) "
           "VALUES (%s, 'PRUEBA PRODUCTOR', 'prueba productor', '{G99999}')", cuit)
    _admin("INSERT INTO consulta.telefono_productor (telefono, clientecuit, tareas) VALUES (%s, %s, %s)",
           admin, cuit, ADMIN_TAREAS)
    return cuit, admin


def test_invitar_aceptar_y_quitar(productor):
    cuit, admin = productor
    chofer = _celular()
    contactos = ContactosBot(_bot_dsn(), admin)
    invitacion = contactos.invitar(cuit, chofer)
    assert invitacion.productor == "PRUEBA PRODUCTOR"
    assert contactos.invitar(cuit, chofer).id == invitacion.id  # reintentar no duplica
    # Todavía no tiene acceso: sólo una invitación.
    assert not _admin("SELECT 1 FROM consulta.telefono_productor WHERE telefono=%s", chofer)
    assert [c.invitado for c in contactos.listar(cuit) if c.telefono == chofer] == [True]

    bot = RepositorioBot(_bot_dsn())
    [pendiente] = bot.invitaciones(chofer)
    # Otro celular no puede aceptar por él.
    assert bot.responder_invitacion(_celular(), pendiente.id, True)[0] == "inexistente"
    assert bot.responder_invitacion(chofer, pendiente.id, True) == ("aceptada", admin)
    [(activo, tareas)] = _admin("SELECT activo, tareas FROM consulta.telefono_productor "
                                "WHERE telefono=%s AND clientecuit=%s", chofer, cuit)
    assert activo and tareas == ["ver_informes"]
    assert bot.invitaciones(chofer) == []

    with pytest.raises(ContactoRechazado, match="ya_es_contacto"):
        contactos.invitar(cuit, chofer)
    with pytest.raises(ContactoRechazado, match="es_el_mismo"):
        contactos.quitar(cuit, admin)
    assert contactos.quitar(cuit, chofer) == "quitado"
    assert _admin("SELECT activo FROM consulta.telefono_productor WHERE telefono=%s", chofer) == [(False,)]


def test_solo_quien_administra_puede_invitar(productor):
    cuit, _ = productor
    otro = _celular()
    _admin("INSERT INTO consulta.telefono_productor (telefono, clientecuit, tareas) VALUES (%s, %s, '{ver_informes}')",
           otro, cuit)
    with pytest.raises(ContactoRechazado, match="sin_permiso"):
        ContactosBot(_bot_dsn(), otro).invitar(cuit, _celular())
    with pytest.raises(ContactoRechazado, match="celular_invalido"):
        ContactosBot(_bot_dsn(), productor[1]).invitar(cuit, "123")


def test_rechazar_y_anular(productor):
    cuit, admin = productor
    contactos = ContactosBot(_bot_dsn(), admin)
    uno, dos = _celular(), _celular()
    invitacion = contactos.invitar(cuit, uno)
    assert RepositorioBot(_bot_dsn()).responder_invitacion(uno, invitacion.id, False)[0] == "rechazada"
    assert not _admin("SELECT 1 FROM consulta.telefono_productor WHERE telefono=%s", uno)
    contactos.invitar(cuit, dos)
    assert contactos.quitar(cuit, dos) == "invitacion_anulada"


def test_los_contactos_del_bot_reciben_el_aviso_de_turnos(productor):
    cuit, admin = productor
    chofer = _celular()
    inv = ContactosBot(_bot_dsn(), admin).invitar(cuit, chofer)
    RepositorioBot(_bot_dsn()).responder_invitacion(chofer, inv.id, True)
    oferta = _admin(
        """INSERT INTO fila.oferta (pedido, temporada, sede, clientecuit, variedad, kg, kg_a_programar, canal,
                                    pedido_por)
           VALUES (%s, 2027, 'chimbas', %s, 'Syrah', 22000, 22000, 'bodega', 'prueba') RETURNING id""",
        uuid.uuid4(), cuit)[0][0]
    [(n,)] = _admin("SELECT fila._encolar_aviso(o, 'Hola') FROM fila.oferta o WHERE id = %s", oferta)
    destinos = {t for (t,) in _admin("SELECT telefono FROM fila.aviso_productor WHERE oferta_id = %s", oferta)}
    assert n == 2 and destinos == {admin, chofer}
    _admin("DELETE FROM fila.aviso_productor WHERE oferta_id = %s", oferta)


def _viaje(telefono_chofer: str | None) -> int:
    patente = f"AA{random.randrange(100, 999)}ZZ"
    return _admin(
        """INSERT INTO fila.viaje (id_cliente, ticket, productor_texto, sede, patente, chofer_tel, origen, estado,
                                   clientecuit, confirmado_en, fecha_operativa, numero_dia)
           VALUES (%s, %s, 'PRUEBA', 'media-agua', %s, %s, 'qr', 'en_espera', '20000000001', now(), current_date,
                   %s) RETURNING id""",
        uuid.uuid4(), uuid.uuid4().hex * 2, patente, telefono_chofer, random.randrange(10**5, 10**6))[0][0]


def test_al_llamar_el_camion_se_avisa_al_chofer_una_vez():
    viaje = _viaje("0264 15 4000002")
    _admin("UPDATE fila.viaje SET estado='llamado', llamado_en=now() WHERE id=%s", viaje)
    [(telefono, plantilla, parametros, texto)] = _admin(
        "SELECT telefono, plantilla, parametros, texto FROM fila.aviso_productor WHERE viaje_id=%s", viaje)
    assert telefono == "5492644000002" and plantilla == "camion_llamado"
    assert parametros[1] == "Media Agua" and texto.startswith("Pasá a báscula")
    # «No vino» y volver a llamar enseguida no repite el mensaje.
    _admin("UPDATE fila.viaje SET estado='en_espera' WHERE id=%s", viaje)
    _admin("UPDATE fila.viaje SET estado='llamado' WHERE id=%s", viaje)
    assert _admin("SELECT count(*) FROM fila.aviso_productor WHERE viaje_id=%s", viaje) == [(1,)]
    # Si el camión ya pasó a báscula, el aviso no se manda.
    _admin("UPDATE fila.viaje SET estado='en_bascula' WHERE id=%s", viaje)
    tomados = RepositorioBot(_bot_dsn()).tomar_avisos(50)
    assert all(a["telefono"] != "5492644000002" for a in tomados)
    [(intentos, nota)] = _admin("SELECT intentos, ultimo_error FROM fila.aviso_productor WHERE viaje_id=%s", viaje)
    assert intentos == 5 and "ya no estaba llamado" in nota
    _admin("DELETE FROM fila.aviso_productor WHERE viaje_id=%s", viaje)


def test_sin_celular_valido_no_hay_aviso_y_el_llamado_sigue():
    viaje = _viaje("123")
    _admin("UPDATE fila.viaje SET estado='llamado' WHERE id=%s", viaje)
    assert _admin("SELECT estado FROM fila.viaje WHERE id=%s", viaje) == [("llamado",)]
    assert _admin("SELECT count(*) FROM fila.aviso_productor WHERE viaje_id=%s", viaje) == [(0,)]


def test_la_tablet_recibe_la_huella_del_ticket():
    from fila_app.repositorio import RepositorioFila

    viaje = _viaje(None)
    [(ticket,)] = _admin("SELECT ticket FROM fila.viaje WHERE id=%s", viaje)
    tablero = RepositorioFila(DSN).tablero("media-agua")
    [dato] = [x for x in tablero["espera"] if x["id"] == viaje]
    import hashlib

    assert dato["ticket_huella"] == hashlib.sha256(ticket.encode()).hexdigest()[:32]


def _descarga(cuit: str, ciu: str, estado: str = "descargado", azucar=230, dias_atras: int = 0):
    ahora = datetime.now(ZoneInfo("America/Argentina/San_Juan")).replace(tzinfo=None)
    _admin(
        """INSERT INTO consulta.descarga_publica (sede, ciu, id_origen, fecha, clientecuit, neto, variedad, azucar,
                                                  estado, actualizado_en, clientecodigo)
           VALUES ('chimbas', %s, '1', %s - make_interval(days => %s), %s, 12340, 'Syrah', %s, %s, now(), 'G99999')
           ON CONFLICT (sede, ciu, id_origen) DO UPDATE SET estado = EXCLUDED.estado""",
        ciu, ahora, dias_atras, cuit, azucar, estado)


def test_comprobante_automatico_una_vez_por_ciu(productor):
    cuit, admin = productor
    ciu = str(random.randrange(10**9, 10**10))
    _descarga(cuit, ciu, estado="pendiente")
    assert _admin("SELECT count(*) FROM consulta.comprobante_automatico WHERE ciu=%s", ciu) == [(0,)]
    _descarga(cuit, ciu)  # pasa a descargado
    _descarga(cuit, ciu)  # republicada: no se anota de nuevo
    bot = RepositorioBot(_bot_dsn())
    [fila] = [f for f in bot.tomar_comprobantes(20) if f["ciu"] == ciu]
    assert fila["telefono"] == admin and fila["titular"] == "PRUEBA PRODUCTOR" and fila["codigo"] == "G99999"
    assert fila["neto"] == 12340 and float(fila["azucar"]) == 230
    bot.marcar_comprobante("chimbas", ciu, admin, "wamid.x", None, None)
    assert [f for f in bot.tomar_comprobantes(20) if f["ciu"] == ciu] == []
    assert _admin("SELECT count(*), bool_and(enviado_en IS NOT NULL) FROM consulta.comprobante_automatico "
                  "WHERE ciu=%s", ciu) == [(1, True)]


def test_las_descargas_viejas_no_mandan_comprobante(productor):
    cuit, _ = productor
    ciu = str(random.randrange(10**9, 10**10))
    _descarga(cuit, ciu, dias_atras=10)
    assert _admin("SELECT count(*) FROM consulta.comprobante_automatico WHERE ciu=%s", ciu) == [(0,)]


def test_el_comprobante_espera_el_azucar(productor):
    cuit, _ = productor
    ciu = str(random.randrange(10**9, 10**10))
    _descarga(cuit, ciu, azucar=None)
    assert [f for f in RepositorioBot(_bot_dsn()).tomar_comprobantes(20) if f["ciu"] == ciu] == []


def test_suite_trae_lo_que_se_hizo_por_el_bot(productor):
    """El publicador de contactos lleva la invitación aceptada y la baja a terceros.* (una sola vez)."""
    from suite_juviar.plataforma.terceros.infrastructure.publicar_contactos import (
        aplicar_contacto_bot,
    )

    cuit, admin = productor
    chofer = _celular()
    contactos = ContactosBot(_bot_dsn(), admin)
    inv = contactos.invitar(cuit, chofer)
    RepositorioBot(_bot_dsn()).responder_invitacion(chofer, inv.id, True)
    contactos.quitar(cuit, chofer)
    with psycopg.connect(DSN, row_factory=dict_row) as cn:
        filas = cn.execute("SELECT * FROM consulta.contacto_bot WHERE clientecuit=%s ORDER BY id", (cuit,)).fetchall()
        assert [aplicar_contacto_bot(cn, f) for f in filas] == [True, True]
        assert [aplicar_contacto_bot(cn, f) for f in filas] == [False, False]  # idempotente
        contacto = cn.execute("SELECT activo, origen, tareas FROM terceros.contacto_whatsapp "
                              "WHERE clientecuit=%s AND telefono=%s", (cuit, chofer)).fetchone()
        assert contacto == {"activo": False, "origen": "invitacion", "tareas": ["ver_informes"]}
        tipos = [e["tipo"] for e in cn.execute(
            "SELECT tipo FROM terceros.contacto_evento WHERE clientecuit=%s ORDER BY momento, id", (cuit,))]
        assert tipos == ["invitado", "validado", "baja"]
        [invitacion] = cn.execute("SELECT estado FROM terceros.invitacion_contacto WHERE clientecuit=%s",
                                  (cuit,)).fetchall()
        assert invitacion["estado"] == "consumida"
