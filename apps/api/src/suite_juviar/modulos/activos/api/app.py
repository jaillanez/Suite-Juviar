from __future__ import annotations

import base64
import binascii
import logging
import threading
from collections.abc import Callable
from dataclasses import asdict
from datetime import date
from io import BytesIO
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Response
from PIL import Image as PILImage
from pydantic import BaseModel, Field

from suite_juviar.plataforma.exportar_csv import armar_csv
from suite_juviar.plataforma.identidad.api.dependencias import (
    SesionActual,
    enviar_correo_interno,
    exigir_alguno,
    exigir_identidad_configurada,
    exigir_permiso,
    usuarios_de_la_suite,
)
from suite_juviar.plataforma.sin_senal.api import EnvioCelular

from ..application.costos import CostosDeEquipos
from ..application.ordenes import OrdenesDeTrabajo
from ..application.panol import GestionarPanol
from ..application.preventivo import EnviarCorreo, GestionarPreventivo, ListarUsuarios
from ..application.remitos import GestionarRemitos
from ..application.servicios import GestionarActivos
from ..application.whatsapp import Interpretar, LeerEtiqueta, TrabajosPorWhatsapp, Transcribir
from ..domain.modelos import BODEGAS, RepuestoCambiado
from ..domain.preventivo import PasoResultado, texto_frecuencia
from ..domain.puertos import Impresora, PuertaGuardia
from ..infrastructure import etiqueta, ia_mantenimiento, transcripcion
from ..infrastructure.guardia_dmz import PuertaSinConfigurar
from ..infrastructure.remito_pdf import remito_pdf
from ..infrastructure.sqlite import (
    ActivosSQLite,
    CostosSQLite,
    OrdenesSQLite,
    PanolSQLite,
    PreventivoSQLite,
    RemitosSQLite,
    TrabajosSQLite,
)
from ..infrastructure.zebra import (
    PUERTO_ZEBRA,
    ConfiguracionEtiqueta,
    ErrorImpresora,
    ImpresoraZebraRed,
    etiqueta_zpl,
)

Costo = Annotated[float, Field(ge=0, lt=1e10, allow_inf_nan=False)]
# Lo que marca el contador de uso: horas, ciclos o km (un contador de ciclos pasa los mil millones).
Horas = Annotated[float, Field(ge=0, lt=1e10, allow_inf_nan=False)]
Frecuencia = Literal["dias", "horas", "ciclos", "km", "vendimia"]
Medidor = Literal["horas", "ciclos", "km"]
CADA_MAXIMO = 1_000_000_000
_registro = logging.getLogger(__name__)
SEGUNDOS_TRABAJOS = 15


class TipoEntrada(BaseModel):
    nombre: str = Field(min_length=1, max_length=60)
    prefijo: str = Field(min_length=2, max_length=5)


class SectorEntrada(BaseModel):
    nombre: str = Field(min_length=1, max_length=80)
    bodega: str


class ActivoEntrada(BaseModel):
    descripcion: str = Field(min_length=1, max_length=120)
    marca: str = Field(default="", max_length=60)
    modelo: str = Field(default="", max_length=60)
    numero_serie: str = Field(default="", max_length=60)
    # Ficha ampliada, todo opcional. Al editar sólo cambia lo que llega.
    fecha_instalacion: date | None = None
    proveedor: str = Field(default="", max_length=120)
    garantia_hasta: date | None = None
    valor: Costo | None = None
    datos_tecnicos: str = Field(default="", max_length=2000)
    importancia: Literal["", "alta", "media", "baja"] = ""
    usa_horometro: bool = False  # tiene contador de uso
    medidor: Medidor = "horas"
    horas_actuales: Horas | None = None
    centro_costo_id: str = Field(default="", max_length=60)  # vacío: sin centro de costos


class RepuestoEntrada(BaseModel):
    descripcion: str = Field(min_length=1, max_length=120)
    cantidad: float = Field(default=1, gt=0, lt=1e6, allow_inf_nan=False)
    costo: Costo | None = None

    def dominio(self) -> RepuestoCambiado:
        return RepuestoCambiado(self.descripcion.strip(), self.cantidad, self.costo)


class TareaEntrada(BaseModel):
    tipo_id: str
    nombre: str = Field(min_length=1, max_length=120)
    frecuencia: Frecuencia
    cada: int | None = Field(default=None, ge=1, le=CADA_MAXIMO)
    pasos: list[Annotated[str, Field(max_length=200)]] = Field(default=[], max_length=40)


class AjusteEntrada(BaseModel):
    activa: bool = True
    frecuencia: Frecuencia | None = None
    cada: int | None = Field(default=None, ge=1, le=CADA_MAXIMO)


class PasoEntrada(BaseModel):
    paso: str = Field(min_length=1, max_length=200)
    resultado: Literal["ok", "problema", "no_hecho"] = "ok"
    nota: str = Field(default="", max_length=300)


class FotoEntrada(BaseModel):
    contenido_base64: str = Field(min_length=4, max_length=14_000_000)  # hasta 10 MB
    paso: str = Field(default="", max_length=200)  # vacío: foto de todo el trabajo

    def contenido(self) -> bytes:
        try:
            return base64.b64decode(self.contenido_base64.split(",")[-1], validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("Una foto no llegó bien; sacala de nuevo.") from None


class HechoEntrada(BaseModel):
    codigo: str = Field(min_length=1, max_length=20)
    tarea_id: str | None = None  # sin tarea = otro trabajo fuera del plan
    otro: str = Field(default="", max_length=200)
    fecha: date | None = None  # sin fecha: hoy
    hecho_por: str = Field(min_length=1, max_length=120)
    minutos: int | None = Field(default=None, ge=1, le=10_000)
    observaciones: str = Field(default="", max_length=1000)
    pasos_hechos: list[Annotated[str, Field(max_length=200)]] = Field(default=[], max_length=40)
    pasos_resultado: list[PasoEntrada] = Field(default=[], max_length=40)
    horas: Horas | None = None
    repuestos: list[RepuestoEntrada] = Field(default=[], max_length=30)
    fotos: list[FotoEntrada] = Field(default=[], max_length=12)
    origen: Literal["gestion", "celular"] = "gestion"


class HorasEntrada(BaseModel):
    horas: Horas  # lo que marca el contador de uso (horas, ciclos o km)
    origen: Literal["ficha", "celular"] = "ficha"


class ParametrosPreventivoEntrada(BaseModel):
    vendimia_mes: int = Field(default=1, ge=1, le=12)
    vendimia_dia: int = Field(default=15, ge=1, le=31)
    destinatarios: list[str] = Field(default=[], max_length=50)
    dia_resumen: int = Field(default=1, ge=1, le=28)
    aviso_semanal: bool = False
    dia_semanal: int = Field(default=0, ge=0, le=6)
    dias_anticipacion: int = Field(default=7, ge=1, le=60)
    hora_envio: int = Field(default=7, ge=0, le=23)
    aviso_whatsapp: bool = False
    hora_whatsapp: int = Field(default=7, ge=0, le=23)
    aviso_uso: int = Field(default=90, ge=50, le=99)
    recordar_lecturas: bool = True
    dias_lecturas: int = Field(default=7, ge=1, le=90)


class EnviarResumenEntrada(BaseModel):
    tipo: Literal["mensual", "semanal"] = "mensual"


class AltaEntrada(ActivoEntrada):
    tipo_id: str
    sector_id: str


class TrasladoEntrada(BaseModel):
    sector_id: str
    detalle: str = Field(default="", max_length=200)


class SalidaTallerEntrada(BaseModel):
    taller: str = Field(min_length=1, max_length=120)
    motivo: str = Field(min_length=1, max_length=300)


class ArchivoEntrada(BaseModel):
    contenido_base64: str = Field(min_length=4, max_length=14_000_000)  # hasta 10 MB
    nombre: str = Field(default="", max_length=120)
    numero: str = Field(default="", max_length=40)
    monto: Costo | None = None

    def dominio(self) -> dict:
        try:
            contenido = base64.b64decode(self.contenido_base64.split(",")[-1], validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("El archivo no llegó bien; elegilo de nuevo.") from None
        return {"contenido": contenido, "nombre": self.nombre, "numero": self.numero, "monto": self.monto}


class AdjuntoEntrada(ArchivoEntrada):
    clase: Literal["presupuesto", "factura"]


class PresupuestoWhatsappEntrada(BaseModel):
    reparacion_id: str = Field(min_length=1, max_length=60)
    monto: Costo | None = None


class ParametrosCostosEntrada(BaseModel):
    costo_hora: Costo | None = None
    aviso_reemplazo: bool = True
    porcentaje_reemplazo: int = Field(default=60, ge=1, le=1000)
    porcentaje_diferencia_oc: int | None = Field(default=None, ge=0, le=100)  # sin mandar: queda el que estaba


class RegresoTallerEntrada(BaseModel):
    costo: Costo
    trabajo_realizado: str = Field(default="", max_length=500)
    sector_id: str
    empresa: str
    repuestos: list[RepuestoEntrada] = Field(default=[], max_length=30)
    factura: ArchivoEntrada | None = None  # factura o remito valorizado del taller (foto o PDF), opcional


class CentroEntrada(BaseModel):
    codigo: str = Field(min_length=1, max_length=20)
    nombre: str = Field(min_length=1, max_length=120)
    activo: bool = True


class OcEntrada(BaseModel):
    numero: str = Field(min_length=1, max_length=40)
    importe: float = Field(gt=0, lt=1e10, allow_inf_nan=False)


class OrdenTrabajoEntrada(BaseModel):
    codigo: str = Field(min_length=1, max_length=20)
    pedido: str = Field(min_length=1, max_length=500)
    origen: Literal["gestion", "celular"] = "gestion"


class AprobarOrdenEntrada(BaseModel):
    asignada_a: str = Field(default="", max_length=120)


class RechazoOrdenEntrada(BaseModel):
    motivo: str = Field(min_length=1, max_length=300)


# --- Pañol -------------------------------------------------------------------------------
Cantidad = Annotated[float, Field(gt=0, lt=1e7, allow_inf_nan=False)]
Bodega = Literal["chimbas", "media-agua", "lavalle"]


class RenglonPanol(BaseModel):
    insumo_id: str = Field(min_length=1, max_length=60)
    cantidad: Cantidad


class InsumoEntrada(BaseModel):
    codigo: str = Field(min_length=1, max_length=30)
    nombre: str = Field(min_length=1, max_length=120)
    unidad: str = Field(min_length=1, max_length=20)
    stock_minimo: float = Field(default=0, ge=0, lt=1e7, allow_inf_nan=False)
    ubicacion: str = Field(default="", max_length=80)
    activo: bool = True


class RenglonIngreso(RenglonPanol):
    precio_unitario: Costo | None = None


class IngresoPanolEntrada(BaseModel):
    bodega: Bodega
    items: list[RenglonIngreso] = Field(min_length=1, max_length=50)
    remito: str = Field(default="", max_length=40)
    orden_compra: str = Field(default="", max_length=40)


class AjustePanolEntrada(BaseModel):
    bodega: Bodega
    insumo_id: str = Field(min_length=1, max_length=60)
    contado: float = Field(ge=-1e7, lt=1e7, allow_inf_nan=False)
    motivo: str = Field(min_length=1, max_length=300)


class DevolucionEntrada(BaseModel):
    insumo_id: str = Field(min_length=1, max_length=60)
    cantidad: Cantidad
    motivo: str = Field(default="", max_length=300)


class ValeEntrada(BaseModel):
    codigo: str = Field(default="", max_length=20)  # equipo (o vacío si va para una OT)
    orden_id: str = Field(default="", max_length=60)  # id o «OT-0001»
    bodega: Bodega | Literal[""] = ""  # vacío: la del equipo
    items: list[RenglonPanol] = Field(min_length=1, max_length=30)
    nota: str = Field(default="", max_length=300)
    origen: Literal["gestion", "celular"] = "gestion"


class RenglonEntrega(BaseModel):
    insumo_id: str = Field(min_length=1, max_length=60)
    cantidad: float = Field(ge=0, lt=1e7, allow_inf_nan=False)


class EntregarValeEntrada(BaseModel):
    items: list[RenglonEntrega] = Field(default=[], max_length=30)


class AnularValeEntrada(BaseModel):
    motivo: str = Field(min_length=1, max_length=300)


class KitEntrada(BaseModel):
    items: list[RenglonPanol] = Field(default=[], max_length=30)


class ParametrosPanolEntrada(BaseModel):
    permitir_negativo: bool = False
    canal_reposicion: Literal["mail", "ninguno"] = "mail"
    destinatarios: list[str] = Field(default=[], max_length=50)
    kit_modo: Literal["pedido", "aviso"] = "pedido"


class CierreOrdenEntrada(BaseModel):
    fecha: date | None = None  # sin fecha: hoy
    hecho_por: str = Field(min_length=1, max_length=120)
    trabajo_realizado: str = Field(min_length=1, max_length=1000)
    minutos: int | None = Field(default=None, ge=1, le=10_000)
    repuestos: list[RepuestoEntrada] = Field(default=[], max_length=30)  # cargados a mano, sin pañol
    panol: list[RenglonPanol] = Field(default=[], max_length=30)  # salen del pañol y descuentan stock
    bodega_panol: Bodega | Literal[""] = ""  # vacío: la del equipo


class ParametrosOrdenesEntrada(BaseModel):
    canal: Literal["mail", "whatsapp", "ninguno"] = "mail"
    destinatarios: list[str] = Field(default=[], max_length=50)
    telefonos: list[str] = Field(default=[], max_length=20)


class BajaEntrada(BaseModel):
    motivo: str = Field(min_length=1, max_length=300)


class ImpresoraEntrada(BaseModel):
    direccion: str
    puerto: int = PUERTO_ZEBRA
    dpi: int = 203
    ancho_mm: float = 100
    alto_mm: float = 50


class ImprimirEntrada(BaseModel):
    copias: int = Field(default=1, ge=1, le=50)


class ItemEntrada(BaseModel):
    codigo: str | None = Field(default=None, max_length=20)
    descripcion: str = Field(default="", max_length=200)
    cantidad: int = Field(default=1, ge=1, le=999)


class RemitoEntrada(BaseModel):
    bodega: str = Field(max_length=20)
    destino: str = Field(min_length=1, max_length=120)
    motivo: str = Field(min_length=1, max_length=300)
    items: list[ItemEntrada] = Field(min_length=1, max_length=50)


class FirmaEntrada(BaseModel):
    modo: Literal["celular", "papel"]
    imagen: str | None = Field(default=None, max_length=420_000)  # PNG en base64


class AnularEntrada(BaseModel):
    motivo: str = Field(min_length=1, max_length=300)


class ParametrosRemitosEntrada(BaseModel):
    dias_maximos_fuera: int | None = Field(default=None, ge=1, le=365)
    modo_whatsapp: Literal["revision", "directo"]


_DEL_ENTORNO = object()  # la IA, la transcripción y la lectura de etiquetas salen del entorno


def _error(exc: Exception) -> HTTPException:
    return HTTPException(404 if isinstance(exc, LookupError) else 400, str(exc))


def crear_router(
    entorno: str = "prueba",
    ruta_base: str = "datos/modulos.sqlite3",
    crear_impresora: Callable[[str, int], Impresora] = ImpresoraZebraRed,
    puerta: PuertaGuardia | None = None,
    sincronizar_cada: int | None = None,
    *,
    avisar_cada: int | None = None,
    enviar_correo: EnviarCorreo | None = enviar_correo_interno,
    listar_usuarios: ListarUsuarios | None = None,
    interpretar: Interpretar | None | object = _DEL_ENTORNO,
    transcribir: Transcribir | None | object = _DEL_ENTORNO,
    leer_etiqueta: LeerEtiqueta | None | object = _DEL_ENTORNO,
) -> APIRouter:
    exigir_identidad_configurada(entorno)
    repo = ActivosSQLite(ruta_base)
    servicio = GestionarActivos(repo)
    puerta_trabajos = puerta if puerta is not None and hasattr(puerta, "tomar_trabajos") else PuertaSinConfigurar()
    remitos = GestionarRemitos(RemitosSQLite(ruta_base), servicio, puerta or PuertaSinConfigurar())
    preventivo = GestionarPreventivo(
        PreventivoSQLite(ruta_base), servicio, listar_usuarios or _usuarios_de_la_suite, enviar_correo,
        dias_maximos_taller=lambda: remitos.parametros().dias_maximos_fuera)
    # Órdenes de trabajo internas: el aviso al jefe sale por mail o por el WhatsApp del bot (infra/054).
    ordenes = OrdenesDeTrabajo(OrdenesSQLite(ruta_base), preventivo, enviar_correo=enviar_correo,
                               avisar_whatsapp=getattr(puerta_trabajos, "encolar_aviso_ot", None),
                               celulares=puerta_trabajos.personal_mantenimiento)

    def buscar_orden(orden_id: str) -> tuple[str, str, str, bool]:
        orden = ordenes.obtener(orden_id)
        return orden.id, orden.ot, orden.codigo, orden.abierta

    # Pañol: stock por bodega, vales, mínimos con aviso a Compras y kits del preventivo.
    panol = GestionarPanol(PanolSQLite(ruta_base), preventivo, enviar_correo=enviar_correo,
                           buscar_orden=buscar_orden)
    ordenes.panol = panol
    costos = CostosDeEquipos(CostosSQLite(ruta_base), preventivo, consumos_panol=panol.consumos_por_equipo)
    servicio.porcentaje_oc = lambda: costos.parametros().porcentaje_diferencia_oc
    # Trabajo hecho por WhatsApp (infra/047): la misma base de la fila que los remitos.
    trabajos = TrabajosPorWhatsapp(
        preventivo, TrabajosSQLite(ruta_base), puerta_trabajos,
        interpretar=(ia_mantenimiento.interpretar if ia_mantenimiento.disponible() else None)
        if interpretar is _DEL_ENTORNO else interpretar,
        transcribir=(transcripcion.transcribir if transcripcion.disponible() else None)
        if transcribir is _DEL_ENTORNO else transcribir,
        leer_etiqueta=etiqueta.leer if leer_etiqueta is _DEL_ENTORNO else leer_etiqueta,
        avisar_falla=remitos.recibir_aviso, remitos=remitos)
    if sincronizar_cada:
        _iniciar_sincronizacion(remitos, sincronizar_cada)
        # El empleado espera la respuesta con el celular en la mano: se revisa más seguido.
        _iniciar_trabajos(trabajos, min(sincronizar_cada, SEGUNDOS_TRABAJOS))
    if avisar_cada:
        _iniciar_avisos(preventivo, avisar_cada, trabajos, panol)
    app = APIRouter()
    operar = [Depends(exigir_permiso("activos.gestionar"))]
    firmar = [Depends(exigir_permiso("activos.remitos.firmar"))]
    planificar = [Depends(exigir_permiso("activos.preventivo.planificar"))]
    administrar = [Depends(exigir_permiso("parametros.gestionar"))]
    # Compras y Mantenimiento tipean la OC de la OTT; Compras ve las OTT sin entrar al resto de Mantenimiento.
    ver_ott = [Depends(exigir_alguno("activos.gestionar", "activos.ott.oc"))]
    cargar_oc = [Depends(exigir_permiso("activos.ott.oc"))]
    # El jefe de Mantenimiento (por perfil) aprueba, rechaza y cierra las órdenes de trabajo internas.
    aprobar_ot = [Depends(exigir_permiso("activos.ot.aprobar"))]
    ver_centros = [Depends(exigir_alguno("activos.gestionar", "parametros.gestionar"))]
    # Pañol (por perfil): el pañolero y el Encargado gestionan; Mantenimiento y el Encargado piden vales;
    # Compras ve el stock y lo que hay que reponer.
    panol_gestionar = [Depends(exigir_permiso("activos.panol.gestionar"))]
    panol_pedir = [Depends(exigir_permiso("activos.panol.pedir"))]
    panol_ver = [Depends(exigir_alguno("activos.panol.ver", "activos.panol.gestionar", "activos.panol.pedir"))]
    panol_vales = [Depends(exigir_alguno("activos.panol.gestionar", "activos.panol.pedir"))]
    panol_kit = [Depends(exigir_alguno("activos.preventivo.planificar", "activos.panol.gestionar"))]

    def mes_actual(desde: date | None, hasta: date | None) -> tuple[date, date]:
        """Las fechas nunca quedan vacías: del 1.º del mes a hoy."""
        hoy = preventivo.hoy()
        return desde or hoy.replace(day=1), hasta or hoy

    def hacer(funcion):
        try:
            return funcion()
        except (ValueError, LookupError) as exc:
            raise _error(exc) from exc

    def sincronizar() -> None:
        try:
            remitos.sincronizar()
        except Exception:  # noqa: BLE001 - sin la base de la fila se muestra lo que hay
            _registro.warning("No se pudo leer la guardia para los remitos.", exc_info=True)

    @app.get("/remitos", dependencies=operar)
    def listar_remitos(estado: str | None = None, texto: str | None = None):
        sincronizar()
        return remitos.listar(estado, texto)

    @app.post("/remitos", status_code=201, dependencies=operar)
    def crear_remito(entrada: RemitoEntrada, sesion: SesionActual):
        return hacer(lambda: remitos.vista(remitos.crear(
            entrada.bodega, entrada.destino, entrada.motivo, [i.model_dump() for i in entrada.items], sesion.actor)))

    @app.get("/remitos/{remito_id}", dependencies=operar)
    def ver_remito(remito_id: str):
        return hacer(lambda: remitos.vista(remitos.obtener(remito_id)))

    @app.put("/remitos/{remito_id}", dependencies=operar)
    def editar_remito(remito_id: str, entrada: RemitoEntrada):
        return hacer(lambda: remitos.vista(remitos.editar(
            remito_id, entrada.bodega, entrada.destino, entrada.motivo, [i.model_dump() for i in entrada.items])))

    @app.post("/remitos/{remito_id}/firma", dependencies=firmar)
    def firmar_remito(remito_id: str, entrada: FirmaEntrada, sesion: SesionActual):
        imagen = None
        if entrada.modo == "celular":
            try:
                imagen = base64.b64decode((entrada.imagen or "").split(",")[-1], validate=True)
                if imagen:
                    with PILImage.open(BytesIO(imagen)) as dibujo:
                        if dibujo.format != "PNG" or dibujo.width > 2000 or dibujo.height > 1000:
                            raise ValueError
                        dibujo.load()
            except (binascii.Error, ValueError, OSError):
                raise HTTPException(400, "La firma no llegó bien; volvé a firmar.") from None
        return hacer(lambda: remitos.vista(remitos.firmar(remito_id, entrada.modo, imagen, sesion.actor)))

    @app.post("/remitos/{remito_id}/anular", dependencies=firmar)
    def anular_remito(remito_id: str, entrada: AnularEntrada, sesion: SesionActual):
        return hacer(lambda: remitos.vista(remitos.anular(remito_id, entrada.motivo, sesion.actor)))

    @app.post("/remitos/{remito_id}/items/{indice}/regreso", dependencies=operar)
    def regreso_item(remito_id: str, indice: int, sesion: SesionActual):
        return hacer(lambda: remitos.vista(remitos.marcar_regreso(remito_id, indice, sesion.actor)))

    @app.post("/remitos/{remito_id}/equipos/{codigo}/regreso", dependencies=operar)
    def regreso_equipo(remito_id: str, codigo: str, entrada: RegresoTallerEntrada, sesion: SesionActual):
        return hacer(lambda: remitos.vista(remitos.regreso_equipo(
            remito_id, codigo, entrada.costo, entrada.trabajo_realizado, entrada.sector_id, entrada.empresa,
            sesion.actor, [r.dominio() for r in entrada.repuestos],
            entrada.factura.dominio() if entrada.factura else None)))

    @app.get("/remitos/{remito_id}/pdf", dependencies=operar)
    def pdf_remito(remito_id: str):
        remito = hacer(lambda: remitos.obtener(remito_id))
        ordenes_taller = {codigo: o["ott"] for codigo, o in remitos.ordenes_de(remito).items()}
        centros = {}
        for item in remito.items:
            activo = repo.activos.get(item.codigo or "")
            centro = repo.centros.get(activo.centro_costo_id) if activo and activo.centro_costo_id else None
            if centro:
                centros[activo.codigo] = centro.texto
        return Response(remito_pdf(remito, ordenes_taller, centros), media_type="application/pdf", headers={
            "Content-Disposition": f'inline; filename="remito-{remito.numero:06d}.pdf"'})

    @app.get("/remitos/{remito_id}/foto", dependencies=operar)
    def foto_remito(remito_id: str):
        remito = hacer(lambda: remitos.obtener(remito_id))
        if remito.foto is None:
            raise HTTPException(404, "Ese remito no tiene foto.")
        return Response(remito.foto, media_type=remito.foto_tipo or "image/jpeg")

    @app.get("/mensajes-whatsapp", dependencies=operar)
    def mensajes_whatsapp():
        sincronizar()
        return remitos.mensajes()

    @app.get("/mensajes-whatsapp/{mensaje_id}/foto", dependencies=operar)
    def foto_mensaje(mensaje_id: str):
        mensaje = hacer(lambda: remitos.obtener_mensaje(mensaje_id))
        if mensaje.foto is None:
            raise HTTPException(404, "Ese mensaje no tiene foto.")
        return Response(mensaje.foto, media_type=mensaje.foto_tipo or "image/jpeg")

    @app.post("/mensajes-whatsapp/{mensaje_id}/remito", status_code=201, dependencies=operar)
    def remito_desde_mensaje(mensaje_id: str, sesion: SesionActual):
        return hacer(lambda: remitos.vista(remitos.armar_desde_mensaje(mensaje_id, sesion.actor)))

    @app.post("/mensajes-whatsapp/{mensaje_id}/presupuesto", status_code=204, dependencies=operar)
    def presupuesto_desde_mensaje(mensaje_id: str, entrada: PresupuestoWhatsappEntrada, sesion: SesionActual):
        hacer(lambda: remitos.usar_como_presupuesto(mensaje_id, entrada.reparacion_id, entrada.monto, sesion.actor))

    # --- Reparaciones: orden de taller (OTT) y sus papeles ---------------------
    @app.get("/reparaciones", dependencies=operar)
    def reparaciones_abiertas():
        """Las que siguen en el taller (para asignarles un presupuesto)."""
        return servicio.reparaciones_abiertas()

    @app.get("/reparaciones/ott/{texto}", dependencies=operar)
    def buscar_ott(texto: str):
        return hacer(lambda: servicio.vista_reparacion(servicio.buscar_ott(texto)))

    @app.post("/reparaciones/{reparacion_id}/adjuntos", status_code=201, dependencies=operar)
    def adjuntar(reparacion_id: str, entrada: AdjuntoEntrada, sesion: SesionActual):
        def accion():
            archivo = entrada.dominio()
            return servicio.vista_reparacion(servicio.adjuntar(
                reparacion_id, entrada.clase, archivo["contenido"], sesion.actor, nombre=entrada.nombre,
                monto=entrada.monto, numero=entrada.numero))
        return hacer(accion)

    @app.put("/reparaciones/{reparacion_id}/oc", dependencies=cargar_oc)
    def cargar_orden_compra(reparacion_id: str, entrada: OcEntrada, sesion: SesionActual):
        return hacer(lambda: servicio.vista_reparacion(servicio.cargar_oc(
            reparacion_id, entrada.numero, entrada.importe, sesion.actor)))

    @app.get("/ordenes-taller", dependencies=ver_ott)
    def ordenes_taller(desde: date | None = None, hasta: date | None = None, sin_oc: bool = False,
                       texto: str | None = None, centro_costo: str | None = None):
        desde, hasta = mes_actual(desde, hasta)
        return servicio.ordenes_taller(desde, hasta, sin_oc, texto, centro_costo)

    @app.get("/reparaciones/{reparacion_id}/adjuntos/{adjunto_id}", dependencies=operar)
    def ver_adjunto(reparacion_id: str, adjunto_id: str):
        contenido, adjunto = hacer(lambda: servicio.archivo(reparacion_id, adjunto_id))
        return Response(contenido, media_type=adjunto.tipo, headers={
            "Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"})

    # --- Lo invertido en cada equipo ----------------------------------------
    @app.get("/equipos/{codigo}/gastos", dependencies=operar)
    def gastos_equipo(codigo: str):
        return hacer(lambda: costos.de_equipo(codigo))

    @app.get("/costos/por-centro", dependencies=operar)
    def gastos_por_centro(desde: date | None = None, hasta: date | None = None, centro_costo: str | None = None):
        desde, hasta = mes_actual(desde, hasta)
        return hacer(lambda: costos.por_centro(desde, hasta, centro_costo))

    # --- Centros de costos (lista editable en Parámetros) ---------------------
    @app.get("/centros-costo", dependencies=ver_centros)
    def centros_costo(incluir_bajas: bool = True):
        return [{**asdict(c), "texto": c.texto} for c in servicio.centros(incluir_bajas)]

    @app.post("/centros-costo", status_code=201, dependencies=administrar)
    def crear_centro(entrada: CentroEntrada, sesion: SesionActual):
        return hacer(lambda: asdict(servicio.guardar_centro(entrada.codigo, entrada.nombre, sesion.actor,
                                                            activo=entrada.activo)))

    @app.put("/centros-costo/{centro_id}", dependencies=administrar)
    def editar_centro(centro_id: str, entrada: CentroEntrada, sesion: SesionActual):
        return hacer(lambda: asdict(servicio.guardar_centro(entrada.codigo, entrada.nombre, sesion.actor, centro_id,
                                                            entrada.activo)))

    @app.delete("/centros-costo/{centro_id}", dependencies=administrar)
    def baja_centro(centro_id: str, sesion: SesionActual):
        """Baja lógica: no se borra, deja de ofrecerse para los equipos."""
        return hacer(lambda: asdict(servicio.baja_centro(centro_id, sesion.actor)))

    # --- Órdenes de trabajo internas (OT) -------------------------------------
    @app.get("/ordenes-trabajo", dependencies=operar)
    def ordenes_trabajo(estado: str | None = None, desde: date | None = None, hasta: date | None = None,
                        codigo: str | None = None):
        desde, hasta = mes_actual(desde, hasta)
        return hacer(lambda: ordenes.listar(estado, desde, hasta, codigo))

    @app.post("/ordenes-trabajo", status_code=201, dependencies=operar)
    def pedir_orden(entrada: OrdenTrabajoEntrada, sesion: SesionActual, envio: EnvioCelular):
        # Desde el celular sin señal: un reintento no pide dos OT y queda la hora real del pedido.
        return envio.registrar(lambda: hacer(lambda: ordenes.vista(ordenes.pedir(
            entrada.codigo, entrada.pedido, sesion.actor, entrada.origen, momento=envio.momento))))

    @app.get("/ordenes-trabajo/{orden_id}", dependencies=operar)
    def ver_orden(orden_id: str):
        return hacer(lambda: ordenes.vista(ordenes.obtener(orden_id)))

    @app.post("/ordenes-trabajo/{orden_id}/aprobar", dependencies=aprobar_ot)
    def aprobar_orden(orden_id: str, entrada: AprobarOrdenEntrada, sesion: SesionActual):
        return hacer(lambda: ordenes.vista(ordenes.aprobar(orden_id, sesion.actor, entrada.asignada_a)))

    @app.post("/ordenes-trabajo/{orden_id}/rechazar", dependencies=aprobar_ot)
    def rechazar_orden(orden_id: str, entrada: RechazoOrdenEntrada, sesion: SesionActual):
        return hacer(lambda: ordenes.vista(ordenes.rechazar(orden_id, entrada.motivo, sesion.actor)))

    @app.post("/ordenes-trabajo/{orden_id}/empezar", dependencies=operar)
    def empezar_orden(orden_id: str, sesion: SesionActual):
        return hacer(lambda: ordenes.vista(ordenes.empezar(orden_id, sesion.actor)))

    @app.post("/ordenes-trabajo/{orden_id}/cerrar", dependencies=aprobar_ot)
    def cerrar_orden(orden_id: str, entrada: CierreOrdenEntrada, sesion: SesionActual):
        return hacer(lambda: ordenes.vista(ordenes.cerrar(
            orden_id, sesion.actor, fecha=entrada.fecha or preventivo.hoy(), hecho_por=entrada.hecho_por,
            trabajo_realizado=entrada.trabajo_realizado, minutos=entrada.minutos,
            repuestos=[r.dominio() for r in entrada.repuestos],
            panol=[(r.insumo_id, r.cantidad) for r in entrada.panol], bodega_panol=entrada.bodega_panol)))

    # --- Pañol -----------------------------------------------------------------------
    def vista_insumo(i) -> dict:
        return {**asdict(i), "texto": i.texto}

    def hacer_panol(funcion):
        try:
            return hacer(funcion)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc

    @app.get("/panol/insumos", dependencies=panol_ver)
    def insumos_panol(incluir_bajas: bool = True):
        return [vista_insumo(i) for i in panol.insumos(incluir_bajas)]

    @app.post("/panol/insumos", status_code=201, dependencies=panol_gestionar)
    def crear_insumo(entrada: InsumoEntrada, sesion: SesionActual):
        return hacer(lambda: vista_insumo(panol.guardar_insumo(sesion.actor, **entrada.model_dump())))

    @app.put("/panol/insumos/{insumo_id}", dependencies=panol_gestionar)
    def editar_insumo(insumo_id: str, entrada: InsumoEntrada, sesion: SesionActual):
        return hacer(lambda: vista_insumo(panol.guardar_insumo(sesion.actor, insumo_id=insumo_id,
                                                               **entrada.model_dump())))

    @app.delete("/panol/insumos/{insumo_id}", dependencies=panol_gestionar)
    def baja_insumo(insumo_id: str, sesion: SesionActual):
        """Baja lógica: el insumo y sus movimientos quedan."""
        return hacer(lambda: vista_insumo(panol.baja_insumo(insumo_id, sesion.actor)))

    @app.get("/panol/stock", dependencies=panol_ver)
    def stock_panol():
        return panol.vista_stock()

    @app.get("/panol/para-reponer", dependencies=panol_ver)
    def para_reponer_panol():
        return panol.para_reponer()

    @app.post("/panol/ingresos", status_code=201, dependencies=panol_gestionar)
    def ingreso_panol(entrada: IngresoPanolEntrada, sesion: SesionActual):
        return hacer(lambda: [asdict(m) for m in panol.ingresar(
            entrada.bodega, [(r.insumo_id, r.cantidad, r.precio_unitario) for r in entrada.items], sesion.actor,
            remito=entrada.remito, orden_compra=entrada.orden_compra)])

    @app.post("/panol/ajustes", status_code=201, dependencies=panol_gestionar)
    def ajuste_panol(entrada: AjustePanolEntrada, sesion: SesionActual):
        return hacer(lambda: asdict(panol.ajustar(entrada.bodega, entrada.insumo_id, entrada.contado,
                                                  entrada.motivo, sesion.actor)))

    @app.get("/panol/movimientos", dependencies=panol_gestionar)
    def movimientos_panol(desde: date | None = None, hasta: date | None = None, bodega: str | None = None,
                          insumo_id: str | None = None, tipo: str | None = None):
        desde, hasta = mes_actual(desde, hasta)
        return hacer(lambda: panol.movimientos(desde, hasta, bodega, insumo_id, tipo))

    @app.get("/panol/movimientos.csv", dependencies=panol_gestionar)
    def movimientos_panol_csv(desde: date | None = None, hasta: date | None = None, bodega: str | None = None,
                              insumo_id: str | None = None, tipo: str | None = None):
        desde, hasta = mes_actual(desde, hasta)
        filas = hacer(lambda: panol.movimientos(desde, hasta, bodega, insumo_id, tipo))
        contenido = armar_csv([t for _, t in panol.COLUMNAS_CSV], panol.filas_csv(filas))
        return Response(contenido, media_type="text/csv; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="panol_movimientos_{desde:%Y%m%d}_{hasta:%Y%m%d}.csv"',
            "Cache-Control": "private, no-store"})

    @app.get("/panol/vales", dependencies=panol_vales)
    def vales_panol(estado: str | None = None, desde: date | None = None, hasta: date | None = None,
                    orden_id: str | None = None, codigo: str | None = None):
        if estado != "pendiente":
            desde, hasta = mes_actual(desde, hasta)
        return panol.vales(estado, desde, hasta, orden_id, codigo)

    @app.post("/panol/vales", status_code=201, dependencies=panol_pedir)
    def pedir_vale(entrada: ValeEntrada, sesion: SesionActual):
        return hacer(lambda: panol.vista_vale(panol.pedir_vale(
            sesion.actor, [(r.insumo_id, r.cantidad) for r in entrada.items], codigo=entrada.codigo,
            orden_id=entrada.orden_id, bodega=entrada.bodega, nota=entrada.nota, origen=entrada.origen)))

    @app.get("/panol/vales/{vale_id}", dependencies=panol_vales)
    def ver_vale(vale_id: str):
        return hacer(lambda: panol.vista_vale(panol.obtener_vale(vale_id)))

    @app.post("/panol/vales/{vale_id}/entregar", dependencies=panol_gestionar)
    def entregar_vale(vale_id: str, entrada: EntregarValeEntrada, sesion: SesionActual):
        entregas = {r.insumo_id: r.cantidad for r in entrada.items}
        return hacer(lambda: panol.vista_vale(panol.entregar(vale_id, sesion.actor, entregas)))

    @app.post("/panol/vales/{vale_id}/anular", dependencies=panol_vales)
    def anular_vale(vale_id: str, entrada: AnularValeEntrada, sesion: SesionActual):
        return hacer_panol(lambda: panol.vista_vale(panol.anular(
            vale_id, entrada.motivo, sesion.actor, gestiona=sesion.puede("activos.panol.gestionar"))))

    @app.post("/panol/vales/{vale_id}/devolver", status_code=201, dependencies=panol_gestionar)
    def devolver_vale(vale_id: str, entrada: DevolucionEntrada, sesion: SesionActual):
        return hacer(lambda: asdict(panol.devolver(vale_id, entrada.insumo_id, entrada.cantidad, sesion.actor,
                                                   entrada.motivo)))

    @app.get("/panol/kits", dependencies=panol_kit)
    def kits_panol():
        return panol.kits()

    @app.put("/panol/kits/{tarea_id}", dependencies=planificar)
    def guardar_kit(tarea_id: str, entrada: KitEntrada, sesion: SesionActual):
        return hacer(lambda: panol.vista_kit(panol.guardar_kit(
            tarea_id, [(r.insumo_id, r.cantidad) for r in entrada.items], sesion.actor)))

    @app.get("/panol/avisos", dependencies=panol_gestionar)
    def avisos_panol():
        return panol.avisos()

    @app.get("/parametros-panol", dependencies=administrar)
    def ver_parametros_panol():
        return panol.vista_parametros()

    @app.put("/parametros-panol", dependencies=administrar)
    def guardar_parametros_panol(entrada: ParametrosPanolEntrada, sesion: SesionActual):
        hacer(lambda: panol.guardar_parametros(sesion.actor, **entrada.model_dump()))
        return panol.vista_parametros()

    @app.get("/parametros-ordenes", dependencies=administrar)
    def ver_parametros_ordenes():
        return ordenes.vista_parametros()

    @app.get("/parametros-ordenes/celulares", dependencies=administrar)
    def celulares_mantenimiento():
        return ordenes.celulares()

    @app.put("/parametros-ordenes", dependencies=administrar)
    def guardar_parametros_ordenes(entrada: ParametrosOrdenesEntrada, sesion: SesionActual):
        hacer(lambda: ordenes.guardar_parametros(entrada.canal, entrada.destinatarios, entrada.telefonos,
                                                 sesion.actor))
        return ordenes.vista_parametros()

    @app.get("/costos/para-reemplazo", dependencies=operar)
    def para_reemplazo():
        return costos.para_reemplazo()

    @app.get("/parametros-costos", dependencies=operar)
    def ver_parametros_costos():
        return costos.vista_parametros()

    @app.put("/parametros-costos", dependencies=administrar)
    def guardar_parametros_costos(entrada: ParametrosCostosEntrada, sesion: SesionActual):
        hacer(lambda: costos.guardar_parametros(entrada.costo_hora, entrada.aviso_reemplazo,
                                                entrada.porcentaje_reemplazo, sesion.actor,
                                                entrada.porcentaje_diferencia_oc))
        return costos.vista_parametros()

    @app.post("/mensajes-whatsapp/{mensaje_id}/descartar", status_code=204, dependencies=operar)
    def descartar_mensaje(mensaje_id: str, sesion: SesionActual):
        hacer(lambda: remitos.descartar_mensaje(mensaje_id, sesion.actor))

    @app.get("/parametros-remitos", dependencies=operar)
    def ver_parametros_remitos():
        p = remitos.parametros()
        return {**asdict(p), "modo_whatsapp": p.modo_whatsapp.value}

    @app.put("/parametros-remitos", dependencies=administrar)
    def guardar_parametros_remitos(entrada: ParametrosRemitosEntrada, sesion: SesionActual):
        p = hacer(lambda: remitos.guardar_parametros(entrada.dias_maximos_fuera, entrada.modo_whatsapp, sesion.actor))
        return {**asdict(p), "modo_whatsapp": p.modo_whatsapp.value}

    def configuracion() -> ConfiguracionEtiqueta | None:
        guardada = repo.impresora.get("etiquetas")
        return ConfiguracionEtiqueta(**guardada) if guardada else None

    @app.get("/tipos", dependencies=operar)
    def tipos():
        return sorted((asdict(t) for t in repo.tipos.values()), key=lambda t: t["nombre"].casefold())

    @app.post("/tipos", status_code=201, dependencies=operar)
    def crear_tipo(entrada: TipoEntrada):
        try:
            return servicio.guardar_tipo(entrada.nombre, entrada.prefijo)
        except (ValueError, LookupError) as exc:
            raise _error(exc) from exc

    @app.put("/tipos/{tipo_id}", dependencies=operar)
    def editar_tipo(tipo_id: str, entrada: TipoEntrada):
        try:
            return servicio.guardar_tipo(entrada.nombre, entrada.prefijo, tipo_id)
        except (ValueError, LookupError) as exc:
            raise _error(exc) from exc

    @app.delete("/tipos/{tipo_id}", status_code=204, dependencies=operar)
    def eliminar_tipo(tipo_id: str):
        try:
            servicio.eliminar_tipo(tipo_id)
        except (ValueError, LookupError) as exc:
            raise _error(exc) from exc

    @app.get("/sectores", dependencies=operar)
    def sectores():
        return sorted(({**asdict(s), "bodega_nombre": BODEGAS[s.bodega]} for s in repo.sectores.values()),
                      key=lambda s: (s["bodega_nombre"], s["nombre"].casefold()))

    @app.get("/bodegas", dependencies=operar)
    def bodegas():
        return [{"id": clave, "nombre": nombre} for clave, nombre in BODEGAS.items()]

    @app.post("/sectores", status_code=201, dependencies=operar)
    def crear_sector(entrada: SectorEntrada):
        try:
            return servicio.guardar_sector(entrada.nombre, entrada.bodega)
        except (ValueError, LookupError) as exc:
            raise _error(exc) from exc

    @app.put("/sectores/{sector_id}", dependencies=operar)
    def editar_sector(sector_id: str, entrada: SectorEntrada):
        try:
            return servicio.guardar_sector(entrada.nombre, entrada.bodega, sector_id)
        except (ValueError, LookupError) as exc:
            raise _error(exc) from exc

    @app.delete("/sectores/{sector_id}", status_code=204, dependencies=operar)
    def eliminar_sector(sector_id: str):
        try:
            servicio.eliminar_sector(sector_id)
        except (ValueError, LookupError) as exc:
            raise _error(exc) from exc

    @app.get("/impresora", dependencies=operar)
    def ver_impresora():
        config = configuracion()
        return asdict(config) if config else None

    @app.put("/impresora", dependencies=administrar)
    def guardar_impresora(entrada: ImpresoraEntrada):
        try:
            config = ConfiguracionEtiqueta(**entrada.model_dump())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        repo.impresora["etiquetas"] = asdict(config)
        return asdict(config)

    @app.get("/equipos", dependencies=operar)
    def listar(tipo_id: str | None = None, sector_id: str | None = None, texto: str | None = None,
               mas_reparados: bool = False, bodega: str | None = None, centro_costo: str | None = None):
        return servicio.listar(tipo_id, sector_id, texto, mas_reparados, bodega, centro_costo)

    @app.post("/equipos", status_code=201, dependencies=operar)
    def alta(entrada: AltaEntrada, sesion: SesionActual):
        try:
            extra = entrada.model_dump(exclude={"tipo_id", "sector_id", "descripcion", "marca", "modelo",
                                                "numero_serie", "horas_actuales"})
            activo = servicio.dar_de_alta(entrada.tipo_id, entrada.descripcion, entrada.sector_id, sesion.actor,
                                          entrada.marca, entrada.modelo, entrada.numero_serie,
                                          horas_actuales=entrada.horas_actuales, **extra)
            return servicio.vista(activo)
        except (ValueError, LookupError) as exc:
            raise _error(exc) from exc

    @app.get("/equipos/{codigo}", dependencies=operar)
    def ficha(codigo: str):
        try:
            return servicio.ficha(codigo)
        except LookupError as exc:
            raise _error(exc) from exc

    @app.put("/equipos/{codigo}", dependencies=operar)
    def editar(codigo: str, entrada: ActivoEntrada, sesion: SesionActual):
        # Sólo lo que llega: una pantalla vieja que manda cuatro datos no borra la ficha ampliada.
        return hacer(lambda: servicio.vista(servicio.editar(
            codigo, sesion.actor, **entrada.model_dump(include=entrada.model_fields_set | {"descripcion"}))))

    @app.post("/equipos/{codigo}/horometro", dependencies=operar)
    def cargar_horas(codigo: str, entrada: HorasEntrada, sesion: SesionActual, envio: EnvioCelular):
        return envio.registrar(lambda: hacer(lambda: servicio.vista(servicio.cargar_horas(
            codigo, entrada.horas, sesion.actor, entrada.origen, envio.momento))))

    @app.post("/equipos/{codigo}/traslado", dependencies=operar)
    def trasladar(codigo: str, entrada: TrasladoEntrada, sesion: SesionActual):
        try:
            return servicio.vista(servicio.trasladar(codigo, entrada.sector_id, sesion.actor, entrada.detalle))
        except (ValueError, LookupError) as exc:
            raise _error(exc) from exc

    @app.post("/equipos/{codigo}/taller", dependencies=operar)
    def enviar_a_taller(codigo: str, entrada: SalidaTallerEntrada, sesion: SesionActual):
        try:
            return servicio.vista_reparacion(servicio.enviar_a_taller(codigo, entrada.taller, entrada.motivo,
                                                                      sesion.actor))
        except (ValueError, LookupError) as exc:
            raise _error(exc) from exc

    @app.post("/equipos/{codigo}/regreso", dependencies=operar)
    def registrar_regreso(codigo: str, entrada: RegresoTallerEntrada, sesion: SesionActual):
        try:
            return servicio.vista_reparacion(servicio.registrar_regreso(
                codigo, entrada.costo, entrada.trabajo_realizado, entrada.sector_id, sesion.actor, entrada.empresa,
                [r.dominio() for r in entrada.repuestos], entrada.factura.dominio() if entrada.factura else None))
        except (ValueError, LookupError) as exc:
            raise _error(exc) from exc

    @app.post("/equipos/{codigo}/baja", dependencies=operar)
    def dar_de_baja(codigo: str, entrada: BajaEntrada, sesion: SesionActual):
        try:
            return servicio.vista(servicio.dar_de_baja(codigo, entrada.motivo, sesion.actor))
        except (ValueError, LookupError) as exc:
            raise _error(exc) from exc

    @app.post("/equipos/{codigo}/etiqueta", dependencies=operar)
    def imprimir(codigo: str, entrada: ImprimirEntrada):
        config = configuracion()
        if config is None:
            raise HTTPException(409, "Falta cargar la impresora de etiquetas en Parámetros.")
        try:
            fila = servicio.vista(servicio.obtener(codigo))
        except LookupError as exc:
            raise _error(exc) from exc
        if fila["estado"] == "DE_BAJA":
            raise HTTPException(400, "El equipo está dado de baja.")
        subtitulo = " · ".join(v for v in (fila["tipo"], fila["marca"], fila["modelo"]) if v)
        zpl = etiqueta_zpl(fila["codigo"], fila["descripcion"], subtitulo, config, entrada.copias)
        try:
            crear_impresora(config.direccion, config.puerto).enviar(zpl)
        except ErrorImpresora as exc:
            raise HTTPException(502, str(exc)) from exc
        return {"ok": True, "copias": entrada.copias}

    # --- Mantenimiento preventivo -----------------------------------------
    def vista_tarea(t) -> dict:
        tipo = repo.tipos.get(t.tipo_id)
        return {**asdict(t), "tipo": tipo.nombre if tipo else "",
                "frecuencia_texto": texto_frecuencia(t.frecuencia, t.cada)}

    @app.get("/preventivo/tareas", dependencies=operar)
    def tareas(tipo_id: str | None = None):
        return [vista_tarea(t) for t in preventivo.tareas(tipo_id)]

    @app.post("/preventivo/tareas", status_code=201, dependencies=planificar)
    def crear_tarea(entrada: TareaEntrada, sesion: SesionActual):
        return hacer(lambda: vista_tarea(preventivo.guardar_tarea(
            entrada.tipo_id, entrada.nombre, entrada.frecuencia, entrada.cada, entrada.pasos, sesion.actor)))

    @app.put("/preventivo/tareas/{tarea_id}", dependencies=planificar)
    def editar_tarea(tarea_id: str, entrada: TareaEntrada, sesion: SesionActual):
        return hacer(lambda: vista_tarea(preventivo.guardar_tarea(
            entrada.tipo_id, entrada.nombre, entrada.frecuencia, entrada.cada, entrada.pasos, sesion.actor,
            tarea_id)))

    @app.delete("/preventivo/tareas/{tarea_id}", status_code=204, dependencies=planificar)
    def eliminar_tarea(tarea_id: str):
        hacer(lambda: preventivo.eliminar_tarea(tarea_id))

    @app.post("/preventivo/plan-de-ejemplo", dependencies=planificar)
    def plan_de_ejemplo(sesion: SesionActual):
        return preventivo.cargar_ejemplo(sesion.actor)

    @app.get("/preventivo/vencimientos", dependencies=operar)
    def vencimientos(bodega: str | None = None, sector_id: str | None = None, tipo_id: str | None = None,
                     estado: str | None = None):
        return preventivo.vencimientos(bodega, sector_id, tipo_id, estado)

    @app.get("/preventivo/hechos", dependencies=operar)
    def hechos(desde: date | None = None, hasta: date | None = None, codigo: str | None = None):
        return preventivo.hechos(desde, hasta, codigo)

    @app.get("/preventivo/personal", dependencies=operar)
    def personal_mantenimiento():
        return preventivo.personal_mantenimiento()

    @app.post("/preventivo/hechos", status_code=201, dependencies=operar)
    def registrar_hecho(entrada: HechoEntrada, sesion: SesionActual, envio: EnvioCelular):
        return envio.registrar(lambda: hacer(lambda: asdict(preventivo.registrar(
            entrada.codigo, entrada.tarea_id, entrada.fecha or preventivo.hoy(), entrada.hecho_por, sesion.actor,
            otro=entrada.otro, minutos=entrada.minutos, observaciones=entrada.observaciones,
            pasos_hechos=entrada.pasos_hechos, horas=entrada.horas,
            repuestos=[r.dominio() for r in entrada.repuestos],
            pasos_resultado=[PasoResultado(p.paso.strip(), p.resultado, p.nota.strip())
                             for p in entrada.pasos_resultado],
            fotos=[(f.contenido(), f.paso) for f in entrada.fotos], origen_fotos=entrada.origen,
            cargado_en=envio.momento))))

    @app.get("/preventivo/hechos/{hecho_id}/fotos/{foto_id}", dependencies=operar)
    def foto_hecho(hecho_id: str, foto_id: str):
        contenido, foto = hacer(lambda: preventivo.foto(hecho_id, foto_id))
        return Response(contenido, media_type=foto.tipo, headers={
            "Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"})

    @app.get("/preventivo/lecturas-pendientes", dependencies=operar)
    def lecturas_pendientes(bodega: str | None = None):
        return preventivo.lecturas_pendientes(bodega=bodega)

    @app.delete("/preventivo/hechos/{hecho_id}", status_code=204, dependencies=planificar)
    def eliminar_hecho(hecho_id: str):
        hacer(lambda: preventivo.eliminar_hecho(hecho_id))

    @app.get("/celular/sin-senal", dependencies=operar)
    def equipos_sin_senal():
        """Lo que el celular se guarda para leer el QR de un equipo en la finca, sin señal."""
        return hacer(preventivo.para_celular)

    @app.get("/equipos/{codigo}/preventivo", dependencies=operar)
    def plan_equipo(codigo: str):
        return hacer(lambda: preventivo.plan_equipo(codigo))

    @app.put("/equipos/{codigo}/preventivo/{tarea_id}", dependencies=planificar)
    def ajustar_tarea(codigo: str, tarea_id: str, entrada: AjusteEntrada, sesion: SesionActual):
        return hacer(lambda: asdict(preventivo.ajustar(codigo, tarea_id, entrada.activa, entrada.frecuencia,
                                                       entrada.cada, sesion.actor)))

    @app.delete("/equipos/{codigo}/preventivo/{tarea_id}", status_code=204, dependencies=planificar)
    def quitar_ajuste(codigo: str, tarea_id: str):
        hacer(lambda: preventivo.quitar_ajuste(codigo, tarea_id))

    def vista_parametros_preventivo() -> dict:
        # Lo que hace falta configurar en el servidor para el trabajo hecho por WhatsApp.
        return {**preventivo.vista_parametros(), "whatsapp_ia": trabajos.con_ia,
                "whatsapp_transcripcion": trabajos.con_transcripcion}

    @app.get("/parametros-preventivo", dependencies=operar)
    def ver_parametros_preventivo():
        return vista_parametros_preventivo()

    @app.put("/parametros-preventivo", dependencies=administrar)
    def guardar_parametros_preventivo(entrada: ParametrosPreventivoEntrada, sesion: SesionActual):
        hacer(lambda: preventivo.guardar_parametros(sesion.actor, **entrada.model_dump()))
        return vista_parametros_preventivo()

    @app.post("/parametros-preventivo/whatsapp-ahora", dependencies=administrar)
    def aviso_whatsapp_ahora(sesion: SesionActual):
        """Para probar: encola el aviso de esta semana a cada persona de Mantenimiento (uno por semana)."""
        try:
            envio = trabajos.revisar_aviso_semanal(forzar=True, actor=sesion.actor)
        except Exception as exc:
            raise HTTPException(502, "No se pudo conectar con el bot de WhatsApp.") from exc
        return {"ok": True, "registrado": envio is not None}

    @app.get("/preventivo/whatsapp", dependencies=operar)
    def trabajos_whatsapp():
        """Lo último que mandó el personal de Mantenimiento por WhatsApp y en qué quedó."""
        return trabajos.listar()

    @app.get("/preventivo/whatsapp/auditoria", dependencies=administrar)
    def auditoria_whatsapp():
        """Cada mensaje que salió hacia la IA o el servicio de transcripción."""
        return trabajos.auditoria()

    @app.get("/parametros-preventivo/usuarios", dependencies=administrar)
    def usuarios_para_avisos():
        return preventivo.usuarios_para_avisos()

    @app.get("/parametros-preventivo/envios", dependencies=administrar)
    def envios_preventivo():
        return preventivo.envios()

    @app.post("/parametros-preventivo/enviar-ahora", dependencies=administrar)
    def enviar_resumen_ahora(entrada: EnviarResumenEntrada, sesion: SesionActual):
        return hacer(lambda: asdict(preventivo.enviar_ahora(entrada.tipo, sesion.actor)))

    app.panol = panol  # type: ignore[attr-defined]  # lo que corre el proceso de fondo (y las pruebas)
    return app


def _usuarios_de_la_suite() -> list[dict]:
    return [{"id": u.id, "nombre": u.nombre, "email": u.email, "perfil": u.perfil, "activo": u.activo}
            for u in usuarios_de_la_suite()]


def _iniciar_avisos(preventivo: GestionarPreventivo, cada_segundos: int,
                    trabajos: TrabajosPorWhatsapp | None = None, panol: GestionarPanol | None = None
                    ) -> threading.Thread:
    """Revisa cada tanto si toca mandar el resumen mensual, el aviso semanal o el de los lunes por
    WhatsApp (no los repite). También arma los kits del preventivo y reintenta los avisos del pañol."""
    def ciclo() -> None:
        while True:
            threading.Event().wait(cada_segundos)
            if panol is not None:
                try:
                    panol.revisar_kits()
                    panol.enviar_avisos()
                except Exception:  # noqa: BLE001 - el ciclo no se corta por un error puntual
                    _registro.exception("No se pudieron revisar los kits y avisos del pañol.")
            try:
                preventivo.revisar_envios()
            except Exception:  # noqa: BLE001 - el ciclo no se corta por un error puntual
                _registro.exception("No se pudieron revisar los avisos de mantenimiento.")
            if trabajos is not None:
                try:
                    trabajos.revisar_aviso_semanal()
                except Exception:  # noqa: BLE001
                    _registro.exception("No se pudo revisar el aviso de los lunes por WhatsApp.")

    hilo = threading.Thread(target=ciclo, name="avisos-mantenimiento", daemon=True)
    hilo.start()
    return hilo


def _iniciar_trabajos(trabajos: TrabajosPorWhatsapp, cada_segundos: int) -> threading.Thread:
    def ciclo() -> None:
        while True:
            threading.Event().wait(cada_segundos)
            try:
                trabajos.sincronizar()
            except Exception:  # noqa: BLE001 - el ciclo no se corta por un error puntual
                _registro.exception("No se pudo sincronizar el trabajo hecho por WhatsApp.")

    hilo = threading.Thread(target=ciclo, name="mantenimiento-whatsapp", daemon=True)
    hilo.start()
    return hilo


def _iniciar_sincronizacion(remitos: GestionarRemitos, cada_segundos: int) -> threading.Thread:
    def ciclo() -> None:
        while True:
            threading.Event().wait(cada_segundos)
            try:
                remitos.sincronizar()
            except Exception:  # noqa: BLE001 - el ciclo no se corta por un error puntual
                _registro.exception("No se pudo sincronizar los remitos con la guardia.")

    hilo = threading.Thread(target=ciclo, name="remitos-guardia", daemon=True)
    hilo.start()
    return hilo


def crear_app(entorno: str = "prueba", ruta_base: str = "datos/modulos.sqlite3") -> FastAPI:
    app = FastAPI(title="Activos")
    app.include_router(crear_router(entorno, ruta_base))
    return app
