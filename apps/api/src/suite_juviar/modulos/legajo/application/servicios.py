from __future__ import annotations

from uuid import uuid4

from ..domain.modelos import Adjunto, normalizar_correo
from ..domain.puertos import FuenteLegajos, RepositorioAdjuntos, RepositorioCorreos


class GestionarLegajo:
    def __init__(self, legajos: FuenteLegajos, adjuntos: RepositorioAdjuntos,
                 correos: RepositorioCorreos | None = None):
        self.legajos = legajos
        self.adjuntos = adjuntos
        self.correos: RepositorioCorreos = correos if correos is not None else {}

    def correo_de(self, legajo: str) -> str | None:
        """Correo de contacto cargado por RRHH; None si la persona no tiene."""
        return self.correos.get(legajo)

    def cambiar_correo(self, legajo: str, correo: str | None) -> str | None:
        if self.legajos.obtener(legajo) is None:
            raise LookupError("El legajo no existe en la fuente maestra.")
        valor = normalizar_correo(correo)
        if valor is None:
            self.correos.pop(legajo, None)
        else:
            self.correos[legajo] = valor
        return valor

    def ficha(self, legajo: str) -> dict[str, str | bool | None] | None:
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
            "correo": self.correo_de(persona.legajo),
            "formato": formato,
            "origen": "Nexus",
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
