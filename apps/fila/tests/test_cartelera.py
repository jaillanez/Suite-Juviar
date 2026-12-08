"""Página /cartelera: el aviso completo con el enlace personal y «Ya lo leí» (infra/056)."""

from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from fila_app import main
from fila_app.web import SERVICE_WORKER, cartelera

CODIGO = "Xk3v9QwErTy7uIoPaSdFgHjKlZxCvBnM1234567890a"
PDF = b"%PDF-1.4 aviso " + b"0" * 200


class Repo:
    def __init__(self, vigente=True):
        self.vigente, self.leidos = vigente, []

    def cartelera_ver(self, token):
        if not self.vigente or token != CODIGO:
            return None
        return {"remitente": "Recursos Humanos", "titulo": "Horario", "texto": "Texto <b>del</b> aviso",
                "vigente_desde": date(2026, 12, 1), "vigente_hasta": date(2026, 12, 9), "pide_confirmacion": True,
                "adjunto_tipo": "application/pdf", "adjunto_nombre": "circular.pdf", "leido_en": None}

    def cartelera_adjunto(self, token):
        return {"contenido": PDF, "tipo": "application/pdf", "nombre": "circular.pdf"} if self.cartelera_ver(token) else None

    def cartelera_confirmar(self, token):
        if not self.cartelera_ver(token):
            return None
        self.leidos.append(token)
        return datetime(2026, 12, 8, 13, tzinfo=UTC)


@pytest.fixture
def cliente(monkeypatch):
    repo = Repo()
    main.app.dependency_overrides[main.repo_publico] = lambda: repo
    monkeypatch.setattr(main, "limite_cartelera", main.LimitePorOrigen(60, 900))
    yield repo, TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_la_pagina_lee_el_codigo_y_lo_saca_de_la_direccion(cliente):
    _, http = cliente
    respuesta = http.get(f"/cartelera?t={CODIGO}")
    assert respuesta.status_code == 200 and respuesta.headers["cache-control"] == "no-store"
    assert respuesta.headers["referrer-policy"] == "no-referrer"
    html = cartelera()
    script = html.split("<script>", 1)[1]
    assert "history.replaceState" in script and "get('t')" in script and ".textContent=d.texto" in script
    assert "innerHTML" not in script and "fila-manifest" not in html
    assert "startsWith('/cartelera'))return" in SERVICE_WORKER


def test_aviso_adjunto_y_leido(cliente):
    repo, http = cliente
    aviso = http.post("/api/cartelera/aviso", json={"token": CODIGO})
    assert aviso.status_code == 200 and aviso.json()["titulo"] == "Horario"
    adjunto = http.post("/api/cartelera/adjunto", json={"token": CODIGO})
    assert adjunto.content == PDF and adjunto.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in adjunto.headers["content-security-policy"]
    leido = http.post("/api/cartelera/leido", json={"token": CODIGO})
    assert leido.status_code == 200 and repo.leidos == [CODIGO]


def test_enlace_que_no_sirve(cliente):
    repo, http = cliente
    otro = "A" * 43
    assert http.post("/api/cartelera/aviso", json={"token": otro}).status_code == 410
    assert http.post("/api/cartelera/aviso", json={"token": "corto"}).status_code == 422
    repo.vigente = False
    assert http.post("/api/cartelera/leido", json={"token": CODIGO}).status_code == 410
    assert http.post("/api/cartelera/adjunto", json={"token": CODIGO}).status_code == 410


def test_tope_de_intentos(cliente, monkeypatch):
    _, http = cliente
    monkeypatch.setattr(main, "limite_cartelera", main.LimitePorOrigen(2, 900))
    for _ in range(2):
        http.post("/api/cartelera/aviso", json={"token": CODIGO})
    assert http.post("/api/cartelera/aviso", json={"token": CODIGO}).status_code == 429
