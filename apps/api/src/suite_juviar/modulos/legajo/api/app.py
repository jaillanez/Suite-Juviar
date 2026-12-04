from __future__ import annotations

import binascii
from base64 import b64decode, b64encode
from dataclasses import asdict
from datetime import date
from html import escape

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from suite_juviar.plataforma.identidad.api.dependencias import SesionActual, exigir_permiso
from suite_juviar.plataforma.presentacion import marca_prueba

from ..application.servicios import GestionarLegajo
from ..domain.modelos import (
    MARCA_SIMULADA,
    TIPO_DDJJ_DOMICILIO,
    TIPO_FOTO,
    FuenteSimuladaEnProduccion,
    tipo_de_imagen,
    tipo_de_papel,
)


def tabla_de_errores() -> list[tuple[type[BaseException], int]]:
    return [(FuenteSimuladaEnProduccion, 503)]


class AdjuntoEntrada(BaseModel):
    legajo: str = Field(min_length=1)
    nombre: str = Field(min_length=1)
    contenido_base64: str = Field(min_length=1)


class CorreoEntrada(BaseModel):
    correo: str | None = Field(default=None, max_length=200)


class BajaAdjuntoEntrada(BaseModel):
    motivo: str = Field(min_length=1)


class FotoEntrada(BaseModel):
    nombre: str = Field(default="foto.jpg", max_length=200)
    contenido_base64: str = Field(min_length=1)


class DomicilioEntrada(BaseModel):
    calle: str = Field(min_length=1, max_length=200)
    numero: str = Field(min_length=1, max_length=20)
    piso_depto: str = Field(default="", max_length=40)
    barrio: str = Field(default="", max_length=200)
    localidad: str = Field(min_length=1, max_length=200)
    departamento: str = Field(min_length=1, max_length=200)
    provincia: str = Field(min_length=1, max_length=200)
    codigo_postal: str = Field(default="", max_length=20)
    referencia: str = Field(default="", max_length=200)
    fecha_declaracion: date
    nombre_archivo: str = Field(min_length=1, max_length=200)
    contenido_base64: str = Field(min_length=1)


class ParametrosEntrada(BaseModel):
    meses_vigencia_ddjj_domicilio: int = Field(ge=1, le=120)


_NOMBRES_TIPO = {TIPO_FOTO: "Foto", TIPO_DDJJ_DOMICILIO: "DDJJ de domicilio"}


def _decodificar(texto: str) -> bytes:
    try:
        return b64decode(texto, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(400, "El archivo llegó dañado. Probá cargarlo de nuevo.") from exc


def _domicilio_en_linea(d: dict) -> str:
    partes = [f"{d['calle']} {d['numero']}".strip()]
    if d.get("piso_depto"):
        partes.append(d["piso_depto"])
    if d.get("barrio"):
        partes.append(f"B° {d['barrio']}")
    partes.append(d["localidad"])
    partes.append(f"{d['departamento']}, {d['provincia']}")
    if d.get("codigo_postal"):
        partes.append(f"CP {d['codigo_postal']}")
    return " · ".join(partes)


def _laborales(datos: dict) -> str:
    """CUIL, convenio, categoría, centro de costos e ingreso, si los trajo el Excel de Nexus."""
    partes = [f"{titulo} {escape(str(datos[clave]))}" for clave, titulo in (
        ("cuil", "CUIL"), ("convenio", "Convenio"), ("categoria", "Categoría"),
        ("centro_costos", "Centro de costos")) if datos.get(clave)]
    if datos.get("fecha_ingreso"):
        partes.append(f"Ingreso {_fecha(str(datos['fecha_ingreso']))}")
    if datos.get("condicion"):
        partes.append("Temporario" if datos["condicion"] == "TEMPORARIO" else "Permanente")
    return f"<p>{' · '.join(partes)}</p>" if partes else ""


def _fecha(iso: str | None) -> str:
    return date.fromisoformat(iso).strftime("%d/%m/%Y") if iso else ""


def crear_router(servicio: GestionarLegajo, entorno: str = "prueba") -> APIRouter:
    if entorno.lower() == "produccion" and servicio.legajos.simulada:
        raise FuenteSimuladaEnProduccion("Legajo no arranca en producción con Nexus simulado.")
    app = APIRouter()

    @app.get("/personas", dependencies=[Depends(exigir_permiso("legajo.leer"))])
    def buscar(apellido: str | None = None, legajo: str | None = None,
               sector: str | None = None, empresa: str | None = None,
               texto: str | None = None, dni: str | None = None):
        """`texto` es el cuadro único: DNI, CUIL (con guiones o sin ellos), apellido o legajo."""
        return [asdict(p) for p in servicio.buscar(
            apellido=apellido, legajo=legajo, sector=sector, empresa=empresa,
            texto=texto or None, dni=dni or None,
        )]

    @app.get("/personas/{legajo}", dependencies=[Depends(exigir_permiso("legajo.leer"))])
    def ficha(legajo: str):
        datos = servicio.ficha(legajo)
        if datos is None:
            raise HTTPException(404, "Legajo inexistente")
        return {**datos, "fuente_simulada": servicio.legajos.simulada,
                "marca": marca_prueba(MARCA_SIMULADA, servicio.legajos.simulada)}

    @app.put("/personas/{legajo}/correo",
             dependencies=[Depends(exigir_permiso("legajo.adjuntos.gestionar"))])
    def cambiar_correo(legajo: str, entrada: CorreoEntrada) -> dict[str, str | None]:
        try:
            return {"legajo": legajo, "correo": servicio.cambiar_correo(legajo, entrada.correo)}
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/personas/{legajo}/formato", response_class=HTMLResponse,
             dependencies=[Depends(exigir_permiso("legajo.leer"))])
    def formato(legajo: str) -> str:
        datos = servicio.ficha(legajo)
        if datos is None:
            raise HTTPException(404, "Legajo inexistente")
        aviso = marca_prueba(MARCA_SIMULADA, servicio.legajos.simulada)
        marca = f'<div class="simulada">{aviso}</div>' if aviso else ""
        dni = f" · DNI {escape(datos['dni'])}" if datos.get("dni") else ""
        titulo = "Ficha de personal ENAV" if datos["formato"] == "FICHA_ENAV" else "Ficha de personal Juviar"
        foto = servicio.foto(legajo)
        mime = tipo_de_imagen(foto.contenido) if foto else None
        imagen = (f'<img class="foto" alt="Foto de {escape(datos["nombre_completo"])}" '
                  f'src="data:{mime};base64,{b64encode(foto.contenido).decode()}">') if foto and mime else \
            '<div class="foto sin-foto">Sin foto</div>'
        ddjj = datos["ddjj_domicilio"]
        actual = next((d for d in ddjj["historial"] if d["id"] == ddjj["vigente_id"]), None)
        if actual is None:
            domicilio = "<p><strong>Domicilio:</strong> sin declaración jurada cargada.</p>"
        else:
            estado = (f'<span class="vencida">DDJJ de domicilio vencida el {_fecha(ddjj["vence_el"])}</span>'
                      if ddjj["vencida"] else f"vigente hasta el {_fecha(ddjj['vence_el'])}")
            referencia = (f"<br>Entre calles / referencia: {escape(actual['referencia'])}"
                          if actual.get("referencia") else "")
            domicilio = (f"<p><strong>Domicilio declarado:</strong> {escape(_domicilio_en_linea(actual))}"
                         f"{referencia}<br>Declaración jurada del {_fecha(actual['fecha_declaracion'])} · "
                         f"{estado}</p>")
        return (
            "<style>.simulada{background:#b00020;color:#fff;padding:16px;font-weight:bold}"
            "@media print{.simulada{display:block}}"
            ".cabecera{display:flex;gap:24px;align-items:flex-start}"
            ".foto{width:120px;height:150px;object-fit:cover;border:1px solid #999}"
            ".sin-foto{display:flex;align-items:center;justify-content:center;color:#777}"
            ".vencida{color:#b00020;font-weight:bold}</style>"
            f'{marca}<div class="cabecera">{imagen}<div><h1>{titulo}</h1>'
            f"<p>{escape(datos['nombre_completo'])}</p>"
            f"<p>Legajo {escape(datos['legajo'])}{dni} · {escape(datos['empresa'])} · "
            f"{escape(datos['sector'])} · {escape(datos['puesto'])}</p>{_laborales(datos)}</div></div>"
            f"{domicilio}"
            f"<p>Datos provenientes de {escape(str(datos['origen']))} · sólo lectura</p>"
        )

    @app.post("/adjuntos", dependencies=[Depends(exigir_permiso("legajo.adjuntos.gestionar"))])
    def adjuntar(entrada: AdjuntoEntrada) -> dict[str, str]:
        try:
            adjunto = servicio.adjuntar(
                entrada.legajo, entrada.nombre, b64decode(entrada.contenido_base64, validate=True)
            )
        except (LookupError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"id": adjunto.id, "legajo": adjunto.legajo, "nombre": adjunto.nombre}

    @app.get("/personas/{legajo}/adjuntos", dependencies=[Depends(exigir_permiso("legajo.leer"))])
    def listar_adjuntos(legajo: str):
        # La foto tiene su propio lugar en la ficha; el papel de la DDJJ sí se lista.
        return [{"id": a.id, "legajo": a.legajo, "nombre": a.nombre, "activo": a.activo,
                 "motivo_baja": a.motivo_baja, "dado_baja_por": a.dado_baja_por,
                 "dado_baja_en": a.dado_baja_en, "tipo": a.tipo,
                 "tipo_texto": _NOMBRES_TIPO.get(a.tipo, "Documento")}
                for a in servicio.adjuntos.listar(legajo) if a.tipo != TIPO_FOTO]

    @app.get("/personas/{legajo}/foto", dependencies=[Depends(exigir_permiso("legajo.leer"))])
    def ver_foto(legajo: str):
        foto = servicio.foto(legajo)
        if foto is None:
            raise HTTPException(404, "La persona no tiene foto cargada.")
        return {"id": foto.id, "nombre": foto.nombre, "tipo_mime": tipo_de_imagen(foto.contenido),
                "contenido_base64": b64encode(foto.contenido).decode()}

    @app.put("/personas/{legajo}/foto",
             dependencies=[Depends(exigir_permiso("legajo.adjuntos.gestionar"))])
    def cambiar_foto(legajo: str, entrada: FotoEntrada, sesion: SesionActual):
        try:
            foto = servicio.cambiar_foto(legajo, entrada.nombre, _decodificar(entrada.contenido_base64),
                                         sesion.actor)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"id": foto.id, "legajo": legajo}

    @app.delete("/personas/{legajo}/foto",
                dependencies=[Depends(exigir_permiso("legajo.adjuntos.gestionar"))])
    def quitar_foto(legajo: str, sesion: SesionActual):
        try:
            servicio.quitar_foto(legajo, sesion.actor)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {"legajo": legajo, "tiene_foto": False}

    @app.get("/personas/{legajo}/ddjj-domicilio", dependencies=[Depends(exigir_permiso("legajo.leer"))])
    def ver_domicilio(legajo: str):
        if servicio.legajos.obtener(legajo) is None:
            raise HTTPException(404, "Legajo inexistente")
        return servicio.estado_domicilio(legajo)

    @app.post("/personas/{legajo}/ddjj-domicilio", status_code=201,
              dependencies=[Depends(exigir_permiso("legajo.adjuntos.gestionar"))])
    def declarar_domicilio(legajo: str, entrada: DomicilioEntrada, sesion: SesionActual):
        datos = entrada.model_dump(exclude={"fecha_declaracion", "nombre_archivo", "contenido_base64"})
        try:
            servicio.declarar_domicilio(legajo, datos, entrada.fecha_declaracion, entrada.nombre_archivo,
                                        _decodificar(entrada.contenido_base64), sesion.actor)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return servicio.estado_domicilio(legajo)

    @app.get("/parametros", dependencies=[Depends(exigir_permiso("legajo.leer"))])
    def ver_parametros():
        return servicio.vista_parametros()

    @app.put("/parametros", dependencies=[Depends(exigir_permiso("parametros.gestionar"))])
    def guardar_parametros(entrada: ParametrosEntrada, sesion: SesionActual):
        try:
            return servicio.cambiar_meses_vigencia_ddjj(entrada.meses_vigencia_ddjj_domicilio, sesion.actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/adjuntos/{adjunto_id}", dependencies=[Depends(exigir_permiso("legajo.leer"))])
    def obtener_adjunto(adjunto_id: str) -> dict[str, str]:
        adjunto = servicio.adjuntos.obtener(adjunto_id)
        if adjunto is None:
            raise HTTPException(404, "Adjunto inexistente")
        return {
            "id": adjunto.id,
            "nombre": adjunto.nombre,
            "tipo": adjunto.tipo,
            "tipo_mime": tipo_de_papel(adjunto.contenido) or "application/octet-stream",
            "contenido_base64": b64encode(adjunto.contenido).decode(),
            "marca": marca_prueba(MARCA_SIMULADA, servicio.legajos.simulada) or "DATOS REALES",
        }

    @app.post("/adjuntos/{adjunto_id}/baja",
              dependencies=[Depends(exigir_permiso("legajo.adjuntos.gestionar"))])
    def baja_adjunto(adjunto_id: str, entrada: BajaAdjuntoEntrada, sesion: SesionActual):
        try:
            a = servicio.baja_adjunto(adjunto_id, entrada.motivo, sesion.actor)
            return {"id": a.id, "activo": a.activo, "motivo_baja": a.motivo_baja,
                    "dado_baja_por": a.dado_baja_por, "dado_baja_en": a.dado_baja_en}
        except (LookupError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc

    return app


def crear_app(servicio: GestionarLegajo, entorno: str = "prueba") -> FastAPI:
    app = FastAPI(title="Legajo digital")
    app.include_router(crear_router(servicio, entorno))
    return app
