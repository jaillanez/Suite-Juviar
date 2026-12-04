# Capacitaciones

Un tema puede tener varios dictados. La asistencia se registra por dictado, pero
los porcentajes se calculan sobre el tema. El mismo motor compartido de Firma se
usa para la conformidad electrónica; mientras sea simulado todo resultado lleva
la marca `SIN VALIDEZ LEGAL` y también puede imprimirse para firma en papel.

## Funcionalidad incorporada

- Temas, dictados y convocatoria por sector, puesto o lista. Sin convocatoria se
  muestra cantidad de asistentes y nunca un porcentaje.
- La asistencia a cualquiera de las tandas cuenta una sola vez por persona y tema;
  las horas tampoco se duplican entre tandas.
- Asistencia electrónica con el motor compartido o planilla imprimible, porcentajes
  por tema y persona, horas anuales por legajo y panel de supervisores bajo el umbral.
- Importación del Excel histórico con previsualización de altas, coincidencias y
  desapariciones; aplicar nunca borra registros anteriores.
- Repositorio PostgreSQL con legajo y nombre cifrados; el umbral vive en un YAML
  `PROPUESTA_SIN_VALIDAR` cuyo dueño declarado es RRHH.
- Corrección sin borrado: una asistencia se anula con motivo, actor y fecha; el
  registro original permanece y deja de computar en reportes.
- Periodicidad opcional por tema, cuyo dueño es Higiene y Seguridad. Vacía no genera
  avisos; configurada alimenta el panel de recapacitación.
- El rol PostgreSQL `suite_capacitacion_rrhh` queda aislado de EPP y Selección;
  la prueba local de §6.5 ejecuta consultas permitidas y prohibidas bajo el rol real.

- Turno del dictado (`hora_desde`/`hora_hasta`, el mismo «desde/hasta» de Turnos): se
  muestra en la lista y en la planilla imprimible. Los dictados guardados antes se leen sin turno.
- Invitación por correo: sale sola al crear el dictado, a cada convocado con correo cargado
  en su legajo, por la casilla de RRHH de Parámetros (`enviar_correo_interno`). «Reenviar
  invitación» en el dictado; la pantalla muestra cuántos convocados no tienen correo. Sin
  casilla configurada el dictado se crea igual y se avisa con un mensaje claro.

- Asistencia por QR: el QR de cada dictado (`GET /dictados/{id}/qr`) se proyecta en la sala y
  cambia cada minuto (HMAC del dictado y del minuto; vale el actual y el anterior); no se imprime.
  Lleva a la página pública `/asistencia` de Gestión, que al abrirse recibe un pase firmado de 5
  minutos para completar legajo y DNI completo. Si el dictado tiene convocados, sólo ellos se
  registran; si no, cualquiera del padrón. Queda presente con `estado_firma = QR_CELULAR`, la hora
  del celular y la del servidor; el instructor la anula con motivo como cualquier asistencia. Sólo
  dentro de la ventana (30 minutos antes a 30 después, en Parámetros), una vez por persona y
  dictado. La API pública (`/api/v1/asistencia-qr/{código}`) nunca devuelve datos de personas y
  corta los intentos fallidos por equipo y por legajo (escrito y real); los contadores están en
  memoria porque la API de Gestión corre en un solo proceso.

## Deuda técnica y datos pendientes

| Deuda o dato | Estado | Para resolverla |
|---|---|---|
| Certificado y sello de tiempo real | PENDIENTE | Reemplazar `MotorFirmaSimulado` por el motor corporativo antes de dejar el papel. |
| Umbral de supervisores | PROPUESTA_SIN_VALIDAR | RRHH debe aprobar el 80% o definir otro valor. |
| API con identidad | PENDIENTE | Exponer el repositorio PostgreSQL sólo cuando exista el perfil real autorizado. |
| Bitácora de consultas | PENDIENTE | Registrar quién consulta planillas y reportes al incorporar la API con identidad. |
| Turno e invitación en PostgreSQL | PENDIENTE | El repositorio PostgreSQL (no conectado a la API) no guarda turno ni envíos; agregar columnas al conectarlo. |
| QR en PostgreSQL | PENDIENTE | El repositorio PostgreSQL no guarda el código del QR ni la hora del celular; agregar columnas al conectarlo. |
| Transporte de avisos a supervisores | PENDIENTE | Definir destinatarios y conectar el notificador cuando exista la API con identidad. |
