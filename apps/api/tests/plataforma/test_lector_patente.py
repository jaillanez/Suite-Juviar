"""«Leer patente» en la consola del portón (infra/060), sin base y sin llamar a DeepSeek.

Las patentes, CUIT y nombres son inventados (ZZ999ZZ, AAA000…): no son de nadie.
"""

import logging
import urllib.error
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from fila_app import lector_patente
from fila_app import main as fila
from fila_app.guardias import Sesion
from fila_app.lector_patente import Lectura, LecturaFallida, interpretar, resultado
from modulos.fila.patente import (
    COSTO_CONFUSION,
    Candidata,
    Conocida,
    PatenteInvalida,
    buscar,
    canonica,
    corregir,
    distancia,
    es_valida,
    fragmentos,
    lecturas_posibles,
    limpiar,
    normalizar,
    parecido,
    proponer,
)

from suite_juviar.plataforma.terceros.api import fila_uva, tablero_fila

BODEGA = {"X-Perfil-Simulado": "BODEGA"}
TOKEN = "g" * 40


# --- Normalización y corrección por formato --------------------------------------------------


@pytest.mark.parametrize(("texto", "esperado"), [
    (" zz-999 zz ", "ZZ999ZZ"), ("aaa.000", "AAA000"), ("", ""), (None, ""),
    ("ZZ 999 ZZ <script>", "ZZ999ZZSCRIP"),  # tope de 12 caracteres
])
def test_limpiar(texto, esperado):
    assert limpiar(texto) == esperado


def test_normalizar_sigue_igual():
    assert normalizar("zz 999 zz") == "ZZ999ZZ" and normalizar("aaa-000") == "AAA000"
    with pytest.raises(PatenteInvalida):
        normalizar("ZZ99ZZ")


@pytest.mark.parametrize(("lectura", "corregida"), [
    ("ZZ999ZZ", "ZZ999ZZ"),
    ("Z2999ZZ", None),          # el 2 no es gemelo de ninguna letra
    ("ZZ9S9ZZ", "ZZ959ZZ"),     # donde va número, la S es 5
    ("8Z999Z0", "BZ999ZO"),     # donde va letra, el 8 es B y el 0 es O
    ("AA1O00", "AAI000"),       # formato viejo: el 1 va como letra (I) y la O como número (0)
    ("AAIO00", "AAI000"),
    ("AA100O", "AAI000"),
    ("A0A000", "AOA000"),
    ("ZZ999Z", None),           # ni viejo ni Mercosur
    ("ZZ999ZZZ", None),
    ("", None),
])
def test_corregir_por_formato(lectura, corregida):
    assert corregir(lectura) == corregida
    if corregida:
        assert es_valida(corregida)


def test_distancia_y_parecido():
    assert distancia("ZZ999ZZ", "ZZ999ZZ") == 0
    assert distancia("ZZ909ZZ", "ZZ9O9ZZ") == COSTO_CONFUSION
    assert distancia("ZZ999ZZ", "ZZ998ZZ") == 1
    assert distancia("ZZ999Z", "ZZ999ZZ") == 1  # falta un carácter
    assert distancia("", "ABC") == 3
    assert parecido("zz-999-zz", "ZZ999ZZ") == 1
    una_confusion = parecido("ZZ9S9ZZ", "ZZ959ZZ")
    un_error = parecido("ZZ999ZZ", "ZZ998ZZ")
    assert 0.95 < una_confusion < 1 and un_error < una_confusion
    assert parecido("ZZ999ZZ", "AA111AA") < 0.5
    assert parecido("", "ZZ999ZZ") == 0


@pytest.mark.parametrize(("a", "b"), [("0", "O"), ("1", "I"), ("8", "B"), ("5", "S")])
def test_las_cuatro_confusiones_valen_en_los_dos_sentidos(a, b):
    assert distancia(a, b) == distancia(b, a) == COSTO_CONFUSION


def test_fragmentos_para_filtrar_en_la_base():
    assert canonica("zz-9s9-zz") == canonica("ZZ959ZZ") == "ZZ959ZZ"
    assert canonica("OIBS") == "0185"
    assert fragmentos(["AB123CD", "AB123C0", "ZZ"]) == {
        "inicio": ["A81"], "fin": ["3CD", "3C0"], "medio": ["123"]}
    assert fragmentos([]) == {"inicio": [], "fin": [], "medio": []}


def test_con_dos_errores_algun_fragmento_coincide():
    """Lo que filtra la base no deja afuera una patente que buscar() mostraría."""
    real = "ZZ999ZZ"
    for leida in ("XZ999ZY", "ZZ9X9ZZ", "QQ999ZZ", "ZZ999QQ", "ZZ99ZZ", "Z999ZZ"):
        if parecido(leida, real) < 0.7:
            continue
        f, c = fragmentos([leida]), canonica(real)
        assert c[:3] in f["inicio"] or c[-3:] in f["fin"] or c[2:5] in f["medio"], leida


def test_lecturas_posibles_sin_repetir():
    assert lecturas_posibles("zz9s9zz", ["ZZ959ZZ", "ZZ", "zz-9s9-zz"]) == ["ZZ9S9ZZ", "ZZ959ZZ"]
    assert lecturas_posibles(None) == []


# --- Búsqueda y propuesta ---------------------------------------------------------------------

CONOCIDAS = [
    Conocida("ZZ999ZZ", "pendiente", {"viaje_id": 1}),
    Conocida("ZZ999ZZ", "conocido", {"productor": None}),   # la misma: gana la de prioridad
    Conocida("ZZ998ZZ", "esperado", {"productor": {"razonsocial": "Productor Ficticio"}}),
    Conocida("AAA000", "en_fila", {"viaje_id": 2, "numero_dia": 4}),
    Conocida("QQ111QQ", "conocido"),
]


def test_buscar_ordena_y_no_repite():
    xs = buscar(["ZZ999ZZ"], CONOCIDAS, 5)
    assert [(c.patente, c.tipo) for c in xs] == [("ZZ999ZZ", "pendiente"), ("ZZ998ZZ", "esperado")]
    assert xs[0].parecido == 1 and xs[0].datos == {"viaje_id": 1}


def test_el_que_ya_esta_en_la_fila_no_se_ofrece_para_cargar_de_nuevo():
    conocidas = [Conocida("AAA000", "esperado", {"productor": None}), Conocida("AAA000", "en_fila", {"viaje_id": 2})]
    assert [(c.tipo, c.datos) for c in buscar(["AAA000"], conocidas, 3)] == [("en_fila", {"viaje_id": 2})]


def test_buscar_respeta_el_maximo_y_el_minimo():
    assert len(buscar(["ZZ999ZZ"], CONOCIDAS, 1)) == 1
    assert buscar(["ZZ999ZZ"], CONOCIDAS, 0) == []
    assert buscar(["XY123XY"], CONOCIDAS, 5) == []
    assert buscar([], CONOCIDAS, 5) == []


def test_buscar_tolera_las_confusiones_de_la_lectura():
    xs = buscar(lecturas_posibles("AAAO0O"), CONOCIDAS, 3)
    assert xs and xs[0].patente == "AAA000" and xs[0].tipo == "en_fila" and xs[0].parecido == 1
    sin_corregir = buscar(["AAAO0O"], CONOCIDAS, 3)
    assert sin_corregir[0].patente == "AAA000" and 0.85 < sin_corregir[0].parecido < 1


def test_proponer_solo_si_es_segura_y_unica():
    una = [Candidata("ZZ999ZZ", "pendiente", 1.0)]
    assert proponer(una, 0.9, 0.7) == una[0]
    assert proponer(una, 0.5, 0.7) is None  # la lectura es dudosa
    assert proponer([], 1.0, 0.0) is None
    empate = [Candidata("ZZ999ZZ", "pendiente", 0.86), Candidata("ZZ998ZZ", "esperado", 0.86)]
    assert proponer(empate, 1.0, 0.5) is None
    claro = [Candidata("ZZ999ZZ", "pendiente", 1.0), Candidata("ZZ998ZZ", "esperado", 0.86)]
    assert proponer(claro, 0.95, 0.7) == claro[0]
    assert proponer(claro, 7, 0.7) == claro[0]  # confianza fuera de rango: se acota a 1


# --- Lector (DeepSeek, siempre simulado) ------------------------------------------------------



def test_interpretar_desconfia_de_la_respuesta():
    lectura = interpretar('```json\n{"patente": "zz 999-zz", "confianza": 0.93, "alternativas": ["ZZ998ZZ"]}\n```')
    assert lectura == Lectura("ZZ999ZZ", 0.93, ["ZZ998ZZ"])
    raro = interpretar('{"patente": "<b>zz999zz</b>", "confianza": "mucha", '
                       '"alternativas": ["a", "b", "c", "d", "e", 3, "ZZ999ZZ"]}')
    assert raro.patente == "BZZ999ZZB" and raro.confianza == 0 and raro.alternativas == ["A", "B", "C"]
    assert interpretar('{"patente": "ZZ999ZZ", "confianza": 5}').confianza == 1
    assert interpretar('{"patente": "ZZ999ZZ", "confianza": NaN}').confianza == 0
    assert interpretar('{"patente": null, "confianza": 0.9}') == Lectura(None, 0.0, [])
    assert interpretar('{"patente": 123, "confianza": 0.9}').patente is None
    for malo in ("no es json", "[1, 2]", ""):
        with pytest.raises(LecturaFallida):
            interpretar(malo)


def test_leer_manda_la_foto_a_deepseek_y_no_la_deja_en_el_log(monkeypatch, caplog):
    monkeypatch.setenv("SJ_IA_DEEPSEEK_API_KEY", "clave-de-prueba")
    monkeypatch.delenv("SJ_IA_DEEPSEEK_MODELO", raising=False)
    enviados = []

    def llamar(cuerpo, clave):
        enviados.append((cuerpo, clave))
        return {"choices": [{"message": {"content": '{"patente": "ZZ999ZZ", "confianza": 0.9}'}}]}

    monkeypatch.setattr(lector_patente, "_llamar", llamar)
    assert lector_patente.leer(b"\xff\xd8\xff" + b"x" * 2000, "image/jpeg").patente == "ZZ999ZZ"
    cuerpo, clave = enviados[0]
    assert clave == "clave-de-prueba" and cuerpo["model"] == "deepseek-flash"
    imagen = cuerpo["messages"][0]["content"][1]["image_url"]["url"]
    assert imagen.startswith("data:image/jpeg;base64,/9j/")

    def caido(cuerpo, clave):
        raise urllib.error.URLError("sin red")

    monkeypatch.setattr(lector_patente, "_llamar", caido)
    with caplog.at_level(logging.DEBUG), pytest.raises(LecturaFallida):
        lector_patente.leer(b"\xff\xd8\xff" + b"x" * 2000, "image/jpeg")
    assert "/9j/" not in caplog.text and "eHh4" not in caplog.text and "URLError" in caplog.text

    monkeypatch.setattr(lector_patente, "_llamar", lambda c, k: {"choices": []})
    with pytest.raises(LecturaFallida):
        lector_patente.leer(b"\xff\xd8\xff" + b"x" * 2000, "image/jpeg")


def test_sin_clave_no_hay_lector(monkeypatch):
    monkeypatch.delenv("SJ_IA_DEEPSEEK_API_KEY", raising=False)
    assert not lector_patente.disponible()
    with pytest.raises(LecturaFallida):
        lector_patente.leer(b"x", "image/jpeg")


PARAMETROS = {"activo": True, "confianza_minima": 70, "candidatos": 3}


def test_resultado_propone_el_camion_con_la_lectura_corregida():
    d = resultado(Lectura("ZZ9S9ZZ", 0.9, []), [Conocida("ZZ959ZZ", "pendiente", {"viaje_id": 7})], PARAMETROS)
    assert d["leida"] == "ZZ959ZZ" and d["valida"] and d["exacta"]
    assert d["propuesta"]["viaje_id"] == 7 and d["propuesta"]["tipo"] == "pendiente"


def test_resultado_dudoso_muestra_candidatos_sin_proponer():
    conocidas = [Conocida("ZZ999ZZ", "pendiente", {"viaje_id": 1}), Conocida("ZZ998ZZ", "esperado")]
    d = resultado(Lectura("ZZ99ZZ", 0.6, []), conocidas, PARAMETROS)
    assert d["propuesta"] is None and not d["valida"] and not d["exacta"]
    assert {c["patente"] for c in d["candidatos"]} == {"ZZ999ZZ", "ZZ998ZZ"}
    d = resultado(Lectura("ZZ999ZZ", 0.6, []), conocidas, {**PARAMETROS, "candidatos": 1})
    assert d["propuesta"] is None and len(d["candidatos"]) == 1  # 1 × 0,6 < 70 %


def test_resultado_sin_coincidencia():
    d = resultado(Lectura("XY123XY", 0.95, []), [Conocida("ZZ999ZZ", "pendiente")], PARAMETROS)
    assert d == {"leida": "XY123XY", "valida": True, "confianza": 0.95, "propuesta": None,
                 "candidatos": [], "exacta": False}
    d = resultado(Lectura(None, 0.0, []), [Conocida("ZZ999ZZ", "pendiente")], PARAMETROS)
    assert d["leida"] is None and not d["valida"] and d["candidatos"] == []


# --- Ruta de la consola del portón -------------------------------------------------------------


JPEG = b"\xff\xd8\xff" + b"\x00" * 2000


class Repositorio:
    def __init__(self, activo=True):
        self.activo, self.anotadas = activo, []

    def sesion_guardia(self, token):
        return Sesion("guardia.lavalle", "lavalle", datetime.now(UTC) + timedelta(hours=1)) if token == "L" * 40 else None

    def tablero(self, sede):
        return {"pendientes": [], "espera": [], "llamados": []}

    def parametros_lector_patente(self, sede):
        return {**PARAMETROS, "activo": self.activo}

    def conocidas_para_patente(self, sede, hoy, lecturas):
        self.pedidas = getattr(self, "pedidas", []) + [(sede, lecturas)]
        return [Conocida("ZZ999ZZ", "pendiente", {"viaje_id": 3, "estado": "pendiente"})]

    def anotar_lectura_patente(self, sede, actor, detalle):
        self.anotadas.append((sede, actor, detalle))


@pytest.fixture
def consola(monkeypatch):
    monkeypatch.setenv("FILA_GUARDIA_TOKEN", TOKEN)
    monkeypatch.setenv("FILA_DSN_GUARDIA", "postgresql://no-se-usa")
    monkeypatch.setenv("SJ_IA_DEEPSEEK_API_KEY", "clave-de-prueba")
    monkeypatch.setattr(fila, "limite_lectura_patente", fila.LimitePorOrigen(20, 600))
    monkeypatch.setattr(fila, "_cache_lector", {})
    repo = Repositorio()
    fila.app.dependency_overrides[fila.repo_guardia] = lambda: repo  # la dependencia de las rutas
    monkeypatch.setattr(fila, "repo_guardia", lambda: repo)  # la que usa la sesión del guardia
    leidas = []
    monkeypatch.setattr(lector_patente, "leer", lambda c, t: leidas.append((len(c), t)) or Lectura("ZZ999ZZ", 0.92, []))
    yield TestClient(fila.app), repo, leidas
    fila.app.dependency_overrides.clear()


def _leer(c, cuerpo=JPEG, token=TOKEN, sede="chimbas"):
    return c.post(f"/api/guardia/{sede}/leer-patente", content=cuerpo,
                  headers={"x-guardia-token": token, "content-type": "image/jpeg"})


def test_lee_y_propone_sin_guardar_la_foto(consola):
    c, repo, leidas = consola
    r = _leer(c)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["propuesta"]["viaje_id"] == 3 and d["leida"] == "ZZ999ZZ"
    assert leidas == [(len(JPEG), "image/jpeg")]
    sede, actor, detalle = repo.anotadas[0]
    assert sede == "chimbas" and actor == "guardia:tablet-transicion"
    assert detalle == {"motor": "deepseek", "leida": "ZZ999ZZ", "confianza": 0.92, "propuesta": "ZZ999ZZ", "candidatos": 1}


def test_solo_guardias_de_esa_bodega(consola):
    c, _, leidas = consola
    assert _leer(c, token="").status_code == 403
    assert _leer(c, token="x" * 40).status_code == 403
    assert _leer(c, token="L" * 40, sede="chimbas").status_code == 403  # guardia de otra bodega
    assert _leer(c, token="L" * 40, sede="lavalle").status_code == 200
    assert _leer(c, sede="<script>").status_code in (404, 422)
    assert len(leidas) == 1


def test_foto_con_tope_y_reconocida_por_sus_bytes(consola):
    c, _, leidas = consola
    assert _leer(c, cuerpo=b"\xff\xd8\xff" + b"0" * fila.FOTO_MAXIMA).status_code == 413
    assert _leer(c, cuerpo=b"<html>" + b"0" * 2000).status_code == 422
    assert _leer(c, cuerpo=b"\xff\xd8\xff").status_code == 422  # muy chica
    assert leidas == []


def test_sin_clave_o_apagado_en_la_bodega(consola, monkeypatch):
    c, repo, leidas = consola
    repo.activo = False
    r = _leer(c)
    assert r.status_code == 409 and "Parámetros" in r.json()["detail"]
    monkeypatch.delenv("SJ_IA_DEEPSEEK_API_KEY")
    assert _leer(c).status_code == 503
    assert leidas == []


def test_tope_de_lecturas_por_guardia(consola, monkeypatch):
    c, _, leidas = consola
    monkeypatch.setattr(fila, "limite_lectura_patente", fila.LimitePorOrigen(2, 600))
    assert [_leer(c).status_code for _ in range(3)] == [200, 200, 429]
    assert len(leidas) == 2


def test_cambiar_de_bodega_no_saltea_el_tope(consola, monkeypatch):
    """El tope es del guardia (o del equipo, con la clave compartida), no de la bodega."""
    c, _, leidas = consola
    monkeypatch.setattr(fila, "limite_lectura_patente", fila.LimitePorOrigen(2, 600))
    assert [_leer(c, sede=s).status_code for s in ("chimbas", "lavalle", "media-agua")] == [200, 200, 429]
    assert len(leidas) == 2
    monkeypatch.setattr(fila, "limite_lectura_patente", fila.LimitePorOrigen(1, 600))
    assert [_leer(c, token="L" * 40, sede="lavalle").status_code for _ in range(2)] == [200, 429]


def test_bodega_desconocida_no_llega_a_la_base(consola):
    c, repo, leidas = consola
    repo.parametros_lector_patente = lambda sede: pytest.fail("no tenía que leer parámetros")
    assert _leer(c, sede="otra-bodega").status_code == 404
    assert c.get("/api/guardia/otra-bodega", headers={"x-guardia-token": TOKEN}).json()["lector_patente"] is False
    assert fila._cache_lector == {} and leidas == []


def test_la_cache_del_boton_no_crece(consola):
    c, _, _ = consola
    fila._cache_lector.update({f"x{i}": (0.0, True) for i in range(60)})
    c.get("/api/guardia/chimbas", headers={"x-guardia-token": TOKEN})
    assert set(fila._cache_lector) == {"chimbas"}


def test_la_base_recibe_las_lecturas_para_filtrar(consola):
    c, repo, _ = consola
    assert _leer(c).status_code == 200
    assert repo.pedidas == [("chimbas", ["ZZ999ZZ"])]


def test_si_el_lector_falla_se_explica(consola, monkeypatch):
    c, repo, _ = consola

    def falla(contenido, tipo):
        raise LecturaFallida("sin respuesta")

    monkeypatch.setattr(lector_patente, "leer", falla)
    r = _leer(c)
    assert r.status_code == 502 and "buscá el camión en la lista" in r.json()["detail"]
    assert repo.anotadas == []


def test_el_tablero_dice_si_mostrar_el_boton(consola, monkeypatch):
    c, repo, _ = consola
    assert c.get("/api/guardia/chimbas", headers={"x-guardia-token": TOKEN}).json()["lector_patente"] is True
    monkeypatch.setattr(fila, "_cache_lector", {})
    repo.activo = False
    assert c.get("/api/guardia/chimbas", headers={"x-guardia-token": TOKEN}).json()["lector_patente"] is False
    monkeypatch.delenv("SJ_IA_DEEPSEEK_API_KEY")
    assert c.get("/api/guardia/chimbas", headers={"x-guardia-token": TOKEN}).json()["lector_patente"] is False


def test_la_consola_tiene_el_boton_y_nunca_confirma_sola():
    from fila_app.web import guardia

    html = guardia("chimbas")
    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
    assert 'id="leerPatente"' in html and 'id="camaraLectura"' in html
    assert html.count('capture="environment"') == 2
    assert "getUserMedia" in script and "/leer-patente" in script
    # La propuesta siempre pasa por los botones y lleva a los pasos de siempre.
    assert "elegir(leida+'. ¿Es este camión? '" in script
    assert "await confirmar(c.viaje_id)" in script and "altaConPatente(c.patente" in script
    for caja in ("prompt(", "confirm(", "alert("):
        assert caja not in script


# --- Gestión → Parámetros → Fila de uva → Lectura de patente -----------------------------------


def _gestion():
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(fila_uva.router, prefix="/api/v1")
    return TestClient(app)


def test_parametros_del_lector_se_validan(monkeypatch):
    monkeypatch.setattr(tablero_fila, "_dsn", "")
    c = _gestion()
    url = "/api/v1/fila-parametros/plantas/chimbas/lector-patente"
    assert c.put(url, headers=BODEGA, json={"activo": True, "confianza_minima": 150, "candidatos": 3}).status_code == 422
    assert c.put(url, headers=BODEGA, json={"activo": True, "confianza_minima": 70, "candidatos": 0}).status_code == 422
    assert c.put(url, headers=BODEGA, json={"activo": True, "confianza_minima": 70, "candidatos": 11}).status_code == 422
    assert c.put("/api/v1/fila-parametros/plantas/otra/lector-patente", headers=BODEGA,
                 json={"activo": True, "confianza_minima": 70, "candidatos": 3}).status_code == 404
    assert c.put(url, headers=BODEGA, json={"activo": True, "confianza_minima": 70, "candidatos": 3}).status_code == 503
    assert c.get("/api/v1/fila-parametros/lector-patente", headers=BODEGA).status_code == 503


def test_parametros_del_lector_con_valores_por_defecto(monkeypatch):
    monkeypatch.setattr(fila_uva, "_leer", lambda consulta, p: [
        {"sede": "lavalle", "activo": False, "confianza_minima": 85, "candidatos": 5,
         "actualizado_por": "bodega:prueba", "actualizado_en": None}])
    xs = {x["sede"]: x for x in _gestion().get("/api/v1/fila-parametros/lector-patente", headers=BODEGA).json()}
    assert xs["chimbas"]["activo"] is True and xs["chimbas"]["confianza_minima"] == 70
    assert xs["chimbas"]["candidatos"] == 3 and xs["chimbas"]["por_defecto"]
    assert xs["lavalle"]["activo"] is False and xs["lavalle"]["candidatos"] == 5 and not xs["lavalle"]["por_defecto"]
    assert xs["media-agua"]["nombre"] == "Media Agua"


def test_otros_perfiles_no_cambian_el_lector(monkeypatch):
    monkeypatch.setattr(tablero_fila, "_dsn", "")
    r = _gestion().put("/api/v1/fila-parametros/plantas/chimbas/lector-patente",
                       headers={"X-Perfil-Simulado": "RRHH"},
                       json={"activo": False, "confianza_minima": 70, "candidatos": 3})
    assert r.status_code in (401, 403)
