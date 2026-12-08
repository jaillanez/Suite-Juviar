# Guía rápida — Suite Juviar Gestión

## Levantar el entorno de prueba

Desde la raíz del repositorio:

```bash
./iniciar_prueba.sh
```

El puerto de la API se configura con `SJ_API_PORT` (predeterminado `8000`). Si
está ocupado, use por ejemplo:

```bash
SJ_API_PORT=8011 ./iniciar_prueba.sh
```

El mismo script pasa ese puerto a Tablet y Gestión mediante `API_INTERNAL_URL`;
no hay que modificar archivos ni URLs internas.

El comando abre tres servicios y los mantiene activos hasta presionar `Ctrl+C`:

- Gestión interna: <http://localhost:3002>
- Tablet de depósito: <http://localhost:3001>
- API y documentación: <http://127.0.0.1:8000/docs>

## Construcción para la red interna

```bash
pnpm --filter @suite-juviar/gestion build:static
```

El resultado queda en `apps/gestion/out`. Son archivos estáticos: Node se usa
para construirlos, pero no debe quedar ejecutándose en el servidor. El servidor
HTTP interno publica ese directorio y deriva `/api/v1/*` a FastAPI en el mismo
origen. Véase ADR 0004.

## ¿Olvidaste tu contraseña?

Con ingreso real, el link «¿Olvidaste tu contraseña?» (escritorio y celular) lleva a
`/recuperar`: la persona pone su correo y siempre ve la misma respuesta, exista o no. Si
la cuenta existe y está activa, le llega un correo con un enlace a
`<SJ_URL_PUBLICA_GESTION>/restablecer/#<código>` (si la variable no está, se usa
`https://juviar-enav.com.ar`). El código va después de `#` para que no quede en los
registros del servidor.

- El correo sale desde la casilla de RRHH cargada en Parámetros (la de ENAV; si no está,
  la de JUVIAR), la misma que usan los avisos de mosto.
- El enlace sirve una sola vez y vence a los 30 minutos; pedir otro anula el anterior.
  Del código sólo se guarda el SHA-256, en la base de usuarios (`SJ_USUARIOS_SQLITE_PATH`).
- Límite: 3 pedidos por hora por correo y 10 por hora por equipo, contados en la base.
- Al elegir la contraseña nueva (mínimo 10 caracteres) se cierran todas las sesiones de
  esa persona y no se le vuelve a pedir que la cambie.
- En Usuarios → Últimos accesos queda cada paso: `RECUPERACION_ENVIADA`, `RECUPERACION_SIN_CUENTA`,
  `RECUPERACION_LIMITE`, `RECUPERACION_ERROR_ENVIO` (por ejemplo, sin casilla de RRHH) y
  `RECUPERACION_CLAVE_CAMBIADA`. Nunca la contraseña ni el código.

### Enlace por WhatsApp al dar de alta o restablecer

Si el usuario tiene celular cargado, Usuarios ofrece mandarle por WhatsApp un enlace a
`/restablecer` (el mismo de arriba) que vence a las 24 horas, en vez de una contraseña
provisoria. En Últimos accesos queda `ENLACE_CLAVE_WHATSAPP` (con los últimos 4 números del
celular) o `ENLACE_CLAVE_ERROR`. Detalle en [CLAVES_POR_WHATSAPP.md](CLAVES_POR_WHATSAPP.md).

## Perfiles de Gestión

El ingreso de escritorio ofrece un selector visible porque identidad todavía es
simulada. Use RRHH para Selección, Legajos y aprobación de Turnos; Servicio
Médico para Salud; Higiene y Seguridad para EPP y Capacitaciones; Compras para
Stock y Analítica; Supervisión para Cronogramas.

Prueba negativa obligatoria: ingrese como RRHH y abra directamente
<http://localhost:3002/salud>. La aplicación debe rechazar el acceso y Salud no
debe aparecer en el menú. El mensaje debe decir `API respondió 403`; una negativa
producida únicamente por el navegador no alcanza. Luego cambie a Servicio Médico: sólo Resumen y Salud
deben quedar visibles.

## Cobertura del Bloque 2

Los recorridos de navegador están en `apps/gestion/e2e/bloque-2.spec.ts`; los
casos que requieren sustituir SMTP o mutar dependencias corren como integración
API porque no dependen de la red ni del navegador.

| Módulo | Caso | Prueba |
|---|---|---|
| EPP | Catálogo, matriz, stock y entregas | Playwright |
| EPP | Reposición y constancia anterior inmutable | `test_constancia_versionada.py` |
| EPP | Reemplazo informa entregas afectadas y limpieza confirmada | `test_gestion_escritorio.py` |
| EPP | URL/operación sin permiso | Playwright + `test_autorizacion.py` |
| EPP | Entrega sin existencias | `test_stock.py` |
| EPP | SMTP inválido/casilla inexistente | `test_stock.py` |
| EPP | Mutación: falso éxito SMTP debe ser detectado | `test_stock.py` |
| Selección | Búsqueda, lote, ranking, revisión y original | Playwright |
| Selección | Perfil sin permiso | `test_api_gestion.py` |
| Selección | Ilegible apartado, nunca descartado | Playwright + `test_api_gestion.py` |
| Selección | Confirmación manual explícita con autor | `test_api_gestion.py` |

Antes del reemplazo real, la previsualización debe indicar `entregas_afectadas`.
La limpieza está disponible en Catálogo para `SJ_ENTORNO=prueba` y, en producción, mientras
queden datos de las pruebas (para borrarlos después del cambio). Requiere
escribir exactamente `LIMPIAR DATOS SIMULADOS`. Elimina entregas, constancias y
stock `SIM-*`; conserva la bitácora y no modifica el catálogo hasta que HyS aplique
el reemplazo por separado.

## Cobertura del Bloque 3

Los recorridos de navegador están en `apps/gestion/e2e/bloque-3.spec.ts`.
Capacitaciones cubre convocatoria, dos tandas, deduplicación por persona y tema,
anulación visible, ausencia de porcentaje sin convocatoria y rechazo 403. La carga
histórica usa un `.xlsx` con previsualización y conserva las desapariciones.

Analítica cubre filtros, comparación entre dos ítems del mismo elemento, N y fecha
de corte visibles, y el bloqueo explicado de exportación ante `SIM-*`. La duración
sólo se cierra ante reposición por rotura o desgaste; los casos estacionales y la
muestra insuficiente se verifican en `test_analitica.py`.

## Cobertura del Bloque 4

Los recorridos de navegador están en `apps/gestion/e2e/bloque-4.spec.ts`.

| Módulo | Caso | Prueba |
|---|---|---|
| Legajo | Búsqueda por apellido, legajo, sector y empresa | API + Playwright |
| Legajo | Ficha Nexus de sólo lectura y formato según empresa del legajo | API + Playwright |
| Legajo | Original cifrado, visualización y baja lógica con motivo | API + Playwright |
| Legajo | Ningún campo o indicador médico cruza a la respuesta | API + Playwright |
| Salud | Certificado completo y escaneo original cifrado | API + Playwright |
| Salud | RRHH recibe 403 aunque intente la URL directa | API + Playwright |
| Salud | Artículo 208 preliminar sin imprimir ni exportar | API + Playwright |
| Salud | Reporte nunca nominado y grupos unitarios suprimidos | API + Playwright |
| Salud | Bitácora sin diagnóstico, consulta auditada e inmutabilidad | API + Playwright |
| Salud | Control por mutación: permisos médicos agregados a RRHH son detectables | API |

Los adjuntos de ambos módulos viven cifrados en memoria sólo para la demostración.
No deben cargarse legajos ni certificados reales hasta conectar la persistencia
PostgreSQL definitiva y sus claves administradas.

## Cobertura del Bloque 5

Los recorridos de navegador están en `apps/gestion/e2e/bloque-5.spec.ts`.

| Caso de Turnos | Prueba |
|---|---|
| Cronograma semanal por sector y vista de turnos | Playwright + API |
| Supervisor limitado a su sector | Playwright/API |
| Día cerrado bloqueado para edición directa | Playwright/API |
| Cambio tardío versionado, visible y contado en el reporte | Playwright + API |
| Conciliación plan contra fichadas con semáforo diario | Playwright + API |
| Aprobar, rechazar o cambiar propuestas en lote | Playwright + API |
| Autor y fecha registrados en cada día resuelto | API |
| Pendiente conserva estado y muestra antigüedad | Playwright + API |
| Bandeja marcada como simulada y sin escritura externa | Playwright + API |
| Control por mutación del permiso de aprobación | API |

Para el recorrido positivo, ingrese primero como Supervisión. El adaptador de
prueba asigna ese perfil al sector Bodega. Registre la semana y, para el ejemplo
histórico, use `Registrar cambio tardío`; luego cambie el perfil a RRHH sin salir
de Turnos, concilie septiembre de 2026 y resuelva las propuestas seleccionadas.
La bandeja muestra únicamente un archivo local de intercambio.

## Tablet

En <http://localhost:3001>, ingrese con el legajo `1210` (depósito) y busque al
trabajador de muestra `1042`. Los datos simulados se identifican con una franja
roja. Las entregas de prueba conservan la constancia exacta y pueden incluir un
reclamo de calidad opcional por ítem.

## Límites de esta etapa

Ningún dato de muestra tiene validez productiva. SMTP, precios de Compras,
identidad, firma digital, Time, catálogo médico y muestra real de CV continúan
pendientes de sus fuentes o credenciales reales. La aplicación no debe arrancar
en producción con esos adaptadores simulados.
