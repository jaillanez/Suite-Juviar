"""Declaración jurada — BLOQUEADO.

Definición pendiente prioritaria (§7.1): el término se usa para cosas muy
distintas y cada una tiene otro firmante, otro destinatario y otro plazo legal:

  * DDJJ de existencias y cosecha ante el INV.
  * DDJJ de salud o domicilio del empleado.
  * DDJJ de carga del transportista.

Hasta que eso se defina, este módulo queda vacío a propósito. Lo único que ya
se sabe es que, sea cual sea, va a reutilizar el motor de firma de la
plataforma (§5.3) y por eso es de las cosas más rápidas de sumar después.

La DDJJ de domicilio del empleado ya quedó definida (datos, papel firmado y vencimiento en
Parámetros) y vive en Legajo (`modulos/legajo`), junto a los demás datos de la persona. Este
módulo sigue bloqueado para las otras dos.

No escribir entidades acá "provisionalmente": una DDJJ mal modelada arrastra al
esquema de firma y a la retención legal.
"""
