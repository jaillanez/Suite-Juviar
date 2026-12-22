from __future__ import annotations

from collections.abc import MutableMapping
from typing import Protocol

from .modelos import (
    AccesoARCA,
    CalificacionReproweb,
    Constancia,
    Constatacion,
    Credencial,
    DatosCertificado,
    Factura,
    Padron,
    Parametros,
)


class RepositorioControles(Protocol):
    facturas: MutableMapping[str, Factura]
    parametros: MutableMapping[str, Parametros]
    archivos: MutableMapping[str, bytes]  # "<factura>:<control>" -> PDF
    padrones: MutableMapping[str, Padron]
    credenciales: MutableMapping[str, Credencial]  # "pendiente" | "activa"


class Cifrador(Protocol):
    def cifrar(self, valor: str) -> bytes: ...

    def descifrar(self, cifrado: bytes) -> str: ...


class Certificados(Protocol):
    def generar_pedido(self, cuit: str, alias: str, organizacion: str) -> tuple[str, str]:
        """Devuelve (clave privada PEM, pedido CSR PEM)."""
        ...

    def leer_certificado(self, certificado_pem: str, clave_pem: str) -> DatosCertificado:
        """Valida que el certificado sea de esa clave; lanza ValueError si no."""
        ...


class ConectorARCA(Protocol):
    def constancia(self, acceso: AccesoARCA, cuit_representada: str, cuit: str) -> Constancia: ...

    def constatar(self, acceso: AccesoARCA, cuit_representada: str, factura: Factura,
                  cuit_receptor: str) -> Constatacion: ...

    def reproweb(self, acceso: AccesoARCA, cuit_consultante: str, cuit: str, periodo: str) -> CalificacionReproweb:
        """Reproweb (wsagr, consulta puntual) de un proveedor para un período mm/aaaa, con el CUIT
        de la empresa que consulta."""
        ...


class DescargaPadrones(Protocol):
    def descargar(self, nombre: str, url: str) -> tuple[str, dict[str, tuple[tuple[str, ...], ...]]]:
        """Baja y lee el listado: (fecha que trae el archivo, registros por CUIT)."""
        ...


class LectorFacturas(Protocol):
    """Lee el texto de la foto de una factura (OCR en el servidor o, si se autorizó, IA externa)."""

    ia_externa: bool  # True si la foto sale de la empresa para leerla

    def leer(self, contenido: bytes, tipo: str) -> tuple[str, str]:
        """Devuelve (texto leído, motor usado)."""
        ...


class PaginasPDF(Protocol):
    """La factura en PDF (la que llegó por mail): sus primeras páginas como imágenes y su texto."""

    def imagenes(self, contenido: bytes) -> list[bytes]: ...

    def texto(self, contenido: bytes) -> str: ...


class LectorQR(Protocol):
    """Busca códigos QR en la foto de la factura, dentro del servidor."""

    def leer(self, contenido: bytes) -> list[str]:
        """Textos de los QR encontrados (vacío si no hay o la foto no se puede abrir)."""
        ...


class GeneradorPDF(Protocol):
    def constancia(self, titulo: str, filas: list[tuple[str, str]], alerta: bool, *,
                   consulta: list[tuple[str, str]] | None = None, momento: str = "") -> bytes: ...
