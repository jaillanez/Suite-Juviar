"""Facturas de proveedores, sus seis controles de ARCA, los listados y el certificado."""

from __future__ import annotations

import io
import logging
import re
import zipfile
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from threading import RLock
from typing import Any
from uuid import uuid4

from ..domain.lectura import PDF, QRInvalido, extraer_datos, leer_qr, validar_archivo
from ..domain.modelos import (
    AMBIENTES,
    AUTORIZACIONES,
    DESCRIPCION_CONTROL,
    EMPRESAS,
    HORA_ARGENTINA,
    MONEDAS,
    NOMBRES_CONTROL,
    NOMBRES_ESTADO,
    TIPOS_ACTIVIDAD,
    TIPOS_COMPROBANTE,
    AccesoARCA,
    Constancia,
    Control,
    Credencial,
    ErrorARCA,
    Estado,
    Factura,
    Padron,
    Parametros,
    Resultado,
    evaluar_actividad,
    evaluar_apocrifa,
    evaluar_constancia,
    evaluar_constatacion,
    evaluar_reproweb,
    evaluar_rg18,
    filas_consulta_reproweb,
    nombre_pdf,
    validar_cuit,
)
from ..domain.puertos import (
    Certificados,
    Cifrador,
    ConectorARCA,
    DescargaPadrones,
    GeneradorPDF,
    LectorFacturas,
    LectorQR,
    PaginasPDF,
    RepositorioControles,
)

_registro = logging.getLogger(__name__)
PARAMETROS = "controles-arca"
PADRONES = {"apocrifas": "Facturas apócrifas", "rg18": "Agentes de retención (RG 18)"}
MAXIMO_PDF = 10 * 1024 * 1024
# Estados en los que se puede subir a mano la constancia (además del control impositivo).
_SUBIBLES = {Estado.PENDIENTE, Estado.ERROR, Estado.SIN_CONFIGURAR}
_FALLA_ARCA = "No se pudo consultar ARCA. Probá de nuevo más tarde."


class FaltaClaveServidor(RuntimeError):
    """El servidor no tiene la clave para cifrar el certificado (SJ_CLAVE_PARAMETROS)."""


def _ahora() -> datetime:
    return datetime.now(UTC)


def _dia(momento: datetime) -> date:
    return momento.astimezone(HORA_ARGENTINA).date()


def _hora(momento: datetime) -> str:
    return momento.astimezone(HORA_ARGENTINA).strftime("%d/%m/%Y %H:%M")


_MESES = ("Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre",
          "Noviembre", "Diciembre")


def _fecha_larga(momento: datetime) -> str:
    """Como el pie de la página de ARCA: «21 Diciembre 2026 16:55:10»."""
    m = momento.astimezone(HORA_ARGENTINA)
    return f"{m.day} {_MESES[m.month - 1]} {m.year} {m:%H:%M:%S}"


def _clave_foto(factura_id: str) -> str:
    """La foto (o el PDF) de la factura se guarda junto a los PDF de los controles."""
    return f"{factura_id}:foto"


def tipo_actividad(datos: dict[str, Any]) -> str:
    """El tipo de la factura para el control 6; los clientes viejos mandan sólo ``es_uva``."""
    tipo = datos.get("tipo_actividad")
    if tipo:
        return str(tipo)
    return "uva" if datos.get("es_uva") else "ninguna"


def _periodo(momento: datetime) -> str:
    """Período de Reproweb: el mes en curso (mm/aaaa), que es el que ARCA deja consultar."""
    return momento.astimezone(HORA_ARGENTINA).strftime("%m/%Y")


class GestionarControles:
    def __init__(self, repo: RepositorioControles, pdf: GeneradorPDF, descargas: DescargaPadrones,
                 conector: ConectorARCA | None = None, certificados: Certificados | None = None,
                 cifrador: Cifrador | None = None, reloj=_ahora, lector: LectorFacturas | None = None,
                 lector_qr: LectorQR | None = None, paginas_pdf: PaginasPDF | None = None) -> None:
        self.repo = repo
        self.lector = lector
        self.lector_qr = lector_qr
        self.paginas_pdf = paginas_pdf
        self.pdf = pdf
        self.descargas = descargas
        self.conector = conector
        self.certificados = certificados
        self.cifrador = cifrador
        self._reloj = reloj
        self._bloqueo = RLock()
        self._padrones: dict[str, Padron] = {}

    # --- Parámetros ------------------------------------------------------
    def parametros(self) -> Parametros:
        return self.repo.parametros.get(PARAMETROS) or Parametros()

    def guardar_parametros(self, datos: dict[str, Any], actor: str) -> Parametros:
        nuevos = Parametros(
            controles_activos=frozenset(int(c) for c in datos["controles_activos"]),
            excluir_controlador_fiscal=bool(datos["excluir_controlador_fiscal"]),
            ambiente=datos["ambiente"],
            cuit_representante=validar_cuit(datos["cuit_representante"], "El CUIT del representante"),
            cuit_empresas={e: validar_cuit(c, f"El CUIT de {e}") if (c := (datos["cuit_empresas"].get(e) or "").strip())
                           else "" for e in EMPRESAS},
            url_apocrifas=datos["url_apocrifas"], url_rg18=datos["url_rg18"],
            enlaces_impositivo=tuple(e.strip() for e in datos["enlaces_impositivo"] if e.strip()),
            actualizado_por=actor, actualizado_en=self._reloj(),
            actividades_uva=tuple(datos.get("actividades_uva") or ()),
            reproweb_automatico=bool(datos.get("reproweb_automatico", True)),
            actividades_mosto=tuple(datos.get("actividades_mosto") or ()),
        )
        self.repo.parametros[PARAMETROS] = nuevos
        return nuevos

    def vista_parametros(self) -> dict[str, Any]:
        p = self.parametros()
        return {
            "controles_activos": sorted(p.controles_activos), "excluir_controlador_fiscal": p.excluir_controlador_fiscal,
            "ambiente": p.ambiente, "cuit_representante": p.cuit_representante, "cuit_empresas": dict(p.cuit_empresas),
            "url_apocrifas": p.url_apocrifas, "url_rg18": p.url_rg18, "enlaces_impositivo": list(p.enlaces_impositivo),
            "actualizado_por": p.actualizado_por, "actualizado_en": p.actualizado_en,
            "actividades_uva": list(p.actividades_uva), "reproweb_automatico": p.reproweb_automatico,
            "actividades_mosto": list(p.actividades_mosto),
        }

    def catalogo(self) -> dict[str, Any]:
        p = self.parametros()
        acceso, motivo = self._acceso(p, descifrar=False)
        return {
            "empresas": list(EMPRESAS), "tipos_comprobante": {str(k): v for k, v in TIPOS_COMPROBANTE.items()},
            "autorizaciones": AUTORIZACIONES, "monedas": MONEDAS, "tipos_actividad": TIPOS_ACTIVIDAD, "estados": {e.value: n for e, n in NOMBRES_ESTADO.items()},
            "controles": [{"numero": int(c), "nombre": NOMBRES_CONTROL[c], "descripcion": DESCRIPCION_CONTROL[c],
                           "activo": int(c) in p.controles_activos} for c in Control],
            "enlaces_impositivo": list(p.enlaces_impositivo), "ambiente": p.ambiente,
            "ambiente_nombre": AMBIENTES[p.ambiente],
            "faltantes": [m for m in (
                motivo if acceso is None else "",
                *(f"Falta cargar en Parámetros el CUIT de {e}." for e in EMPRESAS if not p.cuit_empresas.get(e)),
            ) if m],
            "padrones": self.padrones_info(),
            # La foto de una factura sin QR se manda a una IA externa sólo si se autorizó en el servidor.
            "lectura_ia_externa": bool(self.lector and self.lector.ia_externa),
        }

    # --- Facturas --------------------------------------------------------
    def obtener(self, factura_id: str) -> Factura:
        factura = self.repo.facturas.get(factura_id)
        if factura is None:
            raise LookupError("No existe esa factura.")
        return factura

    def crear_factura(self, datos: dict[str, Any], actor: str) -> Factura:
        fecha = datos["fecha"]
        if fecha > _dia(self._reloj()):
            raise ValueError("La fecha de la factura no puede ser posterior a hoy.")
        autorizacion = datos["autorizacion"]
        factura = Factura(
            uuid4().hex, datos["empresa"], "".join(str(datos["cuit_emisor"]).split()).replace("-", ""),
            (datos.get("razon_social") or "").strip(), int(datos["tipo_comprobante"]), int(datos["punto_venta"]),
            int(datos["numero"]), fecha, float(datos["importe_total"]), autorizacion,
            "".join((datos.get("codigo_autorizacion") or "").split()), actor, self._reloj(),
            moneda=datos.get("moneda") or "PES",
            cotizacion=1.0 if datos.get("cotizacion") is None else float(datos["cotizacion"]),
            tipo_actividad=tipo_actividad(datos),
        )
        with self._bloqueo:
            if any((f.empresa, f.cuit_emisor, f.tipo_comprobante, f.punto_venta, f.numero)
                   == (factura.empresa, factura.cuit_emisor, factura.tipo_comprobante, factura.punto_venta,
                       factura.numero) for f in self.repo.facturas.values()):
                raise ValueError("Esa factura ya está cargada para esa empresa.")
            self.repo.facturas[factura.id] = factura
        return factura

    def listar(self, solo_alertas: bool = False) -> list[dict[str, Any]]:
        facturas = sorted(self.repo.facturas.values(), key=lambda f: f.cargada_en, reverse=True)
        return [self.vista(f) for f in facturas if not solo_alertas or f.alerta]

    def vista(self, factura: Factura) -> dict[str, Any]:
        controles = []
        for control in Control:
            r = factura.resultado(control)
            controles.append({
                "numero": int(control), "nombre": NOMBRES_CONTROL[control],
                "estado": r.estado.value if r else "sin_correr",
                "estado_nombre": NOMBRES_ESTADO[r.estado] if r else "Sin controlar",
                "detalle": r.detalle if r else "", "fuente": r.fuente if r else "",
                "fecha": r.fecha if r else None, "actor": r.actor if r else "", "nota": r.nota if r else "",
                "archivo": f"{r.archivo}.pdf" if r and r.archivo else "",
                "puede_subir": r is not None and (control is Control.IMPOSITIVO or r.estado in _SUBIBLES),
            })
        return {
            "id": factura.id, "empresa": factura.empresa, "cuit_emisor": factura.cuit_emisor,
            "razon_social": factura.razon_social, "tipo_comprobante": factura.tipo_comprobante,
            "tipo_nombre": TIPOS_COMPROBANTE[factura.tipo_comprobante], "punto_venta": factura.punto_venta,
            "numero": factura.numero, "comprobante": factura.comprobante, "fecha": factura.fecha,
            "importe_total": factura.importe_total, "moneda": factura.moneda, "cotizacion": factura.cotizacion,
            "importe_pesos": factura.importe_pesos, "importe_texto": factura.importe_texto,
            "autorizacion": factura.autorizacion,
            "autorizacion_nombre": AUTORIZACIONES[factura.autorizacion],
            "codigo_autorizacion": factura.codigo_autorizacion, "cargada_por": factura.cargada_por,
            "cargada_en": factura.cargada_en, "alerta": factura.alerta, "controles": controles,
            "controlada": bool(factura.resultados), "tiene_foto": _clave_foto(factura.id) in self.repo.archivos,
            "es_uva": factura.es_uva, "tipo_actividad": factura.tipo_actividad,
            "tipo_actividad_nombre": TIPOS_ACTIVIDAD[factura.tipo_actividad],
            "archivo_factura": ("pdf" if (c := self.repo.archivos.get(_clave_foto(factura.id))) and c.startswith(b"%PDF-")
                                else "foto" if c else ""),
        }

    # --- Controles -------------------------------------------------------
    def correr(self, factura_id: str, actor: str) -> Factura:
        factura = self.obtener(factura_id)
        p = self.parametros()
        acceso, motivo = self._acceso(p)
        constancias: dict[str, Constancia] = {}  # una consulta por corrida para los controles 2 y 6
        resultados = tuple(self._correr_uno(c, factura, p, acceso, motivo, actor, constancias) for c in Control)
        with self._bloqueo:
            actual = replace(self.obtener(factura_id), resultados=resultados)
            self.repo.facturas[actual.id] = actual
        return actual

    def _resultado(self, control: Control, estado: Estado, detalle: str, actor: str, fuente: str = "") -> Resultado:
        return Resultado(control, estado, detalle, fuente, self._reloj(), actor)

    def _correr_uno(self, control: Control, factura: Factura, p: Parametros, acceso: AccesoARCA | None,
                    motivo: str, actor: str, constancias: dict[str, Constancia] | None = None) -> Resultado:
        constancias = {} if constancias is None else constancias
        previo = factura.resultado(control)
        if int(control) not in p.controles_activos:
            return self._resultado(control, Estado.NO_APLICA, "Este control está apagado en Parámetros.", actor)
        if control is Control.IMPOSITIVO:
            return self._impositivo(factura, previo, p, acceso, motivo, actor, constancias)
        if control is Control.ACTIVIDAD:
            if factura.tipo_actividad not in {"uva", "mosto"}:
                return self._resultado(control, Estado.NO_APLICA, "No es una factura de uva ni de mosto.", actor)
            if not p.actividades(factura.tipo_actividad):
                return self._resultado(control, Estado.SIN_CONFIGURAR,
                                       "Faltan en Parámetros los códigos de actividad admitidos para "
                                       f"{factura.tipo_actividad}.", actor)
        if control is Control.COMPROBANTE and factura.autorizacion == "CF":
            if p.excluir_controlador_fiscal:
                return self._resultado(control, Estado.NO_APLICA,
                                       "Factura de controlador fiscal: según Parámetros no se controla.", actor)
            if previo is not None and previo.archivo and previo.estado in {Estado.OK, Estado.ALERTA}:
                return previo
            return self._resultado(control, Estado.PENDIENTE,
                                   "ARCA no constata por servicio web las facturas de controlador fiscal: "
                                   "controlala a mano y subí el PDF.", actor)
        try:
            if control in {Control.INSCRIPCION, Control.COMPROBANTE, Control.ACTIVIDAD}:
                cuit_empresa = p.cuit_empresas.get(factura.empresa, "")
                if acceso is None or self.conector is None:
                    return self._resultado(control, Estado.SIN_CONFIGURAR, motivo, actor)
                if not cuit_empresa:
                    return self._resultado(control, Estado.SIN_CONFIGURAR,
                                           f"Falta cargar en Parámetros el CUIT de {factura.empresa}.", actor)
                ambiente = AMBIENTES[p.ambiente]
                # Se consulta con el CUIT dueño del certificado: ARCA no deja delegar estos servicios
                # web a una persona, y ninguno de los dos exige ser la empresa. La empresa va como
                # receptora de la factura en la constatación.
                if control is Control.INSCRIPCION:
                    estado, detalle = evaluar_constancia(self._constancia(acceso, p, factura.cuit_emisor, constancias))
                    fuente = f"ARCA, constancia de inscripción (padrón A5), {ambiente}"
                elif control is Control.ACTIVIDAD:
                    tipo = factura.tipo_actividad
                    codigos = p.actividades(tipo)
                    estado, detalle = evaluar_actividad(self._constancia(acceso, p, factura.cuit_emisor, constancias),
                                                        codigos, tipo)
                    fuente = (f"ARCA, actividades de la constancia de inscripción (padrón A5), {ambiente}; "
                              f"lista de {tipo} de Parámetros: {', '.join(codigos)}")
                else:
                    estado, detalle = evaluar_constatacion(
                        self.conector.constatar(acceso, p.cuit_representante, factura, cuit_empresa),
                        factura.autorizacion)
                    fuente = f"ARCA, constatación de comprobantes (WSCDC), {ambiente}"
            else:
                padron = self._padron("apocrifas" if control is Control.APOCRIFAS else "rg18")
                if control is Control.APOCRIFAS:
                    estado, detalle = evaluar_apocrifa(padron, factura.cuit_emisor)
                else:
                    estado, detalle = evaluar_rg18(padron, factura.cuit_emisor, factura.fecha)
                fuente = (f"ARCA, listado completo de {PADRONES[padron.nombre].lower()} "
                          f"bajado el {_hora(padron.descargado_en)} de {padron.url}")
        except ErrorARCA as exc:
            _registro.warning("Control %s de la factura %s: %s", int(control), factura.id, exc)
            return self._resultado(control, Estado.ERROR, str(exc)[:300] or _FALLA_ARCA, actor)
        except Exception:  # noqa: BLE001 - una consulta caída no frena los demás controles
            _registro.exception("Control %s de la factura %s falló.", int(control), factura.id)
            return self._resultado(control, Estado.ERROR, _FALLA_ARCA, actor)
        resultado = self._resultado(control, estado, detalle, actor, fuente)
        return self._guardar_pdf(factura, resultado, p)

    def _constancia(self, acceso: AccesoARCA, p: Parametros, cuit: str, cache: dict[str, Constancia]) -> Constancia:
        if cuit not in cache:
            assert self.conector is not None
            cache[cuit] = self.conector.constancia(acceso, p.cuit_representante, cuit)
        return cache[cuit]

    def _impositivo(self, factura: Factura, previo: Resultado | None, p: Parametros, acceso: AccesoARCA | None,
                    motivo: str, actor: str, constancias: dict[str, Constancia] | None = None) -> Resultado:
        """Reproweb por servicio web con el CUIT de la empresa; si no se puede, a mano como antes."""
        control = Control.IMPOSITIVO
        if previo is not None and previo.archivo and previo.estado in {Estado.OK, Estado.ALERTA} \
                and previo.fuente.startswith("ARCA con clave fiscal"):
            return previo  # lo que se subió a mano no se pisa
        cuit_empresa = p.cuit_empresas.get(factura.empresa, "")
        if not p.reproweb_automatico:
            return self._manual(factura, previo, actor)
        if acceso is None or self.conector is None or not cuit_empresa:
            falta = motivo if acceso is None or self.conector is None else \
                f"Falta cargar en Parámetros el CUIT de {factura.empresa}."
            return self._manual(factura, previo, actor, f"Reproweb automático: {falta}")
        try:
            calificacion = self.conector.reproweb(acceso, cuit_empresa, factura.cuit_emisor, _periodo(self._reloj()))
        except ErrorARCA as exc:
            _registro.warning("Reproweb de la factura %s: %s", factura.id, exc)
            return self._manual(factura, previo, actor, str(exc)[:300])
        except Exception:  # noqa: BLE001 - si falla, queda a mano como antes
            _registro.exception("Reproweb de la factura %s falló.", factura.id)
            return self._manual(factura, previo, actor, _FALLA_ARCA)
        estado, detalle = evaluar_reproweb(calificacion)
        fuente = (f"ARCA, Reproweb (servicio web wsagr, RG 4035), consulta de {factura.empresa} "
                  f"(CUIT {cuit_empresa}), {AMBIENTES[p.ambiente]}")
        cache = {} if constancias is None else constancias
        # Mismos datos y en el mismo orden que la «Consulta Puntual» de Reproweb en la página de ARCA.
        consulta = filas_consulta_reproweb(
            calificacion, factura.cuit_emisor,
            self._nombre(acceso, p, factura.cuit_emisor, cache) or factura.razon_social,
            cuit_empresa, self._nombre_empresa(acceso, p, cuit_empresa, cache) or factura.empresa)
        return self._guardar_pdf(factura, self._resultado(control, estado, detalle, actor, fuente), p, consulta)

    def _nombre_empresa(self, acceso: AccesoARCA, p: Parametros, cuit: str, cache: dict[str, Constancia]) -> str:
        """La razón social de ENAV o JUVIAR casi no cambia: se pide a ARCA una vez y se recuerda."""
        nombres: dict[str, str] = self.__dict__.setdefault("_nombres_empresas", {})
        if not nombres.get(cuit):
            nombres[cuit] = self._nombre(acceso, p, cuit, cache)
        return nombres[cuit]

    def _nombre(self, acceso: AccesoARCA, p: Parametros, cuit: str, cache: dict[str, Constancia]) -> str:
        """Razón social según el padrón de ARCA, para la constancia. Si no se puede, queda vacía."""
        try:
            return self._constancia(acceso, p, cuit, cache).razon_social.strip()
        except Exception:  # noqa: BLE001 - el nombre es de ayuda: sin él la constancia igual sale
            _registro.info("Sin razón social de ARCA para la constancia de Reproweb.")
            return ""

    def _manual(self, factura: Factura, previo: Resultado | None, actor: str, motivo: str = "") -> Resultado:
        control = Control.IMPOSITIVO
        if previo is not None and previo.archivo and previo.estado in {Estado.OK, Estado.ALERTA}:
            return previo
        # Si ese día ya se subió la constancia del mismo proveedor con otra factura, se reusa.
        hoy = _dia(self._reloj())
        for otra in self.repo.facturas.values():
            r = otra.resultado(control)
            if (otra.id != factura.id and otra.cuit_emisor == factura.cuit_emisor and r is not None and r.archivo
                    and r.estado in {Estado.OK, Estado.ALERTA} and _dia(r.fecha) == hoy
                    and (contenido := self.repo.archivos.get(f"{otra.id}:{int(control)}"))):
                self.repo.archivos[f"{factura.id}:{int(control)}"] = contenido
                return replace(r, detalle=f"{r.detalle} Constancia del día, subida con {otra.comprobante}.")
        return self._resultado(control, Estado.PENDIENTE,
                               "Falta subir el PDF de ARCA (Reproweb, consulta puntual)."
                               + (f" {motivo}" if motivo else ""), actor)

    def _guardar_pdf(self, factura: Factura, r: Resultado, p: Parametros,
                     consulta: list[tuple[str, str]] | None = None) -> Resultado:
        nombre = nombre_pdf(factura.cuit_emisor, r.control, _dia(r.fecha), factura.numero)
        filas = [
            ("Resultado", NOMBRES_ESTADO[r.estado]),
            ("Detalle", r.detalle),
            ("Empresa que recibió la factura", f"{factura.empresa} (CUIT {p.cuit_empresas.get(factura.empresa) or 'sin cargar'})"),
            ("Proveedor", f"{factura.razon_social or 'Sin razón social cargada'} (CUIT {factura.cuit_emisor})"),
            ("Comprobante", factura.comprobante),
            ("Fecha de la factura", factura.fecha.strftime("%d/%m/%Y")),
            ("Importe total", factura.importe_texto),
            ("Autorización", f"{AUTORIZACIONES[factura.autorizacion]} {factura.codigo_autorizacion}".strip()),
            ("Fuente consultada", r.fuente),
            ("Fecha y hora de la consulta", _hora(r.fecha)),
            ("Consultó", r.actor),
        ]
        titulo = f"Control {int(r.control)}: {NOMBRES_CONTROL[r.control]}"
        if consulta:
            contenido = self.pdf.constancia(titulo, filas, r.estado is Estado.ALERTA, consulta=consulta,
                                            momento=_fecha_larga(r.fecha))
        else:
            contenido = self.pdf.constancia(titulo, filas, r.estado is Estado.ALERTA)
        self.repo.archivos[f"{factura.id}:{int(r.control)}"] = contenido
        return replace(r, archivo=nombre)

    def subir_constancia(self, factura_id: str, numero: int, contenido: bytes, resultado: str, nota: str,
                         actor: str) -> Factura:
        control = Control(numero)
        if not contenido.startswith(b"%PDF-"):
            raise ValueError("El archivo tiene que ser un PDF.")
        if len(contenido) > MAXIMO_PDF:
            raise ValueError("El PDF es muy grande: el máximo es 10 MB.")
        if resultado not in {"ok", "alerta"}:
            raise ValueError("Elegí si el control dio bien o con alerta.")
        nota = (nota or "").strip()[:300]
        if resultado == "alerta" and not nota:
            raise ValueError("Escribí qué encontraste en ARCA.")
        with self._bloqueo:
            factura = self.obtener(factura_id)
            previo = factura.resultado(control)
            if previo is None:
                raise ValueError("Primero corré los controles de la factura.")
            if control is not Control.IMPOSITIVO and previo.estado not in _SUBIBLES:
                raise ValueError("Este control ya tiene resultado de ARCA: no se reemplaza a mano.")
            ahora = self._reloj()
            nuevo = Resultado(control, Estado(resultado),
                              "Controlado a mano en ARCA con clave fiscal." + (f" {nota}" if nota else ""),
                              "ARCA con clave fiscal: PDF subido por quien hizo el control", ahora, actor,
                              nombre_pdf(factura.cuit_emisor, control, _dia(ahora), factura.numero), nota)
            self.repo.archivos[f"{factura.id}:{int(control)}"] = contenido
            actual = replace(factura, resultados=tuple(nuevo if r.control == control else r
                                                       for r in factura.resultados))
            self.repo.facturas[actual.id] = actual
        return actual

    def constancias_zip(self, factura_id: str) -> tuple[str, bytes]:
        """Todas las constancias de la factura (y la factura misma) en un solo archivo."""
        factura = self.obtener(factura_id)
        salida = io.BytesIO()
        with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as zip_:
            for r in factura.resultados:
                if r.archivo and (contenido := self.repo.archivos.get(f"{factura.id}:{int(r.control)}")):
                    zip_.writestr(f"{r.archivo}.pdf", contenido)
            if original := self.repo.archivos.get(_clave_foto(factura.id)):
                extension = {"application/pdf": "pdf", "image/png": "png", "image/webp": "webp"}.get(
                    validar_archivo(original), "jpg")
                zip_.writestr(f"factura_{factura.cuit_emisor}_{factura.punto_venta:05d}-{factura.numero:08d}.{extension}",
                              original)
        nombre = re.sub(r"[^A-Za-z0-9_-]", "_", f"constancias_{factura.cuit_emisor}_{factura.numero:08d}")
        return f"{nombre}.zip", salida.getvalue()

    def marcar_tipo(self, factura_id: str, tipo: str, actor: str) -> Factura:
        """Marca la factura como de uva, de mosto o ninguna y vuelve a correr los controles."""
        if tipo not in TIPOS_ACTIVIDAD:
            raise ValueError("Elegí si la factura es de uva, de mosto o ninguna.")
        with self._bloqueo:
            factura = self.obtener(factura_id)
            if factura.tipo_actividad == tipo:
                return factura
            self.repo.facturas[factura.id] = replace(factura, tipo_actividad=tipo, es_uva=tipo == "uva")
        return self.correr(factura_id, actor)

    def marcar_uva(self, factura_id: str, es_uva: bool, actor: str) -> Factura:
        """Como antes del mosto: marca (o desmarca) la factura como de uva."""
        return self.marcar_tipo(factura_id, "uva" if es_uva else "ninguna", actor)

    def archivo(self, factura_id: str, numero: int) -> tuple[str, bytes]:
        factura = self.obtener(factura_id)
        r = factura.resultado(Control(numero))
        contenido = self.repo.archivos.get(f"{factura.id}:{int(numero)}") if r and r.archivo else None
        if r is None or contenido is None:
            raise LookupError("Ese control no tiene PDF guardado.")
        return f"{r.archivo}.pdf", contenido

    # --- Desde el celular: foto de la factura ---------------------------
    def buscar_factura(self, cuit_emisor: str, tipo: int, punto_venta: int, numero: int) -> Factura | None:
        """Misma factura = mismo emisor, tipo, punto de venta y número (sin importar la empresa)."""
        # Igual que en el alta: el CUIT se guarda sin espacios ni guiones.
        clave = ("".join(str(cuit_emisor).split()).replace("-", ""), int(tipo), int(punto_venta), int(numero))
        return next((f for f in self.repo.facturas.values()
                     if (f.cuit_emisor, f.tipo_comprobante, f.punto_venta, f.numero) == clave), None)

    def empresa_de(self, cuit: str) -> str | None:
        """Qué empresa del grupo es el receptor, según los CUIT cargados en Parámetros."""
        return next((e for e, c in self.parametros().cuit_empresas.items() if c and c == cuit), None)

    def _registrar(self, datos: dict[str, Any], foto: bytes, actor: str,
                   empresas: tuple[str, ...] | None = None) -> dict[str, Any]:
        """Da de alta la factura con el alta de siempre (o toma la que ya estaba), guarda la foto y controla.

        Con ``empresas`` (quien sube con PIN) sólo se da de alta en esas empresas, y una factura que
        ya cargó otra persona no se toca: se devuelve tal cual para que la API la muestre recortada.
        """
        with self._bloqueo:
            factura = self.buscar_factura(datos["cuit_emisor"], datos["tipo_comprobante"], datos["punto_venta"],
                                          datos["numero"])
            ya_cargada = factura is not None
            if factura is not None and empresas is not None and factura.cargada_por != actor:
                return {"estado": "listo", "ya_cargada": True, "factura": self.vista(factura)}
            if factura is None:
                if empresas is not None and datos.get("empresa") not in empresas:
                    raise PermissionError(f"No tenés permiso para cargar facturas de {datos.get('empresa') or 'esa empresa'}.")
                factura = self.crear_factura(datos, actor)
            if _clave_foto(factura.id) not in self.repo.archivos:
                self.repo.archivos[_clave_foto(factura.id)] = foto
        # Una factura que ya estaba con controles se muestra como está: no se vuelve a consultar.
        if not factura.resultados:
            factura = self.correr(factura.id, actor)
        return {"estado": "listo", "ya_cargada": ya_cargada, "factura": self.vista(factura)}

    def cargar_desde_qr(self, texto_qr: str, foto: bytes, empresa: str | None, actor: str,
                        empresas: tuple[str, ...] | None = None, es_uva: bool = False,
                        tipo: str | None = None) -> dict[str, Any]:
        """Con el QR de ARCA los datos son los autorizados: se da de alta y se controla sin más."""
        validar_archivo(foto)
        qr = leer_qr(texto_qr)
        datos = {
            "cuit_emisor": qr.cuit_emisor, "razon_social": "", "tipo_comprobante": qr.tipo_comprobante,
            "punto_venta": qr.punto_venta, "numero": qr.numero, "fecha": qr.fecha, "importe_total": qr.importe_total,
            "moneda": qr.moneda, "cotizacion": qr.cotizacion, "autorizacion": qr.autorizacion, "codigo_autorizacion": qr.codigo_autorizacion,
            "tipo_actividad": tipo_actividad({"tipo_actividad": tipo, "es_uva": es_uva}),
        }
        receptora = self.empresa_de(qr.nro_doc_receptor) if qr.nro_doc_receptor else None
        elegida = receptora or empresa
        if elegida is None and self.buscar_factura(qr.cuit_emisor, qr.tipo_comprobante, qr.punto_venta,
                                                   qr.numero) is None:
            # El receptor del QR no es ninguna de las dos empresas (o falta su CUIT en Parámetros).
            return {"estado": "elegir_empresa", "datos": {**datos, "nro_doc_receptor": qr.nro_doc_receptor}}
        # Sin empresa sólo se llega acá si la factura ya estaba: se toma la cargada y la empresa no se usa.
        return self._registrar({**datos, "empresa": elegida or ""}, foto, actor, empresas)

    def buscar_qr_en_foto(self, foto: bytes) -> str | None:
        """Segundo intento de leer el QR, en el servidor: lee códigos borrosos que el celular no lee.

        Devuelve el texto del primer QR que sea de una factura electrónica de ARCA válida.
        """
        if self.lector_qr is None:
            return None
        imagenes = [foto]
        if foto.startswith(b"%PDF-"):
            imagenes = self.paginas_pdf.imagenes(foto) if self.paginas_pdf is not None else []
        textos: list[str] = []
        for imagen in imagenes:
            try:
                textos += self.lector_qr.leer(imagen)
            except Exception:  # noqa: BLE001 - si el lector falla se sigue con la lectura del texto
                _registro.exception("No se pudo buscar el QR de la factura en el servidor.")
        for texto in textos:
            try:
                leer_qr(texto)
            except QRInvalido:
                continue
            return texto
        return None

    def leer_foto(self, foto: bytes, actor: str, empresa: str | None = None, modo: str = "todo",
                  empresas: tuple[str, ...] | None = None, tipo_factura: str | None = None) -> dict[str, Any]:
        """Foto en la que el celular no encontró el QR.

        Primero se busca el QR en el servidor (``modo`` «todo» o «solo_qr»): si aparece uno de ARCA
        se sigue igual que con el QR leído en el celular (alta y controles, o elegir la empresa) y la
        respuesta trae además ``qr`` con el texto leído. Si no, se lee el texto de la foto (``modo``
        «todo» o «solo_texto») y se proponen los datos: no da de alta ni controla nada.
        """
        tipo = validar_archivo(foto)
        if modo not in {"todo", "solo_qr", "solo_texto"}:
            raise ValueError("Modo de lectura desconocido.")
        if modo != "solo_texto" and (texto_qr := self.buscar_qr_en_foto(foto)):
            _registro.info("QR de la factura leído en el servidor (%s).", actor)
            return {**self.cargar_desde_qr(texto_qr, foto, empresa, actor, empresas, tipo=tipo_factura), "qr": texto_qr}
        texto, motor, aviso = "", "ninguno", ""
        if modo == "solo_qr":
            return {"datos": extraer_datos("", {}, _dia(self._reloj())), "motor": motor, "texto_detectado": False,
                    "mensaje": "No se encontró el QR en la foto."}
        if tipo == PDF and self.paginas_pdf is not None:
            # La factura electrónica en PDF trae el texto: se lee directo, sin OCR ni IA.
            texto, motor = self.paginas_pdf.texto(foto), "pdf"
            if not texto.strip() and (paginas := self.paginas_pdf.imagenes(foto)):
                foto, tipo = paginas[0], "image/png"  # PDF escaneado: se lee la primera hoja como foto
        if not texto.strip() and self.lector is not None and tipo != PDF:
            if self.lector.ia_externa:
                _registro.info("Foto de factura enviada a IA externa por %s.", actor)
            try:
                texto, motor = self.lector.leer(foto, tipo)
            except RuntimeError as exc:
                aviso = str(exc)
        p = self.parametros()
        datos = extraer_datos(texto, p.cuit_empresas, _dia(self._reloj()))
        encontrados = sum(v is not None for v in datos.values())
        return {
            "datos": datos, "motor": motor, "texto_detectado": bool(texto.strip()),
            "mensaje": aviso or ("No se pudo leer el texto de la foto: cargá los datos mirando la factura."
                                 if not texto.strip() else
                                 "Revisá cada dato contra la factura y corregí lo que haga falta."
                                 if encontrados else
                                 "Se leyó la foto pero no se encontraron los datos: cargalos mirando la factura."),
        }

    def cargar_confirmada(self, datos: dict[str, Any], foto: bytes, actor: str,
                          empresas: tuple[str, ...] | None = None) -> dict[str, Any]:
        """Datos sin QR que la persona ya revisó: se da de alta y se controla."""
        validar_archivo(foto)
        return self._registrar(datos, foto, actor, empresas)

    def facturas_por_actor(self) -> dict[str, int]:
        """Cuántas facturas cargó cada quien (para la lista de personas que suben con PIN)."""
        cuentas: dict[str, int] = {}
        for factura in self.repo.facturas.values():
            cuentas[factura.cargada_por] = cuentas.get(factura.cargada_por, 0) + 1
        return cuentas

    def foto(self, factura_id: str) -> tuple[str, bytes]:
        self.obtener(factura_id)
        contenido = self.repo.archivos.get(_clave_foto(factura_id))
        if contenido is None:
            raise LookupError("Esa factura no tiene foto.")
        return validar_archivo(contenido), contenido

    # --- Listados completos de ARCA -------------------------------------
    def _padron(self, nombre: str) -> Padron:
        padron = self._padrones.get(nombre) or self.repo.padrones.get(nombre)
        if padron is None:
            padron = self.actualizar_padron(nombre)
        self._padrones[nombre] = padron
        return padron

    def actualizar_padron(self, nombre: str) -> Padron:
        if nombre not in PADRONES:
            raise LookupError("No existe ese listado.")
        p = self.parametros()
        url = p.url_apocrifas if nombre == "apocrifas" else p.url_rg18
        try:
            generado, registros = self.descargas.descargar(nombre, url)
        except (ErrorARCA, ValueError):
            raise
        except Exception as exc:
            _registro.warning("No se pudo bajar el listado %s de %s: %s", nombre, url, exc)
            raise ErrorARCA(f"No se pudo bajar de ARCA el listado de {PADRONES[nombre].lower()}.") from exc
        if not registros:
            raise ErrorARCA(f"El listado de {PADRONES[nombre].lower()} vino vacío: se mantiene el anterior.")
        padron = Padron(nombre, url, self._reloj(), generado, registros)
        self.repo.padrones[nombre] = padron
        self._padrones[nombre] = padron
        return padron

    def actualizar_vencidos(self, horas: float = 24) -> list[str]:
        """Baja los listados que no se actualizaron en las últimas ``horas``; devuelve los bajados."""
        bajados = []
        for nombre in PADRONES:
            padron = self.repo.padrones.get(nombre)
            if padron is not None and self._reloj() - padron.descargado_en < timedelta(hours=horas):
                continue
            try:
                self.actualizar_padron(nombre)
                bajados.append(nombre)
            except Exception:  # noqa: BLE001 - si uno falla se intenta el otro
                _registro.exception("No se pudo actualizar el listado %s.", nombre)
        return bajados

    def padrones_info(self) -> list[dict[str, Any]]:
        info = []
        for nombre, titulo in PADRONES.items():
            padron = self._padrones.get(nombre) or self.repo.padrones.get(nombre)
            if padron is not None:
                self._padrones[nombre] = padron
            info.append({"nombre": nombre, "titulo": titulo,
                         "descargado_en": padron.descargado_en if padron else None,
                         "generado": padron.generado if padron else "",
                         "cuits": len(padron.registros) if padron else 0})
        return info

    # --- Certificado de ARCA --------------------------------------------
    def _herramientas(self) -> tuple[Certificados, Cifrador]:
        if self.cifrador is None or self.certificados is None:
            raise FaltaClaveServidor("Falta configurar SJ_CLAVE_PARAMETROS en el servidor.")
        return self.certificados, self.cifrador

    def _acceso(self, p: Parametros, descifrar: bool = True) -> tuple[AccesoARCA | None, str]:
        credencial = self.repo.credenciales.get(f"activa:{p.ambiente}")
        if credencial is None:
            return None, f"Falta cargar en Parámetros el certificado de ARCA para {AMBIENTES[p.ambiente].lower()}."
        if credencial.cuit != p.cuit_representante:
            return None, "El certificado cargado es de otro CUIT: generá uno nuevo en Parámetros."
        if credencial.vence is not None and credencial.vence <= self._reloj():
            return None, "El certificado de ARCA venció: generá uno nuevo en Parámetros."
        if self.cifrador is None:
            return None, "Falta configurar la clave del servidor para usar el certificado."
        if not descifrar:
            return AccesoARCA(p.ambiente, credencial.certificado_pem, ""), ""
        return AccesoARCA(p.ambiente, credencial.certificado_pem,
                          self.cifrador.descifrar(credencial.clave_cifrada)), ""

    def estado_certificado(self) -> dict[str, Any]:
        """Sólo datos para mostrar: la clave privada nunca sale de acá."""
        p = self.parametros()
        activa = self.repo.credenciales.get(f"activa:{p.ambiente}")
        pendiente = self.repo.credenciales.get(f"pendiente:{p.ambiente}")
        return {
            "ambiente": p.ambiente, "ambiente_nombre": AMBIENTES[p.ambiente], "cuit": p.cuit_representante,
            "servidor_listo": self.cifrador is not None and self.certificados is not None,
            "activo": None if activa is None else {
                "cuit": activa.cuit, "alias": activa.alias, "sujeto": activa.sujeto, "vence": activa.vence,
                "vencido": activa.vence is not None and activa.vence <= self._reloj(),
                "cargado_por": activa.cargado_por, "cargado_en": activa.cargado_en,
            },
            "pedido": None if pendiente is None else {
                "cuit": pendiente.cuit, "alias": pendiente.alias, "pedido_por": pendiente.pedido_por,
                "pedido_en": pendiente.pedido_en,
            },
        }

    def generar_pedido(self, actor: str) -> str:
        """Genera la clave privada en el servidor (queda cifrada) y devuelve sólo el pedido (CSR)."""
        certificados, cifrador = self._herramientas()
        p = self.parametros()
        alias = "suitejuviar" if p.ambiente == "produccion" else "suitejuviarhomo"
        clave, csr = certificados.generar_pedido(p.cuit_representante, alias, "Suite Juviar")
        self.repo.credenciales[f"pendiente:{p.ambiente}"] = Credencial(
            p.cuit_representante, alias, cifrador.cifrar(clave), csr, actor, self._reloj())
        return csr

    def pedido(self) -> tuple[str, str]:
        p = self.parametros()
        pendiente = self.repo.credenciales.get(f"pendiente:{p.ambiente}")
        if pendiente is None:
            raise LookupError("No hay un pedido de certificado generado.")
        return f"pedido_{pendiente.alias}_{pendiente.cuit}.csr", pendiente.csr_pem

    def cargar_certificado(self, certificado_pem: str, actor: str) -> dict[str, Any]:
        certificados, cifrador = self._herramientas()
        p = self.parametros()
        if "BEGIN CERTIFICATE" not in certificado_pem or len(certificado_pem) > 20000:
            raise ValueError("Subí el archivo .crt (o .pem) que te dio ARCA.")
        if "PRIVATE KEY" in certificado_pem:
            raise ValueError("Ese archivo trae una clave privada: no la subas. Subí sólo el certificado de ARCA.")
        error = "El certificado no corresponde al último pedido generado en Gestión."
        for clave in (f"pendiente:{p.ambiente}", f"activa:{p.ambiente}"):
            credencial = self.repo.credenciales.get(clave)
            if credencial is None:
                continue
            try:
                datos = certificados.leer_certificado(certificado_pem, cifrador.descifrar(credencial.clave_cifrada))
            except ValueError as exc:
                error = str(exc)
                continue
            if datos.cuit != credencial.cuit:
                raise ValueError(f"El certificado es del CUIT {datos.cuit or 'desconocido'}, "
                                 f"no del representante {credencial.cuit}.")
            if datos.vence <= self._reloj():
                raise ValueError("El certificado ya está vencido.")
            self.repo.credenciales[f"activa:{p.ambiente}"] = replace(
                credencial, certificado_pem=certificado_pem.strip(), sujeto=datos.sujeto, vence=datos.vence,
                cargado_por=actor, cargado_en=self._reloj())
            if clave.startswith("pendiente"):
                del self.repo.credenciales[clave]
            return self.estado_certificado()
        raise ValueError(error)
