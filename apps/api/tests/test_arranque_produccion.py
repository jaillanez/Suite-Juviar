"""La API completa arranca con SJ_ENTORNO=produccion y no muestra datos simulados.

Se corre en un proceso aparte: ``suite_juviar.main`` arma la aplicación al importarse y deja
configurados servicios globales (ingreso, correo); así no se mezcla con las demás pruebas.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

GUION = textwrap.dedent(
    """
    import json, sys
    from fastapi.testclient import TestClient

    import suite_juviar.main as principal
    from suite_juviar.plataforma.identidad.api import dependencias

    servicio = dependencias.servicio_ingreso()
    usuario = servicio.crear_usuario("prueba", "admin@ejemplo.com", "Admin", "SUPERADMIN",
                                     ["ENAV"], "clave-larga-1")
    guardada = servicio.repositorio.obtener_por_email(usuario.email)[1]
    servicio.repositorio.cambiar_clave(usuario.id, guardada, debe_cambiar=False)

    cliente = TestClient(principal.app, raise_server_exceptions=False)
    assert cliente.post("/api/v1/ingreso", json={"email": "admin@ejemplo.com",
                                                 "clave": "clave-larga-1"}).status_code == 200
    resultado = {"errores": [], "simulados": [], "estados": {}}
    for ruta, metodos in principal.app.openapi()["paths"].items():
        if "get" not in metodos or "{" in ruta or not ruta.startswith("/api/v1/"):
            continue
        if any(p in ruta for p in ("/exportar", "/descargar", "/excel", "/pdf", "/plantilla")):
            continue
        respuesta = cliente.get(ruta, params={"desde": "2026-01-01", "hasta": "2026-01-31"})
        resultado["estados"][ruta] = respuesta.status_code
        # 503 sólo vale para lo que no está conectado en la prueba (DMZ, base de la suite),
        # nunca por una fuente simulada («no arranca en producción con …»).
        if respuesta.status_code >= 500 and (respuesta.status_code != 503
                                             or "producción con" in respuesta.text):
            resultado["errores"].append(f"{ruta} {respuesta.status_code} {respuesta.text[:200]}")
        if "SIM-" in respuesta.text or "MUESTRA-" in respuesta.text:
            resultado["simulados"].append(ruta)
    resultado["estado_epp"] = cliente.get("/api/v1/rrhh-epp/estado").json()
    resultado["avisos_padron"] = cliente.get("/api/v1/padron/avisos").json()
    print("RESULTADO=" + json.dumps(resultado))
    """
)


def test_la_api_arranca_en_produccion_sin_datos_simulados(tmp_path: Path):
    entorno = {
        **{k: v for k, v in os.environ.items() if not k.startswith(("SJ_", "ENTORNO", "FUENTE_"))},
        "SJ_ENTORNO": "produccion",
        "SJ_IDENTIDAD_REAL": "1",
        "SJ_COOKIE_SEGURA": "0",
        "SJ_HMAC_DATOS_PERSONALES": "h" * 32,
        "SJ_CLAVE_CIFRADO_DATOS_PERSONALES": "c" * 32,
        "SJ_CLAVE_PARAMETROS": "p" * 32,
        "SJ_USUARIOS_SQLITE_PATH": str(tmp_path / "usuarios.sqlite3"),
        "SJ_MODULOS_SQLITE_PATH": str(tmp_path / "modulos.sqlite3"),
        "SJ_RRHH_EPP_SQLITE_PATH": str(tmp_path / "rrhh_epp.sqlite3"),
        "SJ_RRHH_EPP_MATRIZ_CAMBIOS_PATH": str(tmp_path / "matriz_cambios.json"),
        "SJ_RECEPCION_SQLITE_PATH": str(tmp_path / "recepcion.sqlite3"),
        # Sin tareas en segundo plano (correo, ARCA, avisos) durante la prueba.
        "SJ_DESCARGA_PADRONES": "0",
        "SJ_CORREO_CV_AUTOMATICO": "0",
        "SJ_ALARMA_MOSTO": "0",
        "SJ_AVISOS_MANTENIMIENTO": "0",
    }
    proceso = subprocess.run(
        [sys.executable, "-c", GUION], check=False, cwd=tmp_path, env=entorno,
        capture_output=True, text=True, timeout=300,
    )
    assert proceso.returncode == 0, proceso.stderr[-3000:]
    linea = next(x for x in proceso.stdout.splitlines() if x.startswith("RESULTADO="))
    resultado = json.loads(linea.removeprefix("RESULTADO="))

    assert len(resultado["estados"]) > 50
    assert not resultado["errores"], resultado["errores"]
    assert not resultado["simulados"], resultado["simulados"]
    estado = resultado["estado_epp"]
    assert estado["entorno"] == "produccion"
    assert estado["modo_simulado"] is False
    assert estado["estado_catalogo_items"] != "SIMULADO"
    assert estado["estado_stock"] != "SIMULADO"
    assert "PIN" not in estado["metodos_firma"]
    # Sin el Excel de Nexus no hay personal simulado: Gestión avisa que falta subirlo.
    assert resultado["avisos_padron"]["faltan"]
