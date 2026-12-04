# Fila de camiones y turnos

El servicio `apps/fila` vive separado del backend interno. Usa exclusivamente
la base DMZ y cuatro roles distintos: público, guardia, turnos y worker.

## Rutas

- `/r/<sede>`: alta del chofer mediante el QR del portón.
- `/t/<ticket>`: estado de un solo viaje mediante un token aleatorio.
- `/guardia/<sede>`: tablet del guardia, con cola offline en IndexedDB.
- `/guardia/clave`: elegir la clave de una tablet con el enlace que llega por WhatsApp
  (ver [CLAVES_POR_WHATSAPP.md](CLAVES_POR_WHATSAPP.md)).
- `/pantalla/<sede>#<token>`: pantalla de espera sin nombres de productores.
- `/turnos`: entrada móvil desde el enlace temporal de WhatsApp.

La tablet es una PWA liviana. Cada acción lleva un UUID de cliente; los
reintentos posteriores a un corte de señal son idempotentes. El servidor no
acepta horas de tablet futuras ni con más de doce horas de antigüedad.

## Migraciones

Se aplican en este orden:

1. `infra/018_permisos_contactos.sql` en Suite.
2. `infra/019_permisos_contactos_dmz.sql` en DMZ.
3. `infra/020_fila_camiones.sql` en DMZ.

Antes de iniciar el servicio se crean contraseñas aleatorias para los cuatro
roles y `/etc/suite/fila.env` con propietario `suite`, modo `600`. No se guardan
tokens, contraseñas ni la pimienta de invitaciones en Git.

## Límites deliberados

El bot y los avisos proactivos continúan apagados hasta obtener credenciales y
plantilla de Chattigo. Lavalle y Media Agua no se habilitan hasta que sus vistas
Oracle existan y autoricen la IP del VPS. La capacidad y los certificados
orgánicos deben cargarlos la bodega antes de ofrecer turnos.

## Ofertas de uva de la temporada (infra/038)

El bot ya no reserva días. En "Ofrecer uva" el productor elige la bodega y dice
cuántos kilos ofrece de cada variedad para toda la temporada. La oferta queda
pendiente en Gestión → Turnos de cosecha → Ofertas de la temporada, donde la
bodega:

- compara lo ofrecido con lo entregado en los últimos años (parámetro, 3 por
  defecto) y ve la alerta cuando el total supera el promedio más el margen;
- filtra por productores constantes, sólo del último año o sin entregas;
- asigna los días corridos sin domingos con los kilos por día de ese productor
  (quedan guardados para la próxima vez). Pasarse de la capacidad del día se
  avisa pero no bloquea;
- detiene una oferta por falta de grado (semanas configurables) o la desestima;
- carga ofertas de productores nuevos con CUIT y nombre (alta preliminar).

Al asignar se crean los turnos de cada día en `fila.turno` (los que ven el
guardia y Báscula) y se encola un aviso en `fila.aviso_productor`; el worker del
bot lo envía. Con Chattigo real, un aviso fuera de la ventana de 24 h necesita
plantilla aprobada.

Aplicar `infra/038_ofertas_uva.sql` en la DMZ antes de desplegar el bot y Gestión.

## Sesión orgánica y foto de la patente (infra/039)

- **Parámetros por bodega** (Gestión → Turnos de cosecha → Sesión orgánica, perfil Bodega):
  si recibe orgánica (sólo Chimbas al instalar), quién abre y cierra la sesión (guardia,
  Báscula o ambos), franjas horarias en el momento o fijas por día de la semana, primer día
  de cosecha y días en que la orgánica va primero (15 por defecto).
- **Con la sesión abierta** no se llama ni pasa a báscula un camión convencional; la consola
  del guardia lo avisa. La orgánica certificada va primero en la fila.
- **Sin sesión abierta** la orgánica espera como cualquier camión y se recibe como
  convencional. Cómo entra cada camión queda en `fila.viaje.recibida_como` al llamarlo.
- **Primeros días de cosecha**: la orgánica pasa adelante aunque no haya sesión (también en
  el lugar que ve el chofer en su ticket).
- **Quién abre**: la guardia desde la consola del portón; Báscula desde Gestión → Fila de
  camiones (permiso `fila.organica.operar`, perfil Báscula). Pasar a franjas fijas o dejar de
  recibir orgánica cierra la sesión manual abierta.
- **Foto de la patente**: botón «Foto patente» en cada camión de la consola; se achica en el
  celular (1280 px, JPEG) y se guarda en `fila.foto_patente` (hasta 3 MB, se reconoce por
  su contenido). Gestión la muestra con «Ver foto de la patente» en el tablero. Hace falta
  conexión para sacarla.

## Fase 1: QR del ticket, aviso al chofer y sonido (infra/050)

- **Leer QR del ticket** (consola de la guardia): el ticket del chofer (`/t/<ticket>`) muestra un
  QR con su dirección. «Leer QR del ticket» abre la cámara de la tablet (lector del navegador o
  ZXing servido en `/fila-qr.js`, guardado para usar sin señal), reconoce el camión por la huella
  del ticket (SHA-256, nunca el ticket) y lo confirma igual que a mano, por la misma cola offline.
  Hace falta entrar por https. La lectura de la patente no está incluida.
- **Aviso al chofer**: al llamarlo (consola o Gestión) se encola un WhatsApp «Pasá a báscula» al
  celular que dejó en el portón (plantilla `camion_llamado`). No sale pasados 20 minutos ni si el
  camión ya no está llamado; un segundo llamado en 2 minutos no lo repite.
- **Sonido**: la consola y `/pantalla/<sede>` suenan cuando aparece un camión llamado. El botón
  «Sonido» lo apaga en ese equipo. El navegador sólo deja sonar después del primer toque.

Aplicar `infra/050_fase1_fila_dmz.sql` en la DMZ y `infra/050_fase1_fila_suite.sql` en Suite antes
de desplegar. La fila instala `segno` (QR del ticket) desde su `pyproject.toml`.

## Fase 2: cierre de la orgánica, día de lluvia y confirmaciones (infra/051)

- **Cerrar cosecha orgánica** (por bodega y temporada): desde Gestión → Turnos de cosecha → Sesión
  orgánica (perfil Bodega), desde el tablero de la fila (Báscula) o desde la consola del portón
  (guardia). Báscula y la guardia sólo si los parámetros los dejan abrir la sesión. Antes de cerrar
  se ve cuántos turnos y ofertas orgánicos pasan a convencional. Al cerrar: se cierra la sesión
  abierta, los turnos orgánicos de hoy en adelante y las ofertas orgánicas sin terminar pasan a
  convencional (queda en `fila.evento`), y cada productor recibe un aviso para que confirme. Con la
  cosecha cerrada no se abre la sesión, la orgánica no pasa adelante y todo lo nuevo de esa bodega
  (bot, Gestión, fila) entra como convencional. **Reabrir** sólo desde Gestión (perfil Bodega):
  vuelve a orgánico lo que se pasó, si no se descargó y el certificado sigue vigente.
- **Día de lluvia** (Gestión → Turnos de cosecha → Lluvia y avisos, perfil Bodega): se elige el día
  y se ve antes a qué día pasa cada turno. Ningún día se pasa de su capacidad, no se usan domingos
  y se busca lugar en los próximos N días hábiles (parámetro por bodega, 6 por defecto). Estrategia
  por bodega: «Repartir en los próximos días con cupo» (por defecto: cada turno al primer día con
  lugar, primero la orgánica y después en el orden en que se anotaron) o «Correr todo al día
  siguiente hábil con cupo». Los turnos que ya descargaron camiones ese día no se mueven; los que
  no entran se suspenden y quedan para reasignar. Se puede **deshacer** la última reprogramación
  mientras no haya llegado ningún camión de los turnos movidos y el día de lluvia no haya pasado.
- **Respuestas**: «Productores que no pueden» lista a los que contestaron «No puedo» y los turnos sin
  lugar, hasta que la bodega los marca como reasignados. El calendario muestra la respuesta de cada
  turno.

Aplicar `infra/051_fase2_fila.sql` en la DMZ antes de desplegar (sólo DMZ: los permisos de Gestión
están en el código).
