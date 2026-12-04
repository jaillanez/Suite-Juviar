# Mantenimiento preventivo

Gestión → Equipos y activos. Sirve para no esperar a que un equipo se rompa: cada tipo de
equipo tiene su lista de tareas, el sistema calcula cuándo toca cada una y avisa por mail.

## Ficha del equipo

En «Editar datos» de cada equipo, además de marca, modelo y serie, se puede cargar (todo es
opcional):

- fecha de compra o instalación, proveedor, garantía hasta, valor;
- datos técnicos (texto libre: potencia, caudal, medidas de sellos…);
- importancia: alta (si se para, se para la planta), media o baja. Ordena los avisos;
- si tiene **horómetro** y cuántas horas marca. Cada vez que se cargan las horas queda
  anotado con la fecha y quién (botón «Cargar horas» en la ficha, o al registrar un
  mantenimiento).

Los equipos cargados antes siguen igual: los datos nuevos quedan vacíos hasta que alguien los
complete.

## El plan: tareas por tipo de equipo

Preventivo → Plan por tipo. Cada tarea tiene un nombre, los pasos para tildar y una frecuencia:

- **cada tantos días** (por ejemplo, cada 7 días);
- **cada tantas horas de uso**: sólo para equipos con horómetro; a los demás no se les pide;
- **antes de vendimia**: una vez por año, antes de la fecha de vendimia de Parámetros
  (15 de enero si no se cambia). Lo hecho hasta 90 días después de esa fecha cuenta para esa
  vendimia (llegó tarde); lo hecho más adelante ya cuenta para la vendimia siguiente.

El plan lo arma el **Encargado de Mantenimiento** (y el superadministrador). El resto de
Mantenimiento lo ve y registra lo que hace.

**Cargar plan de ejemplo**: agrega tareas pensadas para una bodega (bombas, moledoras y
despalilladoras, prensas, equipos de frío, compresores, autoelevadores, tableros eléctricos,
calderas, filtros, línea de envasado, sinfines, tanques) a los tipos que ya existen, según su
nombre. No toca ni repite lo que ya está cargado. Quedan marcadas «Ejemplo» hasta que alguien
las edite; se pueden cambiar o borrar. Sólo se cargan con ese botón, nunca solas.

### Ajuste por equipo

En la ficha del equipo → Preventivo → «Ajustar», el Encargado puede no usar una tarea en ese
equipo o darle otra frecuencia. «Volver a lo del tipo» deshace el ajuste.

## Vencimientos

Para cada equipo que no está dado de baja y cada tarea que le corresponde:

- próxima vez = última vez que se hizo + la frecuencia;
- si nunca se hizo: se cuenta desde la fecha de compra o instalación y, si no está, desde
  el alta en el sistema. Para las tareas por horas, desde la primera lectura del horómetro.

Estados: **vencida**, **vence este mes**, **al día**. Las tareas por uso calculan la fecha
aproximada según cuánto por día se viene usando el equipo (con dos lecturas o más) y avisan al
llegar al porcentaje del ciclo de Parámetros (90 %, ver Fase 2). Un equipo con contador sin
lectura cargada figura como «Falta la lectura».

Preventivo → Vencimientos muestra lo vencido y lo próximo, con filtros por bodega, sector y
tipo. Tocando una fila se abre el equipo; en su ficha está el plan y el historial.

## Registrar lo hecho

Botón «Registrar mantenimiento» (en Vencimientos, en Hechos o en la ficha): equipo, tarea (u
«otro trabajo» fuera del plan), fecha (hoy si no se cambia; no puede ser posterior), quién lo
hizo, tiempo, observaciones, pasos tildados, horas del horómetro (obligatorias en tareas por
horas) y **repuestos cambiados** (descripción, cantidad y costo; sólo queda anotado, no hay
stock).

Al registrar el regreso de un equipo de un taller externo también se pueden anotar los
repuestos que cambió el taller. Si ya están en la factura del taller, conviene dejar el costo
vacío para no contarlos dos veces.

Preventivo → Hechos lista lo registrado (del 1.º del mes a hoy si no se cambian las fechas).
El Encargado puede borrar un registro cargado por error.

## Avisos por mail

Gestión → Parámetros → «Mantenimiento preventivo: vendimia y avisos por mail»:

- fecha de vendimia;
- quién recibe los avisos: se eligen usuarios activos de la suite que tengan mail;
- día del mes del **resumen mensual** y hora a partir de la cual sale;
- **aviso semanal** sí o no, qué día y cuántos días para adelante mira.

El resumen mensual trae: lo vencido, lo que vence en el mes, los equipos que están en un taller
externo hace más de los «días máximos afuera» de los remitos (sin ese número cargado, todos los
que están en taller) y lo que se gastó el mes anterior (talleres externos y repuestos de los
mantenimientos hechos en planta). El aviso semanal trae lo que vence en los días elegidos y lo
ya vencido.

Los mails salen por la misma casilla de Gmail de RRHH que usa «¿Olvidaste tu contraseña?». La
API revisa cada 15 minutos si toca mandar alguno; cada resumen sale una sola vez por mes (o por
semana) y queda anotado. Si ese día el sistema estuvo apagado o el correo falló, sale apenas se
pueda. «Enviar resumen ahora» sirve para probar: no cuenta como el envío del mes.

Para apagar los envíos automáticos en un servidor: `SJ_AVISOS_MANTENIMIENTO=0`.

## Instalación

No hace falta nada en las bases PostgreSQL: todo queda en la base local del módulo (SQLite),
igual que los equipos.

## Lo invertido en cada equipo y «¿reparar o comprar?» (Fase 1)

La ficha del equipo tiene la pestaña **Gastos**: talleres externos, repuestos que cambió el taller
(aparte de su factura), repuestos de los mantenimientos en planta y el tiempo de trabajo propio, con
cada gasto y el total por año. El tiempo se convierte en importe sólo si en **Parámetros → Costos de
equipos** se cargó el costo de la hora; si no, se muestran horas y minutos.

En el mismo lugar se elige el porcentaje del valor del equipo a partir del cual se avisa (60 % si no
se cambia; se puede apagar). La ficha muestra el aviso arriba y la lista **Equipos y activos → Reparar
o reemplazar → Equipos para evaluar reemplazo** junta a todos. Sin valor cargado no se compara: se
pide «cargá el valor del equipo para comparar».

## Checklist en el celular, contadores de ciclos y km, y aviso por uso (Fase 2)

**Checklist en el celular.** Al leer el QR de la etiqueta con el celular (pantalla «Leer QR de un
equipo»), además de la ficha aparece «Mantenimiento para hacer»: las tareas vencidas, las que vencen
este mes y las que esperan la lectura del contador. Se toca una y se marca cada paso como **Bien**,
**Con problema** (con nota obligatoria) o **No se hizo**, con fotos por paso o del trabajo entero (se
sacan con la cámara; hasta 12 por trabajo), los minutos, la lectura del contador, los repuestos (costo
opcional) y quién lo hizo (el usuario del celular, se puede cambiar). «Guardar» registra lo mismo que el
formulario de Gestión. También están «Otro trabajo (fuera del plan)» y «Cargar lectura del …».

Las fotos quedan con el trabajo (también la que llega por WhatsApp) y se ven en el historial de
mantenimientos (columna «Fotos»). Al borrar el registro se borran sus fotos.

**Contador de uso.** En «Editar datos», «Tiene contador de uso» y qué cuenta: **horas** (horómetro),
**ciclos** (contador de ciclos) o **km** (cuentakilómetros). Los equipos cargados antes siguen con
horas. Las tareas del plan pueden ir **cada tantas horas, ciclos o km** (hasta 1.000.000.000; por
ejemplo «cada 1.000.000 ciclos»); sólo se piden en los equipos con ese contador. Si se cambia lo que
cuenta un equipo, la lectura anterior deja de usarse para calcular. La lectura se carga en la ficha, en
el celular o por WhatsApp.

**Aviso al X % del ciclo.** En Parámetros → Mantenimiento preventivo → «Contadores y aviso por uso» se
elige a qué porcentaje del ciclo se avisa (90 % si no se cambia, de 50 % a 99 %). Reemplaza al 10 %
fijo de antes. La tarea pasa a «vence este mes» y el resumen mensual, el aviso semanal y el WhatsApp de
los lunes dicen la tarea, el equipo y que se prepare el kit de repuestos (por ahora sólo el texto; el
pañol con stock es una fase posterior).

**Recordatorio de lecturas.** En la misma pestaña: pedir la lectura de los equipos con contador cada
tantos días (7 si no se cambia; se puede apagar). Los equipos en planta sin lectura en esos días salen
en el aviso semanal, el resumen mensual y el WhatsApp de los lunes.

No hace falta migración: todo queda en la base local del módulo (SQLite); los datos nuevos se agregan
al final y lo guardado antes sigue cargando.
