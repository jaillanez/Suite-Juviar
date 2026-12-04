# Legajo digital

No crea personas: consulta un puerto de legajos. Conserva adjuntos completos cifrados y
emite el formato correspondiente a ENAV o Juviar desde los mismos datos.

| Componente | Estado |
|---|---|
| Fuente de personas | Adaptador estructural sobre el puerto existente; Nexus simulado hoy, sin duplicar personas |
| Adjuntos | Cifrado AES-GCM construido; persistencia PostgreSQL pendiente |
| Pantalla/impresión | Marcada `DATOS SIMULADOS — SIN VALIDEZ` |
| Búsqueda | Un cuadro: DNI, CUIL (con guiones o sin ellos; se toma el DNI, números 3 al 10), apellido o legajo. Parámetro `texto` (y `dni`) en `GET /personas` |
| Foto del trabajador | Se sube (JPG, PNG o WEBP) o se saca con la cámara; va cifrada como un adjunto más (`tipo` FOTO). La nueva da de baja a la anterior, que queda en el historial. Se ve en la ficha y en la ficha imprimible (`PUT/GET/DELETE /personas/{legajo}/foto`) |
| DDJJ de domicilio | Datos estructurados + foto o PDF del papel firmado (obligatorio, cifrado como adjunto `DDJJ_DOMICILIO`). Historial sin borrado; la última declarada es la vigente; «vencida» pasados N meses (Parámetros, `PUT /parametros`, 12 por defecto). Vive acá y no en `modulos/ddjj` (bloqueado a propósito: esa DDJJ tiene otro alcance) |
| Correo de contacto | Opcional, lo carga RRHH en la ficha (`PUT /personas/{legajo}/correo`); Nexus no lo trae. Capacitaciones lo usa para las invitaciones |

Deuda: adaptar Nexus real (y buscar por el CUIL que traiga, no sólo por el DNI que contiene), persistir adjuntos cifrados y validar ambos formatos con RRHH.
