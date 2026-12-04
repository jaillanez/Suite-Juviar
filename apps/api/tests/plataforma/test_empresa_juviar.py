"""La segunda empresa es JUVIAR (con V). Lo guardado con el código viejo (JUBIAR) sigue
andando y se muestra con V; tools/migrar_juviar.py lo corrige en las bases."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import pickle
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from suite_juviar.modulos.activos.domain.modelos import Reparacion
from suite_juviar.modulos.controles_arca.domain.modelos import Parametros
from suite_juviar.modulos.rrhh_whatsapp.domain.modelos import MensajeRRHH, TipoMensaje
from suite_juviar.modulos.seleccion.application.correo import CorreoRRHH
from suite_juviar.plataforma.empresas import (
    MapaPorEmpresa,
    normalizar_claves,
    normalizar_empresa,
    normalizar_empresas,
)
from suite_juviar.plataforma.empresas_api import CodigoEmpresa
from suite_juviar.plataforma.identidad.application.ingreso import ServicioIngreso, cifrar_clave
from suite_juviar.plataforma.identidad.domain.entidades import Empresa
from suite_juviar.plataforma.identidad.infrastructure.usuarios_sqlite import UsuariosSQLite
from suite_juviar.plataforma.persistencia.sqlite_colecciones import (
    BaseColeccionesSQLite,
    MapaSQLite,
)

VIEJO = "JUBIAR"
RAIZ_API = Path(__file__).resolve().parents[2]


def migrador():
    spec = importlib.util.spec_from_file_location("migrar_juviar", RAIZ_API / "tools" / "migrar_juviar.py")
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = modulo
    spec.loader.exec_module(modulo)
    return modulo


def con_codigo_viejo(objeto) -> bytes:
    """El pickle de un objeto tal como quedó guardado antes de corregir el nombre."""
    guardado = pickle.dumps(objeto, protocol=pickle.HIGHEST_PROTOCOL)
    assert b"JUVIAR" in guardado
    return guardado.replace(b"JUVIAR", VIEJO.encode())  # mismo largo: el pickle sigue válido


def reparacion(empresa="JUVIAR") -> Reparacion:
    return Reparacion("r1", "BOM-0001", "Taller Norte", "Pierde aceite", datetime(2026, 11, 2, tzinfo=UTC),
                      "mantenimiento", datetime(2026, 11, 9, tzinfo=UTC), "mantenimiento", 1500.0, "Retén",
                      empresa)


# --- normalización --------------------------------------------------------------------


def test_normalizar_convierte_solo_el_codigo_viejo():
    assert normalizar_empresa(VIEJO) == "JUVIAR"
    assert normalizar_empresa(" jubiar ") == "JUVIAR"
    assert normalizar_empresa("ENAV") == "ENAV"
    assert normalizar_empresa(None) is None
    assert normalizar_empresas(["ENAV", VIEJO, "JUVIAR"]) == ("ENAV", "JUVIAR")
    assert normalizar_claves({"ENAV": "1", VIEJO: "2"}) == {"ENAV": "1", "JUVIAR": "2"}
    # Si están las dos, gana la nueva (se escribió después).
    assert normalizar_claves({VIEJO: "viejo", "JUVIAR": "nuevo"}) == {"JUVIAR": "nuevo"}
    assert Empresa(VIEJO) is Empresa.JUVIAR
    with pytest.raises(ValueError):
        Empresa("OTRA")


def test_la_api_acepta_el_codigo_viejo_y_lo_corrige():
    adaptador = TypeAdapter(CodigoEmpresa)
    assert adaptador.validate_python(VIEJO) == "JUVIAR"
    assert adaptador.validate_python("JUVIAR") == "JUVIAR"
    with pytest.raises(ValueError):
        adaptador.validate_python("OTRA")
    claves = TypeAdapter(dict[CodigoEmpresa, str]).validate_python({"ENAV": "1", VIEJO: "2"})
    assert claves == {"ENAV": "1", "JUVIAR": "2"}


def test_mapa_por_empresa_lee_la_clave_vieja_y_escribe_la_nueva():
    guardado = {VIEJO: {"casilla": "rrhh@juviar.com.ar"}}
    mapa = MapaPorEmpresa(guardado)
    assert mapa["JUVIAR"] == {"casilla": "rrhh@juviar.com.ar"}
    assert "JUVIAR" in mapa and list(mapa) == ["JUVIAR"]
    mapa["JUVIAR"] = {"casilla": "otra@juviar.com.ar"}
    assert guardado == {"JUVIAR": {"casilla": "otra@juviar.com.ar"}}


# --- objetos guardados con el código viejo ---------------------------------------------


def test_reparacion_factura_parametros_y_mensaje_viejos_se_leen_con_v():
    assert reparacion(VIEJO).empresa == "JUVIAR"
    assert pickle.loads(con_codigo_viejo(reparacion())).empresa == "JUVIAR"

    parametros = pickle.loads(con_codigo_viejo(Parametros(cuit_empresas={"ENAV": "", "JUVIAR": "30712345671"})))
    assert parametros.cuit_empresas == {"ENAV": "", "JUVIAR": "30712345671"}
    assert Parametros(cuit_empresas={"ENAV": "", VIEJO: ""}).cuit_empresas == {"ENAV": "", "JUVIAR": ""}

    mensaje = MensajeRRHH("m1", "5492644000000", "1210", "Pérez, Ana", "JUVIAR", TipoMensaje.EPP, "Botines",
                          datetime(2026, 11, 2, tzinfo=UTC))
    assert pickle.loads(con_codigo_viejo(mensaje)).empresa == "JUVIAR"
    assert MensajeRRHH("m1", "5492644000000", "1210", "Pérez, Ana", VIEJO, TipoMensaje.EPP, "Botines",
                       datetime(2026, 11, 2, tzinfo=UTC)).empresa == "JUVIAR"


def test_usuarios_y_sesiones_guardados_con_el_codigo_viejo(tmp_path):
    ruta = tmp_path / "usuarios.sqlite3"
    repo = UsuariosSQLite(ruta)
    cn = sqlite3.connect(ruta)
    cn.execute("INSERT INTO usuario (id, email, nombre, perfil, empresa, clave, activo, debe_cambiar_clave, creado_en) "
               "VALUES (?,?,?,?,?,?,?,?,?)",
               ("u1", "ana@juviar.com.ar", "Ana", "SUPERADMIN", f"ENAV,{VIEJO}", cifrar_clave("clave-larga-123"),
                1, 0, datetime.now(UTC).isoformat()))
    cn.commit()
    servicio = ServicioIngreso(repo, frozenset({"SUPERADMIN"}))
    token, usuario = servicio.ingresar("ana@juviar.com.ar", "clave-larga-123", VIEJO)
    assert usuario.empresas == ("ENAV", "JUVIAR")
    assert servicio.resolver(token)[1].empresa == "JUVIAR"
    cn.execute("UPDATE sesion SET empresa=?", (VIEJO,))
    cn.commit()
    assert servicio.resolver(token)[1].empresa == "JUVIAR"
    servicio.cambiar_empresa(token, VIEJO)
    assert servicio.resolver(token)[1].empresa == "JUVIAR"


class CifradorFalso:
    def cifrar(self, valor: str) -> bytes:
        return valor.encode()

    def descifrar(self, cifrado: bytes) -> str:
        return cifrado.decode()


def test_la_casilla_de_rrhh_guardada_con_el_codigo_viejo_se_sigue_usando():
    enviados = []
    parametros = {VIEJO: {"casilla": "rrhh@juviar.com.ar", "clave": b"abcd",
                          "ultimo_resultado": {"empresa": VIEJO, "adjuntos": 0}}}
    correo = CorreoRRHH(parametros, CifradorFalso(), None, None, None,
                        enviar_correo=lambda *a: enviados.append(a))
    vista = correo.ver("JUVIAR")
    assert vista["casilla"] == "rrhh@juviar.com.ar" and vista["clave_cargada"] is True
    assert vista["ultimo_resultado"]["empresa"] == "JUVIAR"
    assert [v["empresa"] for v in correo.listar()] == ["ENAV", "JUVIAR"]
    assert correo.enviar_aviso("jefe@juviar.com.ar", "Aviso", "Texto") is True
    assert enviados[0][0] == "rrhh@juviar.com.ar"
    correo.guardar(VIEJO, "nueva@juviar.com.ar", None, "admin")
    assert list(parametros) == ["JUVIAR"]


# --- migración de las bases SQLite ------------------------------------------------------


def preparar_bases(tmp_path: Path) -> dict[str, Path]:
    modulos = tmp_path / "modulos.sqlite3"
    base = BaseColeccionesSQLite(modulos)
    reparaciones = MapaSQLite(base, "activos.reparaciones")
    reparaciones["r1"] = reparacion()
    reparaciones["r2"] = reparacion("ENAV")
    parametros = MapaSQLite(base, "controles_arca.parametros")
    parametros["parametros"] = Parametros(cuit_empresas={"ENAV": "", "JUVIAR": "30712345671"})
    correo = MapaSQLite(base, "seleccion.correo_rrhh")
    correo["JUVIAR"] = {"casilla": "rrhh@juviar.com.ar", "clave": b"cifrada"}
    correo["ENAV"] = {"casilla": "rrhh@enav.com.ar", "clave": b"cifrada"}
    # Un archivo que dice JUBIAR adentro (un PDF firmado) no se toca.
    MapaSQLite(base, "controles_arca.archivos")["pdf"] = b"%PDF-1.4 ... JUBIAR ... %%EOF"
    base.cn.commit()
    base.cn.close()
    cn = sqlite3.connect(modulos)
    filas = cn.execute("SELECT rowid, clave, valor FROM objeto_persistente").fetchall()
    for rowid, clave, valor in filas:
        cn.execute("UPDATE objeto_persistente SET clave=?, valor=? WHERE rowid=?",
                   (clave.replace(b"JUVIAR", VIEJO.encode()), valor.replace(b"JUVIAR", VIEJO.encode()), rowid))
    cn.commit()
    cn.close()

    usuarios = tmp_path / "usuarios.sqlite3"
    # Se cierra ya: si la conexión quedara abierta, el recolector la cerraría en cualquier momento
    # (por ejemplo durante la prueba «sin escribir») y el volcado del WAL cambiaría el archivo.
    UsuariosSQLite(usuarios)._cn.close()
    cn = sqlite3.connect(usuarios)
    cn.execute("INSERT INTO usuario (id, email, nombre, perfil, empresa, clave, activo, debe_cambiar_clave, creado_en) "
               "VALUES (?,?,?,?,?,?,?,?,?)",
               ("u1", "ana@juviar.com.ar", "Ana", "SUPERADMIN", f"ENAV,{VIEJO}", "x", 1, 0, "2026-11-01T00:00:00"))
    cn.execute("INSERT INTO usuario (id, email, nombre, perfil, empresa, clave, activo, debe_cambiar_clave, creado_en) "
               "VALUES (?,?,?,?,?,?,?,?,?)",
               ("u2", "beto@juviar.com.ar", "Beto", "RRHH", VIEJO, "x", 1, 0, "2026-11-01T00:00:00"))
    cn.execute("INSERT INTO sesion VALUES ('t1', 'u2', ?, '2026-12-01T00:00:00')", (VIEJO,))
    cn.execute("INSERT INTO evento_acceso (momento, actor, accion, detalle) VALUES ('m', 'a', 'ALTA', ?)",
               (f"Alta en ENAV,{VIEJO} por pedido de {VIEJO} S.A.",))
    cn.commit()
    cn.close()

    rrhh = tmp_path / "rrhh_epp.sqlite3"
    cn = sqlite3.connect(rrhh)
    cn.execute("CREATE TABLE entrega_epp (id TEXT PRIMARY KEY, cabecera_json TEXT, observaciones TEXT)")
    cn.execute("INSERT INTO entrega_epp VALUES ('e1', ?, 'Entregado en JUBIAR')",
               (json.dumps({"legajo": "1210", "empresa": VIEJO}),))
    cn.execute("INSERT INTO entrega_epp VALUES ('e2', ?, '')", (json.dumps({"legajo": "1", "empresa": "ENAV"}),))
    cn.execute("CREATE TABLE constancia_original (id_entrega TEXT PRIMARY KEY, contenido BLOB, entregas_json TEXT)")
    cn.execute("INSERT INTO constancia_original VALUES ('e1', ?, '[]')", (b"%PDF-1.4 JUBIAR %%EOF",))
    cn.execute("INSERT INTO constancia_original VALUES ('e2', ?, '[]')", (b"%PDF-1.4 ENAV %%EOF",))
    cn.commit()
    cn.close()
    return {"modulos": modulos, "usuarios": usuarios, "rrhh": rrhh}


def resumen(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def test_probar_cuenta_sin_escribir_y_despues_migra_una_sola_vez(tmp_path):
    m = migrador()
    bases = preparar_bases(tmp_path)
    antes = {k: resumen(v) for k, v in bases.items()}

    salida = io.StringIO()
    informes = m.migrar(bases.values(), probar=True, salida=salida)
    assert {k: resumen(v) for k, v in bases.items()} == antes
    assert not list(tmp_path.glob("*.antes-juviar-*"))
    por_base = {i.ruta.name: i.cambios for i in informes}
    assert por_base["usuarios.sqlite3"] == {"usuario.empresa": 2, "sesion.empresa": 1, "evento_acceso.detalle": 1}
    assert por_base["rrhh_epp.sqlite3"] == {"entrega_epp.cabecera_json": 1, "entrega_epp.observaciones": 1,
                                            "constancia_original (se vuelven a generar con JUVIAR)": 1}
    # Reparación r1, parámetros y la casilla (clave del registro): el PDF y r2 no.
    assert por_base["modulos.sqlite3"] == {"objeto_persistente.valor": 2, "objeto_persistente.clave": 1}
    assert "cambiaría" in salida.getvalue()

    informes = m.migrar(bases.values(), probar=False, salida=io.StringIO())
    assert all(i.copia and i.copia.exists() for i in informes)
    assert len(list(tmp_path.glob("*.antes-juviar-*"))) == 3

    cn = sqlite3.connect(bases["usuarios"])
    assert cn.execute("SELECT empresa FROM usuario ORDER BY id").fetchall() == [("ENAV,JUVIAR",), ("JUVIAR",)]
    assert cn.execute("SELECT empresa FROM sesion").fetchone() == ("JUVIAR",)
    # También el texto libre: la empresa se escribe con V en todos lados.
    assert cn.execute("SELECT detalle FROM evento_acceso").fetchone()[0] == "Alta en ENAV,JUVIAR por pedido de JUVIAR S.A."
    cn.close()

    cn = sqlite3.connect(bases["rrhh"])
    cabecera, observaciones = cn.execute("SELECT cabecera_json, observaciones FROM entrega_epp WHERE id='e1'").fetchone()
    assert json.loads(cabecera)["empresa"] == "JUVIAR" and observaciones == "Entregado en JUVIAR"
    # La constancia con JUBIAR se borra para que se regenere; la de ENAV queda.
    assert cn.execute("SELECT id_entrega FROM constancia_original").fetchall() == [("e2",)]
    cn.close()

    base = BaseColeccionesSQLite(bases["modulos"])
    assert MapaSQLite(base, "activos.reparaciones")["r1"].empresa == "JUVIAR"
    assert MapaSQLite(base, "controles_arca.parametros")["parametros"].cuit_empresas["JUVIAR"] == "30712345671"
    assert dict(MapaSQLite(base, "seleccion.correo_rrhh"))["JUVIAR"]["casilla"] == "rrhh@juviar.com.ar"
    assert MapaSQLite(base, "controles_arca.archivos")["pdf"] == b"%PDF-1.4 ... JUBIAR ... %%EOF"
    for clave, valor in base.cn.execute("SELECT clave, valor FROM objeto_persistente"):
        assert not m.pickle_con_codigo_viejo(clave) and not m.pickle_con_codigo_viejo(valor)
    base.cn.close()

    # Idempotente: la segunda vez no hay nada que cambiar ni copia nueva.
    despues = {k: resumen(v) for k, v in bases.items()}
    informes = m.migrar(bases.values(), probar=False, salida=io.StringIO())
    assert all(not i.cambios and i.copia is None for i in informes)
    assert {k: resumen(v) for k, v in bases.items()} == despues


def test_si_el_registro_ya_estaba_con_el_codigo_nuevo_se_borra_el_viejo(tmp_path):
    m = migrador()
    ruta = tmp_path / "modulos.sqlite3"
    base = BaseColeccionesSQLite(ruta)
    correo = MapaSQLite(base, "seleccion.correo_rrhh")
    correo["JUVIAR"] = {"casilla": "nueva@juviar.com.ar"}
    base.cn.execute("INSERT INTO objeto_persistente VALUES (?,?,?)",
                    ("seleccion.correo_rrhh", pickle.dumps(VIEJO, protocol=pickle.HIGHEST_PROTOCOL),
                     pickle.dumps({"casilla": "vieja@juviar.com.ar"}, protocol=pickle.HIGHEST_PROTOCOL)))
    base.cn.commit()
    base.cn.close()

    informe = m.migrar([ruta], probar=False, salida=io.StringIO())[0]
    assert informe.descartados == {"objeto_persistente": 1}
    base = BaseColeccionesSQLite(ruta)
    assert dict(MapaSQLite(base, "seleccion.correo_rrhh")) == {"JUVIAR": {"casilla": "nueva@juviar.com.ar"}}
    base.cn.close()


def test_rutas_del_entorno_y_bases_que_no_existen(tmp_path):
    m = migrador()
    entorno = {"SJ_MODULOS_SQLITE_PATH": "/datos/modulos.sqlite3", "SJ_USUARIOS_SQLITE_PATH": "/datos/usuarios.sqlite3",
               "SJ_RRHH_EPP_SQLITE_PATH": "/datos/rrhh_epp.sqlite3", "SJ_RRHH_EPP_MATRIZ_CAMBIOS_PATH": "/datos/m.json"}
    assert m.rutas_del_entorno(entorno) == [Path("/datos/modulos.sqlite3"), Path("/datos/rrhh_epp.sqlite3"),
                                            Path("/datos/usuarios.sqlite3")]
    salida = io.StringIO()
    assert m.migrar([tmp_path / "no.sqlite3"], probar=True, salida=salida) == []
    assert "no existe" in salida.getvalue()
    assert m.main([]) in {0, 2}
