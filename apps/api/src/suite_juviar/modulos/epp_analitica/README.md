# Analítica EPP para Compras

Módulo de sólo lectura sobre un puerto de entregas y otro de precios. No crea tablas ni modifica RRHH/EPP.

| Componente | Estado |
|---|---|
| Fuente de entregas | Proyección de sólo lectura de RRHH/EPP; conserva la marca si contiene ítems `SIM-*`. El centro de costos sale del padrón de Nexus |
| Precios | Reales: los cargan Compras y RRHH en Gestión → EPP → Precios (`rrhh_epp.precios.gestionar`), con fecha desde la que rige |
| Duración | Sólo entrega → reposición por rotura/desgaste. Estacional, baja, cambio de puesto o talle no cierran vida útil; no publica promedio con menos de `N` casos concluyentes |
| Reclamos | Proporción sobre entregas del mismo ítem, conteo absoluto y N visibles |
| Comparador | Sólo ítems del mismo elemento normativo y ambos con muestra suficiente |
| Costos | Precio vigente el día de cada entrega. Lo que no tiene precio no suma: se informa como «sin precio» (unidades y artículos), nunca como cero |
| Costo acumulado | Por persona, sector o centro de costos, con rango de fechas y empresa; exporta CSV |
| Exportación | Bloqueada si existen fuentes o ítems simulados |
