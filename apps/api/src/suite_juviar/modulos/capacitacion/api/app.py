from __future__ import annotations

import base64
from dataclasses import asdict
from datetime import UTC, date, datetime, time
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from suite_juviar.plataforma.firma.domain.entidades import MetodoFirmaElectronica
from suite_juviar.plataforma.firma.infrastructure.simulada import MotorFirmaSimulado
from suite_juviar.plataforma.identidad.api.dependencias import (
    SesionActual,
    enviar_correo_interno,
    exigir_identidad_configurada,
    exigir_permiso,
)
from suite_juviar.plataforma.sin_senal.api import EnvioCelular, EnvioPublico, dias_pendientes

from ..application.asistencia_qr import AsistenciaPorQR, ErrorQR, ObtenerPersona
from ..application.cruce_reloj import CruceConReloj
from ..application.importacion_historica import ImportacionesHistoricas
from ..application.invitaciones import CorreoDe, EnviarCorreo, InvitarDictado
from ..application.planillas import PlanillasEscaneadas
from ..application.servicios import (
    AnularAsistencia,
    RegistrarAsistencia,
    ReportesCapacitacion,
    planilla_html,
    planilla_imprimible,
)
from ..domain.cruce_reloj import ESTADOS as ESTADOS_CRUCE
from ..domain.modelos import (
    QR_CELULAR,
    Dictado,
    EnvioInvitacion,
    FilaPlanilla,
    Participante,
    PlanillaEscaneada,
    Tema,
)
from ..domain.puertos import FuenteMarcasReloj, LectorPlanillas, PadronPersonal
from ..infrastructure.excel_cruce import cruce_csv, cruce_xlsx
from ..infrastructure.lector_planillas import LectorPlanillasIA, usaria_ia_externa
from ..infrastructure.qr import qr_svg
from ..infrastructure.sqlite import CapacitacionSQLite

ZONA = ZoneInfo("America/Argentina/San_Juan")


class TemaEntrada(BaseModel):
    nombre: str = Field(min_length=1)
    horas: float = Field(gt=0)
    periodicidad_meses: int | None = Field(default=None, gt=0)


class DictadoEntrada(BaseModel):
    tema_id: str
    fecha: date
    instructor: str = Field(min_length=1)
    duracion_horas: float = Field(default=1, gt=0)
    convocatoria_tipo: str | None = None
    convocatoria_detalle: str | None = None
    convocados: list[str] = []
    hora_desde: time | None = None
    hora_hasta: time | None = None


class AsistenciaEntrada(BaseModel):
    legajo: str
    nombre_completo: str
    presente: bool
    supervisor: bool = False
    metodo_firma: str | None = None
    evidencia_firma: str | None = None


class AnulacionEntrada(BaseModel):
    motivo: str = Field(min_length=1)


class ImportacionEntrada(BaseModel):
    contenido_base64: str


class PlanillaEntrada(BaseModel):
    nombre: str = Field(min_length=1, max_length=200)
    contenido_base64: str = Field(min_length=1)


class FilaEntrada(BaseModel):
    legajo: str = Field(max_length=20)
    nombre_completo: str = Field(max_length=120)
    presente: bool | None


class AprobacionEntrada(BaseModel):
    filas: list[FilaEntrada] = Field(max_length=500)


class DescarteEntrada(BaseModel):
    motivo: str = Field(min_length=1, max_length=300)


class ParametrosQREntrada(BaseModel):
    minutos_antes: int = Field(ge=0, le=1440)
    minutos_despues: int = Field(ge=0, le=1440)


class ParametrosCruceEntrada(BaseModel):
    tolerancia_minutos: int = Field(ge=0, le=240)


class RegistroQREntrada(BaseModel):
    # Sin señal no hay pase: va la clave del minuto que traía el QR y la hora en que se cargó.
    pase: str = Field(default="", max_length=80)
    clave: str = Field(default="", max_length=40)
    legajo: str = Field(min_length=1, max_length=20)
    dni: str = Field(min_length=1, max_length=20)
    hora_dispositivo: str | None = Field(default=None, max_length=40)


URL_PUBLICA_GESTION = "https://juviar-enav.com.ar"
# Ver el cruce con el reloj (horarios de fichada de cada persona): RRHH, HyS y Superadmin.
PERMISO_CRUCE_RELOJ = "capacitacion.cruce_reloj.leer"


def _url_asistencia(url_publica: str, codigo: str, clave: str) -> str:
    return f"{url_publica.rstrip('/')}/asistencia/?c={codigo}&t={clave}"


def crear_router(
    configuracion,
    entorno: str = "prueba",
    ruta_base: str = "datos/modulos.sqlite3",
    padron: PadronPersonal | None = None,
    lector: LectorPlanillas | None = None,
    correo_de: CorreoDe | None = None,
    enviar_correo: EnviarCorreo | None = enviar_correo_interno,
    url_publica: str = URL_PUBLICA_GESTION,
    reloj: FuenteMarcasReloj | None = None,
) -> APIRouter:
    exigir_identidad_configurada(entorno)
    app = APIRouter(dependencies=[Depends(exigir_permiso("capacitacion.gestionar"))])
    repo = CapacitacionSQLite(ruta_base)
    reportes = ReportesCapacitacion(repo, configuracion)
    anular = AnularAsistencia(repo)
    registrar = RegistrarAsistencia(repo, MotorFirmaSimulado())
    importaciones = ImportacionesHistoricas(repo)
    planillas = PlanillasEscaneadas(repo, repo, lector or LectorPlanillasIA())
    invitar = InvitarDictado(enviar_correo, correo_de)
    qr = AsistenciaPorQR(repo, repo.qr_codigos, repo.qr_por_dictado, repo.parametros)
    # Cruce con las fichadas del reloj (las que RRHH sube en Turnos → Fichadas del reloj).
    cruce = CruceConReloj(repo, lambda: list(repo.dictados.values()), reloj, repo.parametros)

    def padron_para(sesion) -> PadronPersonal | None:
        """El padrón de personal sólo lo ve quien tiene acceso a legajos."""
        return padron if sesion.puede("legajo.leer") else None

    def esperados(dictado: Dictado, sesion) -> list[FilaPlanilla]:
        """Quienes van impresos en la planilla: los convocados y los ya anotados en el dictado."""
        fuente = padron_para(sesion)
        # Sólo personal activo: un legajo cargado a mano no destapa datos de una ficha.
        activos = {p.legajo: p for p in fuente.buscar()} if fuente else {}
        nombres = {a.participante.legajo: a.participante.nombre_completo
                   for a in repo.asistencias_del_dictado(dictado.id)}
        filas = []
        for legajo in dict.fromkeys([*dictado.convocados, *nombres]):
            persona = activos.get(legajo)
            filas.append(FilaPlanilla(legajo, persona.nombre_completo if persona else nombres.get(legajo, ""), None))
        return filas

    def vista_planilla(p: PlanillaEscaneada, con_archivo: bool = False) -> dict:
        dictado = repo.obtener_dictado(p.dictado_id)
        tema = repo.obtener_tema(dictado.tema_id) if dictado else None
        datos = {
            "id": p.id, "dictado_id": p.dictado_id, "tema": tema.nombre if tema else "",
            "fecha_dictado": dictado.fecha.isoformat() if dictado else None,
            "nombre_archivo": p.nombre_archivo, "cargada_en": p.cargada_en.isoformat(),
            "cargada_por": p.cargada_por, "estado": p.estado, "motor": p.motor, "mensaje": p.mensaje,
            "filas": [asdict(f) for f in p.filas], "revisada_por": p.revisada_por,
            "revisada_en": p.revisada_en.isoformat() if p.revisada_en else None,
            "motivo_descarte": p.motivo_descarte, "resultado": p.resultado,
        }
        if con_archivo:
            datos["contenido_base64"] = base64.b64encode(repo.archivo_planilla(p.id) or b"").decode()
        return datos

    def vista_dictado(d: Dictado) -> dict:
        return {**asdict(d), "horario": d.horario}

    def vista_envio(envio: EnvioInvitacion | None) -> dict | None:
        return {**asdict(envio), "enviado_en": envio.enviado_en.isoformat()} if envio else None

    def invitacion(dictado: Dictado, sesion) -> dict:
        """Cuántos convocados tienen correo y el último envío. Los correos no salen de acá."""
        con, sin = invitar.destinatarios(dictado)
        nombres = {f.legajo: f.nombre_completo for f in esperados(dictado, sesion)}
        return {
            "invitados": len(dictado.convocados), "con_correo": len(con),
            "sin_correo": [{"legajo": lg, "nombre_completo": nombres.get(lg, "")} for lg in sin],
            "correos_conectados": correo_de is not None,
            "ultimo_envio": vista_envio(repo.ultima_invitacion(dictado.id)),
        }

    def enviar_invitacion(dictado: Dictado, sesion) -> dict:
        tema = repo.obtener_tema(dictado.tema_id)
        # El nombre va sólo en el saludo del correo que recibe la propia persona.
        nombres = {p.legajo: p.nombre_completo for p in padron.buscar()} if padron else {}
        envio = invitar.ejecutar(tema, dictado, nombres, sesion.actor)
        repo.guardar_invitacion(envio)
        return vista_envio(envio)

    @app.get("/temas")
    def temas():
        return [
            {**asdict(t), "dictados": [vista_dictado(d) for d in repo.dictados_del_tema(t.id)]}
            for t in repo.temas.values()
        ]

    @app.post("/temas", status_code=201)
    def crear_tema(entrada: TemaEntrada):
        tema = Tema(str(uuid4()), entrada.nombre, entrada.horas, entrada.periodicidad_meses)
        repo.guardar_tema(tema)
        return tema

    @app.post("/dictados", status_code=201)
    def crear_dictado(entrada: DictadoEntrada, sesion: SesionActual):
        try:
            dictado = Dictado(
                str(uuid4()),
                entrada.tema_id,
                entrada.fecha,
                entrada.instructor,
                entrada.duracion_horas,
                entrada.convocatoria_tipo,
                entrada.convocatoria_detalle,
                tuple(dict.fromkeys(entrada.convocados)),
                entrada.hora_desde,
                entrada.hora_hasta,
            )
            repo.guardar_dictado(dictado)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        # La invitación sale sola al crear el dictado; si el correo falla, el dictado igual queda.
        envio = enviar_invitacion(dictado, sesion) if dictado.convocados else None
        return {**vista_dictado(dictado), "invitacion": envio}

    @app.get("/dictados/{dictado_id}/invitacion")
    def ver_invitacion(dictado_id: str, sesion: SesionActual):
        dictado = repo.obtener_dictado(dictado_id)
        if dictado is None:
            raise HTTPException(404, "Dictado inexistente")
        return invitacion(dictado, sesion)

    @app.post("/dictados/{dictado_id}/invitacion")
    def reenviar_invitacion(dictado_id: str, sesion: SesionActual):
        dictado = repo.obtener_dictado(dictado_id)
        if dictado is None:
            raise HTTPException(404, "Dictado inexistente")
        if not dictado.convocados:
            raise HTTPException(400, "El dictado no tiene convocados: no hay a quién invitar.")
        enviar_invitacion(dictado, sesion)
        return invitacion(dictado, sesion)

    @app.get("/dictados/{dictado_id}/asistencias")
    def asistencias(dictado_id: str):
        return [
            {
                **asdict(a),
                "anulada": anulacion is not None,
                "anulacion": asdict(anulacion) if anulacion else None,
            }
            for a, anulacion in repo.asistencias_del_dictado_con_anuladas(dictado_id)
        ]

    @app.post("/dictados/{dictado_id}/asistencias", status_code=201)
    async def tomar_asistencia(dictado_id: str, entrada: AsistenciaEntrada, envio: EnvioCelular):
        if repo.obtener_dictado(dictado_id) is None:
            raise HTTPException(404, "Dictado inexistente")
        metodo = MetodoFirmaElectronica(entrada.metodo_firma) if entrada.metodo_firma else None

        async def hacer():
            try:
                return await registrar.ejecutar(
                    dictado_id,
                    Participante(entrada.legajo, entrada.nombre_completo, entrada.supervisor),
                    entrada.presente,
                    metodo,
                    entrada.evidencia_firma.encode() if entrada.evidencia_firma else None,
                    momento=envio.momento,
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc

        # Firmada en el celular sin señal: un reintento no la registra dos veces y queda la hora real.
        return await envio.registrar_async(hacer)

    @app.post("/dictados/{dictado_id}/asistencias/{legajo}/anular")
    def anular_registro(
        dictado_id: str, legajo: str, entrada: AnulacionEntrada, sesion: SesionActual
    ):
        try:
            return anular.ejecutar(dictado_id, legajo, entrada.motivo, sesion.actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/dictados/{dictado_id}/convocados")
    def convocados(dictado_id: str, sesion: SesionActual):
        """La misma lista que la planilla impresa, para tomar la firma en el celular."""
        dictado = repo.obtener_dictado(dictado_id)
        if dictado is None:
            raise HTTPException(404, "Dictado inexistente")
        return [{"legajo": f.legajo, "nombre_completo": f.nombre_completo} for f in esperados(dictado, sesion)]

    @app.get("/dictados/{dictado_id}/planilla", response_class=PlainTextResponse)
    def planilla(dictado_id: str, sesion: SesionActual, formato: str = "texto"):
        """`formato=html`: la planilla para imprimir desde Gestión, con el QR del dictado."""
        dictado = repo.obtener_dictado(dictado_id)
        if dictado is None:
            raise HTTPException(404, "Dictado inexistente")
        tema = repo.obtener_tema(dictado.tema_id)
        personas = [(f.legajo, f.nombre_completo) for f in esperados(dictado, sesion)]
        nombre_tema = tema.nombre if tema else dictado.tema_id
        if formato == "html":
            # Sin QR: el de asistencia cambia cada minuto y sólo se muestra en la pantalla de la sala.
            return HTMLResponse(planilla_html(nombre_tema, dictado.fecha, personas, dictado.horario))
        return planilla_imprimible(nombre_tema, dictado.fecha, personas, dictado.horario)

    @app.get("/dictados/{dictado_id}/qr")
    def ver_qr(dictado_id: str):
        """El QR para proyectar (cambia cada minuto; la pantalla lo vuelve a pedir sola), el dibujo y
        cuántos se anotaron con él (sin nombres)."""
        dictado = repo.obtener_dictado(dictado_id)
        if dictado is None:
            raise HTTPException(404, "Dictado inexistente")
        clave, segundos = qr.clave_rotativa(dictado)
        url = _url_asistencia(url_publica, qr.codigo_de(dictado), clave)
        registrados = sum(1 for a in repo.asistencias_del_dictado(dictado_id) if a.estado_firma == QR_CELULAR)
        return {**qr.resumen(dictado), "url": url, "svg": qr_svg(url), "registrados_qr": registrados,
                "segundos_restantes": segundos}

    @app.get("/parametros-qr")
    def ver_parametros_qr():
        return qr.vista_parametros()

    @app.put("/parametros-qr", dependencies=[Depends(exigir_permiso("parametros.gestionar"))])
    def guardar_parametros_qr(entrada: ParametrosQREntrada, sesion: SesionActual):
        try:
            return qr.guardar_parametros(entrada.minutos_antes, entrada.minutos_despues, sesion.actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    def cruzar(sesion, desde: date | None, hasta: date | None, empresa: str | None, sector: str | None,
               estado: str | None) -> dict:
        # Las fechas nunca quedan vacías: del 1.º del mes a hoy.
        hoy = datetime.now(ZONA).date()
        desde = desde or hoy.replace(day=1)
        hasta = hasta or hoy
        if estado and estado not in ESTADOS_CRUCE:
            raise HTTPException(400, "El semáforo elegido no existe.")
        try:
            # La empresa de cada asistente sale siempre del padrón (para no cruzar con fichadas de la
            # otra empresa); sin acceso a legajos no se muestra ni se filtra por empresa o sector.
            return cruce.cruzar(desde, hasta, padron, empresa=empresa or None, sector=sector or None,
                                estado=estado or None, mostrar_persona=padron is None or sesion.puede("legajo.leer"))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/cruce-reloj", dependencies=[Depends(exigir_permiso(PERMISO_CRUCE_RELOJ))])
    def cruce_reloj(sesion: SesionActual, desde: date | None = None, hasta: date | None = None,
                    empresa: str | None = None, sector: str | None = None, estado: str | None = None):
        """Quién figura presente en cada dictado del período y si el reloj lo muestra en planta."""
        return cruzar(sesion, desde, hasta, empresa, sector, estado)

    @app.get("/cruce-reloj/excel", dependencies=[Depends(exigir_permiso(PERMISO_CRUCE_RELOJ))])
    def cruce_reloj_excel(sesion: SesionActual, desde: date | None = None, hasta: date | None = None,
                          empresa: str | None = None, sector: str | None = None, estado: str | None = None):
        datos = cruzar(sesion, desde, hasta, empresa, sector, estado)
        return Response(cruce_xlsx(datos, sesion.actor),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="cruce-reloj-{datos["desde"]}-'
                                                        f'{datos["hasta"]}.xlsx"'})

    @app.get("/cruce-reloj/csv", dependencies=[Depends(exigir_permiso(PERMISO_CRUCE_RELOJ))])
    def cruce_reloj_csv(sesion: SesionActual, desde: date | None = None, hasta: date | None = None,
                        empresa: str | None = None, sector: str | None = None, estado: str | None = None):
        datos = cruzar(sesion, desde, hasta, empresa, sector, estado)
        return Response(cruce_csv(datos), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="cruce-reloj-{datos["desde"]}-'
                                                        f'{datos["hasta"]}.csv"'})

    @app.get("/parametros-cruce-reloj")
    def ver_parametros_cruce():
        return cruce.vista_parametros()

    @app.put("/parametros-cruce-reloj", dependencies=[Depends(exigir_permiso("parametros.gestionar"))])
    def guardar_parametros_cruce(entrada: ParametrosCruceEntrada, sesion: SesionActual):
        try:
            return cruce.guardar_parametros(entrada.tolerancia_minutos, sesion.actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/planillas-escaneadas/ia-externa")
    def ia_externa(nombre: str):
        return {"usaria_ia_externa": usaria_ia_externa(nombre)}

    @app.post("/dictados/{dictado_id}/planillas-escaneadas", status_code=201)
    def cargar_planilla(dictado_id: str, entrada: PlanillaEntrada, sesion: SesionActual):
        dictado = repo.obtener_dictado(dictado_id)
        if dictado is None:
            raise HTTPException(404, "Dictado inexistente")
        try:
            contenido = base64.b64decode(entrada.contenido_base64, validate=True)
            return vista_planilla(planillas.cargar(dictado_id, entrada.nombre, contenido, sesion.actor,
                                                   esperados(dictado, sesion)))
        except (ValueError, base64.binascii.Error) as exc:
            raise HTTPException(400, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.get("/planillas-escaneadas")
    def listar_planillas(estado: str | None = None):
        return [vista_planilla(p) for p in repo.listar_planillas() if not estado or p.estado == estado]

    @app.get("/planillas-escaneadas/{planilla_id}")
    def ver_planilla(planilla_id: str):
        planilla = repo.obtener_planilla(planilla_id)
        if planilla is None:
            raise HTTPException(404, "No existe la planilla")
        return vista_planilla(planilla, con_archivo=True)

    @app.post("/planillas-escaneadas/{planilla_id}/aprobar")
    def aprobar_planilla(planilla_id: str, entrada: AprobacionEntrada, sesion: SesionActual):
        filas = [FilaPlanilla(f.legajo, f.nombre_completo, f.presente) for f in entrada.filas]
        try:
            return vista_planilla(planillas.aprobar(planilla_id, filas, sesion.actor))
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/planillas-escaneadas/{planilla_id}/descartar")
    def descartar_planilla(planilla_id: str, entrada: DescarteEntrada, sesion: SesionActual):
        try:
            return vista_planilla(planillas.descartar(planilla_id, entrada.motivo, sesion.actor))
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/reportes")
    def reporte(tema_id: str | None = None, legajo: str | None = None, anio: int | None = None):
        return {
            "tema": reportes.resumen_tema(tema_id) if tema_id else None,
            "porcentaje_persona": reportes.porcentaje_persona(legajo) if legajo else None,
            "horas_persona": reportes.horas_por_persona(legajo, anio) if legajo and anio else None,
            "supervisores_baja_asistencia": reportes.alertas_supervisores(),
            "recapacitaciones": reportes.recapacitaciones(),
            "configuracion": configuracion.estado,
            "fecha_corte": datetime.now(UTC).date().isoformat(),
        }

    @app.get("/informe-anual")
    def informe_anual(sesion: SesionActual, anio: int, empresa: str | None = None, sector: str | None = None):
        if not 2000 <= anio <= 2100:
            raise HTTPException(400, "El año no es válido.")
        return {
            **reportes.informe_anual(anio, padron_para(sesion), empresa or None, sector or None),
            "padron_sin_permiso": padron is not None and not sesion.puede("legajo.leer"),
        }

    @app.post("/historico/importaciones")
    def previsualizar_historico(entrada: ImportacionEntrada):
        try:
            return importaciones.previsualizar(
                base64.b64decode(entrada.contenido_base64, validate=True)
            )
        except (ValueError, base64.binascii.Error) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/historico/importaciones/{identificador}/aplicar")
    def aplicar_historico(identificador: str):
        try:
            return importaciones.aplicar(identificador)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    return app


def crear_router_asistencia_qr(
    ruta_base: str = "datos/modulos.sqlite3",
    obtener_persona: ObtenerPersona | None = None,
    servicio: AsistenciaPorQR | None = None,
) -> APIRouter:
    """Página pública del QR (sin sesión): sólo dice el tema y si se registró; nunca datos de nadie."""
    app = APIRouter(tags=["asistencia por QR"])
    if servicio is None:
        repo = CapacitacionSQLite(ruta_base)
        servicio = AsistenciaPorQR(repo, repo.qr_codigos, repo.qr_por_dictado, repo.parametros, obtener_persona)
    estados = {"codigo": 404, "vencido": 410, "todavia_no": 409, "cerrada": 409, "anulada": 409,
               "datos": 400, "demasiados": 429}

    def origen_de(request: Request) -> str:
        # Como en el ingreso y /subir: uvicorn sólo acepta X-Forwarded-For de Caddy (FORWARDED_ALLOW_IPS).
        return request.client.host if request.client else ""

    @app.get("/{codigo}")
    def ver(codigo: str, request: Request, t: str = ""):
        try:
            return servicio.abrir(codigo, t, origen_de(request))
        except ErrorQR as exc:
            raise HTTPException(estados.get(exc.motivo, 400), str(exc)) from exc

    @app.post("/{codigo}")
    def registrar(codigo: str, entrada: RegistroQREntrada, request: Request, envio: EnvioPublico):
        def hacer():
            try:
                servicio.registrar(codigo, entrada.pase, entrada.legajo, entrada.dni, entrada.hora_dispositivo,
                                   origen_de(request), clave=entrada.clave, dias_sin_senal=dias_pendientes())
            except ErrorQR as exc:
                raise HTTPException(estados.get(exc.motivo, 400), str(exc)) from exc
            return {"registrado": True, "mensaje": "Registrado ✓"}

        return envio.registrar(hacer)

    return app


def crear_app(
    configuracion,
    entorno: str = "prueba",
    ruta_base: str = "datos/modulos.sqlite3",
    padron: PadronPersonal | None = None,
    lector: LectorPlanillas | None = None,
    correo_de: CorreoDe | None = None,
    enviar_correo: EnviarCorreo | None = enviar_correo_interno,
    url_publica: str = URL_PUBLICA_GESTION,
    reloj: FuenteMarcasReloj | None = None,
) -> FastAPI:
    app = FastAPI(title="Capacitaciones")
    app.include_router(crear_router(configuracion, entorno, ruta_base, padron, lector, correo_de, enviar_correo,
                                    url_publica, reloj))
    return app
