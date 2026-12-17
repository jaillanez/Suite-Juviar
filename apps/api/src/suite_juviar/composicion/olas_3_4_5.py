"""Único lugar que conecta los puertos de las olas nuevas con adaptadores."""

from __future__ import annotations

import os
from pathlib import Path

from suite_juviar.modulos.activos.api.app import crear_router as crear_activos
from suite_juviar.modulos.activos.infrastructure.guardia_dmz import PuertaDMZ
from suite_juviar.modulos.capacitacion.api.app import crear_router as crear_capacitacion
from suite_juviar.modulos.capacitacion.api.app import crear_router_asistencia_qr
from suite_juviar.modulos.capacitacion.infrastructure.configuracion_yaml import (
    ConfiguracionCapacitacionYAML,
)
from suite_juviar.modulos.cartelera.api.app import crear_router as crear_cartelera
from suite_juviar.modulos.cartelera.application.servicios import GestionarCartelera
from suite_juviar.modulos.cartelera.infrastructure.dmz import PuertaDMZ as PuertaCarteleraDMZ
from suite_juviar.modulos.cartelera.infrastructure.dmz import (
    PuertaSinConfigurar as PuertaCarteleraSinConfigurar,
)
from suite_juviar.modulos.cartelera.infrastructure.sqlite import CarteleraSQLite
from suite_juviar.modulos.controles_arca.api.app import crear_router as crear_controles_arca
from suite_juviar.modulos.controles_arca.application.servicios import GestionarControles
from suite_juviar.modulos.controles_arca.infrastructure import padrones as padrones_arca
from suite_juviar.modulos.controles_arca.infrastructure.arca import ConectorARCAWeb
from suite_juviar.modulos.controles_arca.infrastructure.certificados import CertificadosRSA
from suite_juviar.modulos.controles_arca.infrastructure.cifrado import CifradorARCA
from suite_juviar.modulos.controles_arca.infrastructure.lector import LectorFacturasLocal
from suite_juviar.modulos.controles_arca.infrastructure.pdf import ConstanciaPDF
from suite_juviar.modulos.controles_arca.infrastructure.pdf_factura import PaginasPDFLocal
from suite_juviar.modulos.controles_arca.infrastructure.qr import LectorQRServidor
from suite_juviar.modulos.controles_arca.infrastructure.sqlite import ControlesSQLite
from suite_juviar.modulos.epp_analitica.api.app import crear_router as crear_analitica
from suite_juviar.modulos.epp_analitica.application.servicios import AnalizarEPP
from suite_juviar.modulos.epp_analitica.infrastructure.simulados import (
    FuenteEntregasDesdePuerto,
    NombresDesdePuerto,
)
from suite_juviar.modulos.legajo.api.app import crear_router as crear_legajo
from suite_juviar.modulos.legajo.application.servicios import GestionarLegajo
from suite_juviar.modulos.legajo.infrastructure.simulados import (
    FuenteLegajosDesdePuerto,
)
from suite_juviar.modulos.legajo.infrastructure.sqlite import (
    AdjuntosCifradosSQLite,
    correos_sqlite,
    domicilios_sqlite,
    fotos_sqlite,
    parametros_sqlite,
)
from suite_juviar.modulos.mosto.api.app import crear_router as crear_mosto
from suite_juviar.modulos.mosto.application.servicios import GestionarMosto
from suite_juviar.modulos.mosto.infrastructure import avisos as avisos_mosto
from suite_juviar.modulos.mosto.infrastructure.sqlite import MostoSQLite
from suite_juviar.modulos.rrhh_epp.api.precios import crear_router as crear_precios_epp
from suite_juviar.modulos.rrhh_epp.application.precios import GestionarPrecios
from suite_juviar.modulos.rrhh_epp.infrastructure.precios import PreciosSQLite
from suite_juviar.modulos.rrhh_whatsapp.api.app import crear_router as crear_rrhh_whatsapp
from suite_juviar.modulos.rrhh_whatsapp.application.servicios import BandejaRRHH
from suite_juviar.modulos.rrhh_whatsapp.infrastructure.dmz import PuertaDMZ as PuertaRRHHDMZ
from suite_juviar.modulos.rrhh_whatsapp.infrastructure.dmz import (
    PuertaSinConfigurar as PuertaRRHHSinConfigurar,
)
from suite_juviar.modulos.rrhh_whatsapp.infrastructure.sqlite import BandejaCifradaSQLite
from suite_juviar.modulos.salud.api.app import crear_router as crear_salud
from suite_juviar.modulos.salud.application.examenes import GestionarExamenes
from suite_juviar.modulos.salud.application.lector_certificados import (
    analizar_certificado,
    usaria_ia_externa,
)
from suite_juviar.modulos.salud.application.servicios import GestionarSalud
from suite_juviar.modulos.salud.infrastructure.padron import FuenteLaboralDesdePadron
from suite_juviar.modulos.salud.infrastructure.simulados import (
    FuenteLaboralSimulada,
)
from suite_juviar.modulos.salud.infrastructure.sqlite import (
    AdjuntosSaludCifradosSQLite,
    CatalogoDiagnosticoSQLite,
    SaludSQLite,
    examenes_parametros_sqlite,
    examenes_realizados_sqlite,
)
from suite_juviar.modulos.seleccion.api.app import (
    construir_correo,
    construir_cvs_whatsapp,
    construir_proceso_local,
    crear_router_parametros,
)
from suite_juviar.modulos.seleccion.api.app import crear_router as crear_seleccion
from suite_juviar.modulos.seleccion.api.proceso import (
    crear_router_publico as crear_seleccion_publica,
)
from suite_juviar.modulos.seleccion.application.proceso import iniciar as iniciar_proceso_seleccion
from suite_juviar.modulos.seleccion.infrastructure import lectura_nocturna
from suite_juviar.modulos.seleccion.infrastructure.perfiles_yaml import CriteriosPerfilYAML
from suite_juviar.modulos.turnos.api.app import crear_router as crear_turnos
from suite_juviar.modulos.turnos.application.novedades import GestionarNovedades
from suite_juviar.modulos.turnos.application.servicios import ConciliarTurnos
from suite_juviar.modulos.turnos.infrastructure.sqlite import (
    EstadoNovedadesSQLite,
    EstadoTurnosSQLite,
    ExportadorArchivoLocal,
    FuenteFichadasSQLite,
)
from suite_juviar.plataforma.empresas import normalizar_empresa
from suite_juviar.plataforma.fichadas.api.app import crear_router as crear_fichadas
from suite_juviar.plataforma.identidad.api.dependencias import configurar_envio_correo
from suite_juviar.plataforma.padron.api.app import crear_router as crear_padron
from suite_juviar.plataforma.padron.application.servicio import GestionarPadron
from suite_juviar.plataforma.padron.infrastructure.sqlite import PadronSQLite
from suite_juviar.plataforma.terceros.api.personal_bot import configurar as configurar_personal_bot
from suite_juviar.plataforma.terceros.api.tablero_fila import NOMBRES as NOMBRES_SEDES
from suite_juviar.plataforma.terceros.api.tablero_fila import sedes as sedes_fila

from .creditos_capacitacion.api import crear_router as crear_creditos_capacitacion
from .creditos_capacitacion.armado import construir_creditos
from .fichadas_reloj import construir_fichadas


def ruta_sqlite_modulos() -> str:
    return os.getenv("SJ_MODULOS_SQLITE_PATH") or str(Path(__file__).parents[3] / "datos" / "modulos.sqlite3")


def construir_padron(ruta: str | None = None) -> GestionarPadron:
    """Padrón de personal del Excel de Nexus. main.py lo pasa también a RRHH/EPP: así el resto de la
    suite (EPP, legajo, turnos, salud, buscador) lee lo cargado en lugar del personal simulado."""
    return GestionarPadron(PadronSQLite(ruta or ruta_sqlite_modulos()))


def construir_routers(rrhh, padron: GestionarPadron | None = None):
    entorno = (os.getenv("SJ_ENTORNO") or os.getenv("ENTORNO") or "desarrollo").lower()
    produccion = entorno == "produccion"
    clave_adjuntos = os.getenv("SJ_LEGAJO_CLAVE_PRUEBA", "0" * 32).encode()
    ruta_modulos = ruta_sqlite_modulos()
    padron = padron or construir_padron(ruta_modulos)
    # Precios reales de cada artículo de EPP (los cargan Compras y RRHH), con su historial.
    precios_epp = GestionarPrecios(PreciosSQLite(ruta_modulos), rrhh.catalogo)
    analitica = AnalizarEPP(
        # El centro de costos de cada persona sale del padrón de Nexus.
        # En producción no cuenta las entregas SIM-* que hayan quedado de las pruebas.
        FuenteEntregasDesdePuerto(rrhh.entregas, extras=padron.por_legajo, excluir_simulados=produccion),
        precios_epp,
        int(os.getenv("SJ_EPP_MUESTRA_MINIMA") or "5"),
    )
    # CUIL, convenio, categoría, centro de costos, ingreso y mail salen directo del padrón.
    fuente_legajos = FuenteLegajosDesdePuerto(rrhh.legajos, extras=padron.por_legajo)
    legajo = GestionarLegajo(
        fuente_legajos,
        AdjuntosCifradosSQLite(clave_adjuntos, ruta_modulos),
        correos_sqlite(ruta_modulos),
        fotos=fotos_sqlite(ruta_modulos),
        domicilios=domicilios_sqlite(ruta_modulos),
        parametros=parametros_sqlite(ruta_modulos),
    )
    configurar_personal_bot(legajo.buscar, legajo.legajos.obtener)
    salud = GestionarSalud(
        CatalogoDiagnosticoSQLite(ruta_modulos), SaludSQLite(ruta_modulos),
        AdjuntosSaludCifradosSQLite(clave_adjuntos, ruta_modulos),
        # Art. 208: en producción la antigüedad sale del padrón de Nexus, nunca de datos simulados.
        FuenteLaboralDesdePadron(padron.por_legajo) if produccion else FuenteLaboralSimulada(),
        fuente_legajos,
    )
    examenes = GestionarExamenes(
        examenes_parametros_sqlite(ruta_modulos), examenes_realizados_sqlite(ruta_modulos),
        fuente_legajos, salud.auditar,
    )
    # Fichadas reales del reloj: las sube RRHH con el Excel del reloj (Turnos → Fichadas del reloj).
    fichadas_reloj = FuenteFichadasSQLite(ruta_modulos)
    importar_fichadas = construir_fichadas(ruta_modulos, fichadas_reloj, padron, fuente_legajos.buscar)
    turnos = ConciliarTurnos(
        fichadas_reloj,
        ExportadorArchivoLocal(Path("var/turnos/bandeja")),
        estado=EstadoTurnosSQLite(ruta_modulos),
    )
    # Cambios de turno, banco de horas y permisos: el legajo se lee del padrón de personal.
    novedades_turnos = GestionarNovedades(turnos, fuente_legajos, EstadoNovedadesSQLite(ruta_modulos))
    raiz_modulos = Path(__file__).parents[1] / "modulos"
    perfiles_seleccion = CriteriosPerfilYAML(
        raiz_modulos / "seleccion" / "data" / "criterios_perfil.yaml"
    )
    configuracion_capacitacion = ConfiguracionCapacitacionYAML(
        raiz_modulos / "capacitacion" / "data" / "configuracion.yaml"
    )
    correo_rrhh = None
    clave_parametros = os.getenv("SJ_CLAVE_PARAMETROS", "").strip()
    # Sólo en desarrollo se acepta la clave de prueba; cualquier otro entorno exige la propia.
    if clave_parametros or entorno in {"desarrollo", "development", "dev", "local", "prueba", "test"}:
        correo_rrhh = construir_correo(ruta_modulos, clave_parametros or clave_adjuntos.decode(), entorno)
        if os.getenv("SJ_CORREO_CV_AUTOMATICO", "1").strip() not in {"0", "false", "no"}:
            lectura_nocturna.iniciar(correo_rrhh, int(os.getenv("SJ_CORREO_CV_HORA") or "2"))
    dsn_fila = (os.getenv("SJ_FILA_DSN_DMZ_LECTURA") or "").strip()
    url_publica = os.getenv("SJ_URL_PUBLICA_GESTION", "").strip() or "https://juviar-enav.com.ar"
    proceso_seleccion = construir_seleccion(ruta_modulos, entorno, clave_parametros, clave_adjuntos.decode(),
                                            dsn_fila, url_publica, padron)

    def aviso_desde_rrhh(destino: str, asunto: str, cuerpo: str) -> bool:
        return correo_rrhh.enviar_aviso(destino, asunto, cuerpo) if correo_rrhh else False

    # Los correos de «¿Olvidaste tu contraseña?» salen por la misma casilla (ENAV y si no, JUVIAR).
    configurar_envio_correo(aviso_desde_rrhh)
    mosto = GestionarMosto(MostoSQLite(ruta_modulos), (
        # El aviso por mail sale desde la casilla de RRHH cargada en Parámetros.
        avisos_mosto.CorreoDesdeRRHH(aviso_desde_rrhh),
        avisos_mosto.WhatsappPorBot((os.getenv("SJ_FILA_DSN_DMZ_LECTURA") or "").strip()),
    ))
    if os.getenv("SJ_ALARMA_MOSTO", "1").strip() not in {"0", "false", "no"}:
        avisos_mosto.iniciar(mosto)
    controles = construir_controles_arca(ruta_modulos, clave_parametros, entorno, clave_adjuntos.decode())
    return {
        "parametros": crear_router_parametros(correo_rrhh, entorno),
        "epp-analitica": crear_analitica(analitica, entorno, NombresDesdePuerto(rrhh)),
        "rrhh-epp-precios": crear_precios_epp(precios_epp),
        "legajo": crear_legajo(legajo, entorno),
        "salud": crear_salud(salud, entorno, examenes),
        "padron": crear_padron(padron, entorno),
        "turnos": crear_turnos(turnos, entorno, novedades_turnos),
        "seleccion": crear_seleccion(perfiles_seleccion, entorno, ruta_modulos, proceso=proceso_seleccion),
        # Pública, sin sesión: la postulación por el link o QR de cada búsqueda y la evaluación del
        # entrevistador con su enlace personal (páginas /postular y /evaluacion de Gestión).
        "seleccion-publica": crear_seleccion_publica(proceso_seleccion, url_publica),
        "capacitaciones": crear_capacitacion(
            # La invitación a cada dictado sale por la casilla de RRHH al correo cargado en el legajo.
            configuracion_capacitacion, entorno, ruta_modulos, fuente_legajos, correo_de=legajo.correo_de,
            # El QR de cada dictado lleva a la página pública /asistencia de Gestión.
            url_publica=os.getenv("SJ_URL_PUBLICA_GESTION", "").strip() or "https://juviar-enav.com.ar",
            # Cruce de la asistencia con las fichadas del reloj (mismo almacén que Turnos).
            reloj=fichadas_reloj,
        ),
        "fichadas": crear_fichadas(importar_fichadas),
        # Horas a favor por capacitación fuera del turno: la suite propone y RRHH aprueba.
        "banco-horas-capacitacion": crear_creditos_capacitacion(construir_creditos(
            ruta_modulos, novedades_turnos, turnos, fichadas_reloj, fuente_legajos, legajo.correo_de)),
        # Pública, sin sesión: el celular de quien asiste registra la asistencia con el QR del dictado.
        # Confirma legajo y DNI contra la misma fuente de personal que Legajo.
        "asistencia-qr": crear_router_asistencia_qr(ruta_modulos, fuente_legajos.obtener),
        "activos": crear_activos(
            entorno, ruta_modulos, puerta=PuertaDMZ(dsn_fila) if dsn_fila else None,
            sincronizar_cada=60 if dsn_fila and os.getenv("SJ_SINCRONIZAR_REMITOS", "1").strip() not in {"0", "false", "no"}
            else None,
            # Resumen mensual y aviso semanal de mantenimiento: sale por la casilla de RRHH de Parámetros.
            avisar_cada=900 if os.getenv("SJ_AVISOS_MANTENIMIENTO", "1").strip() not in {"0", "false", "no"}
            else None),
        "mosto": crear_mosto(mosto, entorno),
        "controles-arca": crear_controles_arca(controles, entorno),
        "cartelera": crear_cartelera(
            construir_cartelera(ruta_modulos, dsn_fila, legajo, aviso_desde_rrhh), entorno,
            sincronizar_cada=60 if dsn_fila and os.getenv("SJ_SINCRONIZAR_CARTELERA", "1").strip()
            not in {"0", "false", "no"} else None),
        "rrhh-whatsapp": crear_rrhh_whatsapp(
            construir_bandeja_rrhh(entorno, ruta_modulos, clave_adjuntos, dsn_fila, legajo, salud), entorno,
            sincronizar_cada=60 if dsn_fila and os.getenv("SJ_SINCRONIZAR_RRHH_WHATSAPP", "1").strip()
            not in {"0", "false", "no"} else None),
    }


def construir_seleccion(ruta_modulos: str, entorno: str, clave_parametros: str, clave_prueba: str, dsn_fila: str,
                        url_publica: str, padron: GestionarPadron):
    """Proceso después del CV (infra/061). Los datos del postulante se cifran con SJ_CLAVE_PARAMETROS
    (sólo en desarrollo y prueba se acepta la clave de prueba). Los avisos van a la cola del bot en la
    DMZ. «Alta en Nexus» del ingreso se verifica contra el padrón de Nexus: Selección no lo importa,
    recibe sólo esta búsqueda por DNI."""
    prueba = entorno in {"desarrollo", "development", "dev", "local", "prueba", "test"}

    def legajo_por_dni(dni: str) -> str | None:
        buscado = dni.lstrip("0")
        for legajo, persona in padron.por_legajo().items():
            if str(persona.get("dni") or "").lstrip("0") == buscado:
                return str(legajo)
        return None

    proceso = construir_proceso_local(
        ruta_modulos, entorno, secreto=clave_parametros or (clave_prueba if prueba else None),
        dsn_fila=dsn_fila, url_publica=url_publica, legajo_por_dni=legajo_por_dni)
    # Respuestas del bot, recordatorios del día anterior y retención diaria de CV; nunca en las pruebas.
    por_defecto = "0" if entorno in {"prueba", "test"} else "1"
    if os.getenv("SJ_TAREAS_SELECCION", por_defecto).strip() not in {"0", "false", "no"}:
        iniciar_proceso_seleccion(proceso, 60)
    return proceso


def construir_cartelera(ruta_modulos: str, dsn_fila: str, legajo: GestionarLegajo,
                        enviar_correo) -> GestionarCartelera:
    """Cartelera del personal (infra/056): el personal sale del padrón de Nexus (vía Legajo), el
    celular de «Personal en el bot» (DMZ) y el mail del legajo (o el del Excel de Nexus)."""

    def personal():
        for p in legajo.legajos.buscar():
            yield {"legajo": p.legajo, "empresa": normalizar_empresa(str(p.empresa).upper()),
                   "nombre": p.nombre_completo, "sector": p.sector, "puesto": p.puesto,
                   # El mail cargado por RRHH en el legajo y, si no hay, el del Excel de Nexus.
                   "correo": legajo.correos.get(p.legajo) or p.correo_nexus or None}

    return GestionarCartelera(
        CarteleraSQLite(ruta_modulos),
        PuertaCarteleraDMZ(dsn_fila) if dsn_fila else PuertaCarteleraSinConfigurar(),
        personal, enviar_correo,
    )


class SaludParaBandeja:
    """La bandeja de RRHH carga en Salud sin ver el catálogo ni los diagnósticos."""

    def __init__(self, salud: GestionarSalud) -> None:
        self._salud = salud

    def cargar(self, legajo, diagnostico_codigo, desde, hasta, dias, profesional, nombre_adjunto, contenido,
               resumen, tipo_accidente) -> str:
        return self._salud.cargar(legajo, diagnostico_codigo, desde, hasta, dias, profesional, nombre_adjunto,
                                  contenido, resumen, tipo_accidente).id

    def auditar(self, actor: str, legajo: str | None, accion: str) -> None:
        self._salud.auditar(actor, legajo, accion)


def construir_bandeja_rrhh(entorno: str, ruta_modulos: str, clave_adjuntos: bytes, dsn_fila: str,
                           legajo: GestionarLegajo, salud: GestionarSalud) -> BandejaRRHH:
    """Certificados y pedidos de EPP del personal, CV por WhatsApp y recorridos del micro (infra/042)."""
    # Mandar un certificado a la IA externa saca datos de salud de la empresa y acá corre solo, sin
    # nadie que lo dispare: sólo con autorización expresa en el servidor, en cualquier entorno.
    ia_externa_permitida = os.getenv("SJ_SALUD_IA_EXTERNA_AUTORIZADA", "").strip().lower() in {"1", "true", "si"}

    def leer_certificado(nombre: str, contenido: bytes, legajo_empleado: str) -> dict:
        externa = ia_externa_permitida and usaria_ia_externa(nombre)
        salud.auditar("bandeja-rrhh-whatsapp", legajo_empleado,
                      "ENVIO_CERTIFICADO_A_IA_EXTERNA_DEEPSEEK" if externa else "ANALISIS_CERTIFICADO")
        return analizar_certificado(nombre, contenido, permitir_ia_externa=ia_externa_permitida)

    def adjuntar(legajo_empleado: str, nombre: str, contenido: bytes, actor: str) -> str:
        return legajo.adjuntar(legajo_empleado, nombre, contenido).id

    cvs = construir_cvs_whatsapp(ruta_modulos, entorno)
    return BandejaRRHH(
        BandejaCifradaSQLite(clave_adjuntos, ruta_modulos),
        PuertaRRHHDMZ(dsn_fila) if dsn_fila else PuertaRRHHSinConfigurar(),
        leer_certificado,
        adjuntar,
        lambda cv: cvs.ejecutar(cv.telefono, cv.nombre_archivo, cv.contenido, cv.recibido_en,
                                f"{cv.telefono}:{cv.id}:{cv.recibido_en.isoformat()}"),
        {sede: NOMBRES_SEDES.get(sede, sede.replace("-", " ").title()) for sede in sedes_fila()},
        salud=SaludParaBandeja(salud),
    )


def construir_controles_arca(ruta_modulos: str, clave_parametros: str, entorno: str,
                             clave_prueba: str) -> GestionarControles:
    repo = ControlesSQLite(ruta_modulos)
    cifrador = None
    # La clave privada del certificado se guarda cifrada con SJ_CLAVE_PARAMETROS (derivación
    # propia); sólo en desarrollo y prueba se acepta la clave de prueba.
    if clave_parametros or entorno in {"desarrollo", "development", "dev", "local", "prueba", "test"}:
        cifrador = CifradorARCA.desde_secreto(clave_parametros or clave_prueba)
    controles = GestionarControles(
        repo, ConstanciaPDF(), padrones_arca.DescargaHTTP(),
        ConectorARCAWeb(repo.tickets, cifrador) if cifrador else None,
        CertificadosRSA(), cifrador,
        # Facturas sin QR: OCR en el servidor; IA externa sólo con autorización expresa.
        lector=LectorFacturasLocal(),
        # Segundo intento de leer el QR en el servidor, con códigos borrosos.
        lector_qr=LectorQRServidor(),
        # La factura en PDF que llegó por mail: el QR de sus páginas y su texto.
        paginas_pdf=PaginasPDFLocal(),
    )
    # Bajada diaria de los listados de ARCA; nunca en las pruebas.
    por_defecto = "0" if entorno in {"prueba", "test"} else "1"
    if os.getenv("SJ_DESCARGA_PADRONES", por_defecto).strip() not in {"0", "false", "no"}:
        padrones_arca.iniciar(controles)
    return controles
