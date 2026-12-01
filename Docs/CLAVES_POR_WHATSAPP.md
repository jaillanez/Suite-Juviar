# Claves por WhatsApp

Cuando se da de alta una persona o se le restablece la clave, en vez de dictarle una clave
provisoria se le puede mandar **por WhatsApp un enlace** para que elija la suya. El enlace
no lleva la clave: lleva un código que sirve **una sola vez** y **vence a las 24 horas**.

Sirve para:

- **Usuarios de Gestión** (Gestión → Usuarios).
- **Tablets de guardia** de la fila (Gestión → Contactos → pestaña «Tablets de guardia»).

## Cómo se usa

1. Cargá el **celular** de la persona (es opcional). Se puede escribir como venga
   (`264 15 456-7890`, `+54 9 264 4567890`…): se guarda como `549` + área + número, igual
   que en el resto de la suite.
2. Al crear la cuenta, o al tocar **Restablecer contraseña** (usuarios) o **Clave nueva**
   (tablets), si hay celular aparece la casilla **«Enviar por WhatsApp a 264… un enlace para
   elegir la clave»**. Viene tildada; quien hace el cambio decide cada vez.
3. Con la casilla tildada **no se muestra ninguna clave provisoria**. La cuenta queda con una
   clave al azar que nadie conoce, y la persona elige la suya con el enlace.
   Con la casilla destildada todo sigue como antes: se muestra (tablets) o se escribe
   (usuarios) una clave provisoria.
4. La persona toca el botón del WhatsApp, escribe su clave dos veces (con el ojo para verla)
   y listo:
   - usuarios de Gestión: la página `/restablecer` de `juviar-enav.com.ar`;
   - tablets: la página `/guardia/clave` de `bot.juviar-enav.com.ar`, que al terminar dice
     con qué usuario entrar y lleva a la consola de su bodega.

En la lista de usuarios y de tablets se ve cómo salió el WhatsApp: **enviado**, **mandando…**
o **no salió** (si no salió, se vuelve a tocar Restablecer / Clave nueva).

## Por qué no se muestra la clave provisoria cuando se manda el enlace

Es lo más seguro: si la clave no se muestra, nadie más la puede ver, copiar ni dictar mal.
Si el WhatsApp no llega, se pide otro enlace (anula el anterior) o se destilda la casilla y se
da una clave provisoria como siempre.

## Seguridad

- El código es al azar (`secrets.token_urlsafe(32)`, 256 bits). En las bases sólo se guarda
  su **SHA-256**; se busca por ese resumen y se compara en tiempo constante.
- Sirve **una vez** y vence a las **24 horas**. Pedir otro **anula los anteriores** (y los
  WhatsApp viejos que todavía no habían salido ya no se mandan).
- El código viaja en la cola del bot (DMZ) sólo hasta que sale: apenas se manda, o cuando el
  bot deja de intentar (5 intentos o 2 horas), se borra del mensaje.
- Nunca va a la bitácora ni a los registros. La bitácora dice, por ejemplo,
  `ana@enav.com: enlace de clave enviado por WhatsApp a …7890`. Si Meta devuelve un error que
  repite el mensaje, el bot reemplaza el código por `[código]` antes de anotarlo.
- Por texto el enlace lleva el código después de `#` (no llega al servidor). El botón de la
  plantilla de Meta lo lleva como `?t=` (Meta no deja `#` en la parte fija); las páginas lo
  leen y lo sacan de la barra de direcciones enseguida. Los servidores corren sin registro
  de accesos (`--no-access-log`); si Caddy registra accesos, que no guarde la dirección
  completa de esas dos páginas.
- Las páginas públicas no dicen si el usuario existe: sólo «el enlace ya se usó o venció».
  Tienen un límite de intentos por equipo (10 cada 15 minutos en la fila, 20 en Gestión).
- Límites para mandar: 5 enlaces por hora por cuenta (o celular) y 60 por hora en total.
- Al elegir la clave se cierran las sesiones abiertas de esa cuenta.

## Cómo viaja

1. Gestión guarda el resumen del código (usuarios: en su base de usuarios, como
   «¿Olvidaste tu contraseña?»; tablets: en la DMZ, `fila.guardia_enlace_clave`) y deja el
   mensaje en la cola del bot (`fila.aviso_personal`, tipo `clave`) con las funciones de
   `infra/048_claves_por_whatsapp.sql`.
2. El bot lo manda con la plantilla **`enlace_clave_gestion`** o **`enlace_clave_guardia`**
   (Meta, UTILITY, es_AR, con botón «Elegir mi clave»). Hacen falta dos porque la dirección
   del botón es fija y son dos sitios distintos. Mientras Meta no las apruebe, el bot manda el
   texto con el enlace (llega si la persona le escribió al bot en las últimas 24 horas).

Texto de las plantillas: «Hola. Te dieron acceso a {{1}} con el usuario {{2}}. Tocá el botón
para elegir tu clave. El enlace vence en 24 horas y sirve una sola vez.»

## Instalación

1. Aplicar `infra/048_claves_por_whatsapp.sql` en la DMZ con el rol administrador, **antes**
   de instalar Gestión, el bot y la fila nuevos (es transaccional y se puede repetir).
2. Instalar Gestión, el bot y la fila.
3. Mandar a revisión de Meta las dos plantillas nuevas (crea sólo las que faltan):
   `python -m consulta_publica.bot.registrar_plantillas`
4. Opcional: `SJ_URL_PUBLICA_GESTION` (por omisión `https://juviar-enav.com.ar`) y
   `SJ_URL_PUBLICA_FILA` (por omisión `https://bot.juviar-enav.com.ar`) en `gestion.env`, para
   el enlace que va como texto. La dirección del botón está en `plantillas.py`.
