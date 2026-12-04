"""Foto del trabajador y declaración jurada de domicilio en el legajo (datos ficticios)."""

import base64
import json
import pickle
from datetime import UTC, date, datetime

from fastapi.testclient import TestClient

from suite_juviar.modulos.legajo.api.app import crear_app
from suite_juviar.modulos.legajo.application.servicios import GestionarLegajo
from suite_juviar.modulos.legajo.domain.modelos import (
    TIPO_DOCUMENTO,
    DomicilioDeclarado,
    PersonaLegajo,
    sumar_meses,
)
from suite_juviar.modulos.legajo.infrastructure.simulados import (
    AdjuntosCifradosMemoria,
    FuenteLegajosSimulada,
)
from suite_juviar.modulos.legajo.infrastructure.sqlite import (
    AdjuntosCifradosSQLite,
    domicilios_sqlite,
    fotos_sqlite,
    parametros_sqlite,
)

JPEG = b"\xff\xd8\xff\xe0" + b"foto ficticia de prueba" * 10
PNG = b"\x89PNG\r\n\x1a\n" + b"otra foto ficticia" * 10
PDF = b"%PDF-1.4 declaracion jurada ficticia firmada"
RRHH = {"X-Perfil-Simulado": "RRHH", "X-Actor-Simulado": "rrhh-1"}
ADMIN = {"X-Perfil-Simulado": "SUPERADMIN", "X-Actor-Simulado": "admin-1"}


def b64(contenido: bytes) -> str:
    return base64.b64encode(contenido).decode()


def personas():
    return FuenteLegajosSimulada([
        PersonaLegajo("1", "Prueba, Ana", "ENAV", "Bodega", "Operaria", "30111222"),
        PersonaLegajo("2", "Prueba, Juan", "Juviar", "Finca", "Operario", "30222333"),
    ])


def servicio(hoy=date(2026, 12, 3)):
    return GestionarLegajo(personas(), AdjuntosCifradosMemoria(b"0" * 32), hoy=lambda: hoy)


def domicilio(**extra):
    return {"calle": "Calle Ficticia", "numero": "123", "piso_depto": "2 B", "barrio": "Barrio Prueba",
            "localidad": "Villa Prueba", "departamento": "Rawson", "provincia": "San Juan",
            "codigo_postal": "5425", "referencia": "Entre calle Uno y calle Dos",
            "fecha_declaracion": "2026-11-20", "nombre_archivo": "ddjj.pdf", "contenido_base64": b64(PDF),
            **extra}


def test_foto_se_guarda_cifrada_se_ve_en_la_ficha_y_en_la_ficha_imprimible():
    s = servicio()
    c = TestClient(crear_app(s), headers=RRHH)
    assert c.get("/personas/1").json()["tiene_foto"] is False
    assert c.get("/personas/1/foto").status_code == 404
    r = c.put("/personas/1/foto", json={"nombre": "camara.jpg", "contenido_base64": b64(JPEG)})
    assert r.status_code == 200, r.text
    assert c.get("/personas/1").json()["tiene_foto"] is True
    foto = c.get("/personas/1/foto").json()
    assert base64.b64decode(foto["contenido_base64"]) == JPEG and foto["tipo_mime"] == "image/jpeg"
    assert JPEG not in s.adjuntos.bytes_persistidos(foto["id"])
    assert "data:image/jpeg;base64," in c.get("/personas/1/formato").text
    # La foto no se mezcla con la documentación adjunta.
    assert c.get("/personas/1/adjuntos").json() == []


def test_foto_nueva_reemplaza_a_la_anterior_sin_borrarla():
    s = servicio()
    c = TestClient(crear_app(s), headers=RRHH)
    primera = c.put("/personas/1/foto", json={"contenido_base64": b64(JPEG)}).json()["id"]
    c.put("/personas/1/foto", json={"contenido_base64": b64(PNG)})
    assert c.get("/personas/1/foto").json()["tipo_mime"] == "image/png"
    anterior = s.adjuntos.obtener(primera)
    assert anterior.activo is False and anterior.contenido == JPEG and anterior.dado_baja_por == "rrhh-1"
    assert c.delete("/personas/1/foto").status_code == 200
    assert c.get("/personas/1").json()["tiene_foto"] is False
    assert "Sin foto" in c.get("/personas/1/formato").text


def test_foto_rechaza_lo_que_no_es_imagen_y_respeta_permisos():
    c = TestClient(crear_app(servicio()), headers=RRHH)
    assert c.put("/personas/1/foto", json={"contenido_base64": b64(PDF)}).status_code == 400
    assert c.put("/personas/1/foto", json={"contenido_base64": "no es base64!!"}).status_code == 400
    assert c.put("/personas/99/foto", json={"contenido_base64": b64(JPEG)}).status_code == 404
    otro = TestClient(crear_app(servicio()))
    assert otro.put("/personas/1/foto", json={"contenido_base64": b64(JPEG)},
                    headers={"X-Perfil-Simulado": "MEDICO"}).status_code == 403
    assert otro.get("/personas/1/foto", headers={"X-Perfil-Simulado": "SUPERVISOR"}).status_code == 403


def test_ddjj_de_domicilio_guarda_historial_y_la_ultima_es_la_vigente():
    s = servicio()
    c = TestClient(crear_app(s), headers=RRHH)
    r = c.post("/personas/1/ddjj-domicilio", json=domicilio(fecha_declaracion="2026-01-10", calle="Calle Vieja"))
    assert r.status_code == 201, r.text
    r = c.post("/personas/1/ddjj-domicilio", json=domicilio())
    estado = r.json()
    assert [d["calle"] for d in estado["historial"]] == ["Calle Ficticia", "Calle Vieja"]
    assert estado["vigente_id"] == estado["historial"][0]["id"]
    assert estado["vencida"] is False and estado["vence_el"] == "2027-11-20" and estado["meses_vigencia"] == 12
    # El papel firmado queda cifrado y se lista como documentación del legajo.
    papel = estado["historial"][0]["adjunto_id"]
    assert s.adjuntos.obtener(papel).contenido == PDF
    assert PDF not in s.adjuntos.bytes_persistidos(papel)
    listados = c.get("/personas/1/adjuntos").json()
    assert {a["tipo_texto"] for a in listados} == {"DDJJ de domicilio"}
    assert c.get(f"/adjuntos/{papel}").json()["tipo_mime"] == "application/pdf"
    impresa = c.get("/personas/1/formato").text
    assert "Calle Ficticia 123" in impresa and "vigente hasta el 20/11/2027" in impresa


def test_ddjj_vencida_segun_los_meses_de_parametros():
    s = servicio(hoy=date(2026, 12, 3))
    c = TestClient(crear_app(s), headers=RRHH)
    c.post("/personas/1/ddjj-domicilio", json=domicilio(fecha_declaracion="2025-11-30"))
    ficha = c.get("/personas/1").json()
    assert ficha["ddjj_domicilio"]["vencida"] is True
    assert "DDJJ de domicilio vencida el 30/11/2026" in c.get("/personas/1/formato").text
    # Sólo quien administra Parámetros cambia la vigencia.
    assert c.put("/parametros", json={"meses_vigencia_ddjj_domicilio": 24}).status_code == 403
    admin = TestClient(crear_app(s), headers=ADMIN)
    r = admin.put("/parametros", json={"meses_vigencia_ddjj_domicilio": 24})
    assert r.status_code == 200 and r.json()["actualizado_por"] == "admin-1"
    assert c.get("/parametros").json()["meses_vigencia_ddjj_domicilio"] == 24
    assert c.get("/personas/1").json()["ddjj_domicilio"]["vencida"] is False
    assert admin.put("/parametros", json={"meses_vigencia_ddjj_domicilio": 0}).status_code == 422


def test_ddjj_sin_declaracion_y_validaciones():
    c = TestClient(crear_app(servicio()), headers=RRHH)
    estado = c.get("/personas/2/ddjj-domicilio").json()
    assert estado["falta"] is True and estado["vencida"] is False and estado["historial"] == []
    assert c.post("/personas/1/ddjj-domicilio", json=domicilio(fecha_declaracion="2027-01-01")).status_code == 400
    assert c.post("/personas/1/ddjj-domicilio", json=domicilio(contenido_base64=b64(b"texto"))).status_code == 400
    assert c.post("/personas/1/ddjj-domicilio", json=domicilio(calle="  ")).status_code == 400
    assert c.post("/personas/1/ddjj-domicilio", json=domicilio(contenido_base64=b64(JPEG))).status_code == 201
    assert c.post("/personas/99/ddjj-domicilio", json=domicilio()).status_code == 404
    supervisor = TestClient(crear_app(servicio()), headers={"X-Perfil-Simulado": "SUPERVISOR"})
    assert supervisor.post("/personas/1/ddjj-domicilio", json=domicilio()).status_code == 403


def test_ficha_no_suma_datos_de_salud():
    c = TestClient(crear_app(servicio()), headers=RRHH)
    c.post("/personas/1/ddjj-domicilio", json=domicilio())
    serializado = json.dumps(c.get("/personas/1").json()).casefold()
    for campo_medico in ("salud", "diagnostico", "enfermedad", "licencia"):
        assert campo_medico not in serializado


def test_sumar_meses_cae_en_el_ultimo_dia_si_no_existe():
    assert sumar_meses(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert sumar_meses(date(2026, 11, 20), 12) == date(2027, 11, 20)


def test_adjunto_guardado_antes_sin_tipo_se_lee_como_documento():
    almacen = AdjuntosCifradosMemoria(b"0" * 32)
    s = GestionarLegajo(personas(), almacen)
    adjunto = s.adjuntar("1", "viejo.pdf", PDF)
    # Simula el encabezado cifrado de antes, sin la clave «tipo».
    nonce, cifrado = almacen._filas[adjunto.id]
    plano = almacen._aes.decrypt(nonce, cifrado, b"legajo-adjunto")
    cabecera, contenido = plano.split(b"\0", 1)
    datos = json.loads(cabecera)
    datos.pop("tipo")
    almacen._filas[adjunto.id] = (nonce, almacen._aes.encrypt(
        nonce, json.dumps(datos).encode() + b"\0" + contenido, b"legajo-adjunto"))
    assert almacen.obtener(adjunto.id).tipo == TIPO_DOCUMENTO


def test_domicilio_guardado_con_menos_campos_se_lee_con_los_valores_por_defecto():
    d = DomicilioDeclarado("d1", "1", "Calle Ficticia", "1", "Villa Prueba", "Rawson", "San Juan",
                           date(2026, 1, 1), "a1", "rrhh-1", datetime(2026, 1, 1, tzinfo=UTC))
    funcion, args, estado = d.__reduce_ex__(pickle.HIGHEST_PROTOCOL)[:3]
    viejo = funcion(*args)
    viejo.__setstate__(estado[:11])
    assert viejo.barrio == "" and viejo.referencia == "" and viejo.calle == "Calle Ficticia"


def test_foto_ddjj_y_parametros_sobreviven_al_reinicio(tmp_path):
    ruta = tmp_path / "modulos.sqlite3"

    def abrir():
        return GestionarLegajo(personas(), AdjuntosCifradosSQLite(b"0" * 32, ruta), {},
                               fotos=fotos_sqlite(ruta), domicilios=domicilios_sqlite(ruta),
                               parametros=parametros_sqlite(ruta), hoy=lambda: date(2026, 12, 3))

    s = abrir()
    s.cambiar_foto("1", "foto.jpg", JPEG, "rrhh-1")
    s.declarar_domicilio("1", {k: v for k, v in domicilio().items()
                               if k not in {"fecha_declaracion", "nombre_archivo", "contenido_base64"}},
                         date(2026, 11, 20), "ddjj.pdf", PDF, "rrhh-1")
    s.cambiar_meses_vigencia_ddjj(6, "admin-1")
    otra = abrir()
    assert otra.foto("1").contenido == JPEG
    assert otra.estado_domicilio("1")["historial"][0]["calle"] == "Calle Ficticia"
    assert otra.meses_vigencia_ddjj() == 6
