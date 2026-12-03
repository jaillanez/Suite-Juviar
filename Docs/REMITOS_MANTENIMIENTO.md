# Remitos de salida de Mantenimiento

Reunión del 15-11, punto 5: ningún equipo ni herramienta sale de la planta sin un remito
autorizado por el Encargado de Mantenimiento; se controla que todo vuelva.

## Recorrido

1. **Mantenimiento** carga el remito en Gestión → Equipos y activos → Remitos de salida:
   bodega de la que sale, taller o lugar, motivo y lo que lleva. Un equipo etiquetado se carga
   por su código; una herramienta sin etiqueta, describiéndola a mano.
2. **El Encargado de Mantenimiento** (perfil nuevo `ENCARGADO_MANTENIMIENTO`) lo firma:
   - en la pantalla (celular o computadora): queda la firma dibujada en el PDF, o
   - en papel: autoriza en Gestión y firma a mano el remito impreso.
3. Al firmar, el remito se publica en la base de la fila (`infra/041`). **La guardia** de esa
   bodega lo ve en su consola («Remitos de salida»), revisa lo que lleva y toca «Dejar salir».
   Con firma en papel, la consola le recuerda que revise la firma en el remito impreso.
4. Gestión lee la salida (cada minuto y al abrir la lista): cada equipo con código pasa a
   «En taller externo» con su reparación abierta.
5. **Regreso**: la herramienta sin código vuelve con un clic; el equipo, con su costo, la
   empresa a la que va la factura y el sector al que vuelve (también se puede cargar desde la
   ficha del equipo). Cuando vuelve todo, el remito queda cerrado.

Un remito se puede anular mientras no salió; anulado, la guardia ya no lo deja salir.

## WhatsApp

El personal cargado en «Personal en el bot» manda una foto con un texto (por ejemplo
«Bomba 3 sale a taller Pérez para cambio de sello»). Una foto sin ninguna palabra no entra sola:
el bot pide que diga si es para Mantenimiento, un certificado médico o un pedido de EPP
(ver `RRHH_WHATSAPP.md`).

### Qué se reconoce del texto

- **El equipo**: por el código escrito de cualquier forma («BOM-0003», «BOM-3», «bom 3») o por
  el tipo y el número («bomba 3», «la bomba n.º 3», «compresor 2», «motor eléctrico 1»). El tipo
  se busca por su nombre en singular o plural, sin importar tildes ni mayúsculas, y el número se
  convierte en el código con el prefijo del tipo (tipo «Bombas», prefijo BOM → BOM-0003). Sólo
  cuentan los equipos cargados que no están dados de baja. Si sólo coincide la primera palabra
  del tipo y hay más de un tipo así («motor 1» con «Motor eléctrico» y «Motor a explosión»), hay
  varios candidatos: por WhatsApp se pregunta; en Gestión queda como ítem «Sin código» para
  elegirlo al editar.
- **La bodega**: la del sector del equipo. Si no hay equipo, la que nombre el texto.
- **El destino**: «a taller Pérez» → «Taller Pérez»; «al taller de Gómez» → «Taller de Gómez»;
  «a Metalúrgica Gómez para…» → «Metalúrgica Gómez».
- **El motivo**: lo que sigue a «para», «por» o «a cambiar…» («cambio de sello»); si no lo dice,
  el texto entero.
- Una herramienta sin código («amoladora Bosch») va como ítem sin código, con su nombre.

### Personal de Mantenimiento: se confirma antes de armar el remito

Quien está marcado como Mantenimiento en «Personal en el bot» recibe primero lo que se entendió,
con los botones «Confirmar», «Corregir» y «Cancelar»:

> Salida a taller: BOM-0003 · Bomba de remontaje · sale de Chimbas (Fermentación) → Taller Pérez
> · motivo: cambio de sello. ¿Confirmás?

Si falta algo, el bot pregunta: «¿Qué equipo sale?» (con botones si hay varios candidatos, o
«No tiene código» si es una herramienta), «¿De qué bodega sale?» (si los equipos son de
bodegas distintas) o «¿A qué taller o lugar va?». Si el equipo no puede salir (ya está en un
taller o en otro remito abierto) se le avisa y no se arma nada. Con «Confirmar», según
Parámetros:

- **Para revisar**: queda en «Mensajes de WhatsApp» con lo confirmado a la vista («Confirmado:
  BOM-0003 · Chimbas → Taller Pérez»). El Encargado toca «Armar remito» y sale completo.
- **Directo**: se arma el borrador con el equipo, la bodega, el destino, el motivo y la foto, y
  la persona recibe «Listo, armamos el remito N.º X. Falta la firma del Encargado.»

Detalle del circuito en `MANTENIMIENTO_WHATSAPP.md`.

### El resto del personal y los mensajes viejos

Si el mensaje habla de salida, taller, mantenimiento o remito, el bot lo registra y responde con
un número; en Gestión aparece en «Mensajes de WhatsApp». Al tocar «Armar remito» (o solo, en
modo directo) se aplica el mismo reconocimiento de arriba, así el borrador ya sale con el
equipo, la bodega, el destino y el motivo cuando el texto los dice.

En todos los casos nada sale sin la firma del Encargado.

### Si al remito le falta algo

En la pantalla del remito, si falta la bodega, el destino o el motivo aparece arriba «Antes de
firmar completá: …» con el botón «Completar», que abre «Editar». «Firmar y autorizar» también
lleva ahí mientras falte algo. En «Editar», el código de cada ítem se puede elegir de la lista de
equipos (código · descripción): al elegirlo, la descripción pasa a ser la del equipo.

## Parámetros

Gestión → Parámetros → «Remitos de salida de Mantenimiento»:

- Días que algo puede estar afuera antes de marcarlo **demorado** (sin cargar, no se marca).
- Cómo entra lo que llega por WhatsApp (para revisar o directo).

## Instalación

Aplicar `infra/041_remitos_mantenimiento.sql` en la base de la fila antes de instalar el código.

## Mantenimiento preventivo

Plan por tipo de equipo, vencimientos, registro de lo hecho con repuestos y avisos por mail:
ver `MANTENIMIENTO_PREVENTIVO.md`. Al registrar el regreso de un equipo también se pueden anotar
los repuestos que cambió el taller.

## Orden de taller (OTT), presupuesto y factura (Fase 1)

- Cada salida a un taller externo lleva un número correlativo **OTT-0001, OTT-0002…** (uno solo para
  todo el grupo, igual que los remitos). Las reparaciones cargadas antes reciben su número la primera
  vez que arranca el sistema, por orden de salida. Se ve en la ficha del equipo (Reparaciones e
  Historial), en el remito (pantalla y PDF, columna «Orden de taller») y se busca escribiendo
  «OTT-0003» u «ott 3» en «Leer código» o en el buscador de remitos.
- **Presupuesto del proveedor:** a una reparación se le adjuntan fotos o PDF marcados «Presupuesto»
  (importe opcional), desde la ficha (Reparaciones → Adjuntar) o desde la bandeja de WhatsApp: en un
  mensaje con foto, «Es un presupuesto» y se elige una reparación que siga en el taller.
- **Factura al volver:** en «Registrar regreso» (ficha o remito) se puede adjuntar la factura o el
  remito valorizado (foto o PDF, número e importe opcionales). También se agrega después desde la ficha.
- Archivos: JPG, PNG, WEBP o PDF de hasta 10 MB; un PDF cortado (sin `%%EOF` al final) no se acepta.
  Se guardan aparte de la reparación (`activos.reparaciones_archivos`). No hace falta migración SQL.
