"""Rutas del proceso después del CV (con sesión, dentro de /seleccion) y las dos páginas públicas
sin sesión (/seleccion-publica): la postulación por link o QR y la evaluación del entrevistador.

Las públicas no usan cookies ni la sesión de Gestión: un pedido de otro sitio no puede hacer nada
en nombre de un usuario. Igual se rechaza un «Origin» ajeno, los códigos son de 256 bits y sólo se
guarda su resumen (SHA-256) para buscarlos, vencen, y hay topes por equipo y por búsqueda.
"""

from __future__ import annotations

import binascii
import hashlib
from base64 import b64decode
from collections.abc import Callable
from datetime import date, datetime
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from suite_juviar.plataforma.identidad.api.dependencias import SesionActual, exigir_permiso

from ..application.extraccion import ExtraerDatosCV
from ..application.ingesta import IngestarCVs
from ..application.proceso import ErrorPublico, ProcesoSeleccion
from ..domain.modelos import DocumentoEntrante, OrigenCV
from ..domain.proceso import ErrorProceso
from ..infrastructure.archivos import excel_metricas, qr_svg
from ..infrastructure.cifrado import ProtectorPostulante
from ..infrastructure.dmz import PuertaDMZ, PuertaSinConfigurar
from ..infrastructure.sqlite import DatosCVSQLite, ProcesoSQLite

MAXIMO_MB_PUBLICO = 10
MAXIMO_BASE64_PUBLICO = 4 * -(-(MAXIMO_MB_PUBLICO * 1024 * 1024) // 3)
ENTORNOS_PRUEBA = {"desarrollo", "development", "dev", "local", "prueba", "test"}
SECRETO_PRUEBA = "clave-de-prueba-seleccion-0000000000"


class _FuenteUnica:
    estado = "LINK"

    def __init__(self, documento: DocumentoEntrante) -> None:
        self._documento = documento

    def listar_nuevos(self) -> list[DocumentoEntrante]:
        return [self._documento]


def construir_proceso(ruta_base: str, entorno: str, *, originales, extracciones, extraer: ExtraerDatosCV,
                      busquedas, estados, historial_estados, fichas_ia, al_incorporar: Callable[[str], None],
                      secreto: str | None = None, dsn_fila: str = "", url_publica: str = "",
                      legajo_por_dni: Callable[[str], str | None] | None = None) -> ProcesoSeleccion:
    """En producción, sin SJ_CLAVE_PARAMETROS no hay protector: lo que guarda datos personales
    nuevos contesta 503 en lugar de guardarlos en claro."""
    if not secreto and entorno.lower() in ENTORNOS_PRUEBA:
        secreto = SECRETO_PRUEBA
    ingestar = IngestarCVs(originales)

    def incorporar(nombre: str, contenido: bytes, referencia: str) -> str:
        documento = DocumentoEntrante(OrigenCV.LINK, referencia, nombre, contenido, datetime.now().astimezone(),
                                      fuente_simulada=False)
        for original in ingestar.ejecutar(_FuenteUnica(documento)):
            extraer.ejecutar(original.id)
            al_incorporar(original.id)
        return hashlib.sha256(contenido).hexdigest()

    return ProcesoSeleccion(
        ProcesoSQLite(ruta_base), originales, busquedas, estados, historial_estados, fichas_ia,
        DatosCVSQLite(ruta_base), incorporar,
        ProtectorPostulante(secreto) if secreto else None,
        PuertaDMZ(dsn_fila) if dsn_fila else PuertaSinConfigurar(),
        url_publica or "https://juviar-enav.com.ar", legajo_por_dni,
    )


def _hacer(funcion):
    try:
        return funcion()
    except LookupError as exc:
        raise HTTPException(404, str(exc).strip("'\"")) from exc
    except ErrorProceso as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


class EtapaEntrada(BaseModel):
    etapa: str = Field(max_length=30)
    motivo: str = Field(default="", max_length=500)
    avisar: bool = True


class ContactoEntrada(BaseModel):
    telefono: str = Field(default="", max_length=40)
    no_avisar: bool = False


class PreguntaEntrada(BaseModel):
    id: str = Field(default="", max_length=20)
    texto: str = Field(max_length=300)
    tipo: str = Field(max_length=10)
    opciones: list[str] = Field(default_factory=list, max_length=10)
    obligatoria: bool = True
    esperadas: list[str] = Field(default_factory=list, max_length=10)
    peso: int = 1
    excluyente: bool = False


class LinkEntrada(BaseModel):
    activo: bool = True
    vence: date | None = None
    preguntas: list[PreguntaEntrada] = Field(default_factory=list, max_length=10)
    ponderar: bool = False


class EntrevistadorEntrada(BaseModel):
    nombre: str = Field(max_length=120)
    usuario: str = Field(default="", max_length=120)
    telefono: str = Field(default="", max_length=40)


class EntrevistaEntrada(BaseModel):
    cv_id: str = Field(default="", max_length=64)
    fecha: date
    hora: str = Field(max_length=5)
    lugar: str = Field(max_length=200)
    entrevistador: EntrevistadorEntrada
    avisar: bool = True


class EstadoEntrevistaEntrada(BaseModel):
    estado: str = Field(max_length=30)


class EnlaceEntrada(BaseModel):
    enviar_whatsapp: bool = False


class EvaluacionEntrada(BaseModel):
    puntajes: dict[str, int] = Field(max_length=10)
    comentario: str = Field(default="", max_length=2000)
    recomienda: bool | None = None


class ItemEntrada(BaseModel):
    hecho: bool
    nota: str = Field(default="", max_length=300)
    dni: str = Field(default="", max_length=15)


class ParametrosProcesoEntrada(BaseModel):
    avisos: dict[str, dict[str, object]]
    hora_recordatorio: int
    criterios_evaluacion: list[str] = Field(max_length=10)
    dias_enlace_evaluacion: int
    items_ingreso: list[str] = Field(max_length=15)
    consentimiento: str = Field(max_length=2000)
    retencion_activa: bool
    retencion_meses: int
    dias_vigencia_link: int
    max_mb_postulacion: int


def agregar_rutas(app: APIRouter, servicio: ProcesoSeleccion, evaluar: Callable[[str, str], object]) -> None:
    """Rutas con sesión: el router de Selección ya exige «seleccion.gestionar»."""
    administrar = [Depends(exigir_permiso("parametros.gestionar"))]

    @app.get("/busquedas/{busqueda_id}/proceso")
    def proceso(busqueda_id: str):
        return _hacer(lambda: servicio.listar(busqueda_id, lambda cv_id: evaluar(busqueda_id, cv_id)))

    @app.get("/busquedas/{busqueda_id}/proceso/{cv_id}")
    def detalle(busqueda_id: str, cv_id: str):
        return _hacer(lambda: servicio.detalle(busqueda_id, cv_id))

    @app.put("/busquedas/{busqueda_id}/proceso/{cv_id}/etapa")
    def mover(busqueda_id: str, cv_id: str, entrada: EtapaEntrada, sesion: SesionActual):
        return _hacer(lambda: servicio.mover(busqueda_id, cv_id, entrada.etapa, entrada.motivo, sesion.actor,
                                             avisar=entrada.avisar))

    @app.put("/busquedas/{busqueda_id}/proceso/{cv_id}/contacto")
    def contacto(busqueda_id: str, cv_id: str, entrada: ContactoEntrada, sesion: SesionActual):
        return _hacer(lambda: servicio.cargar_contacto(busqueda_id, cv_id, entrada.telefono, entrada.no_avisar,
                                                       sesion.actor))

    def con_qr(datos: dict) -> dict:
        return {**datos, "qr_svg": qr_svg(datos["url"]) if datos.get("url") else None}

    @app.get("/busquedas/{busqueda_id}/link")
    def ver_link(busqueda_id: str):
        return _hacer(lambda: con_qr(servicio.link(busqueda_id)))

    @app.put("/busquedas/{busqueda_id}/link")
    def guardar_link(busqueda_id: str, entrada: LinkEntrada, sesion: SesionActual):
        return _hacer(lambda: con_qr(servicio.configurar_link(
            busqueda_id, entrada.activo, entrada.vence, [p.model_dump() for p in entrada.preguntas],
            entrada.ponderar, sesion.actor)))

    @app.post("/busquedas/{busqueda_id}/link/regenerar")
    def regenerar_link(busqueda_id: str, sesion: SesionActual):
        return _hacer(lambda: con_qr(servicio.regenerar_link(busqueda_id, sesion.actor)))

    @app.post("/busquedas/{busqueda_id}/entrevistas", status_code=201)
    def agendar(busqueda_id: str, entrada: EntrevistaEntrada, sesion: SesionActual):
        return _hacer(lambda: servicio.agendar(busqueda_id, entrada.cv_id, entrada.fecha, entrada.hora, entrada.lugar,
                                               entrada.entrevistador.model_dump(), sesion.actor, entrada.avisar))

    @app.get("/entrevistas")
    def agenda(desde: date | None = None, hasta: date | None = None):
        return _hacer(lambda: servicio.agenda(desde, hasta))

    @app.put("/entrevistas/{entrevista_id}")
    def reprogramar(entrevista_id: str, entrada: EntrevistaEntrada, sesion: SesionActual):
        return _hacer(lambda: servicio.reprogramar(entrevista_id, entrada.fecha, entrada.hora, entrada.lugar,
                                                   entrada.entrevistador.model_dump(), sesion.actor, entrada.avisar))

    @app.put("/entrevistas/{entrevista_id}/estado")
    def estado_entrevista(entrevista_id: str, entrada: EstadoEntrevistaEntrada, sesion: SesionActual):
        return _hacer(lambda: servicio.estado_entrevista(entrevista_id, entrada.estado, sesion.actor))

    @app.post("/entrevistas/{entrevista_id}/enlace-evaluacion")
    def enlace_evaluacion(entrevista_id: str, entrada: EnlaceEntrada, sesion: SesionActual):
        return _hacer(lambda: servicio.crear_enlace_evaluacion(entrevista_id, sesion.actor, entrada.enviar_whatsapp))

    @app.post("/entrevistas/{entrevista_id}/evaluacion", status_code=201)
    def evaluar_en_gestion(entrevista_id: str, entrada: EvaluacionEntrada, sesion: SesionActual):
        return _hacer(lambda: servicio.cargar_evaluacion_gestion(entrevista_id, entrada.puntajes, entrada.comentario,
                                                                 entrada.recomienda, sesion.actor))

    @app.get("/busquedas/{busqueda_id}/evaluaciones")
    def evaluaciones(busqueda_id: str):
        return _hacer(lambda: servicio.evaluaciones(busqueda_id))

    @app.get("/busquedas/{busqueda_id}/ingresos")
    def ingresos(busqueda_id: str):
        return _hacer(lambda: servicio.ingresos(busqueda_id))

    @app.put("/busquedas/{busqueda_id}/ingresos/{cv_id}/{item}")
    def marcar_item(busqueda_id: str, cv_id: str, item: str, entrada: ItemEntrada, sesion: SesionActual):
        return _hacer(lambda: servicio.marcar_item(busqueda_id, cv_id, item, entrada.hecho, entrada.nota, entrada.dni,
                                                   sesion.actor))

    @app.get("/busquedas/{busqueda_id}/metricas")
    def metricas(busqueda_id: str):
        return _hacer(lambda: servicio.metricas(busqueda_id)[0])

    @app.get("/busquedas/{busqueda_id}/metricas/excel")
    def metricas_excel(busqueda_id: str):
        datos, filas = _hacer(lambda: servicio.metricas(busqueda_id))
        return Response(excel_metricas(datos, filas),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="metricas-busqueda.xlsx"'})

    @app.get("/proceso/parametros")
    def ver_parametros():
        return servicio.parametros()

    @app.put("/proceso/parametros", dependencies=administrar)
    def guardar_parametros(entrada: ParametrosProcesoEntrada, sesion: SesionActual):
        return _hacer(lambda: servicio.guardar_parametros(entrada.model_dump(), sesion.actor))

    @app.get("/proceso/retencion")
    def ver_retencion():
        return servicio.vista_retencion()

    @app.post("/proceso/retencion/ejecutar", dependencies=administrar)
    def ejecutar_retencion(sesion: SesionActual):
        return servicio.ejecutar_retencion(sesion.actor)


# --- Públicas -----------------------------------------------------------------------------

class AbrirEntrada(BaseModel):
    token: str = Field(max_length=100)


class ArchivoEntrada(BaseModel):
    nombre: str = Field(max_length=200)
    contenido_base64: str = Field(max_length=MAXIMO_BASE64_PUBLICO)


class PostulacionEntrada(BaseModel):
    token: str = Field(max_length=100)
    formulario: str = Field(max_length=80)
    nombre: str = Field(max_length=200)
    telefono: str = Field(max_length=40)
    correo: str = Field(default="", max_length=200)
    respuestas: dict[str, str] = Field(default_factory=dict, max_length=12)
    consentimiento: bool = False
    archivo: ArchivoEntrada
    sitio_web: str = Field(default="", max_length=200)  # trampa: una persona no lo ve ni lo completa


class EvaluacionPublicaEntrada(BaseModel):
    token: str = Field(max_length=100)
    puntajes: dict[str, int] = Field(max_length=10)
    comentario: str = Field(default="", max_length=2000)
    recomienda: bool | None = None


ESTADOS_PUBLICOS = {"codigo": 404, "vencido": 410, "datos": 400, "demasiados": 429}


def crear_router_publico(servicio: ProcesoSeleccion, url_publica: str = "") -> APIRouter:
    """Sin sesión. Nunca devuelve datos de otros postulantes ni identificadores internos."""
    app = APIRouter(tags=["selección pública"])
    propio = urlparse(url_publica).netloc if url_publica else ""

    def equipo(request: Request) -> str:
        # Como en /asistencia: uvicorn sólo acepta X-Forwarded-For de Caddy (FORWARDED_ALLOW_IPS).
        return request.client.host if request.client else ""

    def exigir_origen(request: Request) -> None:
        origen = request.headers.get("origin")
        if origen and urlparse(origen).netloc not in {request.headers.get("host", ""), propio}:
            raise HTTPException(403, "Pedido de otro sitio.")

    def publico(funcion):
        try:
            return funcion()
        except ErrorPublico as exc:
            raise HTTPException(ESTADOS_PUBLICOS.get(exc.motivo, 400), str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, "El servicio no está disponible en este momento.") from exc

    @app.post("/postulacion/abrir")
    def abrir_postulacion(entrada: AbrirEntrada, request: Request):
        exigir_origen(request)
        return publico(lambda: servicio.abrir_publico(entrada.token, equipo(request)))

    @app.post("/postulacion/enviar", status_code=201)
    def postular(entrada: PostulacionEntrada, request: Request):
        exigir_origen(request)
        try:
            contenido = b64decode(entrada.archivo.contenido_base64, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise HTTPException(400, "No se pudo leer el archivo. Probá de nuevo.") from exc
        return publico(lambda: servicio.postular(
            entrada.token, equipo(request), entrada.formulario, entrada.nombre, entrada.telefono, entrada.correo,
            entrada.respuestas, entrada.consentimiento, entrada.archivo.nombre, contenido, entrada.sitio_web))

    @app.post("/evaluacion/abrir")
    def abrir_evaluacion(entrada: AbrirEntrada, request: Request):
        exigir_origen(request)
        return publico(lambda: servicio.abrir_evaluacion(entrada.token, equipo(request)))

    @app.post("/evaluacion/enviar", status_code=201)
    def enviar_evaluacion(entrada: EvaluacionPublicaEntrada, request: Request):
        exigir_origen(request)
        return publico(lambda: servicio.cargar_evaluacion_publica(
            entrada.token, equipo(request), entrada.puntajes, entrada.comentario, entrada.recomienda))

    return app
