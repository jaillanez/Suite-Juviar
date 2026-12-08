"use client";

import Link from "next/link";
import { FormEvent, PointerEvent, ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { Empresa, Perfil, perfiles } from "@/lib/acceso";
import { normalizarCodigo } from "@/lib/codigos";
import { api } from "@/lib/api";
import { borrarDatos, guardarDato, leerConRespaldo, parametrosCampo, registrarPantallaSinSenal, sinConexion, type ParametrosCampo } from "@/lib/campo-navegador";
import { hoyLocal } from "@/lib/fechas";
import { esPdf, fotoDeTrabajo, importeEscrito, prepararFoto, prepararPdf } from "@/lib/foto-factura";
import { LectorQrFactura } from "./lector-qr-factura";
import { puedePedirPanol } from "./panol-gestion";
import { cuando, ESTADOS_PREVENTIVO, horas as numeroUso, MEDIDORES, RESULTADOS, type FilaPlan, type PasoHecho, type PlanEquipo } from "./preventivo-gestion";
import { AvisoCola, ColaCampo, GUARDADO_EN_CELULAR, useCola } from "./sin-senal";

// Pantallas para el celular: una tarea por pantalla, botones grandes y palabras simples.
// Las usa gente que no maneja tecnología, así que cada paso dice qué hacer y qué pasó.

type Yo = { nombre: string; email: string; perfil: Perfil; empresas: Empresa[]; empresa_sesion: Empresa; debe_cambiar_clave: boolean };
type Usuario = { nombre: string; email: string; perfil: Perfil; real: boolean };
// Quién entró por última vez en este celular: para abrir sin señal y mandar lo guardado con su sesión.
const USUARIO_GUARDADO = "campo-usuario";
const claveUsuario = (u: Usuario) => u.real ? u.email : `prueba:${u.perfil}`;
function usuarioGuardado(): Usuario | null {
  try { const u = JSON.parse(localStorage.getItem(USUARIO_GUARDADO) ?? "null") as Usuario | null; return u?.perfil ? u : null; } catch { return null; }
}
type Tarea = "equipo" | "epp" | "capacitacion" | "factura";

const TAREAS: Record<Tarea, { titulo: string; detalle: string; perfiles: Perfil[] }> = {
  equipo: { titulo: "Leer QR de un equipo", detalle: "Bombas, motores y máquinas", perfiles: ["SUPERADMIN", "MANTENIMIENTO", "ENCARGADO_MANTENIMIENTO"] },
  epp: { titulo: "Entregar ropa y EPP", detalle: "El trabajador firma lo que recibe", perfiles: ["SUPERADMIN", "DEPOSITO"] },
  capacitacion: { titulo: "Firmar asistencia", detalle: "A una capacitación", perfiles: ["SUPERADMIN", "RRHH", "HYS"] },
  factura: { titulo: "Controlar una factura", detalle: "Sacale una foto y se controla en ARCA", perfiles: ["SUPERADMIN", "ADMINISTRACION"] },
};

const mensaje = (x: unknown, defecto: string) => x instanceof Error && x.message ? x.message : defecto;

export default function Celular({ tareaInicial }: { tareaInicial?: Tarea } = {}) {
  const [estado, setEstado] = useState<"cargando" | "ingreso" | "clave" | "listo">("cargando");
  const [real, setReal] = useState(true);
  const [usuario, setUsuario] = useState<Usuario | null>(null);
  const [tarea, setTarea] = useState<Tarea | null>(tareaInicial ?? null);
  const [parametros, setParametros] = useState<ParametrosCampo | null>(null);

  function entrarCon(u: Usuario) { setUsuario(u); localStorage.setItem(USUARIO_GUARDADO, JSON.stringify(u)); }
  function aplicar(yo: Yo) { entrarCon({ nombre: yo.nombre, email: yo.email, perfil: yo.perfil, real: true }); setEstado(yo.debe_cambiar_clave ? "clave" : "listo"); }
  /** Sin señal: si ya entró alguien en este celular, se abre con esa persona y lo cargado se guarda. */
  function sinSenal(): boolean {
    const g = usuarioGuardado(); if (!g) return false;
    if (g.real) sessionStorage.setItem("gestion-modo", "real");
    else if (!sessionStorage.getItem("gestion-sesion")) sessionStorage.setItem("gestion-sesion", JSON.stringify({ perfil: g.perfil, empresa: "ENAV" }));
    setReal(g.real); setUsuario(g); setEstado("listo"); return true;
  }
  useEffect(() => {
    if (location.pathname.startsWith("/celular")) registrarPantallaSinSenal("/celular/");
    void parametrosCampo().then(setParametros);
    api<{ identidad_real: boolean }>("ingreso/estado").then(async ({ identidad_real }) => {
      if (!identidad_real) { setReal(false); sessionStorage.removeItem("gestion-modo"); const g = sessionStorage.getItem("gestion-sesion"); if (g) { entrarCon({ nombre: "", email: "", perfil: JSON.parse(g).perfil, real: false }); setEstado("listo"); } else setEstado("ingreso"); return; }
      sessionStorage.setItem("gestion-modo", "real");
      try { aplicar(await api<Yo>("ingreso/yo")); } catch (x) { if (!(sinConexion(x) && sinSenal())) setEstado("ingreso"); }
    }).catch(x => { if (!(sinConexion(x) && sinSenal())) setEstado("ingreso"); });
  }, []);
  async function salir() {
    if (usuario?.real) await api("ingreso/salir", { method: "POST" }).catch(() => null);
    // Lo leído (nombres, equipos) se borra; lo cargado sin enviar queda y se manda cuando vuelva a entrar.
    localStorage.removeItem(USUARIO_GUARDADO); void borrarDatos();
    sessionStorage.removeItem("gestion-sesion"); setUsuario(null); setTarea(null); setEstado("ingreso");
  }

  if (estado === "cargando") return <main className="cel" aria-busy="true"><p className="cel-cargando">Cargando…</p></main>;
  if (estado === "ingreso") return real ? <Ingreso entrar={aplicar} /> : <IngresoPrueba entrar={p => { sessionStorage.setItem("gestion-sesion", JSON.stringify({ perfil: p, empresa: "ENAV" })); entrarCon({ nombre: "", email: "", perfil: p, real: false }); setEstado("listo"); }} />;
  if (estado === "clave") return <ClaveNueva listo={aplicar} />;
  if (!usuario) return null;
  const mias = (Object.keys(TAREAS) as Tarea[]).filter(t => TAREAS[t].perfiles.includes(usuario.perfil));
  const volver = () => setTarea(null);
  let pantalla: ReactNode;
  if (tarea === "equipo") pantalla = <LeerEquipo volver={volver} nombre={usuario.nombre} perfil={usuario.perfil} />;
  else if (tarea === "epp") pantalla = <EntregarEpp volver={volver} />;
  else if (tarea === "capacitacion") pantalla = <FirmarCapacitacion volver={volver} />;
  else if (tarea === "factura" && mias.includes("factura")) pantalla = <ControlarFactura volver={volver} />;
  else pantalla = <main className="cel">
    <header className="cel-barra"><span className="cel-marca">Suite Juviar</span><button className="cel-salir" onClick={() => void salir()}>Salir</button></header>
    <AvisoCola />
    <h1 className="cel-titulo">Hola{usuario.nombre ? `, ${usuario.nombre.split(" ")[0]}` : ""}</h1>
    {mias.length ? <><p className="cel-texto">¿Qué vas a hacer?</p>
      <div className="cel-tareas">{mias.map(t => <button key={t} className="cel-tarea" onClick={() => setTarea(t)}><Icono tarea={t} /><span><strong>{TAREAS[t].titulo}</strong><small>{TAREAS[t].detalle}</small></span></button>)}</div></>
      : <p className="cel-aviso">Tu usuario no tiene tareas para el celular. Si creés que es un error, avisale a Sistemas.</p>}
    {mias.includes("equipo") && <EquiposSinSenal />}
  </main>;
  return <ColaCampo usuario={claveUsuario(usuario)} parametros={parametros} entrar={() => setEstado("ingreso")}>{pantalla}</ColaCampo>;
}

type EquipoGuardado = { equipo: Equipo; plan: PlanEquipo };

/** Con señal, el celular se guarda la ficha y el plan de todos los equipos: así se puede leer el
 * QR de un equipo en la finca aunque no haya señal. Se actualiza cada vez que se abre con señal. */
function EquiposSinSenal() {
  const [texto, setTexto] = useState("");
  useEffect(() => {
    let vigente = true;
    api<EquipoGuardado[]>("activos/celular/sin-senal").then(async lista => {
      for (const { equipo, plan } of lista) {
        await guardarDato(`activos/equipos/${encodeURIComponent(equipo.codigo)}`, equipo);
        await guardarDato(`activos/equipos/${encodeURIComponent(equipo.codigo)}/preventivo`, plan);
      }
      if (vigente) setTexto(`${lista.length} ${lista.length === 1 ? "equipo guardado" : "equipos guardados"} en el celular para trabajar sin señal.`);
    }).catch(() => { if (vigente) setTexto(""); });
    return () => { vigente = false; };
  }, []);
  return texto ? <p className="cel-cola-nota">{texto}</p> : null;
}

function Icono({ tarea }: { tarea: Tarea }) {
  const trazos: Record<Tarea, string> = {
    equipo: "M4 4h6v6H4z M14 4h6v6h-6z M4 14h6v6H4z M14 14h2v2h-2z M18 14h2 M14 18h2v2 M18 18h2v2h-2",
    epp: "M7 21v-6a5 5 0 0110 0v6 M9 9V6a3 3 0 016 0v3 M6 10h12v4H6z",
    capacitacion: "M3 6l9-3 9 3-9 3z M7 8v5c3 2 7 2 10 0V8 M4 20c4-3 6 1 9-1s4-4 7-2",
    factura: "M6 3h9l3 3v15H6z M9 9h6 M9 13h6 M9 17h3",
  };
  return <svg className="cel-icono" viewBox="0 0 24 24" aria-hidden="true"><path d={trazos[tarea]} /></svg>;
}

/* ---------- Ingreso ---------- */

function Ingreso({ entrar }: { entrar: (yo: Yo) => void }) {
  const [error, setError] = useState(""); const [enviando, setEnviando] = useState(false); const [ver, setVer] = useState(false);
  async function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setEnviando(true);
    const f = new FormData(e.currentTarget);
    try { entrar(await api<Yo>("ingreso", { method: "POST", body: JSON.stringify({ email: String(f.get("email")).trim(), clave: f.get("clave") }) })); }
    catch (x) { setError(mensaje(x, "No pudimos entrar. Revisá la conexión.")); }
    finally { setEnviando(false); }
  }
  return <main className="cel cel-ingreso">
    <img className="cel-logo" src="/isotipo-enav-juviar.png" alt="Enav Juviar" />
    <h1 className="cel-titulo">Suite Juviar</h1>
    <p className="cel-texto">Entrá con el correo y la contraseña que te dio Sistemas.</p>
    <form className="cel-form" onSubmit={enviar}>
      {error && <p className="cel-error" role="alert">{error}</p>}
      <label>Correo<input name="email" type="email" inputMode="email" autoComplete="username" autoCapitalize="none" required /></label>
      <label>Contraseña<span className="cel-clave"><input name="clave" type={ver ? "text" : "password"} autoComplete="current-password" required /><button type="button" onClick={() => setVer(v => !v)}>{ver ? "Ocultar" : "Ver"}</button></span></label>
      <button className="cel-boton" disabled={enviando}>{enviando ? "Entrando…" : "Entrar"}</button>
    </form>
    <p className="cel-pie"><Link href="/recuperar">¿Olvidaste tu contraseña?</Link></p>
  </main>;
}

function IngresoPrueba({ entrar }: { entrar: (perfil: Perfil) => void }) {
  const opciones: Perfil[] = ["SUPERADMIN", "MANTENIMIENTO", "ENCARGADO_MANTENIMIENTO", "DEPOSITO", "RRHH", "HYS", "ADMINISTRACION"];
  return <main className="cel cel-ingreso"><img className="cel-logo" src="/isotipo-enav-juviar.png" alt="Enav Juviar" /><h1 className="cel-titulo">Modo de prueba</h1><p className="cel-texto">Elegí con qué perfil entrar.</p>
    <div className="cel-lista">{opciones.map(p => <button key={p} className="cel-opcion" onClick={() => entrar(p)}><strong>{perfiles[p].nombre}</strong></button>)}</div></main>;
}

function ClaveNueva({ listo }: { listo: (yo: Yo) => void }) {
  const [error, setError] = useState("");
  async function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError("");
    const f = new FormData(e.currentTarget);
    if (f.get("nueva") !== f.get("repetir")) { setError("Las dos contraseñas nuevas no son iguales. Escribilas de nuevo."); return; }
    try { listo(await api<Yo>("ingreso/clave", { method: "POST", body: JSON.stringify({ actual: f.get("actual"), nueva: f.get("nueva") }) })); }
    catch (x) { setError(mensaje(x, "No pudimos cambiar la contraseña.")); }
  }
  return <main className="cel cel-ingreso"><h1 className="cel-titulo">Elegí tu contraseña</h1>
    <p className="cel-texto">Es la primera vez que entrás. Cambiá la contraseña que te dieron por una que sólo sepas vos. Tiene que tener al menos 10 letras o números.</p>
    <form className="cel-form" onSubmit={enviar}>
      {error && <p className="cel-error" role="alert">{error}</p>}
      <label>La contraseña que te dieron<input name="actual" type="password" autoComplete="current-password" required /></label>
      <label>Tu contraseña nueva<input name="nueva" type="password" minLength={10} autoComplete="new-password" required /></label>
      <label>Repetí la contraseña nueva<input name="repetir" type="password" minLength={10} autoComplete="new-password" required /></label>
      <button className="cel-boton">Guardar y entrar</button>
    </form></main>;
}

/* ---------- Piezas comunes ---------- */

function Pantalla({ titulo, paso, volver, textoVolver = "‹ Volver", children }: { titulo: string; paso?: string; volver: () => void; textoVolver?: string; children: ReactNode }) {
  useEffect(() => { window.scrollTo(0, 0); }, [titulo, paso]);
  return <main className="cel">
    <header className="cel-barra"><button className="cel-volver" onClick={volver}>{textoVolver}</button>{paso && <span className="cel-paso">{paso}</span>}</header>
    <AvisoCola />
    <h1 className="cel-titulo">{titulo}</h1>
    {children}
  </main>;
}

function Listo({ titulo, detalle, otra, textoOtra, inicio }: { titulo: string; detalle?: string; otra: () => void; textoOtra: string; inicio: () => void }) {
  return <main className="cel cel-listo">
    <div className="cel-tilde" aria-hidden="true">✓</div>
    <h1 className="cel-titulo">{titulo}</h1>
    {detalle && <p className="cel-texto">{detalle}</p>}
    <button className="cel-boton" onClick={otra}>{textoOtra}</button>
    <button className="cel-boton cel-secundario" onClick={inicio}>Volver al inicio</button>
  </main>;
}

function Firma({ quien, confirmar, enviando }: { quien: string; confirmar: (firma: string) => void; enviando: boolean }) {
  const lienzo = useRef<HTMLCanvasElement>(null); const dibujando = useRef(false); const [hay, setHay] = useState(false);
  useEffect(() => {
    const canvas = lienzo.current; if (!canvas) return;
    const escala = window.devicePixelRatio || 1; const caja = canvas.getBoundingClientRect();
    canvas.width = Math.round(caja.width * escala); canvas.height = Math.round(caja.height * escala);
    const ctx = canvas.getContext("2d"); if (!ctx) return;
    ctx.scale(escala, escala); ctx.lineWidth = 3; ctx.lineCap = "round"; ctx.lineJoin = "round"; ctx.strokeStyle = "#141a1f";
  }, []);
  function punto(e: PointerEvent<HTMLCanvasElement>) { const c = e.currentTarget.getBoundingClientRect(); return { x: e.clientX - c.left, y: e.clientY - c.top }; }
  function iniciar(e: PointerEvent<HTMLCanvasElement>) { const ctx = e.currentTarget.getContext("2d"); if (!ctx) return; e.currentTarget.setPointerCapture(e.pointerId); const p = punto(e); ctx.beginPath(); ctx.moveTo(p.x, p.y); dibujando.current = true; }
  function mover(e: PointerEvent<HTMLCanvasElement>) { if (!dibujando.current) return; const ctx = e.currentTarget.getContext("2d"); if (!ctx) return; const p = punto(e); ctx.lineTo(p.x, p.y); ctx.stroke(); setHay(true); }
  function borrar() { const c = lienzo.current; c?.getContext("2d")?.clearRect(0, 0, c.width, c.height); setHay(false); }
  return <>
    <p className="cel-texto">Pasale el celular a <strong>{quien}</strong> para que firme con el dedo en el recuadro.</p>
    <div className="cel-firma"><canvas ref={lienzo} aria-label={`Firma de ${quien}`} onPointerDown={iniciar} onPointerMove={mover} onPointerUp={() => { dibujando.current = false; }} onPointerCancel={() => { dibujando.current = false; }} />{!hay && <span className="cel-firma-guia">Firmá acá</span>}</div>
    <button className="cel-boton cel-secundario" onClick={borrar} disabled={!hay}>Borrar y firmar de nuevo</button>
    <button className="cel-boton" disabled={!hay || enviando} onClick={() => lienzo.current && confirmar(lienzo.current.toDataURL("image/png"))}>{enviando ? "Guardando…" : "Confirmar firma"}</button>
  </>;
}

function Buscador({ etiqueta, ayuda, valor, cambiar }: { etiqueta: string; ayuda: string; valor: string; cambiar: (v: string) => void }) {
  return <label className="cel-buscador">{etiqueta}<input value={valor} onChange={e => cambiar(e.target.value)} placeholder={ayuda} autoComplete="off" enterKeyHint="search" /></label>;
}

/* ---------- Leer QR de un equipo ---------- */

type Equipo = { codigo: string; tipo: string; descripcion: string; sector: string; bodega: string; bodega_nombre: string; marca: string; modelo: string; numero_serie: string; estado: "EN_PLANTA" | "EN_TALLER" | "DE_BAJA"; reparaciones: number;
  detalle_reparaciones: Array<{ id: string; taller: string; motivo: string; salida_en: string; regreso_en: string | null; trabajo_realizado: string }>;
  historial: Array<{ tipo: string; fecha: string; desde_sector: string; hacia_sector: string; detalle: string }> };
const ESTADO_EQUIPO = { EN_PLANTA: "En planta", EN_TALLER: "En el taller", DE_BAJA: "Dado de baja" };
const MOVIMIENTO: Record<string, string> = { ALTA: "Alta", TRASLADO: "Traslado", SALIDA_TALLER: "Salió al taller", REGRESO_TALLER: "Volvió del taller", BAJA: "Baja" };
const dia = (v: string) => new Date(v).toLocaleDateString("es-AR", { day: "numeric", month: "short", year: "numeric" });

function Camara({ leido }: { leido: (codigo: string) => void }) {
  const video = useRef<HTMLVideoElement>(null); const alLeer = useRef(leido); const [error, setError] = useState("");
  useEffect(() => { alLeer.current = leido; }, [leido]);
  useEffect(() => {
    let controles: { stop: () => void } | undefined; let vigente = true;
    if (!navigator.mediaDevices?.getUserMedia) { setError("Este celular no deja usar la cámara desde acá."); return; }
    (async () => {
      try {
        const { BrowserMultiFormatReader } = await import("@zxing/browser");
        if (!vigente || !video.current) return;
        controles = await new BrowserMultiFormatReader().decodeFromConstraints({ video: { facingMode: "environment", width: { ideal: 1280 }, height: { ideal: 720 } } }, video.current,
          (r, _e, c) => { if (r && vigente) { vigente = false; c.stop(); navigator.vibrate?.(80); alLeer.current(r.getText().trim()); } });
        if (!vigente) controles.stop();
      } catch (x) {
        const n = x instanceof Error ? x.name : "";
        if (vigente) setError(n === "NotAllowedError" ? "Falta el permiso de la cámara. Andá a Ajustes del celular, entrá a la app y permití la cámara." : "No se pudo abrir la cámara. Cerrá otras apps que la estén usando y probá de nuevo.");
      }
    })();
    return () => { vigente = false; controles?.stop(); };
  }, []);
  if (error) return <p className="cel-error" role="alert">{error}</p>;
  return <div className="cel-camara"><video ref={video} muted playsInline /><span className="cel-mira" aria-hidden="true" /></div>;
}

function LeerEquipo({ volver, nombre, perfil }: { volver: () => void; nombre: string; perfil: Perfil }) {
  const [equipo, setEquipo] = useState<Equipo | null>(null); const [error, setError] = useState(""); const [buscando, setBuscando] = useState(false);
  const [manual, setManual] = useState(false); const [intento, setIntento] = useState(0);
  // Mantenimiento preventivo del equipo: lo que toca hacer, el checklist y la lectura del contador.
  const [plan, setPlan] = useState<PlanEquipo | null>(null); const [trabajo, setTrabajo] = useState<FilaPlan | "otro" | "lectura" | "ot" | "vale" | null>(null);
  const [listo, setListo] = useState(""); const [guardado, setGuardado] = useState(false);
  const leerPlan = useCallback(async (codigo: string) => {
    try { setPlan((await leerConRespaldo<PlanEquipo>(`activos/equipos/${encodeURIComponent(codigo)}/preventivo`)).valor); } catch { setPlan(null); }
  }, []);
  const abrir = useCallback(async (codigo: string) => {
    setError(""); setBuscando(true);
    try { const r = await leerConRespaldo<Equipo>(`activos/equipos/${encodeURIComponent(normalizarCodigo(codigo))}`); setEquipo(r.valor); setGuardado(r.guardado); await leerPlan(r.valor.codigo); }
    catch (x) { setError(sinConexion(x) ? "No hay señal y este equipo no está guardado en el celular. Abrí la app una vez con señal para que se guarden los equipos." : mensaje(x, "No encontramos ese equipo.")); setIntento(n => n + 1); }
    finally { setBuscando(false); }
  }, [leerPlan]);
  if (equipo && listo) return <Listo titulo={listo} detalle={listo === GUARDADO_EN_CELULAR ? "No hace falta que hagas nada más: cuando vuelva la señal se manda solo." : undefined} otra={() => { setListo(""); void leerPlan(equipo.codigo); }} textoOtra="Volver al equipo" inicio={volver} />;
  if (equipo && trabajo === "vale") return <PedirValeCelular codigo={equipo.codigo} bodega={equipo.bodega} volver={() => setTrabajo(null)} guardado={t => { setTrabajo(null); setListo(t); }} />;
  if (equipo && trabajo === "ot") return <PedirOrdenCelular codigo={equipo.codigo} volver={() => setTrabajo(null)} guardado={t => { setTrabajo(null); setListo(t); }} />;
  if (equipo && plan && trabajo === "lectura") return <CargarLectura plan={plan} volver={() => setTrabajo(null)} guardado={t => { setTrabajo(null); setListo(t); }} />;
  if (equipo && plan && trabajo) return <Checklist plan={plan} fila={typeof trabajo === "string" ? null : trabajo} nombre={nombre} volver={() => setTrabajo(null)} guardado={t => { setTrabajo(null); setListo(t); }} />;
  if (equipo) return <Pantalla titulo={equipo.descripcion} volver={() => { setEquipo(null); setPlan(null); setIntento(n => n + 1); }}>
    {guardado && <p className="cel-aviso">Sin señal: estos son los datos guardados en el celular, pueden no estar al día.</p>}
    <div className="cel-ficha">
      <p className="cel-codigo">{equipo.codigo}</p>
      <p className={`cel-estado cel-estado-${equipo.estado.toLowerCase()}`}>{ESTADO_EQUIPO[equipo.estado]}</p>
      <dl>
        <div><dt>Dónde está</dt><dd>{equipo.estado === "EN_TALLER" ? "En el taller externo" : `${equipo.sector} · ${equipo.bodega_nombre}`}</dd></div>
        <div><dt>Tipo</dt><dd>{equipo.tipo}</dd></div>
        {(equipo.marca || equipo.modelo) && <div><dt>Marca y modelo</dt><dd>{[equipo.marca, equipo.modelo].filter(Boolean).join(" ")}</dd></div>}
        {equipo.numero_serie && <div><dt>Número de serie</dt><dd>{equipo.numero_serie}</dd></div>}
      </dl>
    </div>
    {plan && !plan.dado_de_baja && <TareasDelEquipo plan={plan} elegir={setTrabajo} />}
    {equipo.estado !== "DE_BAJA" && <button className="cel-boton cel-secundario" onClick={() => setTrabajo("ot")}>Pedir una orden de trabajo</button>}
    {equipo.estado !== "DE_BAJA" && puedePedirPanol(perfil) && <button className="cel-boton cel-secundario" onClick={() => setTrabajo("vale")}>Pedir repuestos al pañol</button>}
    <h2 className="cel-subtitulo">Reparaciones ({equipo.detalle_reparaciones.length})</h2>
    {equipo.detalle_reparaciones.length ? <ul className="cel-historia">{equipo.detalle_reparaciones.map(r => <li key={r.id}><strong>{r.motivo}</strong><span>{r.taller} · salió {dia(r.salida_en)}{r.regreso_en ? ` · volvió ${dia(r.regreso_en)}` : " · todavía en el taller"}</span>{r.trabajo_realizado && <span>{r.trabajo_realizado}</span>}</li>)}</ul> : <p className="cel-texto">Nunca se mandó a reparar.</p>}
    <h2 className="cel-subtitulo">Movimientos</h2>
    <ul className="cel-historia">{equipo.historial.slice(0, 8).map((m, i) => <li key={i}><strong>{MOVIMIENTO[m.tipo] ?? m.tipo}</strong><span>{dia(m.fecha)}{m.tipo === "TRASLADO" ? ` · ${m.desde_sector} → ${m.hacia_sector}` : ""}</span></li>)}</ul>
    <button className="cel-boton" onClick={() => { setEquipo(null); setPlan(null); setIntento(n => n + 1); }}>Leer otro equipo</button>
  </Pantalla>;
  return <Pantalla titulo="Leer QR de un equipo" volver={volver}>
    <p className="cel-texto">Apuntá la cámara a la etiqueta del equipo. Se abre sola cuando la lee.</p>
    {error && <p className="cel-error" role="alert">{error}</p>}
    {buscando ? <p className="cel-cargando">Buscando el equipo…</p> : <Camara key={intento} leido={c => void abrir(c)} />}
    {manual ? <form className="cel-form" onSubmit={e => { e.preventDefault(); void abrir(String(new FormData(e.currentTarget).get("codigo") || "")); }}>
      <label>Código de la etiqueta<input name="codigo" autoCapitalize="characters" placeholder="Por ejemplo BOM-0001" required /></label>
      <button className="cel-boton">Buscar</button></form>
      : <button className="cel-boton cel-secundario" onClick={() => setManual(true)}>La etiqueta no se lee: escribir el código</button>}
  </Pantalla>;
}

/* ---------- Mantenimiento preventivo del equipo ---------- */

const medidorDe = (plan: PlanEquipo) => MEDIDORES[plan.medidor ?? "horas"];

function TareasDelEquipo({ plan, elegir }: { plan: PlanEquipo; elegir: (t: FilaPlan | "otro" | "lectura") => void }) {
  const [todas, setTodas] = useState(false);
  const usadas = plan.plan.filter(f => f.aplica);
  const pendientes = usadas.filter(f => f.estado && f.estado !== "AL_DIA");
  const resto = usadas.filter(f => !f.estado || f.estado === "AL_DIA");
  const medidor = medidorDe(plan);
  const boton = (f: FilaPlan) => <button key={f.tarea_id} className={`cel-opcion cel-prev cel-prev-${(f.estado ?? "al_dia").toLowerCase()}`} onClick={() => elegir(f)}>
    <strong>{f.tarea}</strong>
    <small>{f.estado ? ESTADOS_PREVENTIVO[f.estado] : ""} · {cuando(f)}</small>
    {f.pasos.length > 0 && <small>{f.pasos.length} {f.pasos.length === 1 ? "paso" : "pasos"} para revisar</small>}
  </button>;
  return <>
    <h2 className="cel-subtitulo">Mantenimiento para hacer ({pendientes.length})</h2>
    {plan.usa_horometro && <button className="cel-opcion" onClick={() => elegir("lectura")}>
      <strong>Cargar lectura del {medidor.nombre}</strong>
      <small>{plan.horas_actuales != null ? `Ahora figura ${numeroUso(plan.horas_actuales)} ${medidor.unidad}` : "Todavía no tiene lectura cargada"}</small>
    </button>}
    {pendientes.length ? <div className="cel-lista">{pendientes.map(boton)}</div>
      : <p className="cel-texto">{usadas.length ? "No hay tareas vencidas ni por vencer." : "Su tipo de equipo todavía no tiene plan de mantenimiento."}</p>}
    {resto.length > 0 && (todas ? <div className="cel-lista"><p className="cel-texto">Las demás tareas del plan:</p>{resto.map(boton)}</div>
      : <button className="cel-boton cel-secundario" onClick={() => setTodas(true)}>Ver las demás tareas del plan ({resto.length})</button>)}
    <button className="cel-boton cel-secundario" onClick={() => elegir("otro")}>Otro trabajo (fuera del plan)</button>
  </>;
}

type FotoCargada = { paso: string; foto_base64: string; vista: string };
type RepuestoCelular = { descripcion: string; cantidad: string; costo: string };
const FOTOS_MAXIMAS = 12;

function SacarFotos({ paso, fotos, cambiar, ocupado, setOcupado, setError }: { paso: string; fotos: FotoCargada[]; cambiar: (f: FotoCargada[]) => void; ocupado: boolean; setOcupado: (v: boolean) => void; setError: (e: string) => void }) {
  const propias = fotos.filter(f => f.paso === paso);
  const tope = useCola()?.parametros.kb_maximo_foto;
  async function agregar(archivo: File | undefined) {
    if (!archivo) return;
    if (fotos.length >= FOTOS_MAXIMAS) { setError(`Se pueden guardar hasta ${FOTOS_MAXIMAS} fotos por trabajo.`); return; }
    setOcupado(true); setError("");
    try { const lista = await fotoDeTrabajo(archivo, tope); cambiar([...fotos, { paso, ...lista }]); }
    catch (x) { setError(mensaje(x, "No se pudo preparar la foto. Sacala de nuevo.")); }
    finally { setOcupado(false); }
  }
  return <div className="cel-fotos">
    {propias.map(f => <span key={f.vista} className="cel-miniatura"><img src={f.vista} alt={paso ? `Foto de ${paso}` : "Foto del trabajo"} />
      <button type="button" aria-label="Quitar la foto" onClick={() => cambiar(fotos.filter(x => x !== f))}>✕</button></span>)}
    <label className={`cel-sacar-foto${ocupado ? " ocupado" : ""}`}>{ocupado ? "Preparando…" : propias.length ? "Otra foto" : "Sacar foto"}
      <input type="file" accept="image/*" capture="environment" hidden disabled={ocupado} onChange={e => { void agregar(e.target.files?.[0]); e.target.value = ""; }} /></label>
  </div>;
}

function Checklist({ plan, fila, nombre, volver, guardado }: { plan: PlanEquipo; fila: FilaPlan | null; nombre: string; volver: () => void; guardado: (texto: string) => void }) {
  const [pasos, setPasos] = useState<Record<string, PasoHecho>>({}); const [fotos, setFotos] = useState<FotoCargada[]>([]);
  const [repuestos, setRepuestos] = useState<RepuestoCelular[]>([]); const [error, setError] = useState("");
  const [enviando, setEnviando] = useState(false); const [preparando, setPreparando] = useState(false);
  const medidor = medidorDe(plan); const cola = useCola();
  const pideLectura = plan.usa_horometro && fila?.frecuencia === (plan.medidor ?? "horas");
  const lista = fila?.pasos ?? [];
  const marcar = (paso: string, cambio: Partial<PasoHecho>) => setPasos(a => ({ ...a, [paso]: { ...(a[paso] ?? { paso, resultado: "ok", nota: "" }), ...cambio } }));
  const ponerRepuesto = (i: number, cambio: Partial<RepuestoCelular>) => setRepuestos(l => l.map((r, j) => j === i ? { ...r, ...cambio } : r));
  async function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError("");
    const f = new FormData(e.currentTarget); const texto = (n: string) => String(f.get(n) ?? "").trim();
    const falta = lista.find(p => !pasos[p]);
    if (falta) { setError(`Marcá cómo quedó cada paso. Falta: «${falta}».`); return; }
    const sinNota = lista.find(p => pasos[p].resultado === "problema" && !pasos[p].nota.trim());
    if (sinNota) { setError(`Contá qué problema hubo en «${sinNota}».`); return; }
    const lectura = texto("lectura"); const minutos = texto("minutos");
    if (pideLectura && !lectura) { setError(`Cargá lo que marca el ${medidor.nombre}.`); return; }
    const costoMal = repuestos.find(r => r.descripcion.trim() && r.costo.trim() && !(importeEscrito(r.costo) >= 0));
    if (costoMal) { setError(`Revisá el costo de «${costoMal.descripcion}».`); return; }
    setEnviando(true);
    const cuerpo = {
      codigo: plan.codigo, tarea_id: fila?.tarea_id ?? null, otro: fila ? "" : texto("otro"), fecha: hoyLocal(), hecho_por: texto("hecho_por"),
      minutos: minutos ? Number(minutos) : null, observaciones: texto("observaciones"), pasos_resultado: lista.map(p => pasos[p]),
      horas: lectura ? Number(lectura.replace(",", ".")) : null, origen: "celular",
      repuestos: repuestos.filter(r => r.descripcion.trim()).map(r => ({ descripcion: r.descripcion.trim(), cantidad: Number(r.cantidad.replace(",", ".")) || 1, costo: r.costo.trim() ? importeEscrito(r.costo) : null })),
      fotos: fotos.map(x => ({ contenido_base64: x.foto_base64, paso: x.paso })),
    };
    const que = fila ? fila.tarea : texto("otro");
    try {
      const r = cola ? await cola.cargar("activos/preventivo/hechos", cuerpo, `${que} · ${plan.codigo}`)
        : (await api("activos/preventivo/hechos", { method: "POST", body: JSON.stringify(cuerpo) }), { guardado: false });
      guardado(r.guardado ? GUARDADO_EN_CELULAR : fila ? `Quedó registrado «${fila.tarea}»` : "Quedó registrado el trabajo");
    } catch (x) { setError(mensaje(x, "No se pudo guardar. Probá de nuevo.")); setEnviando(false); }
  }
  const comunes = { fotos, cambiar: setFotos, ocupado: preparando, setOcupado: setPreparando, setError };
  return <Pantalla titulo={fila ? fila.tarea : "Otro trabajo"} paso={plan.codigo} volver={volver}>
    <form className="cel-form" onSubmit={enviar}>
      {!fila && <label>Qué trabajo hiciste<input name="otro" required maxLength={200} placeholder="Por ejemplo: cambio de manguera" /></label>}
      {lista.length > 0 && <>
        <p className="cel-texto">Marcá cómo quedó cada paso. Si algo no anduvo bien, contá qué pasó y sacale una foto.</p>
        <button type="button" className="cel-boton cel-secundario" onClick={() => lista.forEach(p => marcar(p, { resultado: "ok", nota: "" }))}>Todo bien</button>
        {lista.map((p, i) => <div key={p} className={`cel-paso-tarjeta${pasos[p] ? ` cel-paso-${pasos[p].resultado}` : ""}`}>
          <strong>{i + 1}. {p}</strong>
          <div className="cel-resultados" role="radiogroup" aria-label={p}>
            {RESULTADOS.map(([valor, texto]) => <button key={valor} type="button" role="radio" aria-checked={pasos[p]?.resultado === valor} className={`cel-resultado cel-resultado-${valor}`} onClick={() => marcar(p, { resultado: valor })}>{texto}</button>)}
          </div>
          {pasos[p] && pasos[p].resultado !== "ok" && <textarea className="cel-nota" aria-label={`Qué pasó en ${p}`} maxLength={300} rows={2} value={pasos[p].nota} onChange={e => marcar(p, { nota: e.target.value })}
            placeholder={pasos[p].resultado === "problema" ? "Contá qué problema hubo" : "Por qué no se hizo (opcional)"} />}
          <SacarFotos paso={p} {...comunes} />
        </div>)}
      </>}
      <div className="cel-paso-tarjeta"><strong>Fotos del trabajo (opcional)</strong><SacarFotos paso="" {...comunes} /></div>
      {plan.usa_horometro && <label>Lectura del {medidor.nombre} ({medidor.unidad}){pideLectura ? "" : " (opcional)"}
        <input name="lectura" type="number" inputMode="decimal" min={0} step="any" required={pideLectura} placeholder={plan.horas_actuales != null ? `La última fue ${numeroUso(plan.horas_actuales)}` : ""} /></label>}
      <label>Cuántos minutos te llevó (opcional)<input name="minutos" type="number" inputMode="numeric" min={1} max={10000} /></label>
      <div className="cel-paso-tarjeta"><strong>Repuestos que cambiaste (opcional)</strong>
        {repuestos.map((r, i) => <div key={i} className="cel-repuesto">
          <input aria-label="Repuesto" placeholder="Repuesto, por ejemplo sello 35 mm" maxLength={120} value={r.descripcion} onChange={e => ponerRepuesto(i, { descripcion: e.target.value })} />
          <div className="cel-repuesto-numeros">
            <label>Cantidad<input type="number" inputMode="decimal" min={0.01} step="any" value={r.cantidad} onChange={e => ponerRepuesto(i, { cantidad: e.target.value })} /></label>
            <label>Costo $ (opcional)<input inputMode="decimal" value={r.costo} onChange={e => ponerRepuesto(i, { costo: e.target.value })} /></label>
          </div>
          <button type="button" className="cel-boton cel-secundario" onClick={() => setRepuestos(l => l.filter((_, j) => j !== i))}>Quitar este repuesto</button>
        </div>)}
        <button type="button" className="cel-boton cel-secundario" disabled={repuestos.length >= 30} onClick={() => setRepuestos(l => [...l, { descripcion: "", cantidad: "1", costo: "" }])}>Agregar repuesto</button>
      </div>
      <label>Observaciones (opcional)<textarea className="cel-nota" name="observaciones" maxLength={1000} rows={3} /></label>
      <label>Quién lo hizo<input name="hecho_por" required maxLength={120} defaultValue={nombre} autoComplete="name" /></label>
      {error && <p className="cel-error" role="alert">{error}</p>}
      <button className="cel-boton cel-fijo" disabled={enviando || preparando}>{enviando ? "Guardando…" : "Guardar"}</button>
    </form>
  </Pantalla>;
}

function CargarLectura({ plan, volver, guardado }: { plan: PlanEquipo; volver: () => void; guardado: (texto: string) => void }) {
  const [error, setError] = useState(""); const [enviando, setEnviando] = useState(false);
  const medidor = medidorDe(plan); const cola = useCola();
  async function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setEnviando(true);
    const valor = Number(String(new FormData(e.currentTarget).get("lectura") || "").replace(",", "."));
    const ruta = `activos/equipos/${encodeURIComponent(plan.codigo)}/horometro`; const cuerpo = { horas: valor, origen: "celular" };
    try {
      const r = cola ? await cola.cargar(ruta, cuerpo, `Lectura del ${medidor.nombre} (${numeroUso(valor)} ${medidor.unidad}) · ${plan.codigo}`)
        : (await api(ruta, { method: "POST", body: JSON.stringify(cuerpo) }), { guardado: false });
      guardado(r.guardado ? GUARDADO_EN_CELULAR : `Quedó anotado: ${numeroUso(valor)} ${medidor.unidad}`);
    } catch (x) { setError(mensaje(x, "No se pudo guardar. Probá de nuevo.")); setEnviando(false); }
  }
  return <Pantalla titulo={`Lectura del ${medidor.nombre}`} paso={plan.codigo} volver={volver}>
    <p className="cel-texto">Mirá el {medidor.nombre} del equipo y escribí el número que marca.{plan.horas_actuales != null ? ` La última lectura fue ${numeroUso(plan.horas_actuales)} ${medidor.unidad}.` : ""}</p>
    <form className="cel-form" onSubmit={enviar}>
      <label>Lo que marca ahora ({medidor.unidad})<input name="lectura" type="number" inputMode="decimal" min={0} step="any" required autoFocus /></label>
      {error && <p className="cel-error" role="alert">{error}</p>}
      <button className="cel-boton" disabled={enviando}>{enviando ? "Guardando…" : "Guardar"}</button>
    </form>
  </Pantalla>;
}

/** Orden de trabajo interna (OT) pedida desde el celular: la aprueba el jefe de Mantenimiento. */
function PedirOrdenCelular({ codigo, volver, guardado }: { codigo: string; volver: () => void; guardado: (texto: string) => void }) {
  const [error, setError] = useState(""); const [enviando, setEnviando] = useState(false); const cola = useCola();
  async function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setEnviando(true);
    const pedido = String(new FormData(e.currentTarget).get("pedido") || "");
    const cuerpo = { codigo, pedido, origen: "celular" };
    try {
      const r = cola ? await cola.cargar<{ ot: string }>("activos/ordenes-trabajo", cuerpo, `Pedido de orden de trabajo · ${codigo}`)
        : { guardado: false as const, respuesta: await api<{ ot: string }>("activos/ordenes-trabajo", { method: "POST", body: JSON.stringify(cuerpo) }) };
      guardado(r.guardado ? GUARDADO_EN_CELULAR : `Se pidió la ${r.respuesta.ot}. Le avisamos al jefe de Mantenimiento.`);
    } catch (x) { setError(mensaje(x, "No se pudo pedir. Probá de nuevo.")); setEnviando(false); }
  }
  return <Pantalla titulo="Pedir una orden de trabajo" paso={codigo} volver={volver}>
    <p className="cel-texto">Contá qué hay que hacer o qué le pasa al equipo. El jefe de Mantenimiento la aprueba.</p>
    <form className="cel-form" onSubmit={enviar}>
      <label>Qué hay que hacer<textarea name="pedido" required maxLength={500} rows={4} autoFocus placeholder="Pierde aceite por el sello…" /></label>
      {error && <p className="cel-error" role="alert">{error}</p>}
      <button className="cel-boton" disabled={enviando}>{enviando ? "Enviando…" : "Pedir"}</button>
    </form>
  </Pantalla>;
}

/* ---------- Pedir al pañol ---------- */

type InsumoCelular = { id: string; codigo: string; nombre: string; unidad: string; activo: boolean; stock: Record<string, number> };
type OtAbierta = { id: string; ot: string; pedido: string };

function PedirValeCelular({ codigo, bodega, volver, guardado }: { codigo: string; bodega: string; volver: () => void; guardado: (texto: string) => void }) {
  const [insumos, setInsumos] = useState<InsumoCelular[] | null>(null); const [ordenes, setOrdenes] = useState<OtAbierta[]>([]);
  const [renglones, setRenglones] = useState<{ insumo_id: string; cantidad: string }[]>([{ insumo_id: "", cantidad: "1" }]);
  const [orden, setOrden] = useState(""); const [error, setError] = useState(""); const [enviando, setEnviando] = useState(false);
  useEffect(() => {
    api<{ insumos: InsumoCelular[] }>("activos/panol/stock").then(d => setInsumos(d.insumos.filter(i => i.activo))).catch(() => setInsumos([]));
    api<OtAbierta[]>(`activos/ordenes-trabajo?estado=abiertas&codigo=${encodeURIComponent(codigo)}`).then(setOrdenes).catch(() => setOrdenes([]));
  }, [codigo]);
  const poner = (i: number, cambio: Partial<{ insumo_id: string; cantidad: string }>) => setRenglones(l => l.map((r, j) => j === i ? { ...r, ...cambio } : r));
  async function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError("");
    const items = renglones.filter(r => r.insumo_id && Number(r.cantidad) > 0).map(r => ({ insumo_id: r.insumo_id, cantidad: Number(r.cantidad) }));
    if (!items.length) { setError("Elegí al menos un repuesto y cuántos necesitás."); return; }
    setEnviando(true);
    try {
      const vale = await api<{ vale: string; sin_stock: boolean }>("activos/panol/vales", { method: "POST", body: JSON.stringify({ codigo, orden_id: orden, items, origen: "celular" }) });
      guardado(`Se pidió el ${vale.vale}. Retiralo en el pañol.${vale.sin_stock ? " Ojo: de algún repuesto no hay suficiente." : ""}`);
    } catch (x) { setError(mensaje(x, "No se pudo pedir. Probá de nuevo.")); setEnviando(false); }
  }
  return <Pantalla titulo="Pedir repuestos al pañol" paso={codigo} volver={volver}>
    <p className="cel-texto">Elegí qué necesitás. Lo entrega el pañolero y queda anotado en el equipo.</p>
    {!insumos ? <p className="cel-cargando">Cargando…</p> : !insumos.length ? <p className="cel-aviso">El pañol todavía no tiene repuestos cargados.</p> :
      <form className="cel-form" onSubmit={enviar}>
        {ordenes.length > 0 && <label>Para qué orden de trabajo<select value={orden} onChange={e => setOrden(e.target.value)}><option value="">Para el equipo (sin orden)</option>{ordenes.map(o => <option key={o.id} value={o.id}>{o.ot} · {o.pedido.slice(0, 40)}</option>)}</select></label>}
        {renglones.map((r, i) => {
          const elegido = insumos.find(x => x.id === r.insumo_id);
          return <div key={i} className="cel-repuesto">
            <label>Repuesto<select value={r.insumo_id} onChange={e => poner(i, { insumo_id: e.target.value })}><option value="">Elegí</option>{insumos.map(x => <option key={x.id} value={x.id}>{x.nombre} ({x.codigo})</option>)}</select></label>
            <label>Cuántos{elegido ? ` (${elegido.unidad}; hay ${(elegido.stock[bodega] ?? 0).toLocaleString("es-AR")})` : ""}<input type="number" inputMode="decimal" min={0.001} step="any" value={r.cantidad} onChange={e => poner(i, { cantidad: e.target.value })} /></label>
            {renglones.length > 1 && <button type="button" className="cel-boton cel-secundario" onClick={() => setRenglones(renglones.filter((_, j) => j !== i))}>Quitar</button>}
          </div>;
        })}
        {renglones.length < 30 && <button type="button" className="cel-boton cel-secundario" onClick={() => setRenglones([...renglones, { insumo_id: "", cantidad: "1" }])}>Agregar otro repuesto</button>}
        {error && <p className="cel-error" role="alert">{error}</p>}
        <button className="cel-boton" disabled={enviando}>{enviando ? "Enviando…" : "Pedir"}</button>
      </form>}
  </Pantalla>;
}

/* ---------- Entregar ropa y EPP ---------- */

type Persona = { legajo: string; nombre_completo: string; puesto: string; sector: string };
type ItemStock = { codigo_interno: string; marca: string; modelo: string; talle: string; color: string };
type Elemento = { codigo: string; producto: string; cantidad_sugerida: number; obligatorio: boolean; ultima_entrega: string | null; items: ItemStock[] };
type FichaEpp = { cabecera: Persona; epp_requerido: Elemento[] };
const MOTIVOS_EPP = [
  { id: "temporada", titulo: "Entrega de temporada", detalle: "La que le corresponde por su puesto", circuito: "PROGRAMADA", motivo: "ENTREGA_ESTACIONAL" },
  { id: "rotura", titulo: "Se le rompió", detalle: "Reemplazo por rotura", circuito: "ESPONTANEA", motivo: "ROTURA" },
  { id: "desgaste", titulo: "Se le gastó", detalle: "Reemplazo por desgaste", circuito: "ESPONTANEA", motivo: "DESGASTE" },
] as const;
const descripcionItem = (i: ItemStock) => [i.talle && `Talle ${i.talle}`, i.color, i.marca, i.modelo].filter(Boolean).join(" · ") || i.codigo_interno;

function BuscarPersona({ ruta, elegir }: { ruta: (q: string) => string; elegir: (p: Persona) => void }) {
  const [q, setQ] = useState(""); const [personas, setPersonas] = useState<Persona[] | null>(null); const [error, setError] = useState("");
  useEffect(() => {
    const texto = q.trim(); if (texto.length < 2) { setPersonas(null); return; }
    const t = setTimeout(() => api<Persona[]>(ruta(texto)).then(p => { setPersonas(p); setError(""); }).catch(x => setError(mensaje(x, "No pudimos buscar."))), 300);
    return () => clearTimeout(t);
  }, [q, ruta]);
  return <>
    <Buscador etiqueta="Nombre, apellido o legajo" ayuda="Escribí al menos 2 letras" valor={q} cambiar={setQ} />
    {error && <p className="cel-error" role="alert">{error}</p>}
    {personas && (personas.length ? <div className="cel-lista">{personas.slice(0, 15).map(p => <button key={p.legajo} className="cel-opcion" onClick={() => elegir(p)}><strong>{p.nombre_completo}</strong><small>Legajo {p.legajo}{p.puesto ? ` · ${p.puesto}` : ""}</small></button>)}</div>
      : <p className="cel-texto">No encontramos a nadie con «{q.trim()}». Probá con el apellido o el número de legajo.</p>)}
  </>;
}

function EntregarEpp({ volver }: { volver: () => void }) {
  const [persona, setPersona] = useState<Persona | null>(null); const [ficha, setFicha] = useState<FichaEpp | null>(null);
  const [motivo, setMotivo] = useState<(typeof MOTIVOS_EPP)[number] | null>(null);
  const [elegidos, setElegidos] = useState<Record<string, { item: string; cantidad: number }>>({});
  const [firmando, setFirmando] = useState(false); const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState(""); const [hecho, setHecho] = useState<number | null>(null); const [enCelular, setEnCelular] = useState(false);
  const cola = useCola();
  const reiniciar = () => { setPersona(null); setFicha(null); setMotivo(null); setElegidos({}); setFirmando(false); setHecho(null); setError(""); setEnCelular(false); };
  const rutaPersonas = useCallback((q: string) => `rrhh-epp/legajos?q=${encodeURIComponent(q)}`, []);
  async function elegirPersona(p: Persona) {
    setPersona(p); setError("");
    try { setFicha(await api<FichaEpp>(`rrhh-epp/legajos/${encodeURIComponent(p.legajo)}`)); }
    catch (x) { setError(mensaje(x, "No pudimos leer qué le corresponde.")); }
  }
  function alternar(e: Elemento) {
    setElegidos(actual => {
      const nuevo = { ...actual };
      if (nuevo[e.codigo]) delete nuevo[e.codigo];
      else nuevo[e.codigo] = { item: e.items.length === 1 ? e.items[0].codigo_interno : "", cantidad: Math.max(1, e.cantidad_sugerida) };
      return nuevo;
    });
  }
  async function registrar(firma: string) {
    if (!ficha || !motivo) return;
    setEnviando(true); setError("");
    // El identificador de la entrega es el del envío: si se reintenta, el depósito no la registra dos veces.
    const cuerpo = (id: string, momento: string) => ({
      id_cliente: `celular-${id}`, legajo: ficha.cabecera.legajo, metodo_firma: "TRAZO_TABLET", evidencia_firma: firma,
      entregada_en: momento, circuito: motivo.circuito, motivo: motivo.motivo,
      items: Object.entries(elegidos).map(([codigo, v]) => ({ codigo, item_codigo: v.item, cantidad: v.cantidad })),
    });
    const cantidad = Object.values(elegidos).reduce((t, v) => t + v.cantidad, 0);
    try {
      if (cola) {
        const r = await cola.cargar<{ items: number }>("rrhh-epp/entregas", cuerpo, `Entrega de EPP a ${ficha.cabecera.nombre_completo}`);
        setEnCelular(r.guardado); setHecho(r.guardado ? cantidad : r.respuesta.items);
      } else {
        const r = await api<{ items: number }>("rrhh-epp/entregas", { method: "POST", body: JSON.stringify(cuerpo(crypto.randomUUID(), new Date().toISOString())) });
        setHecho(r.items);
      }
    } catch (x) { setError(mensaje(x, "No se pudo guardar la entrega. Revisá la conexión y probá de nuevo.")); }
    finally { setEnviando(false); }
  }

  if (hecho !== null && persona) return <Listo titulo={enCelular ? GUARDADO_EN_CELULAR : "Entrega guardada"} detalle={`${persona.nombre_completo} firmó que recibió ${hecho} ${hecho === 1 ? "elemento" : "elementos"}.`} otra={reiniciar} textoOtra="Entregar a otra persona" inicio={volver} />;
  if (!persona) return <Pantalla titulo="¿A quién le entregás?" paso="Paso 1 de 4" volver={volver}><BuscarPersona ruta={rutaPersonas} elegir={p => void elegirPersona(p)} /></Pantalla>;
  const atras = () => { if (firmando) setFirmando(false); else if (motivo) setMotivo(null); else reiniciar(); };
  if (!ficha) return <Pantalla titulo={persona.nombre_completo} volver={atras}>{error ? <p className="cel-error" role="alert">{error}</p> : <p className="cel-cargando">Buscando lo que le corresponde…</p>}</Pantalla>;
  if (!motivo) return <Pantalla titulo="¿Por qué se entrega?" paso="Paso 2 de 4" volver={atras}>
    <p className="cel-texto">Entrega para <strong>{persona.nombre_completo}</strong>.</p>
    <div className="cel-lista">{MOTIVOS_EPP.map(m => <button key={m.id} className="cel-opcion" onClick={() => setMotivo(m)}><strong>{m.titulo}</strong><small>{m.detalle}</small></button>)}</div>
  </Pantalla>;
  const lista = Object.entries(elegidos); const faltaTalle = lista.some(([, v]) => !v.item);
  if (firmando) return <Pantalla titulo="Firma del trabajador" paso="Paso 4 de 4" volver={atras}>
    <ul className="cel-resumen">{lista.map(([codigo, v]) => { const e = ficha.epp_requerido.find(x => x.codigo === codigo); const i = e?.items.find(x => x.codigo_interno === v.item); return <li key={codigo}><strong>{v.cantidad} × {e?.producto}</strong>{i && <span>{descripcionItem(i)}</span>}</li>; })}</ul>
    {error && <p className="cel-error" role="alert">{error}</p>}
    <Firma quien={persona.nombre_completo} enviando={enviando} confirmar={f => void registrar(f)} />
  </Pantalla>;
  return <Pantalla titulo="¿Qué le entregás?" paso="Paso 3 de 4" volver={atras}>
    <p className="cel-texto">Tocá cada cosa que le das a <strong>{persona.nombre_completo}</strong>.</p>
    {ficha.epp_requerido.length ? <div className="cel-lista">{ficha.epp_requerido.map(e => { const sel = elegidos[e.codigo]; const sinStock = !e.items.length; return <div key={e.codigo} className={`cel-elemento${sel ? " elegido" : ""}`}>
      <button className="cel-opcion" disabled={sinStock} aria-pressed={Boolean(sel)} onClick={() => alternar(e)}><span className="cel-check" aria-hidden="true">{sel ? "✓" : ""}</span><span><strong>{e.producto}</strong><small>{sinStock ? "No hay en el depósito" : e.ultima_entrega ? `Última entrega: ${dia(e.ultima_entrega)}` : "Nunca se le entregó"}</small></span></button>
      {sel && <div className="cel-detalle-elemento">
        {e.items.length > 1 && <label>Talle o modelo<select value={sel.item} onChange={ev => setElegidos(a => ({ ...a, [e.codigo]: { ...sel, item: ev.target.value } }))}><option value="">Elegí uno</option>{e.items.map(i => <option key={i.codigo_interno} value={i.codigo_interno}>{descripcionItem(i)}</option>)}</select></label>}
        <div className="cel-cantidad"><span>Cantidad</span><button aria-label="Uno menos" disabled={sel.cantidad <= 1} onClick={() => setElegidos(a => ({ ...a, [e.codigo]: { ...sel, cantidad: sel.cantidad - 1 } }))}>−</button><strong>{sel.cantidad}</strong><button aria-label="Uno más" disabled={sel.cantidad >= 20} onClick={() => setElegidos(a => ({ ...a, [e.codigo]: { ...sel, cantidad: sel.cantidad + 1 } }))}>+</button></div>
      </div>}
    </div>; })}</div> : <p className="cel-aviso">Su puesto no tiene elementos asignados. Avisale a Higiene y Seguridad.</p>}
    <button className="cel-boton cel-fijo" disabled={!lista.length || faltaTalle} onClick={() => setFirmando(true)}>{!lista.length ? "Elegí al menos una cosa" : faltaTalle ? "Falta elegir el talle" : `Seguir a la firma (${lista.length})`}</button>
  </Pantalla>;
}

/* ---------- Firmar asistencia a una capacitación ---------- */

type Dictado = { id: string; fecha: string; instructor: string; tema: string };
type Convocado = { legajo: string; nombre_completo: string };
type Asistencia = { participante: { legajo: string }; presente: boolean; anulada: boolean; estado_firma: string };

function FirmarCapacitacion({ volver }: { volver: () => void }) {
  const [dictados, setDictados] = useState<Dictado[] | null>(null); const [dictado, setDictado] = useState<Dictado | null>(null);
  const [personas, setPersonas] = useState<Convocado[]>([]); const [firmaron, setFirmaron] = useState<Set<string>>(new Set());
  const [firmante, setFirmante] = useState<Convocado | null>(null); const [otra, setOtra] = useState(false);
  const [enviando, setEnviando] = useState(false); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const cola = useCola();
  // Las firmas guardadas en el celular (sin enviar todavía) ya cuentan como firmadas en la lista.
  const firmasGuardadas = new Set((cola?.envios ?? []).filter(e => dictado && e.ruta === `capacitaciones/dictados/${dictado.id}/asistencias`)
    .map(e => (e.cuerpo as { legajo?: string }).legajo ?? ""));
  useEffect(() => {
    leerConRespaldo<Array<{ nombre: string; dictados: Array<Omit<Dictado, "tema">> }>>("capacitaciones/temas").then(async ({ valor: temas, guardado }) => {
      const hoy = new Date(); hoy.setHours(0, 0, 0, 0); const desde = new Date(hoy); desde.setDate(desde.getDate() - 7);
      const todos = temas.flatMap(t => t.dictados.map(d => ({ ...d, tema: t.nombre })));
      const lista = todos.filter(d => new Date(`${d.fecha}T12:00:00`) >= desde).sort((a, b) => a.fecha.localeCompare(b.fecha));
      setDictados(lista);
      // Con señal se guardan también las listas de cada capacitación, para tomar firmas sin señal.
      if (!guardado) for (const d of lista) await Promise.all([leerConRespaldo(`capacitaciones/dictados/${d.id}/convocados`), leerConRespaldo(`capacitaciones/dictados/${d.id}/asistencias`)]).catch(() => null);
    }).catch(x => setError(sinConexion(x) ? "No hay señal y las capacitaciones no están guardadas en el celular. Abrí esta pantalla una vez con señal." : mensaje(x, "No pudimos leer las capacitaciones.")));
  }, []);
  async function cargar(d: Dictado) {
    const [c, a] = await Promise.all([leerConRespaldo<Convocado[]>(`capacitaciones/dictados/${d.id}/convocados`), leerConRespaldo<Asistencia[]>(`capacitaciones/dictados/${d.id}/asistencias`)]);
    setPersonas(c.valor); setFirmaron(new Set(a.valor.filter(x => !x.anulada && x.presente && x.estado_firma !== "PENDIENTE_FIRMA_PAPEL").map(x => x.participante.legajo)));
  }
  async function abrir(d: Dictado) { setDictado(d); setError(""); try { await cargar(d); } catch (x) { setError(sinConexion(x) ? "No hay señal y la lista de esta capacitación no está guardada en el celular." : mensaje(x, "No pudimos leer la lista de la capacitación.")); } }
  async function firmar(firma: string) {
    if (!dictado || !firmante) return;
    setEnviando(true); setError("");
    const ruta = `capacitaciones/dictados/${dictado.id}/asistencias`;
    const cuerpo = { legajo: firmante.legajo, nombre_completo: firmante.nombre_completo, presente: true, metodo_firma: "TRAZO_TABLET", evidencia_firma: firma };
    try {
      const r = cola ? await cola.cargar(ruta, cuerpo, `Firma de ${firmante.nombre_completo} · ${dictado.tema}`)
        : (await api(ruta, { method: "POST", body: JSON.stringify(cuerpo) }), { guardado: false });
      setAviso(r.guardado ? `Firma de ${firmante.nombre_completo} guardada en el celular. Se envía cuando haya señal.` : `${firmante.nombre_completo} ya firmó.`);
      setFirmante(null); setOtra(false);
      if (!r.guardado) await cargar(dictado).catch(() => undefined);
    } catch (x) { setError(mensaje(x, "No se pudo guardar la firma. Probá de nuevo.")); }
    finally { setEnviando(false); }
  }

  if (!dictado) return <Pantalla titulo="¿Qué capacitación es?" paso="Paso 1 de 3" volver={volver}>
    {error && <p className="cel-error" role="alert">{error}</p>}
    {!dictados ? !error && <p className="cel-cargando">Buscando capacitaciones…</p>
      : dictados.length ? <div className="cel-lista">{dictados.map(d => <button key={d.id} className="cel-opcion" onClick={() => void abrir(d)}><strong>{d.tema}</strong><small>{dia(`${d.fecha}T12:00:00`)} · {d.instructor}</small></button>)}</div>
      : <p className="cel-aviso">No hay capacitaciones de esta semana ni próximas. Primero hay que cargarlas en Gestión desde la computadora.</p>}
  </Pantalla>;
  if (firmante) return <Pantalla titulo="Firma de asistencia" paso="Paso 3 de 3" volver={() => setFirmante(null)}>
    <p className="cel-texto">{dictado.tema} · {dia(`${dictado.fecha}T12:00:00`)}</p>
    {error && <p className="cel-error" role="alert">{error}</p>}
    <Firma quien={firmante.nombre_completo} enviando={enviando} confirmar={f => void firmar(f)} />
  </Pantalla>;
  const yaFirmo = (legajo: string) => firmaron.has(legajo) || firmasGuardadas.has(legajo);
  const pendientes = personas.filter(p => !yaFirmo(p.legajo));
  return <Pantalla titulo={dictado.tema} paso="Paso 2 de 3" volver={() => { setDictado(null); setAviso(""); setOtra(false); }}>
    <p className="cel-texto">Tocá el nombre de quien va a firmar. {personas.length ? `Firmaron ${personas.length - pendientes.length} de ${personas.length}.` : ""}</p>
    {aviso && <p className="cel-exito" role="status">✓ {aviso}</p>}
    {error && <p className="cel-error" role="alert">{error}</p>}
    {personas.length ? <div className="cel-lista">{personas.map(p => { const ya = yaFirmo(p.legajo); return <button key={p.legajo} className={`cel-opcion${ya ? " firmo" : ""}`} disabled={ya} onClick={() => { setAviso(""); setFirmante(p); }}><span className="cel-check" aria-hidden="true">{ya ? "✓" : ""}</span><span><strong>{p.nombre_completo || `Legajo ${p.legajo}`}</strong><small>{ya ? firmaron.has(p.legajo) ? "Ya firmó" : "Firmó · guardada en el celular" : `Legajo ${p.legajo}`}</small></span></button>; })}</div>
      : <p className="cel-texto">Esta capacitación no tiene una lista de convocados.</p>}
    {otra ? <form className="cel-form" onSubmit={e => { e.preventDefault(); const f = new FormData(e.currentTarget); setAviso(""); setFirmante({ legajo: String(f.get("legajo")).trim(), nombre_completo: String(f.get("nombre")).trim() }); }}>
      <h2 className="cel-subtitulo">Otra persona</h2>
      <label>Legajo<input name="legajo" inputMode="numeric" required /></label>
      <label>Apellido y nombre<input name="nombre" autoCapitalize="words" required /></label>
      <button className="cel-boton">Ir a la firma</button></form>
      : <button className="cel-boton cel-secundario" onClick={() => setOtra(true)}>Firma alguien que no está en la lista</button>}
  </Pantalla>;
}

/* ---------- Controlar una factura de proveedor (Administración) ---------- */

type EstadoArca = "ok" | "alerta" | "pendiente" | "no_aplica" | "sin_configurar" | "error" | "sin_correr";
type ControlArca = { numero: number; nombre: string; estado: EstadoArca; estado_nombre: string; detalle: string };
type FacturaArca = { id: string; empresa: string; cuit_emisor: string; razon_social: string; comprobante: string; fecha: string; importe_total: number; moneda?: string; importe_texto?: string; alerta: boolean; controles: ControlArca[]; es_uva?: boolean; tipo_actividad?: TipoActividad };
type TipoActividad = "ninguna" | "uva" | "mosto";
const TIPOS_ACTIVIDAD: [TipoActividad, string][] = [["uva", "Uva"], ["mosto", "Mosto"], ["ninguna", "Ninguna"]];

/** Uva, mosto o ninguna (control 6): con `valor` cambia en el momento; sin él va dentro del formulario. */
function ElegirTipoFactura({ valor, inicial, cambiar }: { valor?: TipoActividad; inicial?: TipoActividad; cambiar?: (t: TipoActividad) => void }) {
  return <fieldset className="tipo-actividad cel-tipo-actividad"><legend>¿Es factura de uva o de mosto?</legend>
    <div>{TIPOS_ACTIVIDAD.map(([t, nombre]) => <label key={t} className="opcion-paso">
      <input type="radio" name="tipo_actividad" value={t}
        {...(valor === undefined ? { defaultChecked: t === (inicial ?? "ninguna") } : { checked: valor === t, onChange: () => cambiar?.(t) })} /> {nombre}
    </label>)}</div>
  </fieldset>;
}
type DatosFactura = { empresa?: string | null; cuit_emisor: string | null; tipo_comprobante: number | null; punto_venta: number | null; numero: number | null; fecha: string | null; importe_total: number | null; autorizacion: string | null; codigo_autorizacion: string | null };
// Con PIN, una factura que ya había cargado otra persona vuelve recortada: sin controles ni quién la cargó.
type FacturaAjena = Pick<FacturaArca, "comprobante" | "empresa" | "cuit_emisor" | "fecha" | "importe_total" | "moneda" | "importe_texto">;
type RespuestaFactura = { estado: "listo"; ya_cargada: boolean; ajena?: false; factura: FacturaArca }
  | { estado: "listo"; ya_cargada: true; ajena: true; factura: FacturaAjena }
  | { estado: "elegir_empresa"; datos: DatosFactura & { nro_doc_receptor: string } };
type Propuesta = { datos: DatosFactura; motor: string; texto_detectado: boolean; mensaje: string };
// Si el servidor encuentra el QR que el celular no pudo leer, contesta como /celular/qr y agrega el QR leído.
type RespuestaLeer = Propuesta | (RespuestaFactura & { qr: string });
type CatalogoArca = { empresas: string[]; tipos_comprobante: Record<string, string>; autorizaciones: Record<string, string>; monedas?: Record<string, string>; faltantes: string[]; lectura_ia_externa: boolean };
// ``pdf``: nombre del archivo cuando la factura es el PDF que llegó por mail (no hay vista previa).
type Foto = { qr: string; foto_base64: string; vista: string; pdf?: string };

// Semáforo: verde bien, rojo alerta, amarillo no se pudo controlar, gris pendiente o no corresponde.
const SEMAFORO: Record<EstadoArca, { color: string; simbolo: string }> = {
  ok: { color: "verde", simbolo: "✓" }, alerta: { color: "rojo", simbolo: "!" },
  error: { color: "amarillo", simbolo: "?" }, sin_configurar: { color: "amarillo", simbolo: "?" },
  pendiente: { color: "pendiente", simbolo: "…" }, no_aplica: { color: "pendiente", simbolo: "–" }, sin_correr: { color: "pendiente", simbolo: "·" },
};
const SIN_DATOS: DatosFactura = { cuit_emisor: null, tipo_comprobante: null, punto_venta: null, numero: null, fecha: null, importe_total: null, autorizacion: null, codigo_autorizacion: null };
const pesosAR = (v: number) => v.toLocaleString("es-AR", { style: "currency", currency: "ARS" });

/** Misma pantalla para Gestión (`/factura`) y para quien entra con link + PIN (`/subir`, con `subida`). */
export function ControlarFactura({ volver, subida }: { volver: () => void; subida?: { salir: () => void } }) {
  const entrada = useRef<HTMLInputElement>(null);
  const archivo = useRef<HTMLInputElement>(null);
  const [tipoActividad, setTipoActividad] = useState<TipoActividad>("ninguna"); const [arrastrando, setArrastrando] = useState(false);
  const [catalogo, setCatalogo] = useState<CatalogoArca | null>(null);
  const [foto, setFoto] = useState<Foto | null>(null);
  const [ocupado, setOcupado] = useState(""); const [error, setError] = useState("");
  const [resultado, setResultado] = useState<{ ya_cargada: boolean; factura: FacturaArca } | null>(null);
  const [ajena, setAjena] = useState<FacturaAjena | null>(null);
  const [elegir, setElegir] = useState<(DatosFactura & { nro_doc_receptor: string }) | null>(null);
  const [propuesta, setPropuesta] = useState<Propuesta | null>(null);
  const [enVivo, setEnVivo] = useState(false);
  const [qrServidor, setQrServidor] = useState(""); const [moneda, setMoneda] = useState("PES");
  useEffect(() => { api<CatalogoArca>("controles-arca/celular/catalogo").then(setCatalogo).catch(x => setError(mensaje(x, "No pudimos leer la configuración de los controles."))); }, []);
  useEffect(() => () => { if (foto?.vista) URL.revokeObjectURL(foto.vista); }, [foto]);
  function otra() { setFoto(null); setResultado(null); setAjena(null); setElegir(null); setPropuesta(null); setError(""); setQrServidor(""); setMoneda("PES"); }
  // Con PIN no hay menú de Gestión: «volver» lleva a la pantalla de la cámara.
  const inicio = subida ? otra : volver;

  function mostrar(r: RespuestaFactura) {
    if (r.estado === "listo" && r.ajena) { setAjena(r.factura); setElegir(null); setPropuesta(null); }
    else if (r.estado === "listo") { setResultado({ ya_cargada: r.ya_cargada, factura: r.factura }); setElegir(null); setPropuesta(null); }
    else setElegir(r.datos);
  }
  async function conQr(f: Foto, empresa?: string) {
    setOcupado("Controlando en ARCA…"); setError("");
    try { mostrar(await api<RespuestaFactura>("controles-arca/celular/qr", { method: "POST", body: JSON.stringify({ qr: f.qr, foto_base64: f.foto_base64, empresa, tipo_actividad: tipoActividad }) })); }
    catch (x) { setError(mensaje(x, "No se pudo controlar la factura. Revisá la conexión y probá de nuevo.")); }
    finally { setOcupado(""); }
  }
  const aMano: Propuesta = { datos: SIN_DATOS, motor: "ninguno", texto_detectado: false, mensaje: "Cargá los datos mirando la factura." };
  async function leer(f: Foto, modo: "todo" | "solo_qr" | "solo_texto") {
    return api<RespuestaLeer>("controles-arca/celular/leer", { method: "POST", body: JSON.stringify({ foto_base64: f.foto_base64, modo, tipo_actividad: tipoActividad }) });
  }
  /** El servidor encontró el QR (muchas veces borroso) que el celular no leyó: es como haberlo leído acá. */
  function conQrDelServidor(r: RespuestaLeer): boolean {
    if (!("estado" in r)) return false;
    setQrServidor(r.qr); mostrar(r); return true;
  }
  async function sinQr(f: Foto) {
    // Primero el servidor busca el QR con más pasadas. Si no está, los datos se leen de la foto y la
    // persona los confirma: nunca se controla sin confirmar.
    // El PDF trae su texto: el servidor lo lee sin IA externa.
    const iaExterna = Boolean(catalogo?.lectura_ia_externa) && !f.pdf;
    setOcupado("Buscando el QR en la foto…"); setError("");
    try {
      // Con IA externa, antes de pedir permiso para mandar la foto se busca sólo el QR (no sale nada).
      const r = await leer(f, iaExterna ? "solo_qr" : "todo");
      if (conQrDelServidor(r)) return;
      if (!iaExterna) { setPropuesta(r as Propuesta); return; }
    } catch (x) {
      if (!iaExterna) { setError(mensaje(x, "No se pudo leer la foto.")); setPropuesta(aMano); return; }
    } finally { setOcupado(""); }
    if (!window.confirm("La factura no tiene QR. Para leerla, la foto se va a enviar a un servicio de IA externo (DeepSeek). ¿Continuar?")) { setPropuesta(aMano); return; }
    setOcupado("Leyendo la factura…");
    try { setPropuesta(await leer(f, "solo_texto") as Propuesta); }
    catch (x) { setError(mensaje(x, "No se pudo leer la foto.")); setPropuesta(aMano); }
    finally { setOcupado(""); }
  }
  function leidaEnVivo(f: Foto) { setEnVivo(false); otra(); setFoto(f); void conQr(f); }
  function camaraEnVivo() { otra(); setEnVivo(true); }
  async function elegida(elegido: File | undefined) {
    if (!elegido) return;
    otra(); setOcupado(esPdf(elegido) ? "Leyendo el PDF…" : "Buscando el código QR…");
    try {
      if (esPdf(elegido)) { const f = await prepararPdf(elegido); setFoto(f); await sinQr(f); return; }
      const f = await prepararFoto(elegido); setFoto(f);
      if (f.qr) await conQr(f); else await sinQr(f);
    } catch (x) { setError(mensaje(x, "No se pudo abrir el archivo. Probá de nuevo.")); setOcupado(""); }
    finally { if (entrada.current) entrada.current.value = ""; if (archivo.current) archivo.current.value = ""; }
  }
  function sacadaSinQr(f: Foto) { setEnVivo(false); otra(); setFoto(f); void sinQr(f); }
  async function cambiarTipo(fa: FacturaArca, valor: TipoActividad) {
    setOcupado("Controlando en ARCA…"); setError("");
    try { mostrar(await api<RespuestaFactura>(`controles-arca/celular/facturas/${fa.id}/tipo`, { method: "POST", body: JSON.stringify({ tipo_actividad: valor }) })); }
    catch (x) { setError(mensaje(x, "No se pudo cambiar.")); }
    finally { setOcupado(""); }
  }
  async function confirmar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!foto) return;
    const f = new FormData(e.currentTarget); const autorizacion = String(f.get("autorizacion"));
    const factura = {
      empresa: f.get("empresa"), cuit_emisor: String(f.get("cuit_emisor")).replace(/\D/g, ""), tipo_comprobante: Number(f.get("tipo_comprobante")),
      punto_venta: Number(f.get("punto_venta")), numero: Number(f.get("numero")), fecha: f.get("fecha"),
      importe_total: importeEscrito(String(f.get("importe_total"))), autorizacion, moneda,
      cotizacion: moneda === "PES" ? 1 : importeEscrito(String(f.get("cotizacion") ?? "")),
      codigo_autorizacion: autorizacion === "CF" ? "" : String(f.get("codigo_autorizacion") ?? "").replace(/\D/g, ""),
      tipo_actividad: String(f.get("tipo_actividad") ?? "ninguna"),
    };
    setOcupado("Controlando en ARCA…"); setError("");
    try { mostrar(await api<RespuestaFactura>("controles-arca/celular/confirmar", { method: "POST", body: JSON.stringify({ factura, foto_base64: foto.foto_base64 }) })); }
    catch (x) { setError(mensaje(x, "No se pudo guardar la factura. Revisá los datos.")); }
    finally { setOcupado(""); }
  }

  const camara = <>
    <input ref={entrada} type="file" accept="image/*" capture="environment" hidden onChange={e => void elegida(e.target.files?.[0])} />
    <input ref={archivo} type="file" accept="application/pdf,.pdf,image/jpeg,image/png,image/webp" hidden onChange={e => void elegida(e.target.files?.[0])} />
  </>;
  const vistaPrevia = (f: Foto) => f.pdf ? <p className="cel-texto">📄 {f.pdf}</p> : <img className="cel-foto" src={f.vista} alt="Foto de la factura" />;
  const empresas = catalogo?.empresas ?? ["ENAV", "JUVIAR"];

  if (ajena) return <Pantalla titulo={ajena.comprobante} volver={inicio}>
    <p className="cel-aviso" role="status">Esta factura ya estaba cargada en Gestión por otra persona: no hace falta cargarla de nuevo.</p>
    <div className="cel-ficha"><dl>
      <div><dt>Proveedor</dt><dd>CUIT {ajena.cuit_emisor}</dd></div>
      <div><dt>Se le facturó a</dt><dd>{ajena.empresa}</dd></div>
      <div><dt>Fecha e importe</dt><dd>{ajena.fecha.split("-").reverse().join("/")} · {ajena.importe_texto ?? pesosAR(ajena.importe_total)}</dd></div>
    </dl></div>
    <button className="cel-boton" onClick={camaraEnVivo}>Otra factura</button>
  </Pantalla>;

  if (resultado) { const fa = resultado.factura; return <Pantalla titulo={fa.comprobante} volver={inicio}>
    {resultado.ya_cargada && <p className="cel-aviso" role="status">Esta factura ya estaba cargada: estos son sus controles.</p>}
    {error && <p className="cel-error" role="alert">{error}</p>}
    {fa.alerta ? <p className="cel-error" role="alert">Alerta: algún control dio mal. Revisala antes de pagar.</p> : <p className="cel-exito" role="status">✓ Factura guardada en Gestión{foto?.pdf ? " con el PDF" : " con la foto"}.</p>}
    <div className="cel-ficha"><dl>
      <div><dt>Proveedor</dt><dd>{fa.razon_social || `CUIT ${fa.cuit_emisor}`}</dd></div>
      <div><dt>Se le facturó a</dt><dd>{fa.empresa}</dd></div>
      <div><dt>Fecha e importe</dt><dd>{fa.fecha.split("-").reverse().join("/")} · {fa.importe_texto ?? pesosAR(fa.importe_total)}</dd></div>
    </dl></div>
    <ul className="cel-semaforo">{[...fa.controles].sort((a, b) => a.numero - b.numero).map(c => { const s = SEMAFORO[c.estado]; return <li key={c.numero} className={`cel-semaforo-${s.color}`}>
      <span className="cel-luz" aria-hidden="true">{s.simbolo}</span>
      <span><strong>{c.nombre}</strong><em>{c.estado_nombre}</em>{c.detalle && <small>{c.detalle}</small>}</span>
    </li>; })}</ul>
    <ElegirTipoFactura valor={fa.tipo_actividad ?? (fa.es_uva ? "uva" : "ninguna")} cambiar={t => void cambiarTipo(fa, t)} />
    <p className="cel-pie">{subida ? "Administración ve los PDF de cada control y hace el control impositivo en Gestión." : "Los PDF de cada control y el control impositivo están en Gestión, en Controles ARCA."}</p>
    <button className="cel-boton" onClick={camaraEnVivo}>Otra factura</button>
    {!subida && <button className="cel-boton cel-secundario" onClick={volver}>Volver al inicio</button>}
  </Pantalla>; }

  if (enVivo) return <Pantalla titulo="Leer el QR de la factura" volver={() => setEnVivo(false)}>
    <LectorQrFactura leida={leidaEnVivo} cancelar={() => setEnVivo(false)} sinQr={sacadaSinQr} />
  </Pantalla>;

  if (ocupado) return <Pantalla titulo="Controlar una factura" volver={inicio}>
    {foto && vistaPrevia(foto)}
    <p className="cel-cargando" aria-busy="true">{ocupado}</p>
  </Pantalla>;

  if (elegir && foto) return <Pantalla titulo="¿A quién se le facturó?" volver={otra}>
    <p className="cel-texto">El QR dice que se le facturó al CUIT {elegir.nro_doc_receptor || "(sin dato)"}, que no es el de ENAV ni el de JUVIAR cargados en Parámetros. Elegí la empresa.</p>
    {error && <p className="cel-error" role="alert">{error}</p>}
    <div className="cel-lista">{empresas.map(e => <button key={e} className="cel-opcion" onClick={() => void conQr({ ...foto, qr: qrServidor || foto.qr }, e)}><strong>{e}</strong></button>)}</div>
  </Pantalla>;

  if (propuesta && foto) { const d = propuesta.datos; return <Pantalla titulo="Revisá los datos" volver={otra}>
    {vistaPrevia(foto)}
    <p className="cel-aviso">La factura no tiene QR (o no se pudo leer). {propuesta.mensaje} Se controla en ARCA recién cuando confirmes.</p>
    {error && <p className="cel-error" role="alert">{error}</p>}
    <form className="cel-form" onSubmit={confirmar}>
      <label>Se le facturó a<select name="empresa" defaultValue={d.empresa ?? ""} required><option value="" disabled>Elegí la empresa</option>{empresas.map(e => <option key={e}>{e}</option>)}</select></label>
      <label>CUIT del proveedor<input name="cuit_emisor" inputMode="numeric" defaultValue={d.cuit_emisor ?? ""} pattern="[0-9 \-]{11,13}" required /></label>
      <label>Tipo de comprobante<select name="tipo_comprobante" defaultValue={d.tipo_comprobante ?? ""} required><option value="" disabled>Elegí el tipo</option>{Object.entries(catalogo?.tipos_comprobante ?? {}).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      <label>Punto de venta<input name="punto_venta" type="number" inputMode="numeric" min={1} max={99999} defaultValue={d.punto_venta ?? ""} required /></label>
      <label>Número<input name="numero" type="number" inputMode="numeric" min={1} max={99999999} defaultValue={d.numero ?? ""} required /></label>
      <label>Fecha<input name="fecha" type="date" defaultValue={d.fecha || hoyLocal()} max={hoyLocal()} required /></label>
      <label>Moneda<select name="moneda" value={moneda} onChange={e => setMoneda(e.target.value)}>{Object.entries(catalogo?.monedas ?? { PES: "Pesos argentinos" }).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      <label>Importe total{moneda === "PES" ? "" : " (en esa moneda)"}<input name="importe_total" inputMode="decimal" defaultValue={d.importe_total == null ? "" : String(d.importe_total).replace(".", ",")} pattern="[0-9.,]+" required /></label>
      {moneda !== "PES" && <label>Cotización (pesos por unidad, la de la factura)<input name="cotizacion" inputMode="decimal" pattern="[0-9.,]+" required /></label>}
      <label>Autorización<select name="autorizacion" defaultValue={d.autorizacion ?? ""} required><option value="" disabled>CAE, CAEA, CAI o controlador fiscal</option>{Object.entries(catalogo?.autorizaciones ?? {}).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      <label>Código de autorización (14 números; vacío si es controlador fiscal)<input name="codigo_autorizacion" inputMode="numeric" defaultValue={d.codigo_autorizacion ?? ""} pattern="[0-9]{14}" /></label>
      <ElegirTipoFactura inicial={tipoActividad} />
      <button className="cel-boton">Confirmar y controlar</button>
    </form>
    {camara}
    <button className="cel-boton cel-secundario" onClick={camaraEnVivo}>Probar leyendo el QR con la cámara</button>
    <button className="cel-boton cel-secundario" onClick={() => entrada.current?.click()}>Sacar otra foto</button>
  </Pantalla>; }

  return <Pantalla titulo="Controlar una factura" volver={subida ? subida.salir : volver} textoVolver={subida ? "Salir" : undefined}>
    <p className="cel-texto">Apuntá la cámara al código QR de la factura del proveedor, o subí el PDF que llegó por mail: se lee solo, se controla en ARCA y queda guardada en Gestión.</p>
    {catalogo?.faltantes.map(f => <p key={f} className="cel-aviso">{f}</p>)}
    {error && <p className="cel-error" role="alert">{error}</p>}
    {camara}
    <ElegirTipoFactura valor={tipoActividad} cambiar={setTipoActividad} />
    <div className={`cel-soltar${arrastrando ? " cel-soltar-activo" : ""}`} role="button" tabIndex={0}
      onClick={() => archivo.current?.click()} onKeyDown={e => { if (e.key === "Enter" || e.key === " ") archivo.current?.click(); }}
      onDragOver={e => { e.preventDefault(); setArrastrando(true); }} onDragLeave={() => setArrastrando(false)}
      onDrop={e => { e.preventDefault(); setArrastrando(false); void elegida(e.dataTransfer.files?.[0]); }}>
      <strong>Arrastrá acá el PDF de la factura</strong><span>o tocá para elegir el archivo (PDF o foto)</span>
    </div>
    <button className="cel-boton" onClick={camaraEnVivo}>Usar la cámara (celular o la de la compu)</button>
    <button className="cel-boton cel-secundario" onClick={() => entrada.current?.click()}>Sacar foto con el celular (factura sin QR)</button>
  </Pantalla>;
}
