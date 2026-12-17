# Selección de personal

El postulante vive en el registro común de Terceros con tipo `POSTULANTE`; no es
empleado y no se crea una cuarta lista de personas. Su clave es el DNI cuando
existe y, mientras no exista, el correo. El dueño del dato es RRHH. Si ingresa,
el registro se conserva y se vincula al legajo creado externamente en Nexus.

## Funcionalidad incorporada

- Tipo `POSTULANTE`, identidad canónica por DNI o correo y vínculo posterior al
  legajo de Nexus sin convertir ni borrar el registro de selección.
- Ingesta idempotente desde carpeta configurable y correo local simulado; conserva
  los bytes originales, su referencia de origen y SHA-256 sin mover el archivo fuente.
- Extracción explicable de edad/fecha, estudios, experiencia, oficio, localidad y
  contacto: cada valor nace `NO_VERIFICADO` con su fragmento; lo faltante va a revisión.
- Filtros y ranking explicables por edad, secundaria y perfil; cada búsqueda conserva
  quién definió el criterio y cuándo, y una coincidencia abierta genera un aviso simulado.
- Originales y extracciones tienen adaptador PostgreSQL: PDF, nombre, referencia,
  valores y fragmentos se guardan cifrados; la búsqueda técnica usa HMAC.
- El rol PostgreSQL `suite_seleccion_rrhh` puede operar únicamente este esquema;
  el control de §6.5 demuestra en la base local que no lee EPP ni Capacitación.
- La aplicación de Gestión permite abrir búsquedas, cargar lotes manuales, ver el
  ranking con razones, apartar ilegibles, consultar el original auditado y confirmar
  campos explícitamente con autor y fecha. El criterio toma el autor de la sesión,
  no de un valor enviado por el navegador.
- Proceso después del CV (`domain/proceso.py`, `application/proceso.py`, `api/proceso.py`):
  - Etapas por búsqueda y postulante: Nuevo → Preseleccionado → Entrevista → Oferta →
    Contratado / Descartado (motivo obligatorio). Cada movimiento guarda quién y cuándo.
    `NO_CONVOCAR` sigue siendo global y bloquea Entrevista, Oferta y Contratado; pasar a
    Contratado marca el estado global `CONTRATADO` como antes. Los datos viejos no se
    tocan: los CV que ya estaban siguen en el ranking y RRHH los pasa a una etapa con
    «Preseleccionar»; los que llegan por link entran solos como Nuevo.
  - Postulación pública por link y QR (`/postular/?t=…`), sin ingreso: código de 256 bits
    por búsqueda (se guarda sólo su SHA-256), vence y se puede regenerar o apagar;
    formulario firmado, campo trampa, control de «Origin», límites por IP y por búsqueda,
    PDF o foto verificados por contenido y tamaño máximo de Parámetros. Preguntas filtro
    (sí/no, opción, texto corto) con peso y «excluyente»; las respuestas suman o restan
    en el ranking con su razón. Consentimiento obligatorio con el texto de Parámetros.
  - Avisos por WhatsApp (recibido, citación con botones Confirmo / Necesito otro horario,
    recordatorio el día anterior, no seleccionado) por la fila de la DMZ
    (`infra/061_seleccion_avisos_postulantes.sql`); plantilla de Meta si está aprobada,
    texto libre dentro de las 24 h si no. BAJA corta todos los avisos.
  - Agenda de entrevistas (hoy, próximas, por fechas) y reprogramación.
  - Evaluación del entrevistador por enlace personal (`/evaluacion/?t=…`), de un solo uso
    y con vencimiento; criterios de 1 a 5 configurables, comentario y recomendación.
  - Ingreso al contratar: lista de pasos de Parámetros con quién y cuándo; «Alta en
    Nexus» se verifica contra el padrón por DNI (cableado en `composicion/`).
  - Métricas por búsqueda (origen, etapa, días hasta contratar) y exportación a Excel.
  - Retención: una tarea nocturna anonimiza los CV de no contratados sin movimiento
    hace N meses (12 por defecto); Parámetros muestra cuántos se borrarían hoy.
  - Teléfono, correo, respuestas y comentarios se guardan cifrados (AES-GCM, clave
    derivada de `SJ_CLAVE_PARAMETROS`) con índice HMAC para el teléfono.

> El filtro por edad es una decisión de la empresa, no del sistema. El asesor legal
> debe revisarlo antes de usarlo en una búsqueda real.

## Deuda técnica y datos pendientes

| Deuda o dato | Estado | Para resolverla |
|---|---|---|
| Persistencia protegida del postulante | PENDIENTE | El CV y su extracción ya están cifrados; falta el repositorio PostgreSQL del registro Terceros para DNI y correo. |
| Política de retención de CV | IMPLEMENTADA CON VALOR POR DEFECTO | Anonimiza a los 12 meses (Parámetros → Selección). El asesor legal debe validar el plazo y el texto del consentimiento. |
| Plantillas de Meta de Selección | DEFINIDAS, SIN ENVIAR | `seleccion_postulacion_recibida`, `seleccion_entrevista_citada`, `seleccion_entrevista_recordatorio`, `seleccion_no_seleccionado`, `seleccion_evaluacion_entrevista`: enviarlas con `registrar_plantillas`. Hasta su aprobación sólo sale texto libre dentro de las 24 h. |
| Preguntas filtro por el bot de WhatsApp | NO HECHO | El bot sigue recibiendo el CV como antes; agregar preguntas al flujo del bot era invasivo. Quien quiera responderlas usa el link o el QR. |
| Ruta de la carpeta de Chimbas | NO BLOQUEA CALIBRACIÓN | La integración definitiva sigue pendiente; para calibrar alcanza una muestra segura de 20 a 30 CV enviada por RRHH. |
| Muestra de calibración | PENDIENTE DICIEMBRE 2026 | RRHH debe enviar 20 a 30 CV con tratamiento autorizado antes de diciembre; no hace falta esperar la ruta de Chimbas. |
| Acceso a la bandeja de correo | SIMULADO | Reemplazar la bandeja local por un adaptador autenticado cuando RRHH entregue cuenta y credenciales. |
| Rotación y custodia de claves | PENDIENTE | Definir KMS/secret manager y procedimiento de rotación antes de datos reales. |
| Reglas de extracción | SIMULADO | Validar con CV reales de RRHH y sustituir o ajustar las expresiones provisorias; nunca auto-verifican ni descartan. |
| PDF escaneado sin texto | PENDIENTE | Incorporar OCR cuando RRHH confirme el volumen; mientras tanto va completo a revisión. |
| Palabras clave por perfil | PROPUESTA_SIN_VALIDAR | RRHH debe validar el YAML antes de usarlo para una búsqueda real. |
| Canal proactivo a RRHH | SIMULADO | Conectar el notificador al canal corporativo; hoy sólo se prueba en memoria. |
