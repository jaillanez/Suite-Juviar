"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { Empresa, gruposMenu, nombres, puedeEntrar, Perfil, perfiles, Seccion } from "@/lib/acceso";
import { api, ErrorApi } from "@/lib/api";
import { hoyLocal } from "@/lib/fechas";
import { UsuariosGestion } from "./usuarios-gestion";
import { ConfigOrganica } from "./sesion-organica";
import { ResumenFila, TableroFila } from "./tablero-fila";
import { CalendarioCosecha } from "./calendario-cosecha";
import { OfertasUva } from "./ofertas-uva";
import { LluviaYAvisos } from "./lluvia-cosecha";
import { CensoYOrdenes, ReporteDescargas } from "./fila-uva";
import { ErrorVisible, Pestanas } from "./compartidos";
import { EppGestion } from "./epp-gestion";
import { SeleccionGestion } from "./seleccion-gestion";
import { CapacitacionesGestion } from "./capacitaciones-gestion";
import { AnaliticaGestion } from "./analitica-gestion";
import { LegajoGestion } from "./legajo-gestion";
import { SaludGestion } from "./salud-gestion";
import { TurnosGestion } from "./turnos-gestion";
import { ContactosGestion } from "./contactos-gestion";
import { ProduccionGestion } from "./produccion-gestion";
import { BotonWhatsapp } from "./simulador-bot";
import { PersonalBot } from "./personal-bot";
import { ParametrosGestion } from "./parametros-gestion";
import { ActivosGestion } from "./activos-gestion";
import { MostoGestion } from "./mosto-gestion";
import { ControlesArcaGestion } from "./controles-arca-gestion";
import { RrhhWhatsappGestion } from "./rrhh-whatsapp-gestion";
import { ExamenesPeriodicos } from "./examenes-gestion";

const VERSION = process.env.NEXT_PUBLIC_APP_VERSION ?? "0.1.0";
const COMMIT = process.env.NEXT_PUBLIC_GIT_COMMIT ?? "local";
function Icono({ nombre }: { nombre: Seccion }) {
  const rutas: Record<Seccion, string> = {
    inicio: "M4 5h16v14H4z M8 9h3v3H8z M14 9h2 M14 13h2 M8 16h8",
    produccion: "M3 20h18 M5 20V9l5 3V9l5 3V5h4v15 M8 16h2 M14 16h2",
    fila: "M3 16h13V7H3z M16 10h3l2 3v3h-5z M6 19a2 2 0 100-4 2 2 0 000 4z M18 19a2 2 0 100-4 2 2 0 000 4z",
    bot: "M5 7h14v10H5z M9 11h.01 M15 11h.01 M9 15h6 M12 7V4 M10 4h4",
    epp: "M7 20v-5a5 5 0 0110 0v5 M9 9V6a3 3 0 016 0v3 M6 10h12v4H6z",
    analitica: "M5 19V9 M12 19V5 M19 19v-7 M3 19h18",
    seleccion: "M16 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2 M9 11a4 4 0 100-8 4 4 0 000 8z M19 8v6 M22 11h-6",
    capacitaciones: "M3 5l9-3 9 3-9 3z M7 7v6c3 2 7 2 10 0V7 M21 5v8",
    legajo: "M6 3h9l3 3v15H6z M9 10h6 M9 14h6 M9 18h4",
    salud: "M12 21s-8-4.5-8-11a4 4 0 017-2.6L12 9l1-1.6A4 4 0 0120 10c0 6.5-8 11-8 11z M9 13h6 M12 10v6",
    turnos: "M12 22a10 10 0 110-20 10 10 0 010 20z M12 6v6l4 2",
    contactos: "M16 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2 M9 11a4 4 0 100-8 4 4 0 000 8z M19 8v6 M22 11h-6",
    personal: "M4 6h16v13H4z M9 13a2 2 0 100-4 2 2 0 000 4z M6 17c.6-1.6 1.7-2.4 3-2.4s2.4.8 3 2.4 M14 10h4 M14 14h3 M9 6V4h6v2",
    cosecha: "M4 5h16v15H4z M4 9h16 M8 3v4 M16 3v4 M8 13h2 M14 13h2 M8 17h2",
    mosto: "M8 3h8 M9 3v5l-4 9a3 3 0 003 4h8a3 3 0 003-4l-4-9V3 M7 14h10",
    controles: "M6 3h9l3 3v15H6z M9 13l2 2 4-4 M9 18h6",
    "whatsapp-rrhh": "M4 5h16v11H9l-5 4z M8 9h8 M8 12h5",
    examenes: "M8 4h8v3H8z M6 5H5v16h14V5h-1 M9 12h6 M12 9v6 M9 18h6",
    activos: "M12 3v4 M12 17v4 M5 12H3 M21 12h-2 M12 16a4 4 0 100-8 4 4 0 000 8z M7 7l-1.5-1.5 M18.5 18.5L17 17 M7 17l-1.5 1.5 M18.5 5.5L17 7",
    parametros: "M4 6h10 M18 6h2 M4 12h4 M12 12h8 M4 18h12 M14 4v4 M8 10v4 M16 16v4",
    usuarios: "M12 12a4 4 0 100-8 4 4 0 000 8z M4 21v-1a6 6 0 0112 0v1 M17 11l2 2 4-4",
    configuracion: "M12 15.5a3.5 3.5 0 100-7 3.5 3.5 0 000 7z M19.4 15a1.7 1.7 0 00.34 1.88l.06.06-2 3.46-.08-.02a1.7 1.7 0 00-1.8.27l-.4.23a1.7 1.7 0 00-.86 1.68V22h-4v-.1a1.7 1.7 0 00-.86-1.68l-.4-.23a1.7 1.7 0 00-1.8-.27l-.08.02-2-3.46.06-.06A1.7 1.7 0 004.6 15v-.46a1.7 1.7 0 00-1.2-1.61l-.08-.03v-4l.08-.03a1.7 1.7 0 001.2-1.61V6.8l2-3.46.08.02a1.7 1.7 0 001.8-.27l.4-.23A1.7 1.7 0 009.74 1.2V1h4v.1a1.7 1.7 0 00.86 1.68l.4.23a1.7 1.7 0 001.8.27l.08-.02 2 3.46-.06.06a1.7 1.7 0 00-.34 1.88v.46a1.7 1.7 0 001.2 1.61l.08.03v4l-.08.03A1.7 1.7 0 0019.4 15z",
  };
  return <svg viewBox="0 0 24 24" aria-hidden="true"><path d={rutas[nombre]} /></svg>;
}

function Ingreso({ entrar }: { entrar: (empresa: Empresa, perfil: Perfil) => void }) {
  const [empresa, setEmpresa] = useState<Empresa>("ENAV");
  const [perfil, setPerfil] = useState<Perfil>("SUPERADMIN");
  return <main className="ingreso"><section className="ingreso-marca"><img className="logo-ingreso" src="/logo-enav-juviar.png" alt="Enav Juviar" /><p>Suite Juviar</p><h1>Gestión interna, en un solo lugar.</h1><p className="bajada">Operaciones de personas, seguridad y producción con trazabilidad.</p></section>
    <form className="tarjeta ingreso-form" onSubmit={(e) => { e.preventDefault(); entrar(empresa, perfil); }}><h2>Ingresar a Gestión</h2><label>Empresa<select value={empresa} onChange={(e) => setEmpresa(e.target.value as Empresa)}><option>ENAV</option><option>JUVIAR</option></select></label><label>Perfil<select value={perfil} onChange={(e) => setPerfil(e.target.value as Perfil)}>{Object.entries(perfiles).map(([id, p]) => <option key={id} value={id}>{p.nombre}</option>)}</select></label><button className="primario">Continuar</button></form></main>;
}

type SesionGestion = { empresa: Empresa; perfil: Perfil; real?: boolean; nombre?: string; email?: string; empresas?: Empresa[] };
type Yo = { nombre: string; email: string; perfil: Perfil; empresas: Empresa[]; empresa_sesion: Empresa; debe_cambiar_clave: boolean };

function sesionDesde(yo: Yo): SesionGestion {
  return { empresa: yo.empresa_sesion, perfil: yo.perfil, real: true, nombre: yo.nombre, email: yo.email, empresas: yo.empresas };
}

function IngresoReal({ entrar }: { entrar: (yo: Yo) => void }) {
  const [error, setError] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [verClave, setVerClave] = useState(false);
  async function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setEnviando(true);
    const f = new FormData(e.currentTarget);
    try { entrar(await api<Yo>("ingreso", { method: "POST", body: JSON.stringify({ email: f.get("email"), clave: f.get("clave") }) })); }
    catch (x) { setError(x instanceof Error ? x.message : "No pudimos ingresar."); }
    finally { setEnviando(false); }
  }
  return <main className="ingreso"><section className="ingreso-marca"><img className="logo-ingreso" src="/logo-enav-juviar.png" alt="Enav Juviar" /><p>Suite Juviar</p><h1>Gestión interna, en un solo lugar.</h1><p className="bajada">Operaciones de personas, seguridad y producción con trazabilidad.</p></section>
    <form className="tarjeta ingreso-form" onSubmit={enviar}><h2>Ingresar a Gestión</h2>{error && <ErrorVisible mensaje={error} />}<label>Correo<input name="email" type="email" required autoComplete="username" autoFocus /></label><label>Contraseña<span className="con-ojo"><input name="clave" type={verClave ? "text" : "password"} required autoComplete="current-password" /><button type="button" className="ojo" aria-label={verClave ? "Ocultar contraseña" : "Mostrar contraseña"} aria-pressed={verClave} onClick={() => setVerClave(!verClave)}><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg></button></span></label><button className="primario" disabled={enviando}>{enviando ? "Ingresando…" : "Ingresar"}</button><p className="ayuda"><Link href="/recuperar">¿Olvidaste tu contraseña?</Link></p></form></main>;
}

function FormularioClave({ listo, titulo }: { listo: (yo: Yo) => void; titulo: string }) {
  const [error, setError] = useState("");
  async function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError("");
    const form = e.currentTarget; const f = new FormData(form);
    if (f.get("nueva") !== f.get("repetir")) { setError("Las contraseñas nuevas no coinciden."); return; }
    try { const yo = await api<Yo>("ingreso/clave", { method: "POST", body: JSON.stringify({ actual: f.get("actual"), nueva: f.get("nueva") }) }); form.reset(); listo(yo); }
    catch (x) { setError(x instanceof Error ? x.message : "No pudimos cambiar la contraseña."); }
  }
  return <form className="tarjeta ingreso-form" onSubmit={enviar}><h2>{titulo}</h2>{error && <ErrorVisible mensaje={error} />}<label>Contraseña actual<input name="actual" type="password" required autoComplete="current-password" /></label><label>Contraseña nueva<input name="nueva" type="password" required minLength={10} autoComplete="new-password" placeholder="Al menos 10 caracteres" /></label><label>Repetí la contraseña nueva<input name="repetir" type="password" required minLength={10} autoComplete="new-password" /></label><button className="primario">Guardar contraseña</button></form>;
}

function PrimerIngreso({ listo }: { listo: (yo: Yo) => void }) {
  return <main className="ingreso"><section className="ingreso-marca"><img className="logo-ingreso" src="/logo-enav-juviar.png" alt="Enav Juviar" /><p>Suite Juviar</p><h1>Elegí tu contraseña.</h1><p className="bajada">Es tu primer ingreso: reemplazá la contraseña que te dieron por una que sólo sepas vos.</p></section><FormularioClave titulo="Contraseña nueva" listo={listo} /></main>;
}

function TurnosCosecha() {
  const [pestana, setPestana] = useState<"ofertas" | "calendario" | "censo" | "organica" | "lluvia">("ofertas");
  const descripcion = { ofertas: "Lo que ofrece cada productor para la temporada y los días que le asigna la bodega.", calendario: "Cuántos kilos recibe cada bodega por día y qué productores vienen. Tocá un día para anotar.", censo: "El censo de viñedos del INV, las órdenes de compra que marcan la uva orgánica y los viñedos que se pasan del censo.", organica: "Cuándo se recibe sólo uva orgánica en cada bodega, quién abre y cierra la sesión y el cierre de la cosecha orgánica.", lluvia: "Pasar los turnos de un día de lluvia a los días siguientes y ver qué contestó cada productor." }[pestana];
  return <>
    <Encabezado titulo="Turnos de cosecha" descripcion={descripcion} />
    <Pestanas activa={pestana} cambiar={setPestana} opciones={[["ofertas", "Ofertas de la temporada"], ["calendario", "Calendario"], ["censo", "Censo y órdenes de compra"], ["organica", "Sesión orgánica"], ["lluvia", "Lluvia y avisos"]] as const} />
    {pestana === "ofertas" ? <OfertasUva /> : pestana === "calendario" ? <CalendarioCosecha /> : pestana === "censo" ? <CensoYOrdenes /> : pestana === "organica" ? <ConfigOrganica /> : <LluviaYAvisos />}
  </>;
}

function Encabezado({ titulo, descripcion }: { titulo: string; descripcion: string }) {
  return <header className="encabezado"><div><h1>{titulo}</h1><p>{descripcion}</p></div></header>;
}

function Inicio({ empresa, nombre, perfil }: { empresa: Empresa; nombre?: string; perfil: Perfil }) {
  return <><Encabezado titulo={`Buen día, ${nombre ? nombre.split(" ")[0] : empresa}`} descripcion="Estado general de las operaciones habilitadas para tu perfil." /><div className="metricas"><article><span>Empresa</span><strong>{empresa}</strong><small>Contexto aplicado a toda la sesión</small></article><article><span>Conexión</span><strong>Activa</strong><small>API interna disponible</small></article><article><span>Perfil</span><strong>Habilitado</strong><small>Permisos aplicados a la sesión</small></article></div>{puedeEntrar(perfil, "fila") && <ResumenFila />}{puedeEntrar(perfil, "bot") && <BotonWhatsapp />}</>;
}

function Epp() {
  return <><Encabezado titulo="Elementos de protección personal" descripcion="Catálogo, matriz, stock, avisos y constancias de entrega." /><EppGestion /></>;
}

function Analitica() {
  return <><Encabezado titulo="Analítica EPP" descripcion="Consumo, duración concluyente y reclamos en proporción, con el tamaño de muestra visible." /><AnaliticaGestion /></>;
}

function Legajo() {
  return <><Encabezado titulo="Legajos" descripcion="Búsqueda, ficha de Nexus en sólo lectura, carga del Excel de Nexus y exámenes periódicos." /><LegajoGestion /></>;
}

function Salud() {
  return <><Encabezado titulo="Salud laboral" descripcion="Área separada, auditada y exclusiva del Servicio Médico." /><SaludGestion /></>;
}

function Examenes() {
  return <><Encabezado titulo="Exámenes periódicos" descripcion="Vencimientos de los exámenes periódicos de la ART en sólo lectura: qué examen le toca a cada persona y cuándo vence. Sin datos médicos." /><ExamenesPeriodicos puedeRegistrar={false} /></>;
}

const SECCIONES_CON_PERSONAL: Seccion[] = ["inicio", "epp", "analitica", "seleccion", "capacitaciones", "legajo", "salud", "examenes", "turnos", "whatsapp-rrhh"];

/** En producción, la empresa que todavía no subió su Excel de Nexus queda sin personal: se avisa. */
function AvisoPadron() {
  const [mensajes, setMensajes] = useState<string[]>([]);
  useEffect(() => { api<{ mensajes: string[] }>("padron/avisos").then(a => setMensajes(a.mensajes)).catch(() => setMensajes([])); }, []);
  if (!mensajes.length) return null;
  return <div className="aviso-faltantes" role="alert">{mensajes.map(m => <p key={m}><strong>{m}</strong> Mientras tanto esa empresa no tiene personal en la suite. Se sube en Legajos → «Subir Excel de Nexus».</p>)}</div>;
}

function Turnos() {
  return <><Encabezado titulo="Turnos y permisos" descripcion="Cronogramas, conciliación, cambios de turno, banco de horas y permisos excepcionales. Nada se imputa ni se acredita solo." /><TurnosGestion /></>;
}

function Seleccion() {
  return <><Encabezado titulo="Selección" descripcion="Búsquedas explicables, ranking revisable y originales siempre conservados." /><SeleccionGestion /></>;
}

function Capacitaciones() {
  return <><Encabezado titulo="Capacitaciones" descripcion="Temas, dictados, convocatorias, asistencia firmada y seguimiento anual." /><CapacitacionesGestion /></>;
}

function Contactos() {
  return <><Encabezado titulo="Contactos de productores" descripcion="Permisos, reemplazos e historial con trazabilidad completa." /><ContactosGestion /></>;
}

function Personal() {
  return <><Encabezado titulo="Personal en el bot" descripcion="Celulares del personal y de los mandos medios de Juviar-ENAV que el bot reconoce." /><PersonalBot /></>;
}

function Produccion({ area, perfil }: { area: "recepcion" | "fila" | "bot"; perfil?: Perfil }) {
  const textos = {
    recepcion: ["Recepción", "Ingreso de camiones y apertura de romaneos."],
    fila: ["Fila de camiones", "Llamados, confirmaciones y pantalla de espera del portón."],
    bot: ["Conversaciones del bot", "Lo que la gente le escribe al bot de WhatsApp y lo que el bot le responde."],
  } as const;
  return <><Encabezado titulo={textos[area][0]} descripcion={textos[area][1]} />{area === "fila" ? <FilaCamiones perfil={perfil} /> : <ProduccionGestion area={area} />}</>;
}

function FilaCamiones({ perfil }: { perfil?: Perfil }) {
  const [vista, setVista] = useState<"tablero" | "reporte" | "consola">("tablero");
  return <>
    <Pestanas opciones={[["tablero", "Fila por bodega"], ["reporte", "Reporte de descargas"], ["consola", "Consola del portón"]] as const} activa={vista} cambiar={setVista} />
    {vista === "tablero" ? <TableroFila puedeOperarOrganica={perfil === "BASCULA" || perfil === "SUPERADMIN"} /> : vista === "reporte" ? <ReporteDescargas /> : <ProduccionGestion area="fila" />}
  </>;
}

function Configuracion({ sesion, guardar }: { sesion: { empresa: Empresa; perfil: Perfil }; guardar: (empresa: Empresa, perfil: Perfil) => void }) {
  const [empresa, setEmpresa] = useState(sesion.empresa);
  const [perfil, setPerfil] = useState(sesion.perfil);
  return <><Encabezado titulo="Configuración" descripcion="Elegí la empresa y el perfil con los que querés recorrer la aplicación." /><section className="tarjeta configuracion"><label>Empresa<select value={empresa} onChange={(e) => setEmpresa(e.target.value as Empresa)}><option>ENAV</option><option>JUVIAR</option></select></label><label>Perfil<select value={perfil} onChange={(e) => setPerfil(e.target.value as Perfil)}>{Object.entries(perfiles).map(([id, p]) => <option key={id} value={id}>{p.nombre}</option>)}</select></label><button className="primario" onClick={() => guardar(empresa, perfil)}>Aplicar cambios</button></section></>;
}

function ConfiguracionReal({ sesion, actualizar }: { sesion: SesionGestion; actualizar: (yo: Yo) => void }) {
  const [empresa, setEmpresa] = useState(sesion.empresa);
  const [error, setError] = useState("");
  const [aviso, setAviso] = useState("");
  const [vista, setVista] = useState<"datos" | "clave">("datos");
  async function aplicar() {
    setError(""); setAviso("");
    try { actualizar(await api<Yo>("ingreso/empresa", { method: "PUT", body: JSON.stringify({ empresa }) })); setAviso("Empresa cambiada."); }
    catch (x) { setError(x instanceof Error ? x.message : "No pudimos cambiar la empresa."); }
  }
  return <><Encabezado titulo="Mi cuenta" descripcion="Tus datos de acceso y la empresa con la que estás trabajando." />{error && <ErrorVisible mensaje={error} />}{aviso && <div className="aviso-exito" role="status">{aviso}</div>}
    <Pestanas opciones={[["datos", "Mis datos"], ["clave", "Cambiar contraseña"]] as const} activa={vista} cambiar={setVista} />
    {vista === "datos" && <><section className="tarjeta"><h2>{sesion.nombre}</h2><p>{sesion.email} · {perfiles[sesion.perfil].nombre}</p><p className="ayuda">El perfil lo asigna el administrador del sistema.</p></section>
    {(sesion.empresas?.length ?? 0) > 1 ? <section className="tarjeta configuracion"><label>Empresa en la que trabajás<select value={empresa} onChange={(e) => setEmpresa(e.target.value as Empresa)}>{sesion.empresas?.map((e) => <option key={e}>{e}</option>)}</select></label><button className="primario" onClick={aplicar}>Aplicar cambios</button></section> : <section className="tarjeta"><p>Empresa: <strong>{sesion.empresa}</strong></p></section>}</>}
    {vista === "clave" && <FormularioClave titulo="Cambiar contraseña" listo={(yo) => { actualizar(yo); setAviso("Contraseña cambiada."); }} />}</>;
}

function Usuarios() {
  return <><Encabezado titulo="Usuarios" descripcion="Quién puede entrar a Gestión, con qué perfil, y el registro de accesos." /><UsuariosGestion /></>;
}

function Pendiente({ seccion }: { seccion: Seccion }) { return <><Encabezado titulo={nombres[seccion]} descripcion="Módulo incorporado al armazón de Gestión." /><section className="tarjeta"><h2>Integración en curso</h2><p>El dominio existe, pero su API de gestión todavía debe completarse antes de habilitar esta operación. No se simulan reglas en el navegador.</p></section></>; }

function Contenido({ seccion, sesion, guardar, actualizar }: { seccion: Seccion; sesion: SesionGestion; guardar: (empresa: Empresa, perfil: Perfil) => void; actualizar: (yo: Yo) => void }) {
  if (seccion === "usuarios") return <Usuarios />;
  if (seccion === "parametros") return <><Encabezado titulo="Parámetros" descripcion="Casillas de Gmail de RRHH de las que el sistema trae los CV cada noche, vencimiento de la DDJJ de domicilio y QR de capacitaciones, impresora de etiquetas, remitos y avisos de mantenimiento, mosto y controles de ARCA." /><ParametrosGestion /></>;
  if (seccion === "activos") return <><Encabezado titulo="Equipos y activos" descripcion="Bombas, maquinarias y demás bienes de planta: ubicación, traslados, reparaciones externas, remitos de salida, mantenimiento preventivo y etiquetas con código de barras." /><ActivosGestion perfil={sesion.perfil} /></>;
  if (seccion === "cosecha") return <TurnosCosecha />;
  if (seccion === "whatsapp-rrhh") return <><Encabezado titulo="WhatsApp del personal" descripcion="Certificados médicos y pedidos de EPP que manda el personal por WhatsApp, la cartelera de avisos con confirmación de lectura y los recorridos del micro." /><RrhhWhatsappGestion /></>;
  if (seccion === "mosto") return <><Encabezado titulo="Mosto" descripcion="Compras de mosto sulfitado y virgen: análisis y aprobación, camiones en planta, descarga, liquidación por azúcar y alarma del mosto virgen demorado." /><MostoGestion perfil={sesion.perfil} /></>;
  if (seccion === "controles") return <><Encabezado titulo="Controles ARCA" descripcion="Los cinco controles fiscales de cada factura de proveedor, con la constancia en PDF de cada uno. Si alguno da mal, la factura queda en rojo." /><ControlesArcaGestion /></>;
  if (seccion === "configuracion" && sesion.real) return <ConfiguracionReal sesion={sesion} actualizar={actualizar} />;
  if (seccion === "inicio") return <Inicio empresa={sesion.empresa} nombre={sesion.nombre} perfil={sesion.perfil} />; if (seccion === "produccion") return <Produccion area="recepcion" />; if (seccion === "fila") return <Produccion area="fila" perfil={sesion.perfil} />; if (seccion === "bot") return <Produccion area="bot" />; if (seccion === "epp") return <Epp />; if (seccion === "analitica") return <Analitica />; if (seccion === "seleccion") return <Seleccion />; if (seccion === "capacitaciones") return <Capacitaciones />; if (seccion === "legajo") return <Legajo />; if (seccion === "salud") return <Salud />; if (seccion === "examenes") return <Examenes />; if (seccion === "turnos") return <Turnos />; if (seccion === "contactos") return <Contactos />; if (seccion === "personal") return <Personal />; if (seccion === "configuracion") return <Configuracion sesion={sesion} guardar={guardar} />; return <Pendiente seccion={seccion} />;
}

function AccesoDenegado({ perfil, seccion }: { perfil: Perfil; seccion: Seccion }) {
  const [resultadoApi, setResultadoApi] = useState("Verificando autorización con la API…");
  useEffect(() => {
    const sondas: Partial<Record<Seccion, string>> = { salud: "salud/catalogo", capacitaciones: "capacitaciones/temas", analitica: `epp-analitica/tablero?desde=${new Date().getFullYear()}-01-01&hasta=${hoyLocal()}` };
    const ruta = sondas[seccion];
    if (!ruta) { setResultadoApi("La sección no está habilitada para esta sesión."); return; }
    api(ruta).then(() => setResultadoApi("Advertencia: la API permitió un acceso que la interfaz oculta."))
      .catch((error) => setResultadoApi(error instanceof ErrorApi && error.estado === 403
        ? "API respondió 403: permiso insuficiente."
        : `La API no pudo verificar el permiso: ${error instanceof Error ? error.message : "error desconocido"}`));
  }, [seccion]);
  return <><Encabezado titulo="Acceso denegado" descripcion="Tu perfil no tiene permiso para ingresar a esta sección." /><ErrorVisible mensaje={`El perfil ${perfiles[perfil].nombre} no puede acceder a ${nombres[seccion]}. ${resultadoApi}`} /></>;
}

function GrupoMenu({ nombre, secciones, activa }: { nombre: string; secciones: Seccion[]; activa: Seccion }) {
  const [abierto, setAbierto] = useState(secciones.includes(activa));
  return <details className="menu-grupo" open={abierto} onToggle={(evento) => setAbierto(evento.currentTarget.open)}>
    <summary><span>{nombre}</span><i aria-hidden="true" /></summary>
    <div className="menu-grupo-enlaces">{secciones.map((seccion) => <Link key={seccion} href={seccion === "inicio" ? "/" : `/${seccion}`} className={seccion === activa ? "activo" : ""}><Icono nombre={seccion} />{nombres[seccion]}</Link>)}</div>
  </details>;
}

export default function Gestion({ seccionSolicitada }: { seccionSolicitada: Seccion }) {
  const [modo, setModo] = useState<"cargando" | "simulado" | "real">("cargando");
  const [sesion, setSesion] = useState<SesionGestion | null>(null);
  const [debeCambiar, setDebeCambiar] = useState(false);
  useEffect(() => {
    function simulado() { sessionStorage.removeItem("gestion-modo"); setModo("simulado"); const guardada = sessionStorage.getItem("gestion-sesion"); if (guardada) setSesion(JSON.parse(guardada)); }
    api<{ identidad_real: boolean }>("ingreso/estado").then(async (estado) => {
      if (!estado.identidad_real) { simulado(); return; }
      sessionStorage.setItem("gestion-modo", "real"); sessionStorage.removeItem("gestion-sesion");
      try { aplicar(await api<Yo>("ingreso/yo")); } catch { /* sin sesión: se muestra el ingreso */ }
      setModo("real");
    }).catch(simulado);
  }, []);
  function aplicar(yo: Yo) { setSesion(sesionDesde(yo)); setDebeCambiar(yo.debe_cambiar_clave); }
  function entrar(empresa: Empresa, perfil: Perfil) { const nueva = { empresa, perfil }; sessionStorage.setItem("gestion-sesion", JSON.stringify(nueva)); setSesion(nueva); }
  async function salir() { if (sesion?.real) await api("ingreso/salir", { method: "POST" }).catch(() => null); sessionStorage.removeItem("gestion-sesion"); setSesion(null); }
  if (modo === "cargando") return <main className="ingreso" aria-busy="true" />;
  if (modo === "real" && !sesion) return <IngresoReal entrar={aplicar} />;
  if (modo === "real" && debeCambiar) return <PrimerIngreso listo={aplicar} />;
  if (!sesion) return <Ingreso entrar={entrar} />;
  const valida = Object.hasOwn(nombres, seccionSolicitada) ? seccionSolicitada : "inicio";
  const permitido = puedeEntrar(sesion.perfil, valida);
  const permitidas = new Set(perfiles[sesion.perfil].secciones);
  return <div className="aplicacion"><aside><div className="marca"><img className="isotipo" src="/isotipo-enav-juviar.png" alt="" /><div><strong>Suite Juviar</strong><small>Gestión interna</small></div></div><nav aria-label="Secciones">{gruposMenu.map((grupo) => { const secciones = grupo.secciones.filter((s) => permitidas.has(s)); if (!secciones.length) return null; return <GrupoMenu key={`${grupo.nombre}-${valida}`} nombre={grupo.nombre} secciones={secciones} activa={valida} />; })}</nav><Link className="perfil-actual" href="/configuracion"><span>{sesion.nombre ?? perfiles[sesion.perfil].nombre}</span><small>{sesion.real ? perfiles[sesion.perfil].nombre : "Cambiar configuración"}</small></Link></aside><div className="principal-contenedor"><header className="barra"><div><span className="pulso" /> API interna</div>{sesion.real && (sesion.empresas?.length ?? 0) > 1 ? <label className="selector-empresa"><span className="solo-lectores">Empresa</span><select value={sesion.empresa} onChange={(e) => api<Yo>("ingreso/empresa", { method: "PUT", body: JSON.stringify({ empresa: e.target.value }) }).then(aplicar).catch(() => null)}>{sesion.empresas?.map((e) => <option key={e}>{e}</option>)}</select></label> : <strong>{sesion.empresa}</strong>}<button className="salir" onClick={salir}>Salir</button></header><main>{permitido && SECCIONES_CON_PERSONAL.includes(valida) && <AvisoPadron key={valida} />}{permitido ? <Contenido key={`${sesion.perfil}-${valida}`} seccion={valida} sesion={sesion} guardar={entrar} actualizar={aplicar} /> : <AccesoDenegado perfil={sesion.perfil} seccion={valida} />}</main><footer>Suite Juviar Gestión v{VERSION} · commit {COMMIT}</footer></div></div>;
}
