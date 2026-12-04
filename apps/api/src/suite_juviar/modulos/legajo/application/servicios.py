from __future__ import annotations

from collections.abc import Callable, MutableMapping
from dataclasses import asdict
from datetime import UTC, date, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from ..domain.modelos import (
    MESES_VIGENCIA_DDJJ_DOMICILIO,
    TIPO_DDJJ_DOMICILIO,
    TIPO_FOTO,
    TOPE_FOTO,
    TOPE_PAPEL_DDJJ,
    Adjunto,
    DomicilioDeclarado,
    normalizar_correo,
    tipo_de_imagen,
    tipo_de_papel,
    vigente,
)
from ..domain.puertos import FuenteLegajos, RepositorioAdjuntos, RepositorioCorreos

ZONA = ZoneInfo("America/Argentina/San_Juan")
CLAVE_MESES_DDJJ = "meses_vigencia_ddjj_domicilio"


def hoy_local() -> date:
    return datetime.now(ZONA).date()


class GestionarLegajo:
    def __init__(self, legajos: FuenteLegajos, adjuntos: RepositorioAdjuntos,
                 correos: RepositorioCorreos | None = None,
                 fotos: MutableMapping[str, str] | None = None,
                 domicilios: MutableMapping[str, tuple] | None = None,
                 parametros: MutableMapping[str, object] | None = None,
                 hoy: Callable[[], date] = hoy_local):
        self.legajos = legajos
        self.adjuntos = adjuntos
        self.correos: RepositorioCorreos = correos if correos is not None else {}
        # Foto actual por legajo (id del adjunto cifrado) e historial de DDJJ de domicilio.
        self.fotos: MutableMapping[str, str] = fotos if fotos is not None else {}
        self.domicilios: MutableMapping[str, tuple] = domicilios if domicilios is not None else {}
        self.parametros: MutableMapping[str, object] = parametros if parametros is not None else {}
        self._hoy = hoy

    def correo_de(self, legajo: str) -> str | None:
        """Correo de contacto cargado por RRHH; si no hay, el mail del Excel de Nexus; None si no tiene."""
        propio = self.correos.get(legajo)
        if propio:
            return propio
        persona = self.legajos.obtener(legajo)
        return getattr(persona, "correo_nexus", "") or None if persona is not None else None

    def cambiar_correo(self, legajo: str, correo: str | None) -> str | None:
        if self.legajos.obtener(legajo) is None:
            raise LookupError("El legajo no existe en la fuente maestra.")
        valor = normalizar_correo(correo)
        if valor is None:
            self.correos.pop(legajo, None)
        else:
            self.correos[legajo] = valor
        return valor

    def ficha(self, legajo: str) -> dict[str, object] | None:
        persona = self.legajos.obtener(legajo)
        if persona is None:
            return None
        formato = "FICHA_ENAV" if persona.empresa.upper() == "ENAV" else "FICHA_JUVIAR"
        return {
            "legajo": persona.legajo,
            "nombre_completo": persona.nombre_completo,
            "empresa": persona.empresa,
            "sector": persona.sector,
            "puesto": persona.puesto,
            "dni": persona.dni,
            "cuil": persona.cuil,
            "convenio": persona.convenio,
            "categoria": persona.categoria,
            "centro_costos": persona.centro_costos,
            "fecha_ingreso": persona.fecha_ingreso,
            "condicion": persona.condicion,
            "correo": self.correos.get(persona.legajo),
            "correo_nexus": persona.correo_nexus or None,
            "tiene_foto": bool(self.fotos.get(persona.legajo)),
            "ddjj_domicilio": self.estado_domicilio(persona.legajo),
            "formato": formato,
            "origen": persona.origen or "Nexus",
            "solo_lectura": True,
        }

    def buscar(self, **filtros):
        return self.legajos.buscar(**filtros)

    def adjuntar(self, legajo: str, nombre: str, contenido: bytes) -> Adjunto:
        if self.legajos.obtener(legajo) is None:
            raise LookupError("El legajo no existe en la fuente maestra.")
        adjunto = Adjunto(str(uuid4()), legajo, nombre, bytes(contenido))
        self.adjuntos.guardar(adjunto)
        return adjunto

    def baja_adjunto(self, adjunto_id: str, motivo: str, actor: str) -> Adjunto:
        adjunto = self.adjuntos.obtener(adjunto_id)
        if adjunto is None:
            raise LookupError("Adjunto inexistente")
        actualizado = adjunto.dar_baja(motivo, actor)
        self.adjuntos.reemplazar(actualizado)
        return actualizado

    def _exigir_persona(self, legajo: str) -> None:
        if self.legajos.obtener(legajo) is None:
            raise LookupError("El legajo no existe en la fuente maestra.")

    # --- Foto del trabajador -------------------------------------------------------------

    def foto(self, legajo: str) -> Adjunto | None:
        adjunto_id = self.fotos.get(legajo)
        adjunto = self.adjuntos.obtener(adjunto_id) if adjunto_id else None
        return adjunto if adjunto is not None and adjunto.activo else None

    def cambiar_foto(self, legajo: str, nombre: str, contenido: bytes, actor: str) -> Adjunto:
        """La foto nueva queda cifrada como las demás; la anterior se da de baja (no se borra)."""
        self._exigir_persona(legajo)
        if not contenido:
            raise ValueError("Falta la foto.")
        if len(contenido) > TOPE_FOTO:
            raise ValueError("La foto pesa más de 5 MB. Sacala de nuevo o elegí una más chica.")
        if tipo_de_imagen(contenido) is None:
            raise ValueError("La foto tiene que ser JPG, PNG o WEBP.")
        anterior = self.foto(legajo)
        nueva = Adjunto(str(uuid4()), legajo, (nombre or "foto").strip()[:120] or "foto", bytes(contenido),
                        tipo=TIPO_FOTO)
        self.adjuntos.guardar(nueva)
        self.fotos[legajo] = nueva.id
        if anterior is not None:
            self.adjuntos.reemplazar(anterior.dar_baja("Reemplazada por una foto nueva", actor))
        return nueva

    def quitar_foto(self, legajo: str, actor: str) -> None:
        anterior = self.foto(legajo)
        if anterior is None:
            raise LookupError("La persona no tiene foto cargada.")
        self.adjuntos.reemplazar(anterior.dar_baja("Foto quitada de la ficha", actor))
        self.fotos.pop(legajo, None)

    # --- Declaración jurada de domicilio -------------------------------------------------

    def meses_vigencia_ddjj(self) -> int:
        valor = self.parametros.get(CLAVE_MESES_DDJJ)
        return valor["meses"] if isinstance(valor, dict) else MESES_VIGENCIA_DDJJ_DOMICILIO

    def vista_parametros(self) -> dict[str, object]:
        valor = self.parametros.get(CLAVE_MESES_DDJJ)
        datos = valor if isinstance(valor, dict) else {}
        return {"meses_vigencia_ddjj_domicilio": self.meses_vigencia_ddjj(),
                "por_defecto": MESES_VIGENCIA_DDJJ_DOMICILIO,
                "actualizado_por": datos.get("actualizado_por"),
                "actualizado_en": datos.get("actualizado_en")}

    def cambiar_meses_vigencia_ddjj(self, meses: int, actor: str) -> dict[str, object]:
        if isinstance(meses, bool) or not isinstance(meses, int) or not 1 <= meses <= 120:
            raise ValueError("La vigencia tiene que ser de 1 a 120 meses.")
        self.parametros[CLAVE_MESES_DDJJ] = {"meses": meses, "actualizado_por": actor,
                                              "actualizado_en": datetime.now(UTC).isoformat()}
        return self.vista_parametros()

    def domicilios_declarados(self, legajo: str) -> list[DomicilioDeclarado]:
        """Historial, de la más nueva a la más vieja."""
        return sorted(self.domicilios.get(legajo, ()), key=lambda d: (d.fecha_declaracion, d.cargada_en),
                      reverse=True)

    def declarar_domicilio(self, legajo: str, datos: dict[str, str], fecha_declaracion: date,
                           nombre_archivo: str, contenido: bytes, actor: str) -> DomicilioDeclarado:
        self._exigir_persona(legajo)
        if fecha_declaracion > self._hoy():
            raise ValueError("La fecha de la declaración no puede ser posterior a hoy.")
        if fecha_declaracion.year < 1990:
            raise ValueError("Revisá la fecha de la declaración.")
        if not contenido:
            raise ValueError("Falta la foto o el PDF del papel firmado.")
        if len(contenido) > TOPE_PAPEL_DDJJ:
            raise ValueError("El papel firmado pesa más de 10 MB. Sacale una foto más liviana.")
        if tipo_de_papel(contenido) is None:
            raise ValueError("El papel firmado tiene que ser una foto (JPG, PNG o WEBP) o un PDF.")
        campos = {k: str(datos.get(k) or "") for k in (
            "calle", "numero", "localidad", "departamento", "provincia",
            "piso_depto", "barrio", "codigo_postal", "referencia")}
        # Se valida antes de guardar el archivo para no dejar papeles sueltos.
        DomicilioDeclarado("-", legajo, fecha_declaracion=fecha_declaracion, adjunto_id="-",
                           cargada_por=actor, cargada_en=datetime.now(UTC), **campos)
        adjunto = Adjunto(str(uuid4()), legajo, (nombre_archivo or "ddjj-domicilio").strip()[:120],
                          bytes(contenido), tipo=TIPO_DDJJ_DOMICILIO)
        self.adjuntos.guardar(adjunto)
        declaracion = DomicilioDeclarado(str(uuid4()), legajo, fecha_declaracion=fecha_declaracion,
                                         adjunto_id=adjunto.id, cargada_por=actor,
                                         cargada_en=datetime.now(UTC), **campos)
        self.domicilios[legajo] = (*self.domicilios.get(legajo, ()), declaracion)
        return declaracion

    def estado_domicilio(self, legajo: str) -> dict[str, object]:
        """Vigente (la última), si está vencida y el historial. Sin declaración: «falta»."""
        historial = self.domicilios_declarados(legajo)
        actual = vigente(historial)
        meses = self.meses_vigencia_ddjj()
        return {
            "meses_vigencia": meses,
            "vigente_id": actual.id if actual else None,
            "vence_el": actual.vence_el(meses).isoformat() if actual else None,
            "vencida": actual.vencida(meses, self._hoy()) if actual else False,
            "falta": actual is None,
            "historial": [self._vista_domicilio(d) for d in historial],
        }

    @staticmethod
    def _vista_domicilio(d: DomicilioDeclarado) -> dict[str, object]:
        datos = asdict(d)
        datos["fecha_declaracion"] = d.fecha_declaracion.isoformat()
        datos["cargada_en"] = d.cargada_en.isoformat()
        return datos
