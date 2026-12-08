"""Capacitaciones desde el celular sin señal: la firma y el QR de asistencia se registran una sola
vez y con la hora real. Datos ficticios."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from suite_juviar.modulos.capacitacion.application.asistencia_qr import ERROR_VENCIDO, ZONA
from suite_juviar.plataforma.sin_senal import api as sin_senal
from suite_juviar.plataforma.sin_senal.almacen import AlmacenSinSenal

from .test_asistencia_qr import Reloj, armar


@pytest.fixture(autouse=True)
def almacen(tmp_path):
    propio = AlmacenSinSenal(tmp_path / "sin_senal.sqlite3")
    sin_senal.configurar(propio)
    yield propio
    sin_senal.configurar(None)


def _envio(momento: datetime | None = None) -> dict[str, str]:
    cabeceras = {"X-Envio-Id": str(uuid4())}
    if momento:
        cabeceras["X-Envio-Momento"] = momento.isoformat()
    return cabeceras


# --- Capacitaciones ---------------------------------------------------------------------------
def test_la_firma_de_asistencia_reintentada_no_se_duplica_y_guarda_la_hora_del_celular():
    gestion, _, dictado, _, _ = armar()
    firmada = datetime.now(UTC) - timedelta(hours=2)
    cuerpo = {"legajo": "1", "nombre_completo": "Prueba, Ana", "presente": True,
              "metodo_firma": "TRAZO_TABLET", "evidencia_firma": "data:image/png;base64,AAAA"}
    cabeceras = _envio(firmada)
    for _ in range(2):
        assert gestion.post(f"/dictados/{dictado['id']}/asistencias", json=cuerpo, headers=cabeceras).status_code == 201
    asistencias = gestion.get(f"/dictados/{dictado['id']}/asistencias").json()
    assert len(asistencias) == 1
    assert datetime.fromisoformat(asistencias[0]["hora_dispositivo"]) == firmada
    assert asistencias[0]["registrada_en"]


def test_qr_sin_senal_se_acepta_con_la_clave_del_minuto_en_que_se_escaneo():
    _, publica, dictado, reloj, servicio = armar("08:30")
    d = servicio._repo.obtener_dictado(dictado["id"])
    codigo = servicio.codigo_de(d)
    clave, _ = servicio.clave_rotativa(d)  # se escaneó a las 08:30, sin señal
    reloj.momento = Reloj.en("13:00")  # llega a la tarde, con el dictado ya cerrado
    cuerpo = {"clave": clave, "legajo": "1", "dni": "30111222", "hora_dispositivo": "2026-12-10T08:31:10-03:00"}
    envio = _envio()
    for _ in range(2):
        r = publica.post(f"/{codigo}", json=cuerpo, headers=envio)
        assert r.status_code == 200, r.text
    (asistencia,) = servicio._repo.asistencias_del_dictado(dictado["id"])
    assert asistencia.hora_dispositivo == "2026-12-10T08:31:10-03:00"
    assert asistencia.registrada_en is not None


def test_qr_sin_senal_con_la_clave_de_otro_minuto_o_vencida_se_rechaza():
    _, publica, dictado, reloj, servicio = armar("08:30")
    d = servicio._repo.obtener_dictado(dictado["id"])
    codigo = servicio.codigo_de(d)
    clave, _ = servicio.clave_rotativa(d)
    # La hora del celular no la cambia: la clave es de las 08:30 y el dictado abrió a las 08:00.
    lejos = {"clave": clave, "legajo": "1", "dni": "30111222", "hora_dispositivo": "2026-12-10T11:00:00-03:00"}
    r = publica.post(f"/{codigo}", json=lejos)
    assert r.status_code == 410 and r.json()["detail"] == ERROR_VENCIDO
    # Pasados los días de Parámetros (7 por defecto) ya no sirve.
    reloj.momento = Reloj.en("08:30") + timedelta(days=8)
    cerca = {**lejos, "hora_dispositivo": "2026-12-10T08:30:20-03:00"}
    assert publica.post(f"/{codigo}", json=cerca).status_code == 410
    assert servicio._repo.asistencias_del_dictado(dictado["id"]) == []


def test_qr_sin_senal_fuera_del_horario_del_dictado_se_rechaza():
    _, publica, dictado, reloj, servicio = armar("07:00")  # abre a las 07:30 (30 min antes de las 08:00)
    d = servicio._repo.obtener_dictado(dictado["id"])
    codigo = servicio.codigo_de(d)
    clave, _ = servicio.clave_rotativa(d)
    reloj.momento = Reloj.en("09:00")
    r = publica.post(f"/{codigo}", json={"clave": clave, "legajo": "1", "dni": "30111222",
                                         "hora_dispositivo": datetime(2026, 12, 10, 7, 0, tzinfo=ZONA).isoformat()})
    assert r.status_code == 409
