"""Fase 1 (D1 y D2): QR del ticket, lectura en la tablet y aviso sonoro al llamar un camión."""

import hashlib

from fastapi.testclient import TestClient

from fila_app import main
from fila_app.web import SERVICE_WORKER, guardia, pantalla, ticket

TOKEN = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcd"


def _script(html: str) -> str:
    return html.split("<script>", 1)[1].split("</script>", 1)[0]


def test_el_ticket_muestra_el_qr_con_su_direccion():
    r = TestClient(main.app).get(f"/t/{TOKEN}", headers={"x-forwarded-proto": "https", "host": "bot.ejemplo.com.ar"})
    assert r.status_code == 200
    assert '<div id="qrTicket" class="qr-ticket"><svg' in r.text and "Mostrale este código al guardia" in r.text
    import segno  # el QR lleva la dirección pública del ticket
    esperado = segno.make(f"https://bot.ejemplo.com.ar/t/{TOKEN}", error="m").svg_inline(
        scale=6, border=2, dark="#17221c", omitsize=True)
    assert esperado in r.text


def test_el_qr_se_oculta_cuando_el_camion_ya_paso():
    script = _script(ticket(TOKEN, "<svg></svg>"))
    assert "['pendiente','en_espera'].includes(d.estado)" in script
    assert 'id="qrTicket"' not in ticket(TOKEN)  # sin QR, la página sale igual


def test_la_consola_lee_el_qr_con_la_camara_y_confirma_como_a_mano():
    html = guardia("chimbas")
    script = _script(html)
    assert 'id="leerQr"' in html and "Leer QR del ticket" in html
    assert "BarcodeDetector" in script and "/fila-qr.js" in script and "facingMode:'environment'" in script
    assert "x.ticket_huella===h" in script and "await confirmar(p.id)" in script
    assert "Confirmar su llegada" in script
    for caja in ("prompt(", "confirm(", "alert("):
        assert caja not in script


def test_la_huella_del_ticket_es_la_misma_en_la_base_y_en_la_tablet():
    """SQL: left(encode(sha256(convert_to(ticket,'UTF8')),'hex'),32). JS: SHA-256 en hex, 32 letras."""
    from fila_app.repositorio import HUELLA

    assert "sha256(convert_to(ticket,'UTF8'))" in HUELLA and ",32)" in HUELLA
    assert "slice(0,32)" in _script(guardia("chimbas"))
    assert len(hashlib.sha256(TOKEN.encode()).hexdigest()[:32]) == 32


def test_zxing_se_sirve_desde_la_app_y_queda_guardado_para_usar_sin_senal():
    r = TestClient(main.app).get("/fila-qr.js")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/javascript")
    assert b"ZXing" in r.content[:400] and "max-age" in r.headers["cache-control"]
    assert "'/fila-qr.js'" in SERVICE_WORKER and "fila-v4" in SERVICE_WORKER


def test_suena_al_llamar_un_camion_y_se_puede_apagar():
    for html in (guardia("chimbas"), pantalla("chimbas")):
        script = _script(html)
        assert 'id="sonido"' in html
        assert "AudioContext" in script and "createOscillator" in script and "localStorage" in script
        assert "avisarLlamados(" in script
    assert "avisarLlamados(d.llamados.map(x=>x.id))" in _script(pantalla("chimbas"))
