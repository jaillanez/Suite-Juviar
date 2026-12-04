"""Fase 2 (infra/051): la guardia cierra la cosecha orgánica desde la consola."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from fila_app import main
from fila_app.guardias import Sesion
from fila_app.web import guardia


class RepoFalso:
    def __init__(self, error=None):
        self.cierres, self.error = [], error

    def cerrar_cosecha_organica(self, sede, actor):
        if self.error:
            raise ValueError(self.error)
        self.cierres.append((sede, actor))
        return {"recibe": False, "abierta": False, "prioridad": False, "cosecha_cerrada": True}


def _cliente(repo, sede_sesion="chimbas"):
    sesion = Sesion("mgomez", sede_sesion, datetime.now(UTC) + timedelta(hours=1))
    main.app.dependency_overrides[main.repo_guardia] = lambda: repo
    main.app.dependency_overrides[main.autenticar_guardia] = lambda: sesion
    return TestClient(main.app)


def teardown_function():
    main.app.dependency_overrides.clear()


def test_la_guardia_cierra_la_cosecha_organica():
    repo = RepoFalso()
    r = _cliente(repo).post("/api/guardia/chimbas/organica/cerrar-cosecha")
    assert r.status_code == 200 and r.json()["cosecha_cerrada"] is True
    assert repo.cierres == [("chimbas", "guardia:mgomez")]


def test_las_reglas_de_la_base_vuelven_como_motivo():
    repo = RepoFalso("la cosecha orgánica la cierra la bodega o la báscula")
    r = _cliente(repo).post("/api/guardia/chimbas/organica/cerrar-cosecha")
    assert r.status_code == 409 and "la báscula" in r.json()["detail"]


def test_otra_bodega_no_puede_cerrarla():
    repo = RepoFalso()
    r = _cliente(repo, "lavalle").post("/api/guardia/chimbas/organica/cerrar-cosecha")
    assert r.status_code == 403 and repo.cierres == []
    assert _cliente(repo).post("/api/guardia/chimbas/organica/otra-cosa").status_code == 404


def test_la_consola_pregunta_antes_y_muestra_la_cosecha_cerrada():
    script = guardia("chimbas").split("<script>", 1)[1].split("</script>", 1)[0]
    assert "Cerrar cosecha orgánica" in script and "/organica/cerrar-cosecha'" in script
    assert "Sí, cerrar la cosecha orgánica" in script  # se confirma con un botón, nunca con confirm()
    assert "Cosecha orgánica cerrada" in script and "o.cosecha_cerrada" in script
    for caja in ("prompt(", "confirm(", "alert("):
        assert caja not in script
