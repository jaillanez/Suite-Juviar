from __future__ import annotations

import base64
import os
from dataclasses import asdict
from datetime import date

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from suite_juviar.plataforma.identidad.api.dependencias import SesionActual, exigir_permiso
from suite_juviar.plataforma.presentacion import marca_prueba

from ..application.examenes import GestionarExamenes
from ..application.lector_certificados import analizar_certificado, usaria_ia_externa
from ..application.servicios import GestionarSalud
from ..domain.modelos import (
    MARCA_SIMULADA,
    AccesoSaludDenegado,
    Diagnostico,
    FuenteSimuladaEnProduccion,
    ReporteNominadoProhibido,
)
from ..infrastructure.excel_expediente import expediente_xlsx


class CertificadoEntrada(BaseModel):
    legajo: str = Field(min_length=1)
    diagnostico_codigo: str = Field(min_length=1)
    desde: date
    hasta: date
    dias: int = Field(gt=0)
    profesional: str = Field(min_length=1)
    adjunto_nombre: str = Field(min_length=1)
    adjunto_base64: str = Field(min_length=1)
    resumen: str = ""
    tipo_accidente: str = "NO_INFORMADO"


class AdjuntoEntrada(BaseModel):
    adjunto_nombre: str = Field(min_length=1)
    adjunto_base64: str = Field(min_length=1)


class DiagnosticoEntrada(BaseModel):
    codigo: str = Field(min_length=2, max_length=50)
    descripcion: str = Field(min_length=2, max_length=160)
    padre_codigo: str | None = None


class ReglaEntrada(BaseModel):
    id: str | None = Field(default=None, max_length=64)
    criterio: str = Field(min_length=1, max_length=20)
    valor: str = Field(min_length=1, max_length=120)
    examen: str = Field(min_length=1, max_length=120)
    frecuencia_meses: int = Field(ge=1, le=120)
    ejemplo: bool = False


class ParametrosExamenesEntrada(BaseModel):
    dias_aviso: int = Field(ge=1, le=365)
    reglas: list[ReglaEntrada] = Field(default_factory=list, max_length=500)


class ExamenRealizadoEntrada(BaseModel):
    legajo: str = Field(min_length=1, max_length=20)
    examen: str = Field(min_length=1, max_length=120)
    fecha: date
    observacion: str = Field(default="", max_length=300)


def tabla_de_errores() -> list[tuple[type[BaseException], int]]:
    return [
        (AccesoSaludDenegado, 403),
        (ReporteNominadoProhibido, 400),
        (FuenteSimuladaEnProduccion, 503),
    ]


def crear_router(servicio: GestionarSalud, entorno: str = "prueba",
                 examenes: GestionarExamenes | None = None) -> APIRouter:
    if entorno.lower() == "produccion" and servicio.catalogo.simulada:
        raise FuenteSimuladaEnProduccion("Salud no arranca en producción con catálogo simulado.")
    app = APIRouter()
    # Mandar un certificado a DeepSeek saca datos de salud de la empresa: en producción
    # solo se hace si alguien lo autorizó expresamente en la configuración del servidor.
    ia_externa_permitida = entorno.lower() not in {"produccion", "production", "prod"} or (
        os.getenv("SJ_SALUD_IA_EXTERNA_AUTORIZADA", "").strip().lower() in {"1", "true", "si"}
    )
    leer = exigir_permiso("salud.diagnostico.leer")
    gestionar = exigir_permiso("salud.certificado.gestionar")
    buscar = exigir_permiso("salud.persona.buscar")

    @app.get("/", response_class=HTMLResponse, dependencies=[Depends(leer)])
    def pantalla() -> str:
        aviso = marca_prueba(MARCA_SIMULADA, servicio.catalogo.simulada)
        marca = f'<div class="simulada">{aviso}</div>' if aviso else ""
        return (
            "<style>.simulada{background:#b00020;color:white;padding:16px;font-weight:bold}"
            "@media print{.simulada{display:block}}</style>"
            f"{marca}<h1>Salud laboral</h1><p>Acceso exclusivo del servicio médico.</p>"
        )

    @app.get("/catalogo", dependencies=[Depends(leer)])
    def catalogo(sesion: SesionActual):
        servicio.auditar(sesion.actor, None, "CONSULTA_CATALOGO")
        return {
            "items": [asdict(x) for x in servicio.catalogo.listar()],
            "fuente_simulada": servicio.catalogo.simulada,
            "dueno_dato": servicio.catalogo.dueno_dato,
        }

    @app.post("/catalogo", dependencies=[Depends(gestionar)])
    def crear_diagnostico(entrada: DiagnosticoEntrada, sesion: SesionActual):
        codigo = entrada.codigo.strip().upper()
        if servicio.catalogo.obtener(codigo):
            raise HTTPException(409, "Ya existe un diagnóstico con ese código.")
        return _guardar_diagnostico(entrada, codigo, sesion)

    @app.put("/catalogo/{codigo}", dependencies=[Depends(gestionar)])
    def editar_diagnostico(codigo: str, entrada: DiagnosticoEntrada, sesion: SesionActual):
        codigo = codigo.strip().upper()
        if servicio.catalogo.obtener(codigo) is None:
            raise HTTPException(404, "Diagnóstico inexistente.")
        return _guardar_diagnostico(entrada, codigo, sesion)

    def _guardar_diagnostico(entrada: DiagnosticoEntrada, codigo: str, sesion: SesionActual):
        padre = entrada.padre_codigo.strip().upper() if entrada.padre_codigo else None
        if padre == codigo:
            raise HTTPException(400, "Un diagnóstico no puede ser su propia categoría.")
        if padre and servicio.catalogo.obtener(padre) is None:
            raise HTTPException(400, "La categoría elegida no existe.")
        diagnostico = Diagnostico(codigo, entrada.descripcion.strip(), padre)
        servicio.catalogo.guardar(diagnostico)
        servicio.auditar(sesion.actor, None, "GESTION_CATALOGO_DIAGNOSTICOS")
        return asdict(diagnostico)

    @app.delete("/catalogo/{codigo}", dependencies=[Depends(gestionar)])
    def eliminar_diagnostico(codigo: str, sesion: SesionActual):
        try:
            servicio.catalogo.eliminar(codigo.strip().upper())
            servicio.auditar(sesion.actor, None, "GESTION_CATALOGO_DIAGNOSTICOS")
            return {"eliminado": True}
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/personas", dependencies=[Depends(buscar)])
    def buscar_personas(q: str, sesion: SesionActual):
        servicio.auditar(sesion.actor, None, "BUSQUEDA_PERSONA")
        # Solo lo necesario para elegir a la persona; el resto del legajo queda en su módulo.
        return [
            {"legajo": p.legajo, "nombre_completo": p.nombre_completo,
             "empresa": p.empresa, "sector": p.sector, "puesto": p.puesto}
            for p in servicio.buscar_personas(q)
        ]

    @app.post("/certificados/analizar", dependencies=[Depends(gestionar)])
    def analizar(entrada: AdjuntoEntrada, sesion: SesionActual):
        try:
            contenido = base64.b64decode(entrada.adjunto_base64, validate=True)
        except (ValueError, base64.binascii.Error) as exc:
            raise HTTPException(400, "El archivo recibido no es válido.") from exc
        externa = ia_externa_permitida and usaria_ia_externa(entrada.adjunto_nombre)
        servicio.auditar(
            sesion.actor, None,
            "ENVIO_CERTIFICADO_A_IA_EXTERNA_DEEPSEEK" if externa else "ANALISIS_CERTIFICADO",
        )
        try:
            return analizar_certificado(
                entrada.adjunto_nombre, contenido, permitir_ia_externa=ia_externa_permitida,
            )
        except RuntimeError as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.post("/certificados", dependencies=[Depends(gestionar)])
    def cargar(entrada: CertificadoEntrada, sesion: SesionActual):
        try:
            contenido = base64.b64decode(entrada.adjunto_base64, validate=True)
            certificado = servicio.cargar(
                entrada.legajo, entrada.diagnostico_codigo, entrada.desde, entrada.hasta,
                entrada.dias, entrada.profesional, entrada.adjunto_nombre, contenido,
                entrada.resumen, entrada.tipo_accidente,
            )
            servicio.auditar(sesion.actor, entrada.legajo, "CARGA_CERTIFICADO")
            return asdict(certificado)
        except (ValueError, base64.binascii.Error) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/certificados", dependencies=[Depends(leer)])
    def listar_certificados(
        sesion: SesionActual, legajo: str | None = None,
        desde: date | None = None, hasta: date | None = None,
    ):
        return [asdict(x) for x in servicio.listar_certificados(
            sesion.actor, legajo=legajo, desde=desde, hasta=hasta
        )]

    @app.get("/expedientes/{legajo}/excel", dependencies=[Depends(leer)])
    def exportar_expediente(legajo: str, sesion: SesionActual, desde: date | None = None,
                            hasta: date | None = None):
        if desde and hasta and hasta < desde:
            raise HTTPException(400, "La fecha hasta no puede ser anterior a la fecha desde.")
        try:
            expediente = servicio.expediente_ausentismo(sesion.actor, legajo, desde, hasta)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        nombre = "".join(ch for ch in legajo if ch.isalnum()) or "legajo"
        return Response(
            expediente_xlsx(expediente, sesion.actor),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="ausentismo-{nombre}.xlsx"'},
        )

    @app.get("/certificados/{certificado_id}", dependencies=[Depends(leer)])
    def consultar(certificado_id: str, sesion: SesionActual):
        try:
            return asdict(servicio.consultar(certificado_id, sesion.actor, "MEDICO"))
        except AccesoSaludDenegado as exc:
            raise HTTPException(403, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/certificados/{certificado_id}/adjunto", dependencies=[Depends(leer)])
    def consultar_adjunto(certificado_id: str, sesion: SesionActual):
        certificado = servicio.repositorio.obtener(certificado_id)
        if certificado is None:
            raise HTTPException(404, "Certificado inexistente.")
        adjunto = servicio.adjuntos.obtener(certificado.adjunto_id)
        if adjunto is None:
            raise HTTPException(404, "Adjunto inexistente.")
        servicio.auditar(sesion.actor, certificado.legajo, "CONSULTA_ADJUNTO")
        return {"nombre": adjunto.nombre, "contenido_base64": base64.b64encode(adjunto.contenido).decode()}

    @app.get("/reportes", dependencies=[Depends(leer)])
    def reporte(sesion: SesionActual, nominado: bool = False):
        try:
            resultado = servicio.reporte_agregado(nominado)
            servicio.auditar(sesion.actor, None, "CONSULTA_REPORTE_AGREGADO")
            return resultado
        except ReporteNominadoProhibido as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/bitacora", dependencies=[Depends(leer)])
    def bitacora(
        sesion: SesionActual, usuario: str | None = None, legajo: str | None = None,
        desde: date | None = None, hasta: date | None = None,
    ):
        return [asdict(x) for x in servicio.bitacora(
            sesion.actor, usuario=usuario, legajo=legajo, desde=desde, hasta=hasta
        )]

    @app.patch("/bitacora/{consulta_id}", dependencies=[Depends(leer)])
    @app.delete("/bitacora/{consulta_id}", dependencies=[Depends(leer)])
    def bitacora_inmutable(consulta_id: str):
        del consulta_id
        raise HTTPException(405, "La bitácora de Salud es inmutable.")

    @app.get("/articulo-208", dependencies=[Depends(leer)])
    def articulo_208(legajo: str, sesion: SesionActual):
        try:
            resultado = servicio.aviso_articulo_208(legajo)
            servicio.auditar(sesion.actor, legajo, "CONSULTA_ARTICULO_208")
            return resultado
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/articulo-208/{legajo}/imprimir", dependencies=[Depends(leer)])
    @app.get("/articulo-208/{legajo}/exportar", dependencies=[Depends(leer)])
    def bloquear_salida_preliminar(legajo: str):
        resultado = servicio.aviso_articulo_208(legajo)
        if resultado["preliminar"]:
            raise HTTPException(409, "El cálculo preliminar no se puede imprimir ni exportar.")
        return resultado

    if examenes is not None:
        _rutas_examenes(app, examenes)
    return app


def _rutas_examenes(app: APIRouter, examenes: GestionarExamenes) -> None:
    """Exámenes periódicos de la ART. Sólo el nombre del examen y la fecha: nunca el resultado."""
    leer = exigir_permiso("salud.examenes.leer")
    registrar = exigir_permiso("salud.examenes.registrar")

    @app.get("/examenes/parametros", dependencies=[Depends(leer)])
    def ver_parametros_examenes():
        return examenes.vista_parametros()

    @app.put("/examenes/parametros", dependencies=[Depends(exigir_permiso("parametros.gestionar"))])
    def guardar_parametros_examenes(entrada: ParametrosExamenesEntrada, sesion: SesionActual):
        try:
            return examenes.cambiar_parametros(
                entrada.dias_aviso, [r.model_dump() for r in entrada.reglas], sesion.actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/examenes", dependencies=[Depends(leer)])
    def vencimientos(sesion: SesionActual, empresa: str | None = None, sector: str | None = None,
                     estado: str | None = None):
        return examenes.vencimientos(sesion.actor, empresa=empresa or None, sector=sector or None,
                                     estado=estado or None)

    @app.get("/examenes/personas/{legajo}", dependencies=[Depends(leer)])
    def examenes_de_persona(legajo: str, sesion: SesionActual):
        try:
            datos = examenes.de_persona(legajo, sesion.actor)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        if not sesion.puede("salud.examenes.registrar"):
            # Quien sólo lee (Higiene y Seguridad) ve el examen y las fechas, no las observaciones.
            datos["realizados"] = [{"id": r["id"], "examen": r["examen"], "fecha": r["fecha"]}
                                   for r in datos["realizados"]]  # type: ignore[union-attr]
        return datos

    @app.post("/examenes/realizados", status_code=201, dependencies=[Depends(registrar)])
    def registrar_examen(entrada: ExamenRealizadoEntrada, sesion: SesionActual):
        try:
            return examenes.registrar(entrada.legajo, entrada.examen, entrada.fecha, entrada.observacion,
                                      sesion.actor)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


def crear_app(servicio: GestionarSalud, entorno: str = "prueba",
              examenes: GestionarExamenes | None = None) -> FastAPI:
    app = FastAPI(title="Salud laboral")
    app.include_router(crear_router(servicio, entorno, examenes))
    return app
