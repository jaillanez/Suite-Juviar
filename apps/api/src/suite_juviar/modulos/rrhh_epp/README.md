# RRHH / EPP

Módulo único de entrega de ropa de trabajo y elementos de protección personal.
Funciona en entorno de prueba con legajos simulados, catálogo RD 068/11 real,
matriz `PROPUESTA_SIN_VALIDAR`, firma simulada y PostgreSQL local. SQLite queda
limitado al aislamiento de las pruebas automatizadas.

## Funcionalidad incorporada

- Catálogo normativo de 145 elementos y matriz compuesta por base, sector y puesto.
- Perfiles operativos resueltos por Parametría, sin perfil permisivo por defecto.
- Vida útil `REFERENCIAL_INVESTIGADO` y auditoría no bloqueante del catálogo.
- Catálogo de dos niveles: la matriz usa el elemento normativo y la entrega guarda
  código interno, marca, modelo, talle y color del ítem elegido.
- Cola offline en la tablet: guarda antes de enviar, muestra pendientes, reintenta con
  espera exponencial y no ofrece constancia hasta la confirmación idempotente del servidor.
- Constancia PDF individual: un trabajador por archivo, original inmutable conservado con
  SHA-256 y marca visible `SIN VALIDEZ LEGAL` mientras la firma sea simulada.
- Las reposiciones crean una versión nueva de la constancia vigente, agregan los renglones
  anteriores y declaran qué versión reemplazan sin modificar los bytes históricos.
- Dos circuitos: planificación estacional programada por sector y reposición espontánea
  por rotura o desgaste; ambos quedan identificados en entrega, bitácora y constancia.
- Stock por ítem: cada entrega confirmada descuenta existencias y al alcanzar el mínimo
  genera automáticamente un aviso pendiente para Compras. El stock inicial es simulado
  y su dueño declarado es Depósito.
- Persistencia PostgreSQL para entregas, constancias originales, stock, avisos y bitácora;
  el adaptador de Nexus permanece separado y de solo lectura.
- Confirmación atómica: entrega, descuento de stock, aviso de mínimo y bitácora se
  confirman juntos o se revierten juntos, incluso con varias tablets concurrentes.
- El entorno `produccion` se niega a arrancar mientras falten identidad real, firma
  empresarial, Nexus o existan ítems `SIM-*`. Fuera de `prueba`, una entrega con un
  ítem simulado se rechaza antes de tocar stock, bitácora o constancia.
- El catálogo de ítems aprobado reemplaza el YAML completo: el cargador rechaza una
  mezcla de códigos reales y `SIM-*`.
- El aviso de mínimo sale por una outbox durable y un worker SMTP con reintentos. La
  casilla se configura mediante `SJ_COMPRAS_EMAIL`; servidor, remitente y credenciales
  se inyectan con `SJ_SMTP_*`, sin direcciones ni secretos fijados en el código.
- Es un aviso, no una orden: informa ítem, disponible, mínimo y unidades efectivamente
  entregadas en los últimos 30 días, sin proponer cuánto comprar. Mantiene un único ID
  mientras siga pendiente; una reposición cierra el episodio y una caída posterior abre
  otro. Un empeoramiento antes del envío actualiza el aviso existente.
- El rol PostgreSQL `suite_rrhh_epp` queda aislado de Selección y Capacitación y se
  comprueba contra la base local con el control de §6.5.
- Gestión de escritorio incorpora catálogo con baja lógica, reemplazo Excel
  previsualizado, matriz con firma e historial visibles, movimientos y outbox de
  stock, y consulta de entregas/archivos versionados. El recorrido Playwright vive
  en `apps/gestion/e2e/bloque-2.spec.ts`.
- La previsualización del reemplazo informa cuántas entregas quedarían vinculadas
  a ítems dados de baja. Antes de cargar el catálogo real, HyS puede ejecutar una
  limpieza confirmada de entregas, constancias y stock simulados; sólo funciona
  en entorno `prueba` y conserva la bitácora del procedimiento.
- La autorización se declara por permiso en cada ruta. Los perfiles sólo agrupan
  permisos y `resolver_sesion()` es la única costura que cambiará con identidad real.

- Precios por artículo del catálogo (Gestión → EPP → Precios): carga a mano o por Excel/CSV con
  vista previa, columnas elegibles y tope de tamaño; el artículo se reconoce por código o nombre.
  Historial con fecha desde la que rige (nunca se borra, se anula); la analítica valoriza cada
  entrega con el precio vigente ese día y marca «sin precio» lo que no tiene. Permiso
  `rrhh_epp.precios.gestionar` (Compras y RRHH). Se guarda en el SQLite de los módulos.
- En producción, con el padrón del Excel de Nexus, la empresa sin Excel queda sin personal (no se
  usa el simulado) y Gestión avisa «Falta subir el Excel de Nexus de …».

## Deuda técnica y datos pendientes

| Deuda o dato | Estado | Para resolverla |
|---|---|---|
| Protección criptográfica de DNI y legajo en RRHH/EPP | PENDIENTE | Aplicar HMAC + AES-GCM de `plataforma/cripto` antes de cargar datos reales. |
| Umbral offline de 20 entregas o 24 horas | PROPUESTA_SIN_VALIDAR | Confirmación de Operaciones y de Higiene y Seguridad. |
| Identidad real del operario | COSTURA CONSTRUIDA, PROVEEDOR PENDIENTE | Sustituir el cuerpo de `resolver_sesion()`; producción rechaza la identidad simulada. |
| Firma digital del PDF por la empresa | PENDIENTE | Certificado y motor real de `plataforma/firma`; el PDF actual sólo se imprime y firma en papel. |
| Volumen diario de temporada alta | PENDIENTE | Observación presencial en depósito; la pantalla se diseñó como lista masiva mientras falta el dato. |
| Ítems reales de marcas, modelos, talles y colores | SIMULADO | Reemplazar los 435 registros `SIM-*` cuando llegue el Excel maestro de Higiene y Seguridad. |
| Existencias y mínimos reales por ítem | SIMULADO | Depósito debe sustituir las cantidades ficticias y aprobar cada mínimo antes del uso real. |
| Transporte del correo a Compras | CONSTRUIDO, NO CONFIGURADO | Outbox, reclamo concurrente, reintento y SMTP construidos. Configurar `SJ_COMPRAS_EMAIL`, `SJ_SMTP_HOST`, `SJ_SMTP_REMITENTE` y, si corresponde, `SJ_SMTP_USUARIO`, `SJ_SMTP_CLAVE`, `SJ_SMTP_PUERTO` y `SJ_SMTP_TLS`; ejecutar `python -m apps.rrhh_epp_compras`. |
