# Bot de WhatsApp por Chattigo

> **Desde 2026-11-19 el canal es Meta directo** (WhatsApp Cloud API): la licencia
> de Chattigo con Meta es ISV y el número se atiende sin intermediario. Ver
> «Meta directo» al final. Lo de Chattigo queda como alternativa.

El bot vive en `apps/consulta` y sólo consulta la proyección de descargas de la
DMZ. No abre conectividad hacia Oracle ni hacia la base operativa. El webhook
solamente inserta en una cola durable; el worker usa otro rol para leer la cola,
consultar descargas y enviar la respuesta.

## Estado del despliegue

En el VPS de Suite-Turnos/Juviar están aplicadas las migraciones del bot. Los
roles `consulta_webhook` y `consulta_bot` tienen contraseñas aleatorias guardadas
en `/etc/suite/bot.env`. La unidad `bot-whatsapp.service` está instalada,
**deshabilitada e inactiva** hasta completar los datos externos.

No registrar el webhook en Chattigo hasta superar la prueba previa completa. Al
registrarlo, el número deja de entregar los mensajes al bot anterior.

## Datos externos pendientes

- URL base, usuario, clave y DID de Chattigo.
- Confirmación y revisión manual de los contactos que no pudieron vincularse
  de forma exacta y única con un `CLIENTECUIT`.
- Dominio HTTPS: `juviar-bot.duckdns.org`, apuntado al VPS mediante DuckDNS.
- Si Chattigo las provee, IP de salida para filtrarlas además en nginx.

## Importación de teléfonos

La identidad del productor es `CLIENTECUIT`. `NROINSCRIPTO` identifica a la
bodega y no debe usarse para autorizar consultas individuales. El CSV de carga
tiene exclusivamente los encabezados `telefono,clientecuit`.

Después de revisar el CSV privado:

```bash
set -a
. /etc/suite/recepcion.env
. /etc/suite/bot.env
set +a
PYTHONPATH=apps/api/src python -m \
  suite_juviar.plataforma.terceros.infrastructure.importar_whatsapp \
  /ruta/vinculos.csv --por "responsable"
```

La salida separa inválidos y teléfonos que no comienzan con `549`; esos casos
deben revisarse antes del cambio de canal.

El archivo fuente y el CSV de importación permanecen fuera de Git, con permisos
`600`. Una vez confirmada la importación, la publicación en DMZ y la prueba de
consulta, se eliminan. La lista de revisión se conserva privada sólo mientras
sea necesaria para resolver excepciones.

## Puesta en marcha segura

1. Completar las variables `CHATTIGO_*` de `/etc/suite/bot.env`.
2. La app Consulta se ejecuta como `consulta-publica.service`; Caddy publica
   exclusivamente `/webhook/chattigo/*` en `https://juviar-bot.duckdns.org`.
3. Simular el webhook con un teléfono de prueba registrado. Confirmar respuesta
   real en menos de 10 segundos.
4. Confirmar 404 sin secreto y con secreto incorrecto.
5. Enviar dos veces el mismo `wamid`; debe quedar una fila y una respuesta.
6. Habilitar el worker: `systemctl enable --now bot-whatsapp.service`.
7. Coordinado con Juviar-ENAV, registrar el webhook una sola vez:

```bash
set -a
. /etc/suite/bot.env
set +a
PYTHONPATH=apps/consulta/src python -m consulta_publica.bot.configurar_webhook \
  https://juviar-bot.duckdns.org/webhook/chattigo
```

Para volver atrás, Juviar-ENAV debe registrar nuevamente la URL anterior en
Chattigo. Durante la primera semana revisar diariamente mensajes en estado
`error`; ese período forma parte del criterio de cierre.

## Simulador interno

Mientras faltan las credenciales de Chattigo, el worker usa
`BOT_TRANSPORTE=simulado`. El simulador escucha exclusivamente en loopback del
VPS y no está publicado por Caddy. Para usarlo:

```bash
ssh -N -L 8099:127.0.0.1:8099 root@173.212.195.122
```

Después abrir `http://127.0.0.1:8099`. El simulador sólo puede usar vínculos
`telefono → CLIENTECUIT`; no se permiten vínculos por `NROINSCRIPTO`.

Antes de activar Chattigo es obligatorio eliminar los vínculos ficticios:

```bash
set -a
. /etc/suite/terceros.env
set +a
PYTHONPATH=/opt/suite-juviar:/opt/suite-juviar/apps/api/src \
  /opt/suite-juviar/.venv/bin/python -m apps.simulador.cargar_vinculos_prueba --borrar
```

Luego cambiar a `BOT_TRANSPORTE=chattigo`, quitar `BOT_FECHA_SIMULADA`, detener
`bot-simulador.service` y recién entonces registrar el webhook en Chattigo.


## Meta directo (WhatsApp Cloud API)

Dirección que se carga en la app de Meta (WhatsApp → Configuración → Webhook):

- **URL de devolución de llamada:** `https://juviar-bot.duckdns.org/webhook/meta`
- **Token de verificación:** el valor de `META_TOKEN_VERIFICACION`.
- **Campo suscripto:** `messages`.

Meta primero hace un `GET` con `hub.mode=subscribe`, `hub.verify_token` y
`hub.challenge`; si el token coincide se devuelve el challenge. Después cada aviso
llega por `POST` firmado con la clave secreta de la app (`X-Hub-Signature-256`);
sin firma válida se responde 403 y no se encola nada. Si `META_CLAVE_APP` o
`META_TOKEN_VERIFICACION` faltan, la dirección responde 404.

Variables en `/etc/suite/bot.env` (nunca en Git ni por chat):

| Variable | Dónde está en Meta |
|---|---|
| `META_TOKEN` | Token permanente de un usuario del sistema (Administrador comercial → Usuarios del sistema), con `whatsapp_business_messaging` y `whatsapp_business_management` |
| `META_NUMERO_ID` | WhatsApp → Configuración de la API → «Identificador del número de teléfono» |
| `META_CUENTA_ID` | Mismo lugar → «Identificador de la cuenta de WhatsApp Business» |
| `META_CLAVE_APP` | Configuración de la app → Básica → «Clave secreta de la app» |
| `META_TOKEN_VERIFICACION` | Lo generamos nosotros (48 caracteres al azar) y se pega en Meta |

Caddy publica `/webhook/meta` hacia `172.18.0.1:8021`, igual que el de Chattigo.

Puesta en marcha:

1. Cargar las variables y `BOT_TRANSPORTE=meta`; quitar `BOT_FECHA_SIMULADA`.
2. Reiniciar `consulta-publica` y `bot-whatsapp`.
3. En Meta, cargar URL y token de verificación y suscribir `messages`.
4. Suscribir la cuenta a la app:
   `PYTHONPATH=apps/consulta/src python -m consulta_publica.bot.configurar_webhook x`
   (con `BOT_TRANSPORTE=meta` sólo suscribe la cuenta).
5. Escribir al número desde un teléfono registrado y confirmar la respuesta.

### Plantillas (avisos que inicia la empresa)

Los mensajes que el bot manda sin que la persona haya escrito en las últimas 24 h
Meta sólo los entrega como **plantillas aprobadas**. Están todas en
`apps/consulta/src/consulta_publica/bot/plantillas.py` (categoría `UTILITY`,
idioma `es_AR`):

| Plantilla | A quién y cuándo | Parámetros |
|---|---|---|
| `turnos_asignados` | Productor, cuando la bodega asigna los días de una oferta | productor, bodega, variedad, desde, hasta, camiones |
| `oferta_postergada` | Productor, «Stop por falta de grado» | productor, bodega, variedad, desde cuándo |
| `mosto_virgen_demorado` | Personal elegido en Mosto, camión pasado de horas | patente, proveedor, compra, horas, bodega |
| `llegada_micro` | Personal del recorrido, «Llegó el micro» en la guardia | recorrido |

La lectura del certificado médico no lleva plantilla: contesta lo que mandó el
empleado y sale dentro de las 24 h. Las respuestas del bot tampoco.

Cómo sale cada aviso: con `BOT_TRANSPORTE=meta`, si el aviso trae plantilla se
manda la plantilla; si Meta la rechaza (no existe, no está aprobada, pausada:
errores 132000–132999) se manda el texto de siempre, que llega si la persona
escribió en las últimas 24 h, y queda la nota en `ultimo_error` del aviso (marcado
como enviado). En el simulador y por Chattigo sale el texto, como antes.

1. **Aplicar `infra/043_avisos_plantilla.sql`** en la DMZ (como administrador, antes
   de instalar el worker nuevo; es idempotente y el worker anterior sigue andando).
   Agrega `plantilla` y `parametros` a `fila.aviso_productor`; las mismas funciones
   que encolan (`fila._encolar_aviso`, `fila.encolar_aviso_mosto`) los completan.
   El aviso del micro no necesita columnas: el worker usa el recorrido.
2. **Enviar las plantillas a revisión** (sólo crea las que faltan; se puede correr
   de nuevo sin problema):

   ```bash
   set -a; . /etc/suite/bot.env; set +a
   PYTHONPATH=apps/consulta/src python -m consulta_publica.bot.registrar_plantillas
   ```

   Necesita `META_TOKEN` (con `whatsapp_business_management`) y `META_CUENTA_ID`.
3. **Ver el estado** (PENDING, APPROVED, REJECTED con el motivo):
   `... python -m consulta_publica.bot.registrar_plantillas --listar`.
   Meta suele resolver en minutos u horas. Una rechazada se corrige en
   `plantillas.py` y se vuelve a enviar con otro nombre (Meta no deja reusar el
   nombre de una borrada durante un tiempo).

Cambiar el texto de una plantilla aprobada vuelve a pasar por revisión: conviene
hacerlo con un nombre nuevo y mantener el texto libre igual al de la plantilla.

### Botones y listas

Por Meta las opciones del bot salen como **botones** (hasta 3, título de hasta 20
caracteres) o como **lista** (de 4 a 10 filas de hasta 24 caracteres, con
descripción de hasta 72 cuando no entra); con más de 10 la lista muestra 9 y
«Ver más…». El texto va como cuerpo (hasta 1024; si es más largo, lo largo sale
antes como texto). Cada opción lleva un id estable (`op:<opción>`; «Ver más…»
es `pag:<desde>`), así que el bot reconoce la respuesta aunque el título haya
salido recortado. Escribir el número o la palabra sigue funcionando. En el
simulador y por Chattigo sigue el texto numerado. Ver `bot/botones.py`.


## Comprobante DDJJ y acceso sin alta (infra/044)

Recuperado del bot anterior:

- **Comprobante DDJJ – Comprobante de Ingreso de Uva** en PDF, por descarga
  (`DDJJ_CIU_0000017377_20260210.pdf`): CIU, fecha, bodega, cuenta, titular,
  variedad, peso neto y azúcar. Se pide escribiendo el número de CIU (con o sin
  ceros) o con «Comprobante de descarga» en el menú. Sólo de la cuenta activa de la
  conversación. Es informativo, como el detalle de cosecha.
- **Acceso sin alta previa**: un número que no es productor ni personal recibe
  «escribí tu Número de CUENTA, CUIT o Patente de camión». Con el código («J80158»)
  va a esa cuenta; con un CUIT, a la cuenta de ese CUIT o a las cuentas para las
  que entregó ese inscripto en los últimos 3 años (si hay varias, elige); con una
  patente, a las cuentas de sus descargas del último año (Oracle o la fila de
  camiones). El teléfono queda vinculado (`consulta.bot_vinculo`) hasta «Salir»,
  y al vincularse recibe el comprobante de la última descarga. Con el vínculo
  sólo ve estadísticas, el detalle de cosecha y los comprobantes: ofrecer uva,
  turnos y contactos siguen siendo para los números que da de alta la bodega.
  Un archivo de un número sin alta sigue yendo a Selección como CV.
- Cada intento de identificación queda en `consulta.bot_identificacion`; pasados
  `BOT_MAX_IDENTIFICACIONES_HORA` intentos sin resultado (10 por defecto) en una
  hora, la base no busca más para ese teléfono. Cada consulta hecha con el vínculo
  queda en `consulta.bitacora_consulta` con `cliente = 'bot-whatsapp-vinculo'` y el
  teléfono.

Instalación:

1. Aplicar `infra/044_bot_ddjj_y_acceso_abierto.sql` en la DMZ (administrador, antes
   del código; idempotente).
2. Instalar el código nuevo (worker del bot y worker de Recepción, que publica la
   cuenta, la patente y el CUIT del inscripto).
3. Aplicar `infra/045_republicar_descargas_cuenta_patente.sql` en la base de Suite:
   el worker de Recepción vuelve a publicar las descargas de los últimos 3 años con
   los datos nuevos (de a 5000 por vuelta). Hasta que termine, el comprobante sale
   con el código de la cuenta del bot y la patente sólo se busca en la fila.


## Mis contactos y comprobante automático (infra/050)

- **Mis contactos**: quien administra los contactos de un productor ve sus celulares, invita a un
  chofer o contratista y puede quitarlo (nunca a otro administrador: eso lo hace la bodega). El
  invitado recibe un mensaje (plantilla `invitacion_contacto`) y queda agregado **sólo si contesta
  «Sí»** desde ese celular (la invitación vence a los 7 días; hasta 10 por día por productor).
  Queda con «ver informes» y recibe los avisos de turnos y los comprobantes. El publicador de
  contactos de Suite trae cada cambio a Gestión (origen «Lo sumó el productor por WhatsApp»).
- **Comprobante automático**: cuando Recepción publica una descarga nueva («descargado», de los
  últimos 2 días), el bot manda el Comprobante de Ingreso de Uva a cada celular del productor con
  «ver informes», una sola vez por CIU (`consulta.comprobante_automatico`). Espera el azúcar hasta
  2 horas. Plantilla `comprobante_descarga` (lleva el PDF arriba). Se apaga con
  `BOT_COMPROBANTE_AUTOMATICO=0`.

Plantillas nuevas, **todavía sin enviar a Meta**: `invitacion_contacto`, `camion_llamado` (las crea
`registrar_plantillas`) y `comprobante_descarga` (lleva un PDF de ejemplo: se carga a mano en el
Administrador de WhatsApp con el mismo nombre y texto). Hasta que Meta las apruebe, sale el texto
o el PDF solo, que llega si la persona escribió en las últimas 24 h.


## «Confirmo» / «No puedo» (infra/051)

Cuando la bodega pasa turnos por lluvia o cierra la cosecha orgánica, cada productor afectado
recibe un aviso con dos botones de respuesta rápida, «Confirmo» y «No puedo», en cada celular
activo con «pedir turnos» o «ver informes». Cada botón lleva el número del aviso
(`cf:<confirmación>:si|no`), así la respuesta va al aviso correcto; escribir «Confirmo» o
«No puedo» contesta el último aviso sin respuesta. Se puede cambiar de opinión mientras la bodega no
lo haya resuelto. Lo que contesta queda en Gestión → Turnos de cosecha → Lluvia y avisos.

Con la cosecha orgánica de una bodega cerrada, «Ofrecer uva» no pregunta si es orgánica: avisa que
se toma como convencional.

Plantillas nuevas, **todavía sin enviar a Meta** (las crea `registrar_plantillas`):
`turno_reprogramado_lluvia` y `cosecha_organica_cerrada` (con los botones), `turno_suspendido_lluvia`
y `reprogramacion_anulada`. Hasta que Meta las apruebe, sale el texto con los dos botones (llega si
la persona escribió en las últimas 24 h).
