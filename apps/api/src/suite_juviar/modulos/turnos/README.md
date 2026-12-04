# Conciliación de turnos

El supervisor carga cronogramas semanales con autor y fecha de conocimiento; el
sistema concilia, propone y RRHH aprueba, rechaza o cambia en lote. Los días
cerrados no se reescriben: el cambio tardío crea una versión y alimenta el reporte
por sector. Nunca imputa automáticamente ni escribe en Time.

| Componente | Estado |
|---|---|
| Fuente de fichadas | SIMULADA |
| Exportación | Bandeja JSON local marcada, no Time |
| Cambios tardíos | Versionados y reportados por sector |
| Pendientes | Permanecen como propuesta, con antigüedad visible |
| Adaptador Time | Deliberadamente incompleto hasta recibir diccionario |
| Identidad/roles | Simulados; integrar servicio real |

Deuda: persistencia PostgreSQL, perfiles reales, protocolo organizacional y contrato del proveedor.

## Cambios de turno, banco de horas y permisos excepcionales

| Novedad | Cómo funciona |
|---|---|
| Cambio de turno | Pedido → aprobado / rechazado / anulado. Lo pide y aprueba el supervisor o RRHH (`turnos.cambios.pedir`, `turnos.cambios.aprobar`). Tope por persona y mes en Parámetros (1 por defecto); pasarlo es excepción con motivo, sólo RRHH (`turnos.cambios.excepcion`). Al aprobarse se refleja en el cronograma como versión nueva (día abierto) o cambio tardío (día cerrado); con intercambio, el compañero toma el turno original. Anular uno aprobado vuelve al turno original con otra versión. |
| Banco de horas | Créditos (origen del catálogo de Parámetros, «Otro» pide detalle) y devoluciones (día de franco o horas), con quién autorizó. Las devoluciones consumen primero las horas más viejas; no se puede quedar en negativo. Vencimiento opcional en Parámetros (por defecto no vencen). Saldos por sector y empresa, exportables a Excel. Nada se acredita solo: no lee asistencias de Capacitación. |
| Permisos excepcionales | Persona (sector y empresa del legajo), fecha, desde–hasta, horas calculadas y editables, motivo del catálogo de Parámetros, supervisor que autorizó, con o sin goce (valor por defecto en Parámetros). Listado por período (1.º del mes a hoy), sector, empresa y motivo, exportable a Excel. |

Persistencia: colecciones SQLite del archivo de módulos (`turnos.cambios_turno`, `turnos.banco_horas`,
`turnos.permisos`, `turnos.parametros`); sin migración. El padrón de personal lo conecta la composición.
