# Controles ARCA (ex AFIP)

Sección **Controles ARCA** de Gestión (grupo Administración). Por cada factura de proveedor
se hacen cinco controles y cada uno deja su constancia en PDF. Si alguno da mal, la factura
queda **en rojo** («Alerta») en la lista.

| N.º | Control | Cómo se hace |
|-----|---------|--------------|
| 1 | Control impositivo (Reproweb, consulta puntual) | Servicio web `wsagr` (RG 4035, método `Consulta`), con el CUIT de la empresa que recibió la factura y el período del mes en curso. Hace falta que cada empresa autorice en ARCA el servicio «AGR - Reproweb» al representante y lo asocie al certificado. Mientras no esté autorizado (o si se apaga en Parámetros) queda **pendiente** con los enlaces: la persona baja el PDF con clave fiscal y lo sube; si ese día ya se subió para el mismo proveedor, se reusa. Lo subido a mano no se pisa. |
| 2 | Constancia de inscripción | Servicio web `ws_sr_constancia_inscripcion` (padrón A5, `getPersona_v2`). Alerta si no existe, la clave no está activa, ARCA no da la constancia o no tiene impuestos. |
| 3 | Facturas apócrifas | Listado completo de ARCA, cruzado por CUIT. Alerta si figura. |
| 4 | Autorización de la factura (CAE / CAEA / CAI) | Servicio web `wscdc` (`ComprobanteConstatar`). Alerta si ARCA no la aprueba. Las facturas de **controlador fiscal no se controlan** (se puede cambiar en Parámetros; si se apaga la excepción queda pendiente de control a mano). |
| 5 | Agentes de retención (RG 18) | Listado completo de ARCA. Es informativo: nunca da alerta. |
| 6 | Actividad del proveedor (uva y mosto) | Sólo en facturas marcadas «Uva» o «Mosto»; en las demás, «No corresponde». Alguna actividad de la constancia de inscripción (padrón A5) tiene que estar en la lista de ese tipo (Parámetros); si ninguna está, alerta. El detalle y la fuente dicen contra qué lista se controló. El código se compara sin el cero de adelante: ARCA manda `12110` y la lista dice `012110`. |

Estados: bien, alerta, pendiente, no corresponde, falta configurar (sin certificado o sin
CUIT de la empresa) y no se pudo consultar (ARCA no respondió: volver a correr). En los
estados pendiente, falta configurar y no se pudo consultar se puede subir a mano el PDF.

**Nombre de los PDF**: `CUIT_N_DD-MM-AAAA` (ej. `30693135679_1_26-09-2017`) y, para el
control 4, `CUIT_4_NNNNNNNN_DD-MM-AAAA` (ej. `30693135679_4_00000001_26-09-2017`). La fecha
es la del control (hora de Argentina). Los PDF de los controles automáticos los arma Gestión
con el resultado, la fecha y hora y la fuente consultada.

## Desde el celular

Administración (o Superadministrador) entra a **`/factura`** en el celular (también está como tarea
«Controlar una factura» en `/celular`), toca **«Sacar foto»** y le saca una foto a la factura del
proveedor. Funciona con la cámara común del celular (iPhone y Android), sin pedir permisos aparte.

- **Con QR** (factura electrónica, RG 4291): el celular lee el QR de la foto (lector del propio
  navegador si lo tiene; si no, ZXing). El servidor decodifica y valida el QR (sólo
  `https://www.afip.gob.ar/fe/qr/` o `arca.gob.ar`), da de alta la factura con el alta de siempre
  y corre los cinco controles. La empresa sale del CUIT receptor del QR comparado con los CUIT de
  ENAV y JUVIAR de Parámetros; si no coincide, la elige la persona.
- **QR que el celular no lee** (impresión borrosa de una factura escaneada): antes de leer el
  texto, el servidor vuelve a buscar el QR en la foto con `zxing-cpp` y varias pasadas (foto tal
  cual, grises con más contraste, umbral adaptativo, enfoque, recortes por zona empezando abajo a
  la izquierda y agrandados), con un tope de 4 segundos. Si encuentra un QR de ARCA válido sigue
  igual que con el QR leído en el celular (alta, controles, no duplica, elegir empresa) y la
  respuesta trae además el `qr` leído. La foto no sale del servidor para esto. Si hay IA externa
  autorizada, primero se busca sólo el QR (`modo: "solo_qr"`) y recién después se pide permiso
  para mandar la foto (`modo: "solo_texto"`).
- **Sin QR** (factura vieja, controlador fiscal, papel o QR ilegible): la foto se lee con OCR en el
  servidor (tesseract) y con reglas se proponen CUIT, punto de venta y número, fecha, importe y
  CAE. La persona los revisa y corrige; **recién cuando confirma** se da de alta y se controla.
  La foto sólo sale a DeepSeek si hay clave (`SJ_SALUD_IA_API_KEY`) **y** autorización expresa
  `SJ_CONTROLES_ARCA_IA_EXTERNA_AUTORIZADA=si`; en ese caso el celular avisa antes de mandarla.
- Si la factura ya estaba (mismo CUIT emisor, tipo, punto de venta y número) no se duplica: se
  muestran sus controles.
- El resultado se ve como semáforo: verde bien, rojo alerta, amarillo no se pudo consultar o
  falta configurar, gris pendiente (el control impositivo sigue siendo a mano desde Gestión).
- La foto queda guardada con la factura («Ver foto de la factura» en Gestión). El celular la
  achica a JPEG de hasta 1,5 MB; el servidor acepta JPEG, PNG o WEBP de hasta 2 MB y revisa el
  tipo por el contenido del archivo.

### Moneda

Cada factura guarda la moneda (código de ARCA: `PES`, `DOL`, `060` euro u otro de tres letras o
números) y la cotización. Con QR se toman del QR; en el alta a mano se elige la moneda (pesos por
defecto) y, si no es pesos, se carga la cotización. El importe total queda en la moneda de la
factura y así se constata en ARCA (WSCDC). En pantalla y en los PDF se muestra
«USD 297,36 (≈ $ 453.325,32 a 1.524,50)»: la sigla (DOL → USD, 060 → EUR, el resto con su
código), el importe y el equivalente en pesos (importe × cotización). Las facturas cargadas
antes de este cambio se leen como pesos con cotización 1.

Endpoints (permiso `controles_fiscales.operar`): `POST /api/v1/controles-arca/celular/qr`,
`POST .../celular/leer` (sólo propone datos, no carga nada), `POST .../celular/confirmar` y
`GET .../facturas/{id}/foto`. Los de `celular/*` (y `GET .../celular/catalogo`,
`.../celular/facturas/{id}` y `.../celular/facturas/{id}/foto`) también aceptan la sesión de PIN.

### Subir facturas con PIN

Para quien sólo saca fotos de facturas y no tiene usuario de Gestión. En **Parámetros → Controles
de ARCA → «Personas que suben facturas con PIN»** (`parametros.gestionar`) se da de alta a la
persona (nombre y empresas) y el sistema muestra **una sola vez** su PIN de 3 números (o el que
elija quien la da de alta) y su **link personal** `https://<servidor>/subir/#<código>`, con
«Copiar link» y «Compartir». Conviene mandar el link y el PIN por separado. Desde ahí también se
da un PIN nuevo, un link nuevo o se desactiva a la persona; la lista muestra estado, último
ingreso y facturas cargadas, y todo queda en la bitácora de accesos (`/subida-pin/eventos`).

- La persona abre el link, escribe el PIN en el teclado grande y queda en la misma pantalla de
  «Controlar una factura», sin el menú de Gestión. El celular queda recordado **30 días**.
- Las facturas quedan cargadas a nombre de «Nombre (PIN <id>)». Sólo puede cargar en sus
  empresas y sólo ve sus facturas: si la factura ya la había cargado otra persona, se le avisa
  sin mostrar sus controles ni quién la cargó.
- **Por qué el link**: 3 números son 1000 combinaciones. El código del link es `<id>.<secreto>`
  con 192 bits al azar: sin el link no hay a quién probarle PINs. Va después de `#`, así que no
  viaja en la dirección al servidor ni queda en registros; la pantalla lo manda sólo junto con
  el PIN y después lo saca de la barra de direcciones.
- **Bloqueos, en el servidor**: 5 PIN incorrectos seguidos bloquean 15 minutos (avisa cuántos
  intentos quedan y hasta qué hora); 20 sin un ingreso bueno desactivan el link hasta darle uno
  nuevo. Un link equivocado responde siempre lo mismo, exista o no, y 30 desde un mismo equipo
  lo frenan 15 minutos. Con 20 intentos, quien tenga el link tiene 2 % de acertar.
- **Guardado**: del PIN y del secreto del link sólo queda el resumen scrypt con sal (como las
  contraseñas); las comparaciones son en tiempo constante. La sesión va en la cookie
  `sj_subida` (HttpOnly, Secure, SameSite=Strict), guardada por su SHA-256, y el servidor sólo
  la mira cuando la pantalla `/subir` manda la cabecera `X-Ingreso-Subida`: el ingreso normal
  de Gestión no cambia.
- **Sesión acotada**: tiene un único permiso, `controles_fiscales.subir_celular`, que sólo
  piden los endpoints `celular/*` de arriba: todo lo demás (lista de facturas, parámetros, otros
  módulos) da 403. Se revoca al desactivar a la persona o darle PIN o link nuevo.
- Las tablas (`subida_persona`, `subida_sesion`) se crean solas en la base de usuarios
  (`SJ_USUARIOS_SQLITE_PATH`): no hace falta migración ni variable nueva.

## Listados de ARCA (verificados el 18-11-2026)

- Apócrifas: `https://servicioscf.afip.gob.ar/Facturacion/facturasApocrifas/DownloadFile.aspx`
  → ZIP con `FacturasApocrifas.txt` (latin-1, comas: CUIT, fecha condición, fecha publicación, descripción; ~45.900 CUIT).
- RG 18: `https://servicioscf.afip.gob.ar/Publico/rg18/Archivos/RG18.csv`
  → CSV latin-1 con `;`: CUIT, razón social, fecha desde, fecha hasta, inciso (~3.000 CUIT).

Se bajan solos una vez por día (hilo `padrones-arca`) y con el botón «Actualizar ahora».
`SJ_DESCARGA_PADRONES=0` apaga la bajada automática (en pruebas viene apagada). Si un listado
viene vacío o no se puede bajar, se conserva el anterior.

## Parámetros (requiere `parametros.gestionar`)

- Controles activos (1 a 6) y la excepción de controlador fiscal.
- Códigos de actividad de ARCA admitidos en el control 6, una lista por tipo de factura (pedido de ENAV):
  - **Uva** (`actividades_uva`): 012110 (cultivo de vid para vinificar) y 012121 (cultivo de uva de mesa).
  - **Mosto** (`actividades_mosto`): 012110, 012121, 110211 (elaboración de mosto) y 103020 (elaboración de
    jugos naturales y sus concentrados).

  Hasta 30 códigos de hasta 10 números por lista. Una lista vacía (o que todavía no existía en los parámetros
  guardados) usa esos códigos.
- Ambiente: homologación o producción (cada ambiente tiene su propio certificado).
- CUIT del representante (20172238832) y CUIT de ENAV y de JUVIAR (a cargar).
- Direcciones de los listados (sólo sitios `afip.gob.ar`, `afip.gov.ar` o `arca.gob.ar`, con https) y enlaces del control impositivo.

## Certificado: paso a paso

La clave privada **nunca** sale del servidor: no viaja por chat ni por mail ni se sube desde
una PC. Se guarda cifrada con `SJ_CLAVE_PARAMETROS` (derivación y contexto propios del módulo);
ninguna pantalla ni la API la devuelven.

1. En **Parámetros → Controles de ARCA**, elegí el ambiente y tocá **«Generar pedido de certificado»**.
   El servidor genera la clave (RSA 2048) y se baja el pedido `.csr`.
2. Con la clave fiscal de 20172238832 entrá a ARCA → **«Administración de Certificados Digitales»**
   (para homologación: «WSASS»), agregá el alias que figura en el pedido y subí el `.csr`.
3. Bajá el certificado `.crt` que da ARCA y subilo en Gestión con **«Subir certificado de ARCA»**.
   Gestión comprueba que sea del pedido generado, del CUIT del representante y que no esté vencido.
4. En el **«Administrador de Relaciones de Clave Fiscal»** asociá el certificado (alias) a
   `ws_sr_constancia_inscripcion` y a `wscdc`. ENAV y JUVIAR tienen que delegar esos dos
   servicios en 20172238832.

Para renovar, se repite desde el paso 1: el certificado anterior sigue funcionando hasta que se
carga el nuevo.

## Técnica

Módulo `apps/api/src/suite_juviar/modulos/controles_arca` (dominio, servicio, adaptadores, API en
`/api/v1/controles-arca`). WSAA: TRA firmado en CMS/PKCS#7 (SHA-256) con el certificado; el permiso
(token y firma, ~12 h) se guarda cifrado y se reusa hasta 5 minutos antes de vencer, porque ARCA no
da otro mientras siga vigente. SOAP con `httpx` y XML a mano (sin zeep). Algunos servidores de
ARCA usan claves DH cortas: el cliente baja el nivel de cifrado aceptado (`SECLEVEL=1`) pero sigue
verificando el certificado del servidor. Permisos: `controles_fiscales.operar` (perfiles
Administración y Compras) y `parametros.gestionar` para Parámetros.

## Factura en PDF, cámara de la compu y todas las constancias juntas

- **PDF que llegó por mail**: en `/factura` (también desde Gestión → Controles ARCA → «Cargar factura: PDF,
  foto o cámara») se arrastra el PDF o se elige el archivo. El servidor busca el QR de ARCA en las dos primeras
  hojas dibujadas como imagen y, si no está, lee el texto del PDF (sin OCR ni IA externa). Un PDF escaneado sin
  texto se lee como foto. El PDF (hasta 10 MB) queda guardado con la factura («Ver la factura (PDF)»).
- **Cámara de la compu**: «Usar la cámara» abre la cámara conectada (o la del celular) y lee el QR solo; para una
  factura sin QR está «Sacar foto así».
- **Factura de uva o de mosto**: elección «Uva / Mosto / Ninguna» al cargarla (celular, PDF o a mano) y en la
  ficha de Gestión; al cambiarla se vuelven a correr los controles. En la API es `tipo_actividad`
  (`ninguna`, `uva` o `mosto`) en el alta y en `POST .../facturas/{id}/tipo` (y `.../celular/facturas/{id}/tipo`).
  Se sigue aceptando `es_uva` (y los endpoints `.../uva`) para los clientes de antes; las facturas guardadas
  con `es_uva` quedan como uva.
- **Constancias**: cada control tiene su PDF y además «Bajar todas las constancias» arma un .zip con los PDF de
  los controles y la factura.
