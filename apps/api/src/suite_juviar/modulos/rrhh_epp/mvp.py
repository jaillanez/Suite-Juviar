"""Armado de la aplicación: qué adaptador se enchufa a cada puerto.

Este es el único archivo que hay que tocar el día que aparezca la conexión a
Nexus. Se cambia la variable de entorno y listo:

    FUENTE_LEGAJOS=yaml    -> lee data/nexus_simulado.yaml   (hoy)
    FUENTE_LEGAJOS=nexus   -> lee la Vista dbo.vw_legajos_activos

Con FUENTE_LEGAJOS=yaml y un padrón (el Excel de Nexus que sube RRHH por empresa), cada
empresa ya cargada usa esos datos y la otra sigue con el YAML simulado. En producción no hay
simulados: la empresa sin Excel queda sin personal hasta que se suba, el catálogo de ítems no
carga los SIM-*, no hay stock inicial simulado y la firma es la de pantalla o papel.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from suite_juviar.plataforma.db.dsn import dsn_psycopg
from suite_juviar.plataforma.identidad.api.dependencias import identidad_es_simulada
from suite_juviar.plataforma.parametria.domain.perfiles_acceso import MapaPerfilesAcceso
from suite_juviar.plataforma.parametria.infrastructure.perfiles_acceso_yaml import (
    PerfilesAccesoYAML,
)

from .application.avisos_compras import DespacharAvisosCompras
from .application.catalogo_admin import ImportacionesCatalogo
from .application.constancias import ObtenerConstanciaPDF
from .application.programadas import PlanificarEntregasProgramadas
from .application.servicios_mvp import ConsultarLegajo, RegistrarEntrega
from .domain.puertos_mvp import (
    Bitacora,
    MotorFirma,
    RepositorioConstancias,
    RepositorioEntregas,
    RepositorioLegajos,
    RepositorioStock,
)
from .infrastructure.catalogo_yaml import CatalogoYAML
from .infrastructure.constancia_pdf import GeneradorConstanciaPDF
from .infrastructure.correo_smtp import CorreoComprasSMTP
from .infrastructure.firma_pantalla import FirmaEnPantallaOPapel
from .infrastructure.firma_simulada import FirmaSimulada
from .infrastructure.legajos_nexus import LegajosNexusSQLServer
from .infrastructure.legajos_padron import LegajosConPadron, Padron
from .infrastructure.legajos_yaml import LegajosYAML
from .infrastructure.persistencia_mvp import (
    BaseLocal,
    BitacoraSQLite,
    ConfirmadorEntregaSQLite,
    ConstanciasSQLite,
    EntregasSQLite,
    StockSQLite,
)
from .infrastructure.persistencia_postgres import (
    BasePostgreSQL,
    BitacoraPostgreSQL,
    ConfirmadorEntregaPostgreSQL,
    ConstanciasPostgreSQL,
    EntregasPostgreSQL,
    EsquemaPostgreSQLFaltante,
    StockPostgreSQL,
)

RAIZ = Path(__file__).resolve().parent
RAIZ_SUITE = RAIZ.parents[1]


class ErrorDeConfiguracion(Exception):
    pass


@dataclass
class Contenedor:
    legajos: RepositorioLegajos
    perfiles_acceso: MapaPerfilesAcceso
    catalogo: CatalogoYAML
    entregas: RepositorioEntregas
    firma: MotorFirma
    bitacora: Bitacora
    consultar_legajo: ConsultarLegajo
    registrar_entrega: RegistrarEntrega
    obtener_constancia_pdf: ObtenerConstanciaPDF
    planificar_entregas: PlanificarEntregasProgramadas
    stock: RepositorioStock
    entorno: str
    modo_simulado: bool
    persistencia: str
    email_compras: str | None
    importaciones_catalogo: ImportacionesCatalogo


def construir_despachador_compras(c: Contenedor) -> DespacharAvisosCompras:
    host = (os.getenv("SJ_SMTP_HOST") or "").strip()
    remitente = (os.getenv("SJ_SMTP_REMITENTE") or "").strip()
    if not c.email_compras or not host or not remitente:
        raise ErrorDeConfiguracion(
            "El correo a Compras requiere SJ_COMPRAS_EMAIL, SJ_SMTP_HOST y SJ_SMTP_REMITENTE."
        )
    try:
        puerto = int(os.getenv("SJ_SMTP_PUERTO") or "587")
    except ValueError as exc:
        raise ErrorDeConfiguracion("SJ_SMTP_PUERTO debe ser un entero.") from exc
    transporte = CorreoComprasSMTP(
        host=host,
        puerto=puerto,
        remitente=remitente,
        usuario=(os.getenv("SJ_SMTP_USUARIO") or "").strip() or None,
        clave=os.getenv("SJ_SMTP_CLAVE"),
        usar_tls=(os.getenv("SJ_SMTP_TLS") or "SI").strip().upper()
        in {"1", "SI", "SÍ", "TRUE"},
    )
    return DespacharAvisosCompras(c.stock, transporte, c.email_compras)


def construir(
    entorno: str | None = None,
    fuente_legajos: str | None = None,
    ruta_base: str | None = None,
    persistencia: str | None = None,
    postgres_dsn: str | None = None,
    email_compras: str | None = None,
    padron: Padron | None = None,
) -> Contenedor:
    entorno = (entorno or os.getenv("SJ_ENTORNO") or os.getenv("ENTORNO") or "desarrollo").lower()
    fuente_legajos = (
        fuente_legajos or os.getenv("SJ_FUENTE_LEGAJOS") or os.getenv("FUENTE_LEGAJOS") or "yaml"
    ).lower()
    email_compras = (email_compras or os.getenv("SJ_COMPRAS_EMAIL") or "").strip() or None
    if email_compras is not None and (
        "@" not in email_compras or email_compras.startswith("@") or email_compras.endswith("@")
    ):
        raise ErrorDeConfiguracion("SJ_COMPRAS_EMAIL no contiene una dirección válida.")

    produccion = entorno == "produccion"
    catalogo = CatalogoYAML(
        RAIZ / "data" / "catalogo_rd068.yaml",
        RAIZ / "data" / "matriz_sector_puesto_epp.yaml",
        RAIZ / "data" / "vida_util_referencial.yaml",
        RAIZ / "data" / "catalogo_items.yaml",
        os.getenv("SJ_RRHH_EPP_MATRIZ_CAMBIOS_PATH") or None,
        # En producción no se cargan los ítems SIM-* de ejemplo: el catálogo de ítems arranca con
        # lo que Higiene y Seguridad cargó o importó desde Gestión.
        sin_simulados=produccion,
    )
    # Producción: la firma del trabajador es la de los remitos (en pantalla o en papel).
    firma = FirmaEnPantallaOPapel() if produccion else FirmaSimulada()

    # Guarda de arranque: enumera cada sustituto simulado que impide producción.
    if produccion:
        bloqueos = []
        # Con SJ_IDENTIDAD_REAL la sesión es la del ingreso de Gestión (usuario y perfil).
        if identidad_es_simulada():
            bloqueos.append("autenticación real no integrada")
        if isinstance(firma, FirmaSimulada):
            bloqueos.append("firma del trabajador simulada")
        # El padrón del Excel de Nexus cuenta como fuente real (sin simulados en producción).
        if fuente_legajos != "nexus" and padron is None:
            bloqueos.append("fuente de legajos distinta de Nexus")
        if catalogo.tiene_items_simulados:
            bloqueos.append("catálogo con ítems SIM-*")
        if bloqueos:
            raise ErrorDeConfiguracion(
                "RRHH/EPP no arranca en producción: " + "; ".join(bloqueos) + "."
            )

    identidad_declarada_habilitada = os.getenv(
        "SJ_HABILITAR_IDENTIDAD_DECLARADA", ""
    ).strip().upper() in {"1", "SI", "SÍ", "TRUE"}
    if entorno != "prueba" and identidad_es_simulada() and not identidad_declarada_habilitada:
        raise ErrorDeConfiguracion(
            "No hay autenticación real. Para una prueba exclusivamente local declare "
            "SJ_HABILITAR_IDENTIDAD_DECLARADA=SI; nunca use esta opción en una red compartida."
        )

    legajos: RepositorioLegajos
    if fuente_legajos == "yaml":
        simulados = LegajosYAML(RAIZ / "data" / "nexus_simulado.yaml")
        # El Excel de Nexus de cada empresa reemplaza a sus simulados.
        legajos = simulados if padron is None else LegajosConPadron(
            padron, simulados, catalogo, sin_simulados=entorno == "produccion")
    elif fuente_legajos == "nexus":
        cadena = os.getenv("SJ_NEXUS_DSN") or os.getenv("NEXUS_CONEXION")
        if not cadena:
            raise ErrorDeConfiguracion(
                "Falta NEXUS_CONEXION (cadena ODBC al servidor de Santa Fe)."
            )
        legajos = LegajosNexusSQLServer(cadena)
    else:
        raise ErrorDeConfiguracion(
            f"FUENTE_LEGAJOS='{fuente_legajos}' no es válido. Use 'yaml' o 'nexus'."
        )

    perfiles_acceso = PerfilesAccesoYAML(
        RAIZ_SUITE / "plataforma" / "parametria" / "data" / "perfiles_acceso.yaml"
    )
    # El servidor de Gestión guarda todo en SQLite bajo /datos (SJ_RRHH_EPP_SQLITE_PATH).
    ruta_sqlite_declarada = (os.getenv("SJ_RRHH_EPP_SQLITE_PATH") or "").strip() or None
    tipo_persistencia = (
        persistencia
        or os.getenv("SJ_RRHH_EPP_PERSISTENCIA")
        or ("sqlite" if entorno == "prueba" or ruta_base is not None or ruta_sqlite_declarada
            else "postgresql")
    ).lower()
    constancias: RepositorioConstancias
    if tipo_persistencia == "sqlite":
        if entorno != "prueba" and ruta_base is None and ruta_sqlite_declarada is None:
            raise ErrorDeConfiguracion(
                "SQLite quedó limitado a pruebas automatizadas. Use PostgreSQL en desarrollo local."
            )
        ruta_sqlite = (
            ruta_base
            or os.getenv("SJ_RRHH_EPP_SQLITE_PATH")
            or str(RAIZ_SUITE.parents[1] / "datos" / "rrhh_epp.sqlite3")
        )
        base_sqlite = BaseLocal(ruta_sqlite)
        entregas = EntregasSQLite(base_sqlite)
        bitacora = BitacoraSQLite(base_sqlite)
        constancias = ConstanciasSQLite(base_sqlite)
        stock = StockSQLite(base_sqlite, None if produccion else RAIZ / "data" / "stock_inicial_simulado.yaml")
        confirmador = ConfirmadorEntregaSQLite(
            base_sqlite,
            entregas,
            stock,
            bitacora,
        )
    elif tipo_persistencia == "postgresql":
        dsn = postgres_dsn or dsn_psycopg()
        try:
            base_postgres = BasePostgreSQL(dsn)
        except EsquemaPostgreSQLFaltante as exc:
            raise ErrorDeConfiguracion(str(exc)) from exc
        entregas = EntregasPostgreSQL(base_postgres)
        bitacora = BitacoraPostgreSQL(base_postgres)
        constancias = ConstanciasPostgreSQL(base_postgres)
        stock = StockPostgreSQL(
            base_postgres,
            None if produccion else RAIZ / "data" / "stock_inicial_simulado.yaml",
        )
        confirmador = ConfirmadorEntregaPostgreSQL(base_postgres, stock)
    else:
        raise ErrorDeConfiguracion(
            f"SJ_RRHH_EPP_PERSISTENCIA='{tipo_persistencia}' no es válida. "
            "Use 'postgresql' o 'sqlite' sólo en pruebas."
        )
    generador_constancia = GeneradorConstanciaPDF(simulado=isinstance(firma, FirmaSimulada))

    return Contenedor(
        legajos=legajos,
        perfiles_acceso=perfiles_acceso,
        catalogo=catalogo,
        entregas=entregas,
        firma=firma,
        bitacora=bitacora,
        consultar_legajo=ConsultarLegajo(legajos, catalogo, entregas),
        registrar_entrega=RegistrarEntrega(
            legajos,
            catalogo,
            entregas,
            firma,
            confirmador,
            permitir_items_simulados=entorno == "prueba",
        ),
        obtener_constancia_pdf=ObtenerConstanciaPDF(
            entregas,
            constancias,
            generador_constancia,
        ),
        planificar_entregas=PlanificarEntregasProgramadas(legajos, catalogo),
        stock=stock,
        entorno=entorno,
        modo_simulado=(
            (fuente_legajos != "nexus" and not (produccion and padron is not None))
            or catalogo.tiene_items_simulados
            or isinstance(firma, FirmaSimulada)
        ),
        persistencia=tipo_persistencia,
        email_compras=email_compras,
        importaciones_catalogo=ImportacionesCatalogo(catalogo, entregas),
    )
