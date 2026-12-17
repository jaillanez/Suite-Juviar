from __future__ import annotations

from collections.abc import Iterable
from html import escape

from .modelos import MAX_VARIEDAD

BASE_CSS = """
:root{color-scheme:light;--ink:#17221c;--muted:#607068;--paper:#f4f0e7;--card:#fffefa;
--green:#12633d;--green2:#dcecdf;--amber:#d48a18;--blue:#245e83;--red:#9b332c;
font-family:Inter,ui-sans-serif,system-ui,-apple-system,sans-serif}*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font-size:18px}main{max-width:760px;margin:auto;
padding:clamp(20px,5vw,56px)}h1{font-size:clamp(2rem,7vw,4.3rem);line-height:.95;letter-spacing:-.035em;
margin:0 0 18px}h2{font-size:1.45rem;margin:36px 0 12px}p{line-height:1.45}.muted{color:var(--muted)}
form,.panel{background:var(--card);padding:clamp(18px,4vw,32px);border-radius:16px;box-shadow:0 10px 28px #3c443817}
label{display:block;font-weight:750;margin:18px 0 7px}input,select,button{width:100%;min-height:58px;
font:inherit;border-radius:12px;border:2px solid #bdc5bd;padding:12px 14px;background:#fff}input:focus,select:focus,
button:focus-visible{outline:4px solid #86b99b;outline-offset:2px}button{margin-top:22px;border:0;background:var(--green);
color:white;font-weight:850;cursor:pointer}button.secondary{background:#e4e8e3;color:var(--ink)}
.con-ojo{position:relative}.con-ojo input{padding-right:64px}.con-ojo .ojo{position:absolute;
right:4px;top:4px;bottom:4px;width:52px;min-height:0;margin:0;padding:0;display:grid;place-items:center;background:transparent;
color:var(--muted)}.con-ojo .ojo[aria-pressed=true]{color:var(--green)}.error-dialogo{color:var(--red);font-weight:600}button.danger{background:var(--red)}
.status{text-align:center;min-height:70vh;display:grid;place-content:center}.status strong{font-size:clamp(4rem,18vw,9rem);
line-height:.9}.llamado{background:#0b7d43;color:#fff}.list{display:grid;gap:10px}.row{display:grid;grid-template-columns:1fr auto;
gap:10px;align-items:center;background:var(--card);padding:16px;border-radius:14px}.row button{width:auto;margin:0}.tag{font-size:.8rem;
font-weight:800;padding:5px 9px;border-radius:99px;background:var(--green2)}.offline{position:sticky;top:0;background:#2b2923;
color:#fff;padding:10px;text-align:center;font-weight:750;z-index:5}.oculto{display:none!important}.acciones{display:flex;gap:8px}
.acciones button{margin:0}.espera{background:#111;color:#fff;min-height:100vh}.espera main{max-width:1200px}.espera h1{font-size:5vw}
.pantalla-fila{font-size:3vw}.parpadea{animation:pulso 1s infinite alternate}@keyframes pulso{to{opacity:.28}}
@media(max-width:600px){.row{grid-template-columns:1fr}.acciones{display:grid}.espera h1{font-size:10vw}.pantalla-fila{font-size:7vw}}
@media(prefers-reduced-motion:reduce){.parpadea{animation:none}}
.tag.uva{background:#f3e3c3;color:#5c3b08;margin-left:8px;vertical-align:.12em}
.tag.org,.tag.conv{display:inline-block;white-space:nowrap;margin-left:8px;vertical-align:.12em}.tag.org{background:#12633d;color:#fff}.tag.conv{background:#e4e8e3}
.remito ul{margin:8px 0;padding-left:20px}.firma-papel{background:#fff4cc;padding:8px 10px;border-radius:10px;font-weight:700}
.organica{margin:0 0 18px;border-left:8px solid #bdc5bd}.organica.abierta{border-color:var(--green);background:#e8f4ec}
.organica strong{font-size:1.2rem}.organica p{margin:6px 0 0}.organica button{margin-top:14px}
.velo{position:fixed;inset:0;background:#17221c99;display:grid;align-items:end;z-index:20;padding:12px}
.caja{background:var(--card);border-radius:18px;padding:22px 20px calc(20px + env(safe-area-inset-bottom));max-width:640px;width:100%;
margin:0 auto;max-height:90vh;overflow:auto}.caja h2{margin:0 0 8px}.caja .list button{margin:0;text-align:left;min-height:62px}
.caja form{padding:0;box-shadow:none;background:transparent}.caja .cancelar{background:transparent;color:var(--ink);border:2px solid #bdc5bd}
@media(min-width:700px){.velo{align-items:center}}
.qr-ticket{margin:26px auto 0;max-width:280px;background:#fff;padding:14px;border-radius:16px}.qr-ticket svg{width:100%;height:auto;display:block}
.qr-ticket p{font-size:.95rem;margin:8px 0 0}.video-qr{width:100%;border-radius:12px;background:#000;max-height:60vh}
button.sonido{width:auto;min-height:44px;padding:8px 16px;margin:0 0 12px;background:#e4e8e3;color:var(--ink);font-weight:700}
.espera button.sonido{background:#2b2923;color:#fff;position:fixed;right:16px;bottom:16px;margin:0}
::selection{background:#b5dac3;color:#102018}*{scrollbar-color:#789386 #eee9df}
"""


# Motivo legible de un error de la API: el servidor a veces responde con una lista de campos
# (validación) y mostrarla tal cual sale «[object Object]».
MOTIVO_JS = ("function motivo(d,porDefecto){if(d&&typeof d.detail==='string'&&d.detail)return d.detail;"
             "return porDefecto||'No se pudo completar. Revisá los datos y probá de nuevo.'}")


def pagina(titulo: str, cuerpo: str, script: str = "", clase: str = "") -> str:
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#12633d">
<link rel="manifest" href="/fila-manifest.json"><title>{titulo}</title><style>{BASE_CSS}</style></head>
<body class="{clase}">{cuerpo}<script>{MOTIVO_JS}{script}</script></body></html>"""


def lista_variedades(id_lista: str, variedades: Iterable[str]) -> str:
    """<datalist> con variedades reales; los valores se escapan porque vienen de la base."""
    opciones = "".join(f'<option value="{escape(v, quote=True)}">' for v in variedades)
    return f'<datalist id="{id_lista}">{opciones}</datalist>'


def porton(sede: str, variedades: Iterable[str] = ()) -> str:
    cuerpo = f"""<main><p class="muted">Portón · {sede.title()}</p><h1>Registrá tu llegada</h1>
<p>Patente y productor alcanzan. El guardia confirmará cuando vea el camión.</p><form id="alta">
<label for="patente">Patente</label><input id="patente" autocomplete="off" required placeholder="AB 123 CD">
<div id="conocido" class="muted"></div><label for="productor">Productor</label>
<input id="productor" required maxlength="120" placeholder="Nombre del productor">
<label for="variedad">Variedad de uva que trae <span class="muted">(opcional)</span></label>
<input id="variedad" list="variedades" maxlength="{MAX_VARIEDAD}" autocomplete="off"
 placeholder="Escribila o elegila de la lista">{lista_variedades("variedades", variedades)}
<label for="telefono">Tu teléfono <span class="muted">(opcional)</span></label>
<input id="telefono" inputmode="tel" placeholder="549264..."><button>Ya llegué</button>
<p id="error" role="alert"></p></form></main>"""
    script = f"""
const $=s=>document.querySelector(s);let espera;
$('#patente').addEventListener('blur',async()=>{{const p=$('#patente').value;if(p.length<5)return;
 const r=await fetch('/api/publico/vehiculos/'+encodeURIComponent(p));if(r.ok){{const d=await r.json();
 $('#conocido').textContent=d.productor+'. Confirmá el productor antes de continuar.';}}
 else if(r.status===429){{$('#conocido').textContent='No podemos consultar más patentes ahora. Completá los datos.';}}}});
$('#alta').addEventListener('submit',async e=>{{e.preventDefault();$('#error').textContent='';
 const body={{sede:'{sede}',patente:$('#patente').value,productor:$('#productor').value,
 telefono:$('#telefono').value||null,variedad:$('#variedad').value.trim()||null,
 id_cliente:crypto.randomUUID()}};
 const r=await fetch('/api/publico/viajes',{{method:'POST',headers:{{'content-type':'application/json'}},body:JSON.stringify(body)}});
 const d=await r.json();if(!r.ok){{$('#error').textContent=motivo(d,'No pudimos registrar. Avisale al guardia.');return}}
 location.href='/t/'+d.ticket;}});
"""
    return pagina("Llegada al portón", cuerpo, script)


def ticket(ticket: str, qr_svg: str = "") -> str:
    """Estado del viaje. ``qr_svg``: el QR con la dirección del ticket, para que la guardia lo lea
    con la tablet (se muestra mientras el camión espera que lo confirmen o está en la fila)."""
    qr = (f'<div id="qrTicket" class="qr-ticket">{qr_svg}<p>Mostrale este código al guardia: '
          'lo lee con la tablet.</p></div>') if qr_svg else ""
    cuerpo = f"""<main id="estado" class="status"><div><p class="muted">Estado de tu camión</p>
<h1 id="mensaje">Consultando…</h1><strong id="numero"></strong><p id="detalle"></p>{qr}</div></main>"""
    script = f"""
async function actualizar(){{const r=await fetch('/api/publico/tickets/{ticket}');if(!r.ok)return;
 const d=await r.json(),m=document.querySelector('#mensaje'),n=document.querySelector('#numero'),x=document.querySelector('#detalle');
 document.body.classList.toggle('llamado',d.estado==='llamado');n.textContent=d.numero_dia||'';
 if(d.estado==='pendiente'){{m.textContent='Esperando que el guardia confirme';x.textContent='Avisale que ya llegaste.'}}
 else if(d.estado==='en_espera'){{m.textContent='Estás en la fila';x.textContent=(d.adelante||0)+' camión(es) adelante';}}
 else if(d.estado==='llamado'){{m.textContent='PASÁ A BÁSCULA';x.textContent='El guardia te está esperando.'}}
 else if(d.estado==='en_bascula'){{m.textContent='Ya pasaste a báscula';x.textContent='Gracias.'}}
 else{{m.textContent='Este registro está cerrado';x.textContent=d.estado;}}
 const q=document.querySelector('#qrTicket');if(q)q.classList.toggle('oculto',!['pendiente','en_espera'].includes(d.estado))}}
actualizar();setInterval(actualizar,15000);
"""
    return pagina("Estado del camión", cuerpo, script)


# Ventanas en pantalla con botones grandes. Reemplazan a prompt(), confirm() y alert(): esas
# cajas del navegador confunden a quien no maneja tecnología y obligaban a escribir números.
DIALOGOS_JS = r"""
const MOTIVOS={no_responde:'No responde',documentacion_incompleta:'Le falta documentación',problema_mecanico:'Problema mecánico',
indicacion_de_planta:'Lo pidió la planta',otro:'Otro motivo',patente_no_coincide:'La patente no coincide',
no_esta_en_porton:'No está en el portón',registro_duplicado:'Está anotado dos veces',datos_incorrectos:'Los datos están mal',
se_retiro:'Se fue',rechazado_por_planta:'Lo rechazó la planta'};
const escH=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
function ventana(html){return new Promise(ok=>{caja.innerHTML=html;velo.classList.remove('oculto');
 const listo=v=>{velo.classList.add('oculto');caja.innerHTML='';ok(v)};
 caja.querySelectorAll('[data-v]').forEach(b=>b.onclick=()=>listo(b.dataset.v));
 const f=caja.querySelector('form');if(f)f.onsubmit=e=>{e.preventDefault();listo(Object.fromEntries(new FormData(f)))};
 (caja.querySelector('input')||caja.querySelector('button'))?.focus()})}
function elegir(titulo,opciones){return ventana(`<h2>${escH(titulo)}</h2><div class="list">${opciones.map(([v,t])=>
 `<button class="secondary" data-v="${escH(v)}">${escH(t)}</button>`).join('')}</div><button class="cancelar" data-v="">Cancelar</button>`).then(v=>v||null)}
const OJO='<button type="button" class="ojo" aria-label="Mostrar clave" aria-pressed="false" onclick="const c=this.previousElementSibling;const ver=c.type===\'password\';c.type=ver?\'text\':\'password\';this.setAttribute(\'aria-pressed\',ver);this.setAttribute(\'aria-label\',ver?\'Ocultar clave\':\'Mostrar clave\')"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg></button>';
function pedir(titulo,ayuda,campos,error){return ventana(`<h2>${escH(titulo)}</h2><p class="muted">${escH(ayuda)}</p>${error?`<p role="alert" class="error-dialogo">${escH(error)}</p>`:''}<form>${campos.map(([n,et,extra])=>
 /type="password"/.test(extra)?`<label>${escH(et)}<div class="con-ojo"><input name="${n}" ${extra} required>${OJO}</div></label>`
 :`<label>${escH(et)}<input name="${n}" ${extra} required></label>`).join('')}<button>Seguir</button></form><button class="cancelar" data-v="">Cancelar</button>`).then(v=>typeof v==='object'?v:null)}
async function pedirClaveNueva(){let error='';for(;;){const f=await pedir('Elegí tu clave nueva','Es la primera vez que entrás. Elegí una clave que sólo sepas vos, de al menos 6 letras o números.',
 [['nueva','Clave nueva','type="password" minlength="6" autocomplete="new-password"'],['repetida','Repetí la clave nueva','type="password" minlength="6" autocomplete="new-password"']],error);
 if(!f)return null;if(f.nueva===f.repetida)return f.nueva;error='Las dos claves no coinciden. Escribilas de nuevo.'}}
function avisar(texto){return ventana(`<h2>Atención</h2><p>${escH(texto)}</p><button data-v="1">Entendido</button>`)}
async function esOrganica(){const r=await elegir('¿La carga es orgánica?',[['si','Sí, es orgánica'],['no','No, es común']]);return r===null?null:r==='si'}
"""


# Aviso sonoro cuando llaman a un camión (consola y pantalla de espera). Dos tonos con WebAudio,
# sin archivos. Se apaga con el botón «Sonido» y queda así en ese equipo (localStorage). El
# navegador sólo deja sonar después de que alguien tocó la pantalla una vez.
SONIDO_JS = r"""
const SILENCIO='fila-silencio';let audio=null,llamadosVistos=null;
const silencio=()=>localStorage.getItem(SILENCIO)==='1';
function prepararAudio(){try{audio=audio||new (window.AudioContext||window.webkitAudioContext)();if(audio.state==='suspended')audio.resume()}catch(_){}}
function sonar(){if(silencio())return;prepararAudio();if(!audio)return;const t=audio.currentTime;
 [[0,880],[0.35,1175]].forEach(([d,f])=>{const o=audio.createOscillator(),g=audio.createGain();o.type='sine';o.frequency.value=f;
  g.gain.setValueAtTime(0.0001,t+d);g.gain.exponentialRampToValueAtTime(0.6,t+d+0.02);g.gain.exponentialRampToValueAtTime(0.0001,t+d+0.3);
  o.connect(g).connect(audio.destination);o.start(t+d);o.stop(t+d+0.32)})}
function pintarSonido(){const b=document.getElementById('sonido');if(!b)return;const s=silencio();
 b.textContent=s?'Sonido apagado: tocá para prenderlo':'Sonido prendido: tocá para apagarlo';b.setAttribute('aria-pressed',String(!s))}
function cambiarSonido(){localStorage.setItem(SILENCIO,silencio()?'0':'1');pintarSonido();if(!silencio())sonar()}
function avisarLlamados(ids){const nuevos=llamadosVistos?ids.filter(i=>!llamadosVistos.has(i)):[];llamadosVistos=new Set(ids);if(nuevos.length)sonar()}
addEventListener('pointerdown',prepararAudio,{once:true});
document.addEventListener('DOMContentLoaded',()=>{const b=document.getElementById('sonido');if(b){b.onclick=cambiarSonido;pintarSonido()}});
"""


# Leer el QR del ticket del chofer con la cámara de la tablet. Primero el lector del navegador
# (BarcodeDetector, en Chrome de Android); si no está, ZXing servido por esta misma app
# (/fila-qr.js, guardado para usar sin señal). El ticket se reconoce por su huella (SHA-256 del
# código) entre los camiones de la última lectura de la fila: anda sin conexión y la confirmación
# va a la misma cola offline de siempre.
QR_JS = r"""
function cargarZxing(){return window.ZXing?Promise.resolve(window.ZXing):new Promise((ok,no)=>{const s=document.createElement('script');
 s.src='/fila-qr.js';s.onload=()=>ok(window.ZXing);s.onerror=no;document.head.appendChild(s)})}
async function lectorNativo(){if(!('BarcodeDetector' in window))return null;try{const f=await BarcodeDetector.getSupportedFormats();
 if(!f.includes('qr_code'))return null;const d=new BarcodeDetector({formats:['qr_code']});return async v=>{const r=await d.detect(v);return r[0]?.rawValue||null}}catch(_){return null}}
async function lectorZxing(){const Z=await cargarZxing(),lector=new Z.QRCodeReader(),c=document.createElement('canvas'),g=c.getContext('2d',{willReadFrequently:true});
 return async v=>{const w=v.videoWidth,h=v.videoHeight;if(!w||!h)return null;const k=Math.min(1,800/Math.max(w,h));c.width=Math.round(w*k);c.height=Math.round(h*k);
  g.drawImage(v,0,0,c.width,c.height);const px=g.getImageData(0,0,c.width,c.height).data,lum=new Uint8ClampedArray(c.width*c.height);
  for(let i=0,j=0;j<lum.length;i+=4,j++)lum[j]=(px[i]*299+px[i+1]*587+px[i+2]*114)/1000;
  try{return lector.decode(new Z.BinaryBitmap(new Z.HybridBinarizer(new Z.RGBLuminanceSource(lum,c.width,c.height)))).getText()}catch(_){return null}}}
function motivoCamara(x){const n=(x&&x.name)||'';if(n==='NotAllowedError')return 'La tablet no dio permiso para usar la cámara. Habilitalo en los permisos del navegador y probá de nuevo.';
 if(n==='NotFoundError'||n==='OverconstrainedError')return 'No se encontró una cámara en este equipo.';if(n==='NotReadableError')return 'La cámara está ocupada por otra app. Cerrala y probá de nuevo.';
 return 'No se pudo abrir la cámara. Buscá el camión en la lista.'}
function leerCodigo(){return new Promise(async ok=>{
 if(!navigator.mediaDevices?.getUserMedia){await avisar('La cámara sólo funciona entrando por la dirección segura (https).');ok(null);return}
 caja.innerHTML='<h2>Leer el QR del ticket</h2><p class="muted">Apuntá la cámara al código que el chofer tiene en el celular. Se cierra sola cuando lo lee.</p><video id="videoQr" class="video-qr" muted playsinline></video><button class="cancelar" id="cancelarQr">Cancelar</button>';
 velo.classList.remove('oculto');let flujo=null,vivo=true;
 const fin=v=>{if(!vivo)return;vivo=false;flujo?.getTracks().forEach(t=>t.stop());velo.classList.add('oculto');caja.innerHTML='';ok(v)};
 document.getElementById('cancelarQr').onclick=()=>fin(null);
 try{flujo=await navigator.mediaDevices.getUserMedia({video:{facingMode:'environment'}});if(!vivo){flujo.getTracks().forEach(t=>t.stop());return}
  const v=document.getElementById('videoQr');v.srcObject=flujo;await v.play();const leer=(await lectorNativo())||(await lectorZxing());
  const vuelta=async()=>{if(!vivo)return;let t=null;try{t=await leer(v)}catch(_){}if(t){fin(t);return}setTimeout(vuelta,200)};vuelta()}
 catch(x){const abierta=vivo;fin(null);if(abierta)await avisar(motivoCamara(x))}})}
function tokenDeTicket(t){const x=String(t||'').trim();const m=x.match(/\/t\/([A-Za-z0-9_-]{20,200})(?:[?#/]|$)/)||x.match(/^([A-Za-z0-9_-]{20,200})$/);return m?m[1]:null}
async function huellaTicket(token){const b=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(token));return [...new Uint8Array(b)].map(x=>x.toString(16).padStart(2,'0')).join('').slice(0,32)}
async function leerTicket(){const texto=await leerCodigo();if(!texto)return;const token=tokenDeTicket(texto);
 if(!token){await avisar('Ese código no es un ticket de la fila. Pedile al chofer que abra su ticket en el celular.');return}
 if(!window.crypto?.subtle){await avisar('Para leer tickets hay que entrar por la dirección segura (https).');return}
 const h=await huellaTicket(token),p=datos.pendientes.find(x=>x.ticket_huella===h);
 if(p){const r=await elegir('Ticket del camión '+p.patente+(p.productor_texto?' · '+p.productor_texto:''),[['si','Confirmar su llegada']]);if(r==='si')await confirmar(p.id);return}
 const ya=[...datos.espera,...datos.llamados].find(x=>x.ticket_huella===h);
 if(ya){await avisar('Ese camión ya está confirmado: es el N.º '+ya.numero_dia+' ('+ya.patente+').');return}
 await avisar('No encontramos ese ticket entre los camiones por confirmar de esta bodega. Puede ser de otra bodega o estar vencido: buscalo en la lista o cargalo a mano.')}
"""


# «Leer patente»: el guardia apunta la cámara a la patente y saca la foto (o, si el navegador no
# deja usar la cámara en vivo, la saca con la cámara de la tablet). El servidor la lee y la compara
# con los camiones de hoy; acá sólo se muestran las opciones. Nada se confirma solo: cada opción
# lleva a los mismos pasos de siempre (confirmar la llegada o cargar el camión sin celular).
PATENTE_JS = r"""
function fotoPorArchivo(){return new Promise(ok=>{camaraLectura.value='';camaraLectura.onchange=async()=>{const a=camaraLectura.files[0];camaraLectura.value='';
 if(!a){ok(null);return}try{ok(await achicar(a,1600))}catch(_){ok(null)}};camaraLectura.click()})}
function fotoParaLeer(){return new Promise(async ok=>{
 if(!navigator.mediaDevices?.getUserMedia){ok(await fotoPorArchivo());return}
 caja.innerHTML='<h2>Leer patente</h2><p class="muted">Apuntá la cámara a la patente del camión: que se vea entera, derecha y sin reflejos. Después tocá «Sacar foto».</p><video id="videoPatente" class="video-qr" muted playsinline></video><button id="sacarPatente">Sacar foto</button><button class="cancelar" id="cancelarPatente">Cancelar</button>';
 velo.classList.remove('oculto');let flujo=null,vivo=true;
 const fin=v=>{if(!vivo)return;vivo=false;flujo?.getTracks().forEach(t=>t.stop());velo.classList.add('oculto');caja.innerHTML='';ok(v)};
 document.getElementById('cancelarPatente').onclick=()=>fin(null);
 try{flujo=await navigator.mediaDevices.getUserMedia({video:{facingMode:'environment',width:{ideal:1920},height:{ideal:1080}}});if(!vivo){flujo.getTracks().forEach(t=>t.stop());return}
  const v=document.getElementById('videoPatente');v.srcObject=flujo;await v.play();
  document.getElementById('sacarPatente').onclick=()=>{const w=v.videoWidth,h=v.videoHeight;if(!w||!h)return;const k=Math.min(1,1600/Math.max(w,h)),c=document.createElement('canvas');
   c.width=Math.round(w*k);c.height=Math.round(h*k);c.getContext('2d').drawImage(v,0,0,c.width,c.height);c.toBlob(b=>fin(b),'image/jpeg',0.8)}}
 catch(x){if(!vivo)return;vivo=false;flujo?.getTracks().forEach(t=>t.stop());velo.classList.add('oculto');caja.innerHTML='';
  const r=await elegir(motivoCamara(x).replace('Buscá el camión en la lista.','')+' También podés sacar la foto con la cámara de la tablet.',[['archivo','Sacar la foto con la cámara de la tablet']]);
  ok(r==='archivo'?await fotoPorArchivo():null)}})}
const TIPO_CAMION={pendiente:'Anotado con el QR, falta confirmar',en_fila:'Ya está en la fila',esperado:'Su productor tiene turno hoy',conocido:'Vino otras veces'};
function textoCamion(c){const quien=c.productor_texto||c.productor?.razonsocial||'';return c.patente+(c.numero_dia?' · N.º '+c.numero_dia:'')+(quien?' · '+quien:'')+' · '+(TIPO_CAMION[c.tipo]||'')}
function accionCamion(c){return c.tipo==='pendiente'?'Sí, confirmar su llegada':c.tipo==='en_fila'?'Sí, ver su número':'Sí, cargarlo en la fila'}
async function usarCamion(c){if(c.tipo==='pendiente'){await confirmar(c.viaje_id);return}
 if(c.tipo==='en_fila'){await avisar('Ese camión ya está confirmado'+(c.numero_dia?': es el N.º '+c.numero_dia:'')+' ('+c.patente+').');return}
 await altaConPatente(c.patente,c.productor||null)}
async function mostrarLectura(d){const leida=d.leida?'Se leyó la patente '+d.leida:'No se pudo leer bien la patente';
 if(d.propuesta){const r=await elegir(leida+'. ¿Es este camión? '+textoCamion(d.propuesta),[['si',accionCamion(d.propuesta)],['otros','No es este: ver otras opciones']]);
  if(r==='si'){await usarCamion(d.propuesta);return}if(r!=='otros')return}
 const xs=(d.candidatos||[]).filter(c=>!d.propuesta||otroCamion(c,d.propuesta));
 const opciones=xs.map((c,i)=>['c'+i,textoCamion(c)]);
 if(d.valida&&!d.exacta)opciones.push(['nueva','Cargar '+d.leida+' como camión sin celular']);
 opciones.push(['qr','Leer el QR del ticket']);
 const titulo=xs.length?leida+'. Elegí el camión (revisá la patente antes de seguir):':leida+'. No coincide con ningún camión de hoy: buscalo en la lista, leé el QR o cargalo a mano.';
 const r=await elegir(titulo,opciones);if(!r)return;
 if(r==='qr'){await leerTicket();return}
 if(r==='nueva'){const p=await pedirPatente(d.leida);if(p)await altaConPatente(p);return}
 const c=xs[Number(r.slice(1))];if(c)await usarCamion(c)}
function otroCamion(a,b){return a.patente!==b.patente||a.tipo!==b.tipo}
async function leerPatenteCamara(){if(!navigator.onLine){await avisar('Sin conexión: la patente se lee cuando vuelva la señal. Mientras tanto leé el QR o buscá el camión en la lista.');return}
 const foto=await fotoParaLeer();if(!foto)return;
 caja.innerHTML='<h2>Leyendo la patente…</h2><p class="muted">Esperá unos segundos.</p>';velo.classList.remove('oculto');let r,d;
 try{r=await fetch('/api/guardia/'+sede+'/leer-patente',{method:'POST',headers:{'x-guardia-token':token,'content-type':'image/jpeg'},body:foto});d=await r.json()}
 catch(_){r=null}velo.classList.add('oculto');caja.innerHTML='';
 if(!r){await avisar('No se pudo leer la patente. Probá de nuevo, leé el QR o buscá el camión en la lista.');return}
 if(!r.ok){await avisar(motivo(d));return}await mostrarLectura(d)}
"""


def guardia(sede: str, variedades: Iterable[str] = ()) -> str:
    cuerpo = f"""<div id="offline" class="offline oculto">Sin conexión — <span>0</span> acciones por enviar</div>
<main id="ingreso"><p class="muted">Guardia · {sede.title()}</p><h1>Ingresar</h1>
<form id="formIngreso"><label>Usuario<input id="usuario" autocomplete="username" required></label>
<label for="clave">Clave</label><div class="con-ojo"><input id="clave" type="password" autocomplete="current-password" required><button type="button" class="ojo" aria-label="Mostrar clave" aria-pressed="false" onclick="const c=document.getElementById('clave');const ver=c.type==='password';c.type=ver?'text':'password';this.setAttribute('aria-pressed',ver);this.setAttribute('aria-label',ver?'Ocultar clave':'Mostrar clave')"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg></button></div>
<button>Entrar</button><p id="errorIngreso" role="alert"></p></form></main>
<main id="aplicacion" class="oculto"><p class="muted">Guardia · {sede.title()}</p><h1>Fila del portón</h1>
<button id="sonido" class="sonido" type="button" aria-pressed="true">Sonido prendido: tocá para apagarlo</button>
<section id="organica" class="panel organica oculto" aria-live="polite"></section>
<section id="seccionMicro" class="oculto"><h2>Micro del personal</h2><p class="muted">Cuando llega el micro, tocá el botón y elegí el recorrido: el personal de ese recorrido recibe el aviso por WhatsApp.</p><button id="llegoMicro">Llegó el micro</button></section>
<section id="seccionRemitos" class="oculto"><h2>Remitos de salida</h2><p class="muted">Equipos y herramientas que salen a talleres. Sin remito autorizado no sale nada.</p><div id="remitos" class="list"></div></section>
<input id="camaraPatente" type="file" accept="image/*" capture="environment" class="oculto">
<input id="camaraLectura" type="file" accept="image/*" capture="environment" class="oculto">
<div class="acciones" style="margin-top:22px"><button id="leerQr">Leer QR del ticket</button><button id="leerPatente" class="oculto">Leer patente</button></div>
<button id="altaDirecta" class="secondary">+ Camión sin celular</button><h2>Por confirmar</h2><div id="pendientes" class="list"></div>
<h2>Fila</h2><button id="siguiente">Llamar siguiente</button><div id="porLagar" class="acciones oculto"></div><div id="fila" class="list"></div>
<h2>Llamados</h2><div id="llamados" class="list"></div>
<section id="selectorProductor" class="panel oculto"><h2>Elegir productor</h2>
<label for="variedadGuardia">Variedad de uva declarada <span class="muted">(opcional)</span></label>
<input id="variedadGuardia" list="variedadesGuardia" maxlength="{MAX_VARIEDAD}" autocomplete="off"
 placeholder="La que dice el chofer">{lista_variedades("variedadesGuardia", variedades)}
<label for="buscarProductor">Productor</label>
<input id="buscarProductor" placeholder="Nombre o cuenta, por ejemplo G03436" autocomplete="off">
<div id="resultadosProductor" class="list"></div><button id="manualProductor" class="secondary">No está en la lista</button>
<button id="cancelarProductor" class="danger">Cancelar</button></section></main>
<div id="velo" class="velo oculto" role="dialog" aria-modal="true"><div id="caja" class="caja"></div></div>"""
    script = DIALOGOS_JS + SONIDO_JS + QR_JS + PATENTE_JS + f"""
const sede='{sede}';let token=sessionStorage.getItem('guardia-token')||'';
let H={{'content-type':'application/json','x-guardia-token':token}};
const id=()=>crypto.randomUUID(),ahora=()=>new Date().toISOString();let datos={{pendientes:[],espera:[],llamados:[]}};
function mostrarApp(){{ingreso.classList.add('oculto');aplicacion.classList.remove('oculto');cargar();copiarProductores()}}
formIngreso.onsubmit=async e=>{{e.preventDefault();errorIngreso.textContent='';const actual=clave.value;const r=await fetch('/api/guardia/ingreso',{{method:'POST',headers:{{'content-type':'application/json'}},body:JSON.stringify({{usuario:usuario.value.trim().toLowerCase(),clave:actual}})}});if(!r.ok){{errorIngreso.textContent=motivo(await r.json(),'Usuario o clave incorrectos. Si no los tenés, pediselos al encargado.');return}}const d=await r.json();if(d.sede!==sede){{errorIngreso.textContent='Este usuario corresponde a '+d.sede;return}}token=d.token;H={{'content-type':'application/json','x-guardia-token':token}};if(d.debe_cambiar_clave){{const nueva=await pedirClaveNueva();if(!nueva)return;const c=await fetch('/api/guardia/cambiar-clave',{{method:'POST',headers:H,body:JSON.stringify({{actual,nueva}})}});if(!c.ok){{errorIngreso.textContent=motivo(await c.json());return}}}}sessionStorage.setItem('guardia-token',token);mostrarApp()}};
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}})[c]);
function filaHtml(x,acciones=''){{const uva=x.variedad_declarada?`<span class="tag uva" title="Variedad declarada">${{esc(x.variedad_declarada)}}</span>`:'';
 const org=x.recibida_como==='organica'?'<span class="tag org">Entra como orgánica</span>':x.recibida_como==='convencional'?'<span class="tag conv">Entra como convencional</span>':x.organico&&x.grupo!==1?'<span class="tag org">Orgánica</span>':'';
 acciones=`<button class="secondary" onclick="foto(${{x.id}})">${{x.foto?'Foto ✓':'Foto patente'}}</button>`+acciones;
 const orden=x.numero_orden?`<span class="tag" title="Número de orden que pidió por WhatsApp">N.º de orden ${{esc(x.numero_orden)}}</span>`:'';
 const destino=x.destino?`<span class="tag">${{x.destino==='vino'?'Vino':'Mosto'}}${{x.origen_uva==='propia'?' · finca propia':''}}</span>`:(x.origen_uva==='propia'?'<span class="tag">Finca propia</span>':'');
 const lagar=x.lagar?`<span class="tag org">Lagar ${{esc(x.lagar)}}</span>`:'';
 return `<article class="row"><div><strong>${{esc(x.numero_dia)}} ${{esc(x.patente)}}</strong>${{orden}}${{uva}}${{org}}${{destino}}${{lagar}}
<div class="muted">${{esc(x.productor_texto)}}</div></div><div class="acciones">${{acciones}}</div></article>`}}
const horaCorta=v=>v?new Date(v).toLocaleTimeString('es-AR',{{hour:'2-digit',minute:'2-digit',hourCycle:'h23'}}):'';
function pintarOrganica(){{const o=datos.organica||{{}};organica.classList.toggle('oculto',!o.recibe&&!o.cosecha_cerrada);
 if(o.cosecha_cerrada){{organica.classList.remove('abierta');organica.innerHTML='<strong>Cosecha orgánica cerrada</strong><p>Toda la uva se recibe como convencional. La reabre la bodega desde Gestión.</p>';return}}
 if(!o.recibe)return;const cupo=datos.cupo_organica;const kgs=n=>Number(n).toLocaleString('es-AR')+' kg';
 organica.classList.toggle('abierta',!!o.abierta);const cierra=o.quien_abre==='guardia'||o.quien_abre==='ambos';const opera=o.modo_franjas==='manual'&&cierra;
 const quien={{guardia:'la guardia',bascula:'Báscula',ambos:'la guardia o Báscula'}}[o.quien_abre]||'';
 let t=o.abierta?`<strong>Sesión orgánica abierta</strong><p>Desde las ${{horaCorta(o.desde)}}${{o.hasta?' hasta las '+horaCorta(o.hasta):''}}. Sólo se llama uva orgánica certificada.</p>`
  :`<strong>Sesión convencional</strong><p>La uva orgánica que entre ahora se recibe como convencional.</p>`;
 if(o.prioridad)t+='<p>Primeros días de cosecha: la orgánica va primero en la fila.</p>';
 if(o.modo_franjas==='fijas')t+='<p class="muted">La sesión sigue las franjas horarias fijas.</p>';
 else if(opera)t+=`<button class="${{o.abierta?'danger':''}}" onclick="cambiarSesion(${{o.abierta?'false':'true'}})">${{o.abierta?'Cerrar sesión orgánica':'Abrir sesión orgánica'}}</button>`;
 else t+=`<p class="muted">La abre y la cierra ${{quien}}.</p>`;
 if(cupo)t+=cupo.alcanzado?`<p><strong>Se llegó al cupo de uva orgánica</strong>: entraron ${{kgs(cupo.ingresado_kg)}} de ${{kgs(cupo.cupo_kg)}}. Avisale a Báscula: se puede cerrar la cosecha orgánica.</p>`:`<p class="muted">Cupo orgánico: ${{kgs(cupo.ingresado_kg)}} de ${{kgs(cupo.cupo_kg)}}.</p>`;
 if(cierra)t+=`<button class="secondary" onclick="cerrarCosecha()">Cerrar cosecha orgánica</button>`;organica.innerHTML=t}}
async function cerrarCosecha(){{const r=await elegir('¿Cerrar la cosecha orgánica de la temporada? Los turnos y ofertas orgánicos que quedan pasan a convencional y se avisa a cada productor. La reabre sólo la bodega.',[['si','Sí, cerrar la cosecha orgánica']]);if(r!=='si')return;
 if(!navigator.onLine){{await avisar('Sin conexión: la cosecha orgánica se cierra cuando vuelva la señal.');return}}
 const x=await fetch('/api/guardia/'+sede+'/organica/cerrar-cosecha',{{method:'POST',headers:H}});if(!x.ok){{await avisar(motivo(await x.json()));return}}await cargar()}}
async function cambiarSesion(abrir){{const r=await elegir(abrir?'¿Abrir la sesión orgánica?':'¿Cerrar la sesión orgánica?',[['si',abrir?'Sí, abrir: sólo entra orgánica':'Sí, cerrar: vuelve a entrar convencional']]);if(r!=='si')return;
 if(!navigator.onLine){{await avisar('Sin conexión: la sesión se cambia cuando vuelva la señal.');return}}
 const x=await fetch('/api/guardia/'+sede+'/organica/'+(abrir?'abrir':'cerrar'),{{method:'POST',headers:H}});if(!x.ok){{await avisar(motivo(await x.json()));return}}await cargar()}}
let fotoViaje=null;function foto(viaje){{if(!navigator.onLine){{avisar('Sin conexión: la foto se puede sacar cuando vuelva la señal.');return}}fotoViaje=viaje;camaraPatente.value='';camaraPatente.click()}}
async function achicar(archivo,lado=1280){{const img=await createImageBitmap(archivo);const k=Math.min(1,lado/Math.max(img.width,img.height));const c=document.createElement('canvas');c.width=Math.round(img.width*k);c.height=Math.round(img.height*k);c.getContext('2d').drawImage(img,0,0,c.width,c.height);return new Promise(ok=>c.toBlob(ok,'image/jpeg',0.7))}}
camaraPatente.onchange=async()=>{{const a=camaraPatente.files[0],viaje=fotoViaje;fotoViaje=null;if(!a||!viaje)return;try{{const b=await achicar(a);const r=await fetch('/api/guardia/viajes/'+viaje+'/foto',{{method:'POST',headers:{{'x-guardia-token':token,'content-type':'image/jpeg'}},body:b}});if(!r.ok){{await avisar(motivo(await r.json()));return}}await cargar()}}catch{{await avisar('No se pudo enviar la foto. Probá de nuevo.')}}}};
function pintar(){{pintarOrganica();leerPatente.classList.toggle('oculto',!datos.lector_patente);pendientes.innerHTML=datos.pendientes.map(x=>filaHtml(x,`<button onclick="confirmar(${{x.id}})">Confirmar</button><button class="danger" onclick="cerrar(${{x.id}},'rechazar')">Rechazar</button>`)).join('')||'<p class="muted">Ninguno.</p>';
 pintarLagares();
 fila.innerHTML=datos.espera.map((x,i)=>filaHtml(x,`<span class="tag">${{['','Orgánico','Con turno','Espontáneo'][x.grupo]}}</span><button class="secondary" onclick="llamar(${{x.id}},${{i}})">Llamar</button><button class="danger" onclick="cerrar(${{x.id}},'cancelar')">Sacar de la fila</button>`)).join('')||'<p class="muted">Fila vacía.</p>';
 pintarRemitos();seccionMicro.classList.toggle('oculto',!(datos.recorridos||[]).length);
 avisarLlamados(datos.llamados.map(x=>x.id));
 llamados.innerHTML=datos.llamados.map(x=>filaHtml(x,`<button onclick="accion(${{x.id}},'paso')">Pasó</button><button class="secondary" onclick="accion(${{x.id}},'no_vino')">No vino</button><button class="danger" onclick="cerrar(${{x.id}},'cancelar')">Cancelar</button>`)).join('')||'<p class="muted">Ninguno.</p>';}}
function pintarRemitos(){{const xs=datos.remitos||[];seccionRemitos.classList.toggle('oculto',!xs.length);
 remitos.innerHTML=xs.map(r=>`<article class="row remito"><div><strong>Remito N.º ${{esc(r.numero)}}</strong> → ${{esc(r.destino)}}
<div class="muted">${{esc(r.motivo)}}</div><ul>${{(r.items||[]).map(i=>`<li>${{i.cantidad>1?esc(i.cantidad)+' × ':''}}${{esc(i.descripcion)}}${{i.codigo?' <span class="tag">'+esc(i.codigo)+'</span>':''}}</li>`).join('')}}</ul>
<div class="${{r.firma==='papel'?'firma-papel':'muted'}}">${{r.firma==='papel'?'Firma en papel: revisá que el remito impreso tenga la firma del Encargado ('+esc(r.autorizado_por)+').':'Firmado en el celular por '+esc(r.autorizado_por)+'.'}}</div></div>
<div class="acciones"><button onclick="dejarSalir('${{esc(r.id)}}',${{Number(r.numero)}})">Dejar salir</button></div></article>`).join('')}}
async function dejarSalir(remito,numero){{const r=await elegir('¿Sale ahora lo del remito N.º '+numero+'?',[['si','Sí, revisé lo que lleva y sale']]);if(r!=='si')return;
 if(!navigator.onLine){{await avisar('Sin conexión: la salida se marca cuando vuelva la señal.');return}}
 const x=await fetch('/api/guardia/'+sede+'/remitos/'+remito+'/salida',{{method:'POST',headers:H}});if(!x.ok){{await avisar(motivo(await x.json()));return}}await cargar()}}
llegoMicro.onclick=async()=>{{const xs=datos.recorridos||[];if(!xs.length)return;
 const r=await elegir('¿De qué recorrido llegó el micro?',xs.map(x=>[String(x.id),x.nombre+' ('+x.personas+(x.personas===1?' persona':' personas')+')']));if(!r)return;
 if(!navigator.onLine){{await avisar('Sin conexión: el aviso del micro se manda cuando vuelva la señal.');return}}
 const x=await fetch('/api/guardia/'+sede+'/micro/'+r+'/llego',{{method:'POST',headers:H}});const d=await x.json();if(!x.ok){{await avisar(motivo(d));return}}
 await avisar('Listo: se avisó a '+d.destinatarios+(d.destinatarios===1?' persona':' personas')+' del recorrido '+d.recorrido+'.');await cargar()}};
async function cargar(){{try{{const r=await fetch('/api/guardia/{sede}',{{headers:H}});if(!r.ok)throw 0;datos=await r.json();pintar();offline.classList.add('oculto')}}catch{{offline.classList.remove('oculto')}}}}
async function enviar(url,body){{if(!navigator.onLine){{await cola(url,body);return}}try{{const r=await fetch(url,{{method:'POST',headers:H,body:JSON.stringify(body)}});if(!r.ok){{await avisar(motivo(await r.json()));return}}await cargar()}}catch{{await cola(url,body)}}}}
async function confirmar(viaje){{const x=datos.pendientes.find(v=>v.id===viaje);const p=await elegirProductor(x?.variedad_declarada);if(!p)return;const organica=await esOrganica();if(organica===null)return;await enviar('/api/guardia/viajes/'+viaje+'/confirmar',{{id_cliente:id(),clientecuit:p.clientecuit,clientecodigo:p.codigos?.[0]||null,declara_organica:organica,productor_revision_manual:!!p.manual,variedad:p.variedad,momento_cliente:ahora()}})}}
async function pedirPatente(inicial=''){{const f=await pedir('Camión sin celular',inicial?'Revisá que la patente esté bien escrita.':'Escribí la patente del camión.',[['patente','Patente','autocapitalize="characters" autocomplete="off" minlength="5" value="'+escH(inicial)+'"']]);return f?f.patente.trim().toUpperCase():null}}
altaDirecta.onclick=async()=>{{const patente=await pedirPatente();if(patente)await altaConPatente(patente)}};
// sugerido: el productor que trajo ese camión la última vez. Se busca en la lista para que el
// guardia lo elija (o elija otro) y pueda cargar la variedad como siempre.
async function altaConPatente(patente,sugerido=null){{const p=await elegirProductor('',sugerido?(sugerido.codigos?.[0]||sugerido.razonsocial||''):'');if(!p)return;const organica=await esOrganica();if(organica===null)return;
 await enviar('/api/guardia/viajes/directo',{{id_cliente:id(),sede,patente,productor:p.razonsocial,telefono:null,clientecuit:p.clientecuit,clientecodigo:p.codigos?.[0]||null,declara_organica:organica,momento_cliente:ahora(),productor_revision_manual:!!p.manual,variedad:p.variedad}})}}
const motivosSalto=['no_responde','documentacion_incompleta','problema_mecanico','indicacion_de_planta','otro'];
const motivosCierre=['patente_no_coincide','no_esta_en_porton','registro_duplicado','datos_incorrectos','se_retiro','rechazado_por_planta','problema_mecanico','indicacion_de_planta','otro'];
function elegirMotivo(opciones,titulo){{return elegir(titulo,opciones.map(m=>[m,MOTIVOS[m]||m]))}}
const ORIGEN={{propia:'Finca propia',terceros:'Terceros'}},DESTINO={{vino:'vino',mosto:'mosto',ambos:'vino o mosto'}};
const nombreLagar=l=>'Lagar '+l.numero+' · '+(ORIGEN[l.origen]||l.origen)+', '+(DESTINO[l.destino]||l.destino);
const conLagares=()=>(datos.lagares||[]).length>0;
function pintarLagares(){{const xs=datos.lagares||[];siguiente.classList.toggle('oculto',xs.length>0);porLagar.classList.toggle('oculto',!xs.length);
 porLagar.innerHTML=xs.map(l=>{{const hay=datos.espera.some(x=>(x.lagares||[]).includes(l.numero));return `<button class="${{hay?'':'secondary'}}" ${{hay?'':'disabled'}} onclick="siguienteLagar(${{l.numero}})">Llamar al ${{esc(nombreLagar(l))}}</button>`}}).join('')}}
function siguienteLagar(n){{const x=datos.espera.find(e=>(e.lagares||[]).includes(n));if(x)accion(x.id,'llamar',null,n)}}
async function llamar(viaje,pos){{let lagar=null;const x=datos.espera.find(e=>e.id===viaje);
 if(conLagares()&&x&&(x.lagares||[]).length){{const ls=(datos.lagares||[]).filter(l=>x.lagares.includes(l.numero));
  if(ls.length===1)lagar=ls[0].numero;else{{const r=await elegir('¿A qué lagar va este camión?',ls.map(l=>[String(l.numero),nombreLagar(l)]));if(!r)return;lagar=Number(r)}}
  pos=datos.espera.filter(e=>(e.lagares||[]).includes(lagar)).findIndex(e=>e.id===viaje)}}
 let motivo=null;if(pos>0){{motivo=await elegirMotivo(motivosSalto,'Elegí por qué se saltea el orden');if(!motivo)return}}await accion(viaje,'llamar',motivo,lagar)}}
async function cerrar(viaje,accionCierre){{const motivo=await elegirMotivo(motivosCierre,accionCierre==='rechazar'?'Elegí por qué se rechaza':'Elegí por qué se saca de la fila');if(motivo)await accion(viaje,accionCierre,motivo)}}
async function accion(viaje,a,motivo=null,lagar=null){{await enviar('/api/guardia/viajes/'+viaje+'/'+a,{{id_cliente:id(),momento_cliente:ahora(),motivo,lagar}})}}
siguiente.onclick=()=>datos.espera[0]&&accion(datos.espera[0].id,'llamar');
leerQr.onclick=()=>leerTicket();leerPatente.onclick=()=>leerPatenteCamara();
async function db(){{return new Promise((ok,no)=>{{const q=indexedDB.open('fila-offline',2);q.onupgradeneeded=()=>{{if(!q.result.objectStoreNames.contains('acciones'))q.result.createObjectStore('acciones',{{keyPath:'id'}});if(!q.result.objectStoreNames.contains('productores'))q.result.createObjectStore('productores',{{keyPath:'clientecuit'}})}};q.onsuccess=()=>ok(q.result);q.onerror=no}})}}
async function copiarProductores(){{try{{const r=await fetch('/api/guardia/'+sede+'/productores-copia',{{headers:H}});if(!r.ok)return;const xs=await r.json(),d=await db(),tx=d.transaction('productores','readwrite'),s=tx.objectStore('productores');s.clear();xs.forEach(x=>s.put(x))}}catch{{}}}}
async function buscarLocal(q){{const d=await db();return new Promise(ok=>{{const x=d.transaction('productores').objectStore('productores').getAll();x.onsuccess=()=>{{const ts=q.toUpperCase().normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').split(/\\s+/).filter(t=>t.length>1);ok(ts.length?x.result.filter(p=>ts.every(t=>(p.busqueda||'').split(' ').includes(t))||p.codigos?.includes(q.toUpperCase())).slice(0,20):[])}}}})}}
function elegirProductor(variedadPrevia='',buscarPrimero=''){{return new Promise(entregar=>{{const resolve=p=>entregar(p&&{{...p,variedad:variedadGuardia.value.trim().slice(0,{MAX_VARIEDAD})||null}});variedadGuardia.value=variedadPrevia||'';selectorProductor.classList.remove('oculto');buscarProductor.value='';resultadosProductor.innerHTML='';let timer;buscarProductor.oninput=()=>{{clearTimeout(timer);timer=setTimeout(async()=>{{const q=buscarProductor.value.trim();let xs=[];try{{if(navigator.onLine){{const r=await fetch('/api/guardia/'+sede+'/productores?q='+encodeURIComponent(q),{{headers:H}});if(r.ok)xs=await r.json()}}else xs=await buscarLocal(q)}}catch{{xs=await buscarLocal(q)}}resultadosProductor.innerHTML=xs.map((p,i)=>`<button data-i="${{i}}" class="secondary"><strong>${{p.razonsocial}}</strong><br><small>${{(p.codigos||[]).join(', ')}}</small></button>`).join('');resultadosProductor.querySelectorAll('button').forEach(b=>b.onclick=()=>{{selectorProductor.classList.add('oculto');resolve(xs[Number(b.dataset.i)])}})}} ,180)}};manualProductor.onclick=async()=>{{const f=await pedir('Productor que no está en la lista','Pedile al chofer los datos del productor.',[['cuit','CUIT (11 números)','inputmode="numeric" pattern="[0-9-]{{11,13}}"'],['nombre','Nombre o razón social','autocapitalize="words"']]);if(!f)return;selectorProductor.classList.add('oculto');resolve({{clientecuit:f.cuit.replace(/\\D/g,''),razonsocial:f.nombre.trim(),codigos:[],manual:true}})}};cancelarProductor.onclick=()=>{{selectorProductor.classList.add('oculto');resolve(null)}};if(buscarPrimero){{buscarProductor.value=buscarPrimero;buscarProductor.oninput()}}buscarProductor.focus()}})}}
async function cola(url,body){{const d=await db(),tx=d.transaction('acciones','readwrite');tx.objectStore('acciones').put({{id:body.id_cliente,url,body}});await estadoCola()}}
async function estadoCola(){{const d=await db(),tx=d.transaction('acciones');const q=tx.objectStore('acciones').count();q.onsuccess=()=>{{offline.querySelector('span').textContent=q.result;offline.classList.toggle('oculto',navigator.onLine&&q.result===0)}}}}
async function sincronizar(){{if(!navigator.onLine)return;const d=await db(),tx=d.transaction('acciones','readonly'),q=tx.objectStore('acciones').getAll();q.onsuccess=async()=>{{for(const a of q.result){{const r=await fetch(a.url,{{method:'POST',headers:H,body:JSON.stringify(a.body)}});if(r.ok){{const t=d.transaction('acciones','readwrite');t.objectStore('acciones').delete(a.id)}}}}await estadoCola();await cargar()}}}}
addEventListener('online',sincronizar);navigator.serviceWorker?.register('/fila-sw.js');estadoCola();if(token)mostrarApp();setInterval(()=>token&&cargar(),10000);
"""
    return pagina("Fila del portón", cuerpo, script)


def pantalla(sede: str) -> str:
    cuerpo = f"""<main><p>Portón · {sede.title()}</p><h1>Próximos camiones</h1><div id="lista" class="pantalla-fila"></div></main>
<button id="sonido" class="sonido" type="button" aria-pressed="true">Sonido prendido: tocá para apagarlo</button>"""
    script = SONIDO_JS + f"""async function ver(){{const r=await fetch('/api/pantalla/{sede}?token='+encodeURIComponent(location.hash.slice(1)));
if(!r.ok)return;const d=await r.json();avisarLlamados(d.llamados.map(x=>x.id));lista.innerHTML=d.llamados.map(x=>`<div class="parpadea"><strong>${{x.numero_dia}} · ${{x.patente}}</strong> — PASE A BÁSCULA${{x.lagar?' · LAGAR '+x.lagar:''}}</div>`).join('')||'<p>Sin llamados.</p>'}}ver();setInterval(ver,5000)"""
    return pagina("Pantalla de espera", cuerpo, script, "espera")


OJO_SVG = ('<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor" '
           'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 '
           '7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>')


def _campo_clave(id_: str, etiqueta: str) -> str:
    return (f'<label for="{id_}">{etiqueta}</label><div class="con-ojo"><input id="{id_}" type="password" '
            f'minlength="6" maxlength="200" autocomplete="new-password" required><button type="button" class="ojo" '
            f'aria-label="Mostrar clave" aria-pressed="false" data-campo="{id_}">{OJO_SVG}</button></div>')


def clave_por_enlace() -> str:
    """Página del enlace que llega por WhatsApp (infra/048): la persona elige su clave de la
    consola de guardia. El código va en la dirección (después de «#», o en ?t= cuando viene del
    botón de la plantilla); la página lo lee, lo saca de la barra de direcciones y lo manda sólo
    junto con la clave nueva. No dice si el usuario existe: sólo si el enlace sirve o no."""
    cuerpo = f"""<main><p class="muted">Consola de guardia</p><h1>Elegí tu clave</h1>
<div id="sinEnlace" class="panel oculto" role="alert"><p class="error-dialogo" id="motivoEnlace">El enlace no está completo.</p>
<p id="ayudaEnlace">Abrilo de nuevo desde el WhatsApp o pedile uno nuevo al encargado.</p></div>
<form id="formClave" class="oculto"><p>Escribí una clave que sólo sepas vos, de al menos 6 letras o números. La vas a usar
para entrar a la consola del portón.</p>
{_campo_clave("nueva", "Clave nueva")}
{_campo_clave("repetida", "Repetí la clave nueva")}
<p id="error" role="alert" class="error-dialogo"></p><button id="guardar">Guardar mi clave</button></form>
<div id="listo" class="panel oculto" role="status"><h2>Listo, ya tenés tu clave</h2>
<p>Entrá a la consola con el usuario <strong id="usuarioListo"></strong> y la clave que elegiste.</p>
<a id="irConsola" href="#" style="display:grid;place-items:center;min-height:58px;margin-top:22px;border-radius:12px;background:var(--green);color:#fff;font-weight:850;text-decoration:none">Ir a la consola</a></div></main>"""
    script = r"""
const $=s=>document.querySelector(s);
function codigo(){const h=location.hash.replace(/^#/,'');const q=new URLSearchParams(location.search).get('t')||'';
 let t=h||q;try{t=decodeURIComponent(t).trim()}catch(_){t=''}return /^[A-Za-z0-9_-]{40,100}$/.test(t)?t:''}
const token=codigo();
// El código no queda a la vista en la barra de direcciones ni en el historial.
if(location.hash||location.search)history.replaceState(null,'',location.pathname);
function sinEnlace(texto){$('#formClave').classList.add('oculto');if(texto){$('#motivoEnlace').textContent=texto;$('#ayudaEnlace').classList.add('oculto')}$('#sinEnlace').classList.remove('oculto')}
if(!token)sinEnlace();else $('#formClave').classList.remove('oculto');
document.querySelectorAll('.ojo').forEach(b=>b.addEventListener('click',()=>{const c=document.getElementById(b.dataset.campo);
 const ver=c.type==='password';c.type=ver?'text':'password';b.setAttribute('aria-pressed',ver);
 b.setAttribute('aria-label',ver?'Ocultar clave':'Mostrar clave')}));
$('#formClave').addEventListener('submit',async e=>{e.preventDefault();$('#error').textContent='';
 const nueva=$('#nueva').value,repetida=$('#repetida').value;
 if(nueva.length<6){$('#error').textContent='La clave tiene que tener al menos 6 letras o números.';return}
 if(nueva!==repetida){$('#error').textContent='Las dos claves no coinciden. Escribilas de nuevo.';return}
 $('#guardar').disabled=true;$('#guardar').textContent='Guardando…';
 try{const r=await fetch('/api/guardia/clave-por-enlace',{method:'POST',headers:{'content-type':'application/json'},
   body:JSON.stringify({token,nueva})});const d=await r.json().catch(()=>({}));
  if(r.status===410){sinEnlace(motivo(d,'El enlace ya se usó o venció.'));return}
  if(!r.ok){$('#error').textContent=motivo(d,'No pudimos guardar la clave. Probá de nuevo en un rato.');return}
  $('#formClave').classList.add('oculto');$('#usuarioListo').textContent=d.usuario;
  $('#irConsola').href='/guardia/'+encodeURIComponent(d.sede);$('#listo').classList.remove('oculto')}
 catch(_){$('#error').textContent='No hay conexión. Revisá internet y probá de nuevo.'}
 finally{$('#guardar').disabled=false;$('#guardar').textContent='Guardar mi clave'}});
"""
    html = pagina("Elegí tu clave", cuerpo, script)
    # Que el código no salga hacia otros sitios en el encabezado Referer.
    return html.replace('<meta charset="utf-8">', '<meta charset="utf-8"><meta name="referrer" content="no-referrer">'
                        '<meta name="robots" content="noindex">', 1)


def cartelera() -> str:
    """Página del enlace personal de un aviso de la cartelera (infra/056). El código va en ?t= (botón
    «Ver aviso» de WhatsApp o el mail) o después de «#»; la página lo lee, lo saca de la barra de
    direcciones y lo manda por POST. Muestra el aviso completo con su adjunto y el botón para
    confirmar la lectura. No dice por qué un enlace no sirve."""
    cuerpo = """<main><p class="muted" id="remitente">Cartelera del personal</p><h1 id="titulo">Aviso</h1>
<p id="cargando" class="muted">Cargando el aviso…</p>
<div id="sinEnlace" class="panel oculto" role="alert"><p class="error-dialogo" id="motivoEnlace">Este enlace no sirve.</p>
<p>Puede ser que el aviso ya no esté vigente o que te hayan mandado uno más nuevo. Si tenés dudas, consultá a RRHH.</p></div>
<article id="aviso" class="panel oculto"><p class="muted" id="vigencia"></p><p id="texto" style="white-space:pre-wrap"></p>
<div id="adjunto" class="oculto"><img id="imagen" class="oculto" alt="Imagen del aviso" style="width:100%;border-radius:12px">
<button type="button" id="abrirPdf" class="secondary oculto">Abrir el PDF</button></div>
<p id="error" role="alert" class="error-dialogo"></p>
<button type="button" id="confirmar" class="oculto">Ya lo leí</button>
<p id="leido" role="status" class="oculto"><span class="tag">Leído</span> <span id="leidoEn"></span></p></article></main>"""
    script = r"""
const $=s=>document.querySelector(s);
function codigo(){const h=location.hash.replace(/^#/,'');const q=new URLSearchParams(location.search).get('t')||'';
 let t=h||q;try{t=decodeURIComponent(t).trim()}catch(_){t=''}return /^[A-Za-z0-9_-]{40,100}$/.test(t)?t:''}
const token=codigo();
if(location.hash||location.search)history.replaceState(null,'',location.pathname);
const pedir=(ruta)=>fetch(ruta,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({token})});
const dia=v=>new Date(v+'T12:00:00').toLocaleDateString('es-AR');
function sinEnlace(texto){$('#cargando').classList.add('oculto');$('#aviso').classList.add('oculto');
 if(texto)$('#motivoEnlace').textContent=texto;$('#sinEnlace').classList.remove('oculto')}
function leido(cuando){$('#confirmar').classList.add('oculto');$('#leidoEn').textContent=cuando?
 'Quedó registrado el '+new Date(cuando).toLocaleString('es-AR',{dateStyle:'short',timeStyle:'short'})+'.':'';
 $('#leido').classList.remove('oculto')}
let archivo=null;
async function adjunto(){const r=await pedir('/api/cartelera/adjunto');if(!r.ok)throw new Error('adjunto');
 archivo=await r.blob();return URL.createObjectURL(archivo)}
async function cargar(){
 if(!token){sinEnlace('El enlace no está completo. Abrilo de nuevo desde el WhatsApp o el mail.');return}
 try{const r=await pedir('/api/cartelera/aviso');const d=await r.json().catch(()=>({}));
  if(r.status===410||r.status===422){sinEnlace(motivo(d,'Este enlace no sirve.'));return}
  if(!r.ok){sinEnlace(motivo(d,'No pudimos mostrar el aviso. Probá de nuevo en un rato.'));return}
  document.title=d.titulo;$('#titulo').textContent=d.titulo;$('#remitente').textContent='Aviso de '+d.remitente;
  $('#vigencia').textContent='Vigente del '+dia(d.vigente_desde)+' al '+dia(d.vigente_hasta);
  $('#texto').textContent=d.texto;$('#cargando').classList.add('oculto');$('#aviso').classList.remove('oculto');
  if(d.leido_en)leido(d.pide_confirmacion?d.leido_en:null);else if(d.pide_confirmacion)$('#confirmar').classList.remove('oculto');
  if(d.adjunto_tipo){$('#adjunto').classList.remove('oculto');
   if(d.adjunto_tipo.startsWith('image/')){try{$('#imagen').src=await adjunto();$('#imagen').classList.remove('oculto')}
    catch(_){$('#error').textContent='No pudimos mostrar la imagen. Probá de nuevo en un rato.'}}
   else{const b=$('#abrirPdf');b.textContent='Abrir el PDF'+(d.adjunto_nombre?' ('+d.adjunto_nombre+')':'');b.classList.remove('oculto');
    b.addEventListener('click',async()=>{$('#error').textContent='';try{const u=await adjunto();window.open(u,'_blank')||(location.href=u)}
     catch(_){$('#error').textContent='No pudimos abrir el PDF. Probá de nuevo en un rato.'}})}}}
 catch(_){sinEnlace('No hay conexión. Revisá internet y probá de nuevo.')}}
$('#confirmar').addEventListener('click',async()=>{$('#error').textContent='';$('#confirmar').disabled=true;
 try{const r=await pedir('/api/cartelera/leido');const d=await r.json().catch(()=>({}));
  if(r.status===410){sinEnlace(motivo(d,'Este enlace no sirve.'));return}
  if(!r.ok){$('#error').textContent=motivo(d,'No pudimos registrar la lectura. Probá de nuevo.');return}
  leido(d.leido_en)}catch(_){$('#error').textContent='No hay conexión. Revisá internet y probá de nuevo.'}
 finally{$('#confirmar').disabled=false}});
cargar();
"""
    html = pagina("Aviso para el personal", cuerpo, script)
    # Sin «manifest» de la consola: esta página no es de la tablet de la guardia.
    html = html.replace('<link rel="manifest" href="/fila-manifest.json">', "")
    return html.replace('<meta charset="utf-8">', '<meta charset="utf-8"><meta name="referrer" content="no-referrer">', 1)


MANIFEST = '{"name":"Fila Juviar","short_name":"Fila","start_url":"/guardia/chimbas","display":"standalone","background_color":"#f4f0e7","theme_color":"#12633d","icons":[]}'
# La página del enlace para elegir la clave no se guarda en el teléfono: su dirección lleva el código.
SERVICE_WORKER = """const C='fila-v4';self.addEventListener('install',e=>e.waitUntil(caches.open(C).then(c=>c.addAll(['/guardia/chimbas','/guardia/lavalle','/guardia/media-agua','/fila-manifest.json','/fila-qr.js']))));self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(xs=>Promise.all(xs.filter(x=>x!==C).map(x=>caches.delete(x))))));self.addEventListener('fetch',e=>{if(new URL(e.request.url).pathname.startsWith('/cartelera'))return;if(new URL(e.request.url).pathname.startsWith('/guardia/clave'))return;if(e.request.method==='GET')e.respondWith(fetch(e.request).then(r=>{let x=r.clone();caches.open(C).then(c=>c.put(e.request,x));return r}).catch(()=>caches.match(e.request)))})"""
