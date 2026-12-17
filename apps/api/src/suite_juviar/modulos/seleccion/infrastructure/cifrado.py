"""Cifrado AES-GCM de parámetros secretos y de los datos personales del postulante."""

from __future__ import annotations

import hashlib
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_CONTEXTO = b"seleccion-correo-rrhh"


class CifradorAESGCM:
    def __init__(self, clave: bytes, contexto: bytes = _CONTEXTO) -> None:
        if len(clave) not in {16, 24, 32}:
            raise ValueError("La clave AES debe tener 16, 24 o 32 bytes.")
        self._aes = AESGCM(clave)
        self._contexto = contexto

    def cifrar(self, valor: str) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._aes.encrypt(nonce, valor.encode(), self._contexto)

    def descifrar(self, cifrado: bytes) -> str:
        return self._aes.decrypt(cifrado[:12], cifrado[12:], self._contexto).decode()


class ProtectorPostulante:
    """Datos personales de la postulación (nombre, celular, correo, respuestas, comentarios):
    se guardan cifrados (AES-256-GCM) y el celular además con su HMAC para buscarlo (ADR 0003).

    Las tres claves se derivan del secreto del servidor (SJ_CLAVE_PARAMETROS) con sales propias:
    no se comparten con la contraseña de Gmail ni con ARCA."""

    def __init__(self, secreto: str) -> None:
        if len(secreto) < 16:
            raise ValueError("El secreto para los datos del postulante es demasiado corto.")

        def derivar(sal: bytes) -> bytes:
            return hashlib.scrypt(secreto.encode(), salt=sal, n=2**14, r=8, p=1, dklen=32)

        self._aes = CifradorAESGCM(derivar(b"suite-juviar-seleccion-postulante"), b"seleccion-postulante")
        self._hmac = derivar(b"suite-juviar-seleccion-indice")
        self._firma = derivar(b"suite-juviar-seleccion-formulario")

    def cifrar(self, valor: str) -> bytes:
        return self._aes.cifrar(valor)

    def descifrar(self, cifrado: bytes | None) -> str:
        return self._aes.descifrar(cifrado) if cifrado else ""

    def indice(self, valor: str) -> str:
        return hmac.new(self._hmac, valor.encode(), hashlib.sha256).hexdigest()

    def firmar(self, texto: str) -> str:
        return hmac.new(self._firma, texto.encode(), hashlib.sha256).hexdigest()[:40]
