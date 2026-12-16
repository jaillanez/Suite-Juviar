from __future__ import annotations

import hmac
import logging
import os
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path as Ruta
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, Response
from modulos.fila.cupo import SinCupo
from modulos.fila.patente import PatenteInvalida, lecturas_posibles

from . import lector_patente
from .guardias import ClaveInvalida, Sesion
from .modelos import (
    Accion,
    AltaGuardia,
    AltaPublica,
    CambioClave,
    ClavePorEnlace,
    CodigoCartelera,
    Confirmacion,
    IngresoGuardia,
    PedidoTurno,
)
from .repositorio import ZONA_OPERATIVA, RepositorioFila, RepositorioPublico
from .web import (
    MANIFEST,
    SERVICE_WORKER,
    cartelera,
    clave_por_enlace,
    guardia,
    pagina,
    pantalla,
    porton,
    ticket,
)

log = logging.getLogger("fila.web")
SEGUNDOS_CACHE_VARIEDADES = 900
_cache_variedades: tuple[float, list[str]] | None = None


@lru_cache
def repo_guardia() -> RepositorioFila:
    dsn = os.environ.get("FILA_DSN_GUARDIA", "").strip()
    if not dsn:
        raise RuntimeError("Falta FILA_DSN_GUARDIA")
    return RepositorioFila(dsn)


@lru_cache
def repo_publico() -> RepositorioPublico:
    dsn = os.environ.get("FILA_DSN_PUBLICO", "").strip()
    if not dsn:
        raise RuntimeError("Falta FILA_DSN_PUBLICO")
    return RepositorioPublico(dsn)


@lru_cache
def repo_turnos() -> RepositorioFila:
    dsn = os.environ.get("FILA_DSN_TURNOS", "").strip()
    if not dsn:
        raise RuntimeError("Falta FILA_DSN_TURNOS")
    return RepositorioFila(dsn)


def variedades_sugeridas() -> list[str]:
    """Sugerencias para el portón desde las descargas reales.

    fila_publico no lee consulta.descarga_publica; quien sí puede es fila_worker
    (022), cuyo DSN ya está en el mismo fila.env. Se consulta poco (caché) y, si
    falla o falta el DSN, el formulario queda con texto libre sin sugerencias.
    """
    global _cache_variedades
    if _cache_variedades is not None:
        momento, lista = _cache_variedades
        if time.monotonic() - momento < SEGUNDOS_CACHE_VARIEDADES:
            return lista
    dsn = os.environ.get("FILA_DSN_WORKER", "").strip()
    ahora = time.monotonic()
    lista = []
    if dsn:
        try:
            lista = RepositorioFila(dsn).variedades_sugeridas()
        except psycopg.Error:
            log.warning("no se pudieron leer las variedades sugeridas", exc_info=True)
            ahora -= SEGUNDOS_CACHE_VARIEDADES - 60  # reintenta en un minuto
    _cache_variedades = (ahora, lista)
    return lista


def _token_valido(recibido: str | None, variable: str) -> bool:
    esperado = os.environ.get(variable, "")
    return (
        len(esperado) >= 32
        and recibido is not None
        and hmac.compare_digest(recibido, esperado)
    )


def autenticar_guardia(x_guardia_token: str | None = Header(default=None)) -> Sesion:
    """Sesión de la consola. Con la clave provisoria sin cambiar no sirve para nada más."""
    sesion = autenticar_guardia_para_cambio(x_guardia_token)
    if sesion.debe_cambiar_clave:
        raise HTTPException(403, "Primero elegí tu clave nueva.")
    return sesion


def autenticar_guardia_para_cambio(x_guardia_token: str | None = Header(default=None)) -> Sesion:
    if _token_valido(x_guardia_token, "FILA_GUARDIA_TOKEN"):
        return Sesion("tablet-transicion", "*", datetime.now(UTC) + timedelta(hours=12))
    if not x_guardia_token:
        raise HTTPException(403, "credencial de guardia inválida")
    if not os.environ.get("FILA_DSN_GUARDIA", "").strip():
        raise HTTPException(403, "credencial de guardia inválida")
    sesion = repo_guardia().sesion_guardia(x_guardia_token or "")
    if not sesion:
        raise HTTPException(403, "credencial de guardia inválida")
    return sesion


app = FastAPI(
    title="Fila de camiones Juviar",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
GuardiaRepoDep = Annotated[RepositorioFila, Depends(repo_guardia)]
PublicoRepoDep = Annotated[RepositorioPublico, Depends(repo_publico)]
TurnosRepoDep = Annotated[RepositorioFila, Depends(repo_turnos)]
Guardia = Annotated[Sesion, Depends(autenticar_guardia)]
GuardiaCambiandoClave = Annotated[Sesion, Depends(autenticar_guardia_para_cambio)]


# Las páginas meten la sede y el ticket dentro del HTML y del JavaScript: sólo se aceptan
# con forma de nombre de sede o de ticket, así una dirección armada no puede inyectar código.
SedeEnRuta = Annotated[str, Path(pattern=r"^[a-z0-9][a-z0-9-]{1,29}$")]
TicketEnRuta = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{20,200}$")]


@app.get("/health")
def health() -> dict[str, str]:
    return {"estado": "ok"}


@app.get("/r/{sede}", response_class=HTMLResponse)
def pagina_porton(sede: SedeEnRuta) -> str:
    return porton(sede, variedades_sugeridas())


def qr_del_ticket(direccion: str) -> str:
    """El QR (SVG) con la dirección del ticket, para que la guardia lo lea con la tablet. Sin la
    librería instalada, la página sale igual sin el QR."""
    try:
        import segno
    except ImportError:
        return ""
    svg = segno.make(direccion, error="m").svg_inline(scale=6, border=2, dark="#17221c", omitsize=True)
    return svg if svg.startswith("<svg") else ""


@app.get("/t/{token}", response_class=HTMLResponse)
def pagina_ticket(token: TicketEnRuta, request: Request) -> str:
    # Detrás del proxy la app ve http: el QR lleva la dirección pública (https).
    esquema = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    anfitrion = request.headers.get("host", request.url.netloc)
    if esquema not in {"http", "https"} or not re.fullmatch(r"[A-Za-z0-9.:-]{1,253}", anfitrion):
        esquema, anfitrion = request.url.scheme, request.url.netloc
    return ticket(token, qr_del_ticket(f"{esquema}://{anfitrion}/t/{token}"))


# Va antes que /guardia/{sede}: «clave» también tendría forma de nombre de sede.
@app.get("/guardia/clave", response_class=HTMLResponse)
def pagina_clave_por_enlace() -> HTMLResponse:
    """Elegir la clave con el enlace que llegó por WhatsApp. El código no se mira acá: lo lee la
    página (de la dirección) y lo manda sólo junto con la clave nueva."""
    return HTMLResponse(clave_por_enlace(), headers={
        "Referrer-Policy": "no-referrer", "Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


@app.get("/guardia/{sede}", response_class=HTMLResponse)
def pagina_guardia(sede: SedeEnRuta) -> str:
    return guardia(sede, variedades_sugeridas())


@app.get("/pantalla/{sede}", response_class=HTMLResponse)
def pagina_pantalla(sede: SedeEnRuta) -> str:
    return pantalla(sede)


@app.get("/turnos", response_class=HTMLResponse)
def pagina_turnos() -> str:
    return pagina(
        "Turnos de cosecha",
        """<main><p class="muted">Productores</p><h1>Pedí un turno</h1>
        <div class="panel"><p>Este enlace se abre desde WhatsApp y vence en 10 minutos.</p>
        <p class="muted">La bodega debe definir primero la capacidad de cada sede.</p></div></main>""",
    )


@app.get("/fila-manifest.json")
def manifest() -> Response:
    return Response(MANIFEST, media_type="application/manifest+json")


ZXING = Ruta(__file__).parent / "estatico" / "zxing-library-0.23.0.min.js"


@app.get("/fila-qr.js")
def lector_qr() -> Response:
    """ZXing (Apache 2.0, ver estatico/ZXING-LICENSE) para leer el QR del ticket en tablets cuyo
    navegador no trae lector propio. Se sirve desde acá: sin depender de otro sitio."""
    return Response(ZXING.read_bytes(), media_type="application/javascript",
                    headers={"Cache-Control": "public, max-age=604800"})


@app.get("/fila-sw.js")
def service_worker() -> Response:
    return Response(SERVICE_WORKER, media_type="application/javascript")


@app.get("/api/publico/vehiculos/{patente}")
def vehiculo(patente: str, request: Request, repositorio: PublicoRepoDep):
    ip = request.client.host if request.client else "desconocida"
    try:
        dato = repositorio.autocompletar(patente, ip)
    except PatenteInvalida as exc:
        raise HTTPException(422, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(429, str(exc)) from exc
    if not dato:
        raise HTTPException(404, "camión no conocido")
    return dato


@app.post("/api/publico/viajes", status_code=201)
def alta_publica(
    alta: AltaPublica,
    request: Request,
    repositorio: PublicoRepoDep,
):
    ip = request.client.host if request.client else "desconocida"
    try:
        return repositorio.alta_publica(**alta.model_dump(), ip=ip)
    except PatenteInvalida as exc:
        raise HTTPException(422, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(429, str(exc)) from exc
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(409, "esa patente ya tiene un viaje activo") from exc


@app.get("/api/publico/tickets/{token}")
def estado_ticket(token: str, repositorio: PublicoRepoDep):
    dato = repositorio.ticket(token)
    if not dato:
        raise HTTPException(404, "ticket inexistente")
    return dato


@app.get("/api/guardia/{sede}")
def tablero_guardia(
    sede: str,
    sesion: Guardia,
    repositorio: GuardiaRepoDep,
):
    if not sesion.puede_operar(sede):
        raise HTTPException(403, "la sesión no corresponde a esta sede")
    return {**repositorio.tablero(sede), "lector_patente": lector_activo(repositorio, sede)}


@app.post("/api/guardia/ingreso")
def ingreso_guardia(datos: IngresoGuardia, request: Request, repositorio: GuardiaRepoDep):
    try:
        return repositorio.ingresar_guardia(
            datos.usuario, datos.clave, request.client.host if request.client else "desconocida"
        )
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


class LimitePorOrigen:
    """Pocos intentos por equipo en la página pública del enlace: el código no se puede adivinar,
    pero tampoco se deja probar sin freno."""

    def __init__(self, maximo: int, ventana_s: float) -> None:
        self.maximo, self.ventana_s = maximo, ventana_s
        self._intentos: dict[str, list[float]] = {}
        self._bloqueo = threading.Lock()

    def permitir(self, origen: str) -> bool:
        ahora = time.monotonic()
        with self._bloqueo:
            if len(self._intentos) > 5000:
                self._intentos = {k: v for k, v in self._intentos.items() if ahora - v[-1] < self.ventana_s}
            recientes = [t for t in self._intentos.get(origen, []) if ahora - t < self.ventana_s]
            if len(recientes) >= self.maximo:
                self._intentos[origen] = recientes
                return False
            self._intentos[origen] = [*recientes, ahora]
            return True


limite_enlace_clave = LimitePorOrigen(10, 15 * 60)
ENLACE_QUE_NO_SIRVE = "El enlace ya se usó o venció. Pedile uno nuevo al encargado."


@app.post("/api/guardia/clave-por-enlace")
def clave_con_enlace(datos: ClavePorEnlace, request: Request, repositorio: GuardiaRepoDep):
    if not limite_enlace_clave.permitir(request.client.host if request.client else "desconocida"):
        raise HTTPException(429, "Demasiados intentos desde este equipo. Esperá 15 minutos y probá de nuevo.")
    try:
        resultado = repositorio.canjear_enlace_clave(datos.token, datos.nueva)
    except ClaveInvalida as exc:
        raise HTTPException(422, "La clave tiene que tener al menos 6 letras o números.") from exc
    if resultado is None:
        raise HTTPException(410, ENLACE_QUE_NO_SIRVE)
    return resultado


# --- Cartelera del personal (infra/056): enlace personal de cada aviso ------------------------

limite_cartelera = LimitePorOrigen(60, 15 * 60)
ENLACE_CARTELERA_NO_SIRVE = "Este enlace ya no sirve: el aviso no está vigente o te mandaron uno más nuevo."
CABECERAS_PRIVADAS = {"Referrer-Policy": "no-referrer", "Cache-Control": "no-store", "X-Robots-Tag": "noindex"}


@app.get("/cartelera", response_class=HTMLResponse)
def pagina_cartelera() -> HTMLResponse:
    """El aviso completo con su adjunto y «Ya lo leí». El código no se mira acá: lo lee la página."""
    return HTMLResponse(cartelera(), headers=CABECERAS_PRIVADAS)


def _cartelera_permitida(request: Request) -> None:
    if not limite_cartelera.permitir(request.client.host if request.client else "desconocida"):
        raise HTTPException(429, "Demasiados intentos desde este equipo. Esperá 15 minutos y probá de nuevo.")


@app.post("/api/cartelera/aviso")
def aviso_cartelera(datos: CodigoCartelera, request: Request, repositorio: PublicoRepoDep):
    _cartelera_permitida(request)
    aviso = repositorio.cartelera_ver(datos.token)
    if aviso is None:
        raise HTTPException(410, ENLACE_CARTELERA_NO_SIRVE)
    return JSONResponse(jsonable_encoder(aviso), headers=CABECERAS_PRIVADAS)


@app.post("/api/cartelera/adjunto")
def adjunto_cartelera(datos: CodigoCartelera, request: Request, repositorio: PublicoRepoDep):
    _cartelera_permitida(request)
    adjunto = repositorio.cartelera_adjunto(datos.token)
    if adjunto is None:
        raise HTTPException(410, ENLACE_CARTELERA_NO_SIRVE)
    # Sólo PDF o imágenes (lo valida la base al publicar); nunca se interpreta como otra cosa.
    return Response(bytes(adjunto["contenido"]), media_type=adjunto["tipo"], headers={
        **CABECERAS_PRIVADAS, "X-Content-Type-Options": "nosniff", "Content-Disposition": "inline",
        "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox"})


@app.post("/api/cartelera/leido")
def leido_cartelera(datos: CodigoCartelera, request: Request, repositorio: PublicoRepoDep):
    _cartelera_permitida(request)
    leido_en = repositorio.cartelera_confirmar(datos.token)
    if leido_en is None:
        raise HTTPException(410, ENLACE_CARTELERA_NO_SIRVE)
    return {"leido_en": leido_en}


@app.post("/api/guardia/cambiar-clave", status_code=204)
def cambiar_clave(datos: CambioClave, sesion: GuardiaCambiandoClave, repositorio: GuardiaRepoDep):
    if sesion.sede == "*":
        raise HTTPException(409, "la clave compartida no se puede cambiar aquí")
    try:
        repositorio.cambiar_clave(sesion.usuario, datos.actual, datos.nueva)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


@app.get("/api/guardia/{sede}/productores")
def productores(sede: str, q: str, sesion: Guardia, repositorio: GuardiaRepoDep):
    if not sesion.puede_operar(sede):
        raise HTTPException(403, "la sesión no corresponde a esta sede")
    return repositorio.buscar_productores(q)


@app.get("/api/guardia/{sede}/productores-copia")
def copia_productores(sede: str, sesion: Guardia, repositorio: GuardiaRepoDep):
    if not sesion.puede_operar(sede):
        raise HTTPException(403, "la sesión no corresponde a esta sede")
    return repositorio.copia_productores()


@app.post("/api/guardia/viajes/{viaje_id}/confirmar")
def confirmar(
    viaje_id: int,
    datos: Confirmacion,
    sesion: Guardia,
    repositorio: GuardiaRepoDep,
):
    if sesion.sede != "*":
        sede = repositorio.sede_viaje(viaje_id)
        if not sede or not sesion.puede_operar(sede):
            raise HTTPException(403, "la sesión no corresponde a esta sede")
    try:
        return repositorio.confirmar(
            viaje_id,
            actor=sesion.actor,
            cambiar_variedad="variedad" in datos.model_fields_set,
            **datos.model_dump(),
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/guardia/viajes/directo")
def alta_directa(
    datos: AltaGuardia,
    sesion: Guardia,
    repositorio: GuardiaRepoDep,
):
    try:
        if not sesion.puede_operar(datos.sede):
            raise HTTPException(403, "la sesión no corresponde a esta sede")
        return repositorio.alta_directa(datos.model_dump(), sesion.actor)
    except (ValueError, psycopg.errors.UniqueViolation) as exc:
        raise HTTPException(409, str(exc)) from exc


FOTO_MAXIMA = 3_000_000
FOTO_MINIMA = 1_000


def tipo_de_imagen(contenido: bytes) -> str | None:
    """Reconoce la foto por sus primeros bytes, no por lo que dice el pedido."""
    if contenido.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if contenido[:4] == b"RIFF" and contenido[8:12] == b"WEBP":
        return "image/webp"
    return None


async def _foto_del_pedido(request: Request) -> tuple[bytes, str]:
    """La foto que manda la tablet: con tope de tamaño y reconocida por sus primeros bytes."""
    largo = request.headers.get("content-length")
    if largo and largo.isdigit() and int(largo) > FOTO_MAXIMA:
        raise HTTPException(413, "la foto es demasiado grande")
    contenido = b""
    async for parte in request.stream():
        contenido += parte
        if len(contenido) > FOTO_MAXIMA:
            raise HTTPException(413, "la foto es demasiado grande")
    tipo = tipo_de_imagen(contenido)
    if len(contenido) < FOTO_MINIMA or not tipo:
        raise HTTPException(422, "no llegó una foto válida")
    return contenido, tipo


@app.post("/api/guardia/viajes/{viaje_id}/foto", status_code=204)
async def foto_patente(viaje_id: int, request: Request, sesion: Guardia, repositorio: GuardiaRepoDep):
    sede = repositorio.sede_viaje(viaje_id)
    if not sede:
        raise HTTPException(404, "viaje inexistente")
    if not sesion.puede_operar(sede):
        raise HTTPException(403, "la sesión no corresponde a esta sede")
    contenido, tipo = await _foto_del_pedido(request)
    try:
        repositorio.guardar_foto(viaje_id, contenido, tipo, sesion.actor)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


# --- Leer la patente con la cámara (lector_patente.py, infra/060) ----------------------------

# Cada lectura es un envío a DeepSeek: tope por guardia para que un error de la tablet (o alguien
# con la sesión) no mande fotos sin freno.
limite_lectura_patente = LimitePorOrigen(20, 10 * 60)
SEGUNDOS_CACHE_LECTOR = 60
_cache_lector: dict[str, tuple[float, bool]] = {}


def sedes_fila() -> frozenset[str]:
    """Las bodegas con fila (las mismas que Gestión, SJ_FILA_SEDES)."""
    valor = os.environ.get("FILA_SEDES") or os.environ.get("SJ_FILA_SEDES") or "chimbas,lavalle,media-agua"
    return frozenset(s.strip() for s in valor.split(",") if s.strip())


def quien_lee(sesion: Sesion, request: Request) -> str:
    """A quién se le cuenta el tope de lecturas: el guardia (en cualquier bodega). Con la clave
    compartida de transición no hay usuario: se cuenta por equipo."""
    if sesion.sede == "*":
        return "ip:" + (request.client.host if request.client else "desconocida")
    return "guardia:" + sesion.usuario


def lector_activo(repositorio: RepositorioFila, sede: str) -> bool:
    """Si la consola muestra «Leer patente»: hay clave de DeepSeek y la bodega no lo apagó.
    Se mira poco (la consola pide el tablero cada 10 segundos)."""
    if not lector_patente.disponible() or sede not in sedes_fila():
        return False
    guardado = _cache_lector.get(sede)
    if guardado and time.monotonic() - guardado[0] < SEGUNDOS_CACHE_LECTOR:
        return guardado[1]
    try:
        activo = bool(repositorio.parametros_lector_patente(sede)["activo"])
    except psycopg.Error:
        log.warning("no se pudieron leer los parámetros de la lectura de patente", exc_info=True)
        return False
    if len(_cache_lector) > 50:  # sólo hay unas pocas sedes; por las dudas nunca crece
        _cache_lector.clear()
    _cache_lector[sede] = (time.monotonic(), activo)
    return activo


@app.post("/api/guardia/{sede}/leer-patente")
async def leer_patente(sede: SedeEnRuta, request: Request, sesion: Guardia, repositorio: GuardiaRepoDep):
    """Lee la patente de la foto y la compara con los camiones de hoy. No da entrada a nadie: la
    consola le propone el camión al guardia y él confirma con los botones de siempre."""
    if sede not in sedes_fila():
        raise HTTPException(404, "bodega inexistente")
    if not sesion.puede_operar(sede):
        raise HTTPException(403, "la sesión no corresponde a esta sede")
    if not lector_patente.disponible():
        raise HTTPException(503, "La lectura de patentes no está configurada. Leé el QR o buscá el camión en la lista.")
    parametros = await run_in_threadpool(repositorio.parametros_lector_patente, sede)
    if not parametros["activo"]:
        raise HTTPException(409, "La lectura de patentes está apagada en esta bodega. Se prende en Gestión → Parámetros.")
    if not limite_lectura_patente.permitir(quien_lee(sesion, request)):
        raise HTTPException(429, "Se leyeron muchas patentes seguidas. Esperá unos minutos o buscá el camión en la lista.")
    contenido, tipo = await _foto_del_pedido(request)
    try:
        lectura = await run_in_threadpool(lector_patente.leer, contenido, tipo)
    except lector_patente.LecturaFallida as exc:
        raise HTTPException(502, "No se pudo leer la patente. Probá de nuevo, leé el QR o buscá el camión en la lista.") from exc
    finally:
        del contenido  # la foto no se guarda: se descarta apenas vuelve la lectura
    hoy = datetime.now(UTC).astimezone(ZONA_OPERATIVA).date()
    lecturas = lecturas_posibles(lectura.patente, lectura.alternativas)
    conocidas = await run_in_threadpool(repositorio.conocidas_para_patente, sede, hoy, lecturas)
    salida = await run_in_threadpool(lector_patente.resultado, lectura, conocidas, parametros)
    await run_in_threadpool(repositorio.anotar_lectura_patente, sede, sesion.actor, {
        "motor": "deepseek", "leida": salida["leida"], "confianza": salida["confianza"],
        "propuesta": (salida["propuesta"] or {}).get("patente"), "candidatos": len(salida["candidatos"]),
    })
    return salida


@app.post("/api/guardia/{sede}/organica/{accion}")
def sesion_organica(sede: str, accion: str, sesion: Guardia, repositorio: GuardiaRepoDep):
    """Abrir o cerrar la sesión del día, o cerrar la cosecha orgánica de la temporada (infra/051)."""
    if accion not in {"abrir", "cerrar", "cerrar-cosecha"}:
        raise HTTPException(404)
    if not sesion.puede_operar(sede):
        raise HTTPException(403, "la sesión no corresponde a esta sede")
    try:
        if accion == "cerrar-cosecha":
            return repositorio.cerrar_cosecha_organica(sede, sesion.actor)
        return repositorio.sesion_organica(sede, accion == "abrir", sesion.actor)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


RemitoEnRuta = Annotated[str, Path(pattern=r"^[0-9a-f-]{36}$")]


@app.post("/api/guardia/{sede}/remitos/{remito_id}/salida")
def salida_remito(sede: str, remito_id: RemitoEnRuta, sesion: Guardia, repositorio: GuardiaRepoDep):
    if not sesion.puede_operar(sede):
        raise HTTPException(403, "la sesión no corresponde a esta sede")
    try:
        return repositorio.salida_remito(remito_id, sede, sesion.actor)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/guardia/{sede}/micro/{recorrido_id}/llego")
def llego_micro(sede: str, recorrido_id: Annotated[int, Path(ge=1)], sesion: Guardia,
                repositorio: GuardiaRepoDep):
    """«Llegó el micro»: el bot avisa al personal de ese recorrido (infra/042)."""
    if not sesion.puede_operar(sede):
        raise HTTPException(403, "la sesión no corresponde a esta sede")
    try:
        return repositorio.avisar_micro(recorrido_id, sede, sesion.actor)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/guardia/viajes/{viaje_id}/{accion}")
def accionar(
    viaje_id: int,
    accion: str,
    datos: Accion,
    sesion: Guardia,
    repositorio: GuardiaRepoDep,
):
    if accion not in {"llamar", "paso", "no_vino", "rechazar", "cancelar"}:
        raise HTTPException(404)
    if sesion.sede != "*":
        sede = repositorio.sede_viaje(viaje_id)
        if not sede or not sesion.puede_operar(sede):
            raise HTTPException(403, "la sesión no corresponde a esta sede")
    try:
        return repositorio.accionar(
            viaje_id, accion, actor=sesion.actor, **datos.model_dump()
        )
    except (ValueError, LookupError) as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/pantalla/{sede}")
def datos_pantalla(
    sede: str,
    repositorio: GuardiaRepoDep,
    token: str | None = None,
):
    if not _token_valido(token, "FILA_PANTALLA_TOKEN"):
        raise HTTPException(404)
    tablero = repositorio.tablero(sede)
    return {
        "llamados": [
            {k: x.get(k) for k in ("id", "numero_dia", "patente", "llamado_en", "lagar")}
            for x in tablero["llamados"]
        ]
    }


@app.post("/api/turnos", status_code=201)
def reservar_turno(
    pedido: PedidoTurno,
    repositorio: TurnosRepoDep,
    x_turnos_token: str | None = Header(default=None),
):
    if not _token_valido(x_turnos_token, "FILA_TURNOS_TOKEN"):
        raise HTTPException(403)
    try:
        return repositorio.reservar_turno(pedido.model_dump())
    except SinCupo as exc:
        raise HTTPException(409, {"error": "sin_cupo", "disponibles_kg": exc.disponibles}) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
