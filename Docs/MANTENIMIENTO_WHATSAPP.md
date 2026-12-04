# Mantenimiento por WhatsApp

El personal de Mantenimiento cuenta por WhatsApp lo que hizo (con texto, audio o una foto de la
etiqueta del equipo) o avisa que algo sale a un taller. Antes de guardarlo (o de armar el
remito), el bot le muestra lo que entendió para que lo confirme.
Además, los lunes le llega lo que está vencido y lo que vence en la semana en su bodega.

## Quiénes

Las personas marcadas como **Mantenimiento** en Gestión → «Personal en el bot». Para marcar a
alguien: tocar su fila, tildar «Es del personal de Mantenimiento» y elegir la bodega (o «Todas
las bodegas»). El resto del personal sigue igual que antes: certificados, EPP y avisos de
salida a taller.

## Cómo se usa desde el celular

1. **Contar el trabajo hecho**, con texto o con un audio. Ejemplos:
   - «BOM-1 revisión semanal, todo bien, 40 minutos»
   - «Hice el service de la prensa 2, el horómetro marca 1250, cambié el filtro de aceite»
   - «Revisión semanal de la bomba de la pileta 3, el sello gotea un poco, tardé media hora»
   - «Le cambié 2 juntas a la BOM-4, $3.500 cada una, 1 hora»
   - Si no sabés el código, mandá una **foto de la etiqueta** del equipo (con o sin texto).
2. El bot contesta «Recibido» y en un momento manda lo que entendió, por ejemplo:
   «Bomba centrífuga BOM-0001 · Revisión semanal · todos los pasos bien · repuesto: 1 junta ·
   40 min», con tres botones:
   - **Confirmar**: queda guardado y llega «Listo, quedó registrado».
   - **Corregir**: mandá de nuevo el mensaje corregido o decí qué cambiar («fueron 50
     minutos»), con texto o audio. Se vuelve a leer todo junto y llega un resumen nuevo.
   - **Cancelar**: no se guarda nada.
3. Si falta algo, el bot pregunta:
   - **¿Qué equipo?** Con botones si hay varios parecidos («la bomba»), o pidiendo el código.
   - **¿Qué tarea?** Las tareas del plan de ese tipo de equipo y «Otro trabajo».
   - **¿Cuánto marca el horómetro?** (o el contador de ciclos, o el cuentakilómetros) Sólo en
     tareas que van por uso.
   - **Sólo la lectura**: «PRE-0001 contador 1.250.000», «BOM-1 horómetro 1250» o «AUT-2 45.300 km»
     sin contar un trabajo se anota como lectura del contador del equipo (con «Confirmar»), sin
     registrar un mantenimiento.
4. **Salida a taller**: «Bomba 3 sale a taller Pérez para cambio de sello» (con la foto, si
   quiere). El bot contesta, por ejemplo: «Salida a taller: BOM-0003 · Bomba de remontaje · sale
   de Chimbas (Fermentación) → Taller Pérez · motivo: cambio de sello. ¿Confirmás?», con
   «Confirmar», «Corregir» y «Cancelar». Si falta algo pregunta qué equipo sale, de qué bodega o
   a qué taller va. Con «Confirmar», según Parámetros → Remitos: en modo directo se arma el
   borrador del remito («Listo, armamos el remito N.º X. Falta la firma del Encargado.»); en
   modo revisión queda en «Mensajes de WhatsApp», ya identificado, para que el Encargado toque
   «Armar remito». Cómo se reconoce el equipo, el destino y el motivo: `REMITOS_MANTENIMIENTO.md`.
5. Si el mensaje parece un **aviso de falla** («la bomba pierde agua»), el bot pregunta si es una
   falla o un trabajo hecho. Si es falla, va a la bandeja del Encargado («Mensajes de WhatsApp»
   de los remitos). Si no está claro para qué es un mensaje, el bot pregunta con botones:
   «Trabajo hecho», «Falla o salida» o «Certificado o EPP».

Lo confirmado aparece en Gestión → Equipos y activos → Preventivo → **Hechos**, con la marca
«por WhatsApp» y el nombre de la persona como quien lo hizo. El Encargado lo puede borrar si
hace falta.

## Aviso de los lunes

En Gestión → Parámetros → «Mantenimiento preventivo», en «WhatsApp del personal de
Mantenimiento»: tildar el aviso y elegir la hora (por defecto, las 7). Sale **sólo los lunes**,
una vez por semana, a cada persona de Mantenimiento: lo vencido y lo que vence hasta el domingo
en su bodega (si no tiene bodega, todas). Si no hay nada, no se manda. El botón «Mandar el aviso
por WhatsApp ahora» sirve para probar y cuenta como el de esa semana.

## Qué hay que configurar (una sola vez)

1. **Base del bot (DMZ)**: aplicar `infra/047_mantenimiento_whatsapp.sql` antes de instalar el
   bot y Gestión nuevos.
2. **Gestión** (`/etc/suite/gestion.env`):
   - `SJ_IA_TRANSCRIPCION_API_KEY`: clave del servicio que pasa los audios a texto. Sin esta
     clave el bot le pide a la persona que escriba el trabajo.
   - `SJ_IA_TRANSCRIPCION_URL` (opcional): `https://api.openai.com/v1` por defecto. Para Groq:
     `https://api.groq.com/openai/v1`.
   - `SJ_IA_TRANSCRIPCION_MODELO` (opcional): `whisper-1` por defecto. Para Groq:
     `whisper-large-v3-turbo`.
   - La IA para entender los mensajes usa la clave de DeepSeek que ya está
     (`SJ_IA_DEEPSEEK_API_KEY`). Con `SJ_MANTENIMIENTO_IA_EXTERNA=no` se apaga y se usan reglas
     simples (código, nombre de la tarea, «todo bien», minutos y horómetro).
3. **Plantilla de Meta** `mantenimiento_semanal` (UTILITY, es_AR), para que el aviso de los lunes
   llegue aunque la persona no haya escrito en las últimas 24 horas. Se manda a revisión con
   `python -m consulta_publica.bot.registrar_plantillas` (sólo crea las que faltan). Mientras
   Meta no la apruebe, el aviso sale como texto común, que sólo llega si la persona escribió en
   las últimas 24 horas.
4. **Órdenes de trabajo (OT) por WhatsApp** (opcional, sólo si en Parámetros → Órdenes de trabajo
   el aviso al jefe va por WhatsApp): aplicar `infra/054_ot_mantenimiento_whatsapp.sql` en la DMZ
   antes de instalar el bot y Gestión nuevos, y mandar a revisión la plantilla
   `orden_trabajo_nueva` con el mismo `registrar_plantillas`. Por defecto el aviso va por mail y
   no hace falta nada de esto.

En Parámetros se ve si la IA y la transcripción están configuradas.

## Cuidado de los datos

- El audio se baja de WhatsApp, se pasa a texto y se borra: en la DMZ se borra apenas Gestión lo
  toma y en Gestión nunca se guarda. Queda sólo el texto. La foto se usa para leer el código en el
  servidor (no sale de la empresa) y se guarda mientras se conversa: si es un **trabajo hecho**, al
  confirmar queda con el trabajo (se ve en el historial, columna «Fotos»); si es una **salida a
  taller**, pasa al remito (o al mensaje de la bandeja); si se cancela, se descarta.
- A la IA (DeepSeek) va el texto del mensaje y la lista de equipos y tareas del plan; nada de
  datos personales. Al servicio de transcripción va sólo el audio.
- Cada envío a un servicio externo queda anotado (`ENVIO_MENSAJE_MANTENIMIENTO_A_IA_EXTERNA_DEEPSEEK`,
  `ENVIO_AUDIO_MANTENIMIENTO_A_TRANSCRIPCION_EXTERNA`); se consulta en
  `GET /api/v1/activos/preventivo/whatsapp/auditoria` (perfil administrador).
- Lo que propone la IA es sólo una propuesta: el equipo, la tarea, los pasos, los repuestos y los
  números se controlan contra los datos reales y la persona confirma antes de guardar.
- Topes: audios de hasta 5 MB (ogg, mp3, m4a, aac o amr, revisados por su contenido), fotos de
  hasta 3 MB y 40 mensajes por hora por celular.

## Cómo funciona por dentro

- El bot (DMZ) decide a dónde va cada mensaje y lo deja en `fila.registro_mantenimiento`
  (trabajo hecho y salida a taller; el aviso de falla sin salida sigue yendo a la bandeja de
  remitos, `infra/041`). No hace falta ninguna migración nueva. Las
  respuestas («Confirmar», la corrección, el equipo elegido) quedan enganchadas al primer
  mensaje.
- Gestión revisa cada 15 segundos: transcribe, lee la etiqueta, interpreta y escribe la respuesta
  en la cola de mensajes al personal (`fila.aviso_personal`, con botones). Las respuestas tienen
  una clave propia: si la DMZ no contesta se reintentan, y nunca salen dos veces.
- El aviso de los lunes también va por esa cola, con la plantilla y una clave por persona y
  semana para no repetirlo.
- Lo que se conversó se ve en `GET /api/v1/activos/preventivo/whatsapp`.
