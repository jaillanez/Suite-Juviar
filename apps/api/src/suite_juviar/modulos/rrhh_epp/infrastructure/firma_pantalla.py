"""Firma real de la entrega de EPP: la misma que usan los remitos de Mantenimiento.

* ``TRAZO_TABLET``: el trabajador firma con el dedo en la pantalla (tablet o celular) y queda la
  imagen PNG de su firma en la constancia.
* ``PAPEL``: se imprime la constancia y el trabajador la firma a mano; la evidencia es la nota
  de quien registra (por ejemplo «firmó la constancia impresa»).

No es firma digital del empleador (Ley 25.506): la constancia queda como original imprimible
con la conformidad del trabajador, igual que el remito firmado en el celular o en papel.
"""

from __future__ import annotations

import base64
import binascii
from datetime import UTC, datetime

from ..domain.modelos_mvp import Firma, FirmaFaltante

FIRMA_MAXIMA = 300_000  # bytes de la imagen PNG, igual que los remitos de Mantenimiento
PREFIJO_PNG = "data:image/png;base64,"


class FirmaEnPantallaOPapel:
    """Motor de firma de producción: devuelve firmas con ``simulada=False``."""

    def __init__(self, metodos: tuple[str, ...] = ("TRAZO_TABLET", "PAPEL")) -> None:
        self._metodos = metodos

    @property
    def metodos_habilitados(self) -> tuple[str, ...]:
        return self._metodos

    def firmar_trabajador(
        self,
        metodo: str,
        evidencia: str,
        documento: dict,
        sello_tiempo: datetime | None = None,
    ) -> Firma:
        evidencia = (evidencia or "").strip()
        if metodo == "TRAZO_TABLET":
            if not evidencia.startswith(PREFIJO_PNG):
                raise FirmaFaltante("Falta la firma dibujada en la pantalla.")
            try:
                imagen = base64.b64decode(evidencia[len(PREFIJO_PNG):], validate=True)
            except (binascii.Error, ValueError) as exc:
                raise FirmaFaltante("La firma dibujada no se pudo leer.") from exc
            if not imagen.startswith(b"\x89PNG") or len(imagen) > FIRMA_MAXIMA:
                raise FirmaFaltante("Falta la firma dibujada en la pantalla.")
        elif metodo == "PAPEL":
            evidencia = evidencia[:500] or "Firmó la constancia impresa."
        return Firma(
            metodo=metodo,
            evidencia=evidencia,
            sello_tiempo=sello_tiempo or datetime.now(UTC),
            simulada=False,
        )
