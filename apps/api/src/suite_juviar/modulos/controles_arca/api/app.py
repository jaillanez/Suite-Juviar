from __future__ import annotations

import base64
import binascii
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel, Field

from suite_juviar.plataforma.empresas_api import CodigoEmpresa
from suite_juviar.plataforma.identidad.api.dependencias import (
    SesionActual,
    exigir_alguno,
    exigir_identidad_configurada,
    exigir_permiso,
    servicio_subida,
)
from suite_juviar.plataforma.identidad.domain.sesion import Sesion
from suite_juviar.plataforma.identidad.domain.subida_pin import PERMISO_SUBIDA

from ..application.servicios import FaltaClaveServidor, GestionarControles
from ..domain.modelos import ErrorARCA

Importe = Annotated[float, Field(gt=0, lt=1e12, allow_inf_nan=False)]
Cuit = Annotated[str, Field(max_length=13)]
# Tipo de la factura para el control 6 (actividad del proveedor). Sin mandarlo, vale ``es_uva``.
TipoActividad = Literal["ninguna", "uva", "mosto"]


class FacturaEntrada(BaseModel):
    empresa: CodigoEmpresa
    cuit_emisor: Cuit
    razon_social: str = Field(default="", max_length=120)
    tipo_comprobante: int = Field(gt=0, lt=1000)
    punto_venta: int = Field(gt=0, le=99999)
    numero: int = Field(gt=0, le=99999999)
    fecha: date
    importe_total: Importe  # en la moneda de la factura
    moneda: str = Field(default="PES", pattern=r"^[A-Z0-9]{3}$")
    cotizacion: float = Field(default=1.0, gt=0, lt=1e7, allow_inf_nan=False)
    autorizacion: Literal["CAE", "CAEA", "CAI", "CF"]
    codigo_autorizacion: str = Field(default="", max_length=20)
    es_uva: bool = False
    tipo_actividad: TipoActividad | None = None


# La foto llega ya comprimida por el navegador (~1,5 MB; el servidor acepta hasta 2 MB) o es la
# factura en PDF que llegó por mail (hasta 10 MB).
FotoBase64 = Annotated[str, Field(min_length=1, max_length=14_000_000)]


class FacturaQREntrada(BaseModel):
    qr: str = Field(min_length=1, max_length=2000)
    foto_base64: FotoBase64
    empresa: CodigoEmpresa | None = None
    es_uva: bool = False
    tipo_actividad: TipoActividad | None = None


class TipoEntrada(BaseModel):
    """Uva, mosto o ninguna. Los clientes de antes mandan sólo ``es_uva``."""

    tipo_actividad: TipoActividad | None = None
    es_uva: bool | None = None

    def tipo(self) -> str:
        if self.tipo_actividad is not None:
            return self.tipo_actividad
        if self.es_uva is None:
            raise HTTPException(422, "Elegí si la factura es de uva, de mosto o ninguna.")
        return "uva" if self.es_uva else "ninguna"


class FotoEntrada(BaseModel):
    foto_base64: FotoBase64
    # Si el servidor encuentra el QR y el receptor no es del grupo, con qué empresa cargarla.
    empresa: CodigoEmpresa | None = None
    # «solo_qr»: buscar sólo el QR (antes de pedir permiso para mandar la foto a la IA externa);
    # «solo_texto»: sólo leer el texto (el QR ya se buscó).
    modo: Literal["todo", "solo_qr", "solo_texto"] = "todo"
    # Si el servidor encuentra el QR y da de alta la factura, con qué tipo (control 6).
    tipo_actividad: TipoActividad | None = None


class FacturaConfirmadaEntrada(BaseModel):
    factura: FacturaEntrada
    foto_base64: FotoBase64


def _foto(texto: str) -> bytes:
    try:
        return base64.b64decode(texto, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(400, "La foto no llegó bien: sacala de nuevo.") from exc


class ConstanciaEntrada(BaseModel):
    contenido_base64: str = Field(min_length=1, max_length=14_000_000)
    resultado: Literal["ok", "alerta"]
    nota: str = Field(default="", max_length=300)


class ParametrosEntrada(BaseModel):
    controles_activos: list[Annotated[int, Field(ge=1, le=6)]] = Field(max_length=6)
    excluir_controlador_fiscal: bool
    ambiente: Literal["homologacion", "produccion"]
    cuit_representante: Cuit
    cuit_empresas: dict[CodigoEmpresa, Annotated[str, Field(max_length=13)]]
    url_apocrifas: str = Field(max_length=300)
    url_rg18: str = Field(max_length=300)
    enlaces_impositivo: list[Annotated[str, Field(max_length=300)]] = Field(min_length=1, max_length=6)
    actividades_uva: list[Annotated[str, Field(pattern=r"^\s*\d{1,10}\s*$")]] = Field(default=[], max_length=30)
    actividades_mosto: list[Annotated[str, Field(pattern=r"^\s*\d{1,10}\s*$")]] = Field(default=[], max_length=30)
    reproweb_automatico: bool = True


class CertificadoEntrada(BaseModel):
    certificado_pem: str = Field(min_length=1, max_length=20000)


Empresas = list[CodigoEmpresa]
Pin = Annotated[str, Field(pattern=r"^[0-9]{3}$")]


class PersonaSubidaEntrada(BaseModel):
    nombre: str = Field(min_length=1, max_length=80)
    empresas: Empresas = Field(min_length=1, max_length=2)
    pin: Pin | None = None  # vacío: lo elige el sistema


class PinEntrada(BaseModel):
    pin: Pin | None = None


def _limite(sesion: Sesion) -> tuple[str, ...] | None:
    """Quien sube con PIN sólo carga en sus empresas; Gestión, en cualquiera."""
    return sesion.empresas if sesion.subida_pin else None


def _para(sesion: Sesion, respuesta: dict[str, Any]) -> dict[str, Any]:
    """Con PIN, una factura que ya había cargado otra persona se muestra sin sus datos de Gestión."""
    if not sesion.subida_pin or respuesta.get("estado") != "listo":
        return respuesta
    factura = respuesta["factura"]
    if factura["cargada_por"] == sesion.actor:
        return respuesta
    return {
        "estado": "listo", "ya_cargada": True, "ajena": True,
        "factura": {k: factura[k] for k in ("comprobante", "empresa", "cuit_emisor", "fecha", "importe_total",
                                            "moneda", "importe_texto")},
        **({"qr": respuesta["qr"]} if "qr" in respuesta else {}),
    }


def crear_router(servicio: GestionarControles, entorno: str = "prueba") -> APIRouter:
    exigir_identidad_configurada(entorno)
    app = APIRouter()
    operar = [Depends(exigir_permiso("controles_fiscales.operar"))]
    administrar = [Depends(exigir_permiso("parametros.gestionar"))]
    # Pantalla del celular: Gestión con «operar» o la sesión acotada de link + PIN (/subir).
    celular = [Depends(exigir_alguno("controles_fiscales.operar", PERMISO_SUBIDA))]

    def hacer(funcion):
        try:
            return funcion()
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except FaltaClaveServidor as exc:
            raise HTTPException(503, str(exc)) from exc
        except ErrorARCA as exc:
            raise HTTPException(502, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/catalogo", dependencies=operar)
    def catalogo():
        return servicio.catalogo()

    @app.get("/facturas", dependencies=operar)
    def facturas(solo_alertas: bool = False):
        return servicio.listar(solo_alertas)

    @app.post("/facturas", status_code=201, dependencies=operar)
    def crear(entrada: FacturaEntrada, sesion: SesionActual):
        return hacer(lambda: servicio.vista(servicio.crear_factura(entrada.model_dump(), sesion.actor)))

    @app.get("/facturas/{factura_id}", dependencies=operar)
    def ficha(factura_id: str):
        return hacer(lambda: servicio.vista(servicio.obtener(factura_id)))

    @app.post("/facturas/{factura_id}/controles", dependencies=operar)
    def correr(factura_id: str, sesion: SesionActual):
        return hacer(lambda: servicio.vista(servicio.correr(factura_id, sesion.actor)))

    @app.post("/facturas/{factura_id}/controles/{numero}/constancia", dependencies=operar)
    def subir(factura_id: str, numero: Annotated[int, Path(ge=1, le=6)], entrada: ConstanciaEntrada,
              sesion: SesionActual):
        try:
            contenido = base64.b64decode(entrada.contenido_base64, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise HTTPException(400, "El archivo no llegó bien: probá subirlo de nuevo.") from exc
        return hacer(lambda: servicio.vista(servicio.subir_constancia(
            factura_id, numero, contenido, entrada.resultado, entrada.nota, sesion.actor)))

    @app.get("/facturas/{factura_id}/controles/{numero}/pdf", dependencies=operar)
    def pdf(factura_id: str, numero: Annotated[int, Path(ge=1, le=6)]):
        nombre, contenido = hacer(lambda: servicio.archivo(factura_id, numero))
        return Response(contenido, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{nombre}"',
                                 "X-Content-Type-Options": "nosniff"})

    @app.get("/facturas/{factura_id}/constancias.zip", dependencies=operar)
    def constancias_zip(factura_id: str):
        nombre, contenido = hacer(lambda: servicio.constancias_zip(factura_id))
        return Response(contenido, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{nombre}"',
                                 "X-Content-Type-Options": "nosniff"})

    # «/uva» queda por compatibilidad: las dos aceptan ``tipo_actividad`` o ``es_uva``.
    @app.post("/facturas/{factura_id}/tipo", dependencies=operar)
    @app.post("/facturas/{factura_id}/uva", dependencies=operar)
    def tipo(factura_id: str, entrada: TipoEntrada, sesion: SesionActual):
        elegido = entrada.tipo()
        return hacer(lambda: servicio.vista(servicio.marcar_tipo(factura_id, elegido, sesion.actor)))

    @app.get("/facturas/{factura_id}/foto", dependencies=operar)
    def foto(factura_id: str):
        tipo, contenido = hacer(lambda: servicio.foto(factura_id))
        return Response(contenido, media_type=tipo,
                        headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff",
                                 "Cache-Control": "no-store"})

    # --- Desde el celular: una foto de la factura ---------------------------
    # Con PIN sólo se pasa por acá: cargar la factura de la foto y ver las propias.
    @app.get("/celular/catalogo", dependencies=celular)
    def catalogo_celular(sesion: SesionActual):
        c = servicio.catalogo()
        limite = _limite(sesion)
        return {
            "empresas": [e for e in c["empresas"] if limite is None or e in limite],
            **{k: c[k] for k in ("tipos_comprobante", "autorizaciones", "monedas", "faltantes",
                                 "lectura_ia_externa")},
        }

    @app.post("/celular/qr", dependencies=celular)
    def desde_qr(entrada: FacturaQREntrada, sesion: SesionActual):
        foto = _foto(entrada.foto_base64)
        return _para(sesion, hacer(lambda: servicio.cargar_desde_qr(
            entrada.qr, foto, entrada.empresa, sesion.actor, _limite(sesion), entrada.es_uva,
            entrada.tipo_actividad)))

    @app.post("/celular/leer", dependencies=celular)
    def leer(entrada: FotoEntrada, sesion: SesionActual):
        foto = _foto(entrada.foto_base64)
        return _para(sesion, hacer(lambda: servicio.leer_foto(
            foto, sesion.actor, entrada.empresa, entrada.modo, _limite(sesion), entrada.tipo_actividad)))

    @app.post("/celular/confirmar", dependencies=celular)
    def confirmar(entrada: FacturaConfirmadaEntrada, sesion: SesionActual):
        foto = _foto(entrada.foto_base64)
        return _para(sesion, hacer(lambda: servicio.cargar_confirmada(
            entrada.factura.model_dump(), foto, sesion.actor, _limite(sesion))))

    def _propia(factura_id: str, sesion: Sesion):
        factura = hacer(lambda: servicio.obtener(factura_id))
        if sesion.subida_pin and factura.cargada_por != sesion.actor:
            # Igual que si no existiera: con PIN no se ven facturas de otros.
            raise HTTPException(404, "No existe esa factura.")
        return factura

    @app.get("/celular/facturas/{factura_id}", dependencies=celular)
    def ficha_celular(factura_id: str, sesion: SesionActual):
        return servicio.vista(_propia(factura_id, sesion))

    @app.post("/celular/facturas/{factura_id}/tipo", dependencies=celular)
    @app.post("/celular/facturas/{factura_id}/uva", dependencies=celular)
    def tipo_celular(factura_id: str, entrada: TipoEntrada, sesion: SesionActual):
        elegido = entrada.tipo()
        factura = _propia(factura_id, sesion)
        return _para(sesion, {"estado": "listo", "ya_cargada": True, "factura": hacer(
            lambda: servicio.vista(servicio.marcar_tipo(factura.id, elegido, sesion.actor)))})

    @app.get("/celular/facturas/{factura_id}/foto", dependencies=celular)
    def foto_celular(factura_id: str, sesion: SesionActual):
        tipo, contenido = hacer(lambda: servicio.foto(_propia(factura_id, sesion).id))
        return Response(contenido, media_type=tipo,
                        headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff",
                                 "Cache-Control": "no-store"})

    # --- Personas que suben facturas con link + PIN (Parámetros) ----------
    def _persona(persona, cuentas: dict[str, int] | None = None):
        vista = servicio_subida().vista(persona)
        cuentas = servicio.facturas_por_actor() if cuentas is None else cuentas
        return {**vista, "facturas": cuentas.get(persona.actor, 0)}

    @app.get("/subida-pin/personas", dependencies=administrar)
    def personas_subida():
        cuentas = servicio.facturas_por_actor()
        return [_persona(p, cuentas) for p in servicio_subida().listar()]

    # El PIN y el código del link se devuelven una sola vez: sólo queda su resumen.
    @app.post("/subida-pin/personas", status_code=201, dependencies=administrar)
    def alta_subida(entrada: PersonaSubidaEntrada, sesion: SesionActual):
        persona, pin, codigo = hacer(lambda: servicio_subida().alta(
            sesion.actor, entrada.nombre, entrada.empresas, entrada.pin))
        return {"persona": _persona(persona), "pin": pin, "codigo": codigo}

    @app.post("/subida-pin/personas/{persona_id}/pin", dependencies=administrar)
    def nuevo_pin(persona_id: str, entrada: PinEntrada, sesion: SesionActual):
        persona, pin = hacer(lambda: servicio_subida().regenerar_pin(sesion.actor, persona_id, entrada.pin))
        return {"persona": _persona(persona), "pin": pin}

    @app.post("/subida-pin/personas/{persona_id}/link", dependencies=administrar)
    def nuevo_link(persona_id: str, sesion: SesionActual):
        persona, codigo = hacer(lambda: servicio_subida().regenerar_link(sesion.actor, persona_id))
        return {"persona": _persona(persona), "codigo": codigo}

    @app.post("/subida-pin/personas/{persona_id}/desactivar", dependencies=administrar)
    def desactivar_subida(persona_id: str, sesion: SesionActual):
        return _persona(hacer(lambda: servicio_subida().desactivar(sesion.actor, persona_id)))

    @app.get("/subida-pin/eventos", dependencies=administrar)
    def eventos_subida():
        return servicio_subida().repositorio.eventos(100)

    @app.post("/padrones/{nombre}/actualizar", dependencies=operar)
    def actualizar(nombre: Literal["apocrifas", "rg18"]):
        hacer(lambda: servicio.actualizar_padron(nombre))
        return servicio.padrones_info()

    @app.get("/parametros", dependencies=administrar)
    def ver_parametros():
        return servicio.vista_parametros()

    @app.put("/parametros", dependencies=administrar)
    def guardar_parametros(entrada: ParametrosEntrada, sesion: SesionActual):
        hacer(lambda: servicio.guardar_parametros(entrada.model_dump(), sesion.actor))
        return servicio.vista_parametros()

    # La clave privada se genera y queda en el servidor: ningún endpoint la devuelve.
    @app.get("/certificado", dependencies=administrar)
    def certificado():
        return servicio.estado_certificado()

    @app.post("/certificado/pedido", dependencies=administrar)
    def generar_pedido(sesion: SesionActual):
        csr = hacer(lambda: servicio.generar_pedido(sesion.actor))
        nombre, _ = servicio.pedido()
        return {"nombre": nombre, "csr_pem": csr, "estado": servicio.estado_certificado()}

    @app.get("/certificado/pedido", dependencies=administrar)
    def bajar_pedido():
        nombre, csr = hacer(servicio.pedido)
        return Response(csr, media_type="application/pkcs10",
                        headers={"Content-Disposition": f'attachment; filename="{nombre}"'})

    @app.put("/certificado", dependencies=administrar)
    def cargar_certificado(entrada: CertificadoEntrada, sesion: SesionActual):
        return hacer(lambda: servicio.cargar_certificado(entrada.certificado_pem, sesion.actor))

    return app
