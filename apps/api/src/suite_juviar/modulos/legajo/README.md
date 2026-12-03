# Legajo digital

No crea personas: consulta un puerto de legajos. Conserva adjuntos completos cifrados y
emite el formato correspondiente a ENAV o Juviar desde los mismos datos.

| Componente | Estado |
|---|---|
| Fuente de personas | Adaptador estructural sobre el puerto existente; Nexus simulado hoy, sin duplicar personas |
| Adjuntos | Cifrado AES-GCM construido; persistencia PostgreSQL pendiente |
| Pantalla/impresión | Marcada `DATOS SIMULADOS — SIN VALIDEZ` |
| Búsqueda | Un cuadro: DNI, CUIL (con guiones o sin ellos; se toma el DNI, números 3 al 10), apellido o legajo. Parámetro `texto` (y `dni`) en `GET /personas` |
| Correo de contacto | Opcional, lo carga RRHH en la ficha (`PUT /personas/{legajo}/correo`); Nexus no lo trae. Capacitaciones lo usa para las invitaciones |

Deuda: adaptar Nexus real (y buscar por el CUIL que traiga, no sólo por el DNI que contiene), persistir adjuntos cifrados y validar ambos formatos con RRHH.
