"use client";

import { ChangeEvent, FormEvent, ReactNode, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { rangoMesActual } from "@/lib/fechas";
import { type EstadoLectura, ORIGEN, avisoFaltantes, campo, estadoDetalle, leyendo, pedirLectura, progresoLectura, resumenFaltantes } from "@/lib/seleccion";
import { ErrorVisible, Pestanas, Tabla, Vacio, Ventana, urlDeArchivo } from "./compartidos";
import { MiniaturaArchivo } from "./vista-archivo";
import { AgendaEntrevistas, ProcesoBusqueda } from "./seleccion-proceso";
import { type Etapa, NOMBRE_ETAPA } from "@/lib/seleccion-proceso";

type Busqueda = Record<string, unknown> & { id: string; nombre: string; perfil: string; definido_por: string; definido_en: string; edad_minima?: number | null; edad_maxima?: number | null; secundaria_completa?: boolean };
type Campo = { nombre: string; valor: string; fragmento_fuente?: string; fragmento?: string; verificado: boolean; origen?: "IA" | "LECTURA_AUTOMATICA" | "RRHH"; otra_lectura?: string };
type Resultado = { cumple?: boolean; requiere_revision?: boolean; puntaje: number; razones: string[] };
type EstadoCv = { estado: "DISPONIBLE" | "CONTRATADO" | "NO_CONVOCAR"; motivo?: string; por?: string; en?: string };
const ESTADO_CV: Record<string, string> = { DISPONIBLE: "Disponible", CONTRATADO: "Contratado", NO_CONVOCAR: "No volver a convocar" };
type Extra = EstadoLectura & { genero?: "F" | "M" | "X" | null; origen?: "CV" | "NOMBRE" | null; cargado_en?: string };
type Cv = Record<string, unknown> & Extra & { id: string; etapa?: Etapa | null; estado?: EstadoCv; nombre: string; requiere_revision: boolean; campos?: Campo[]; campos_pendientes?: string[]; resultado?: Resultado | null };
type Ficha = Extra & { id: string; tipo?: "imagen" | "pdf"; ficha_ia?: FichaIA | null; error_ia?: { error?: string } | null; estado?: EstadoCv; historial_estado?: Array<EstadoCv & { anterior: string }>; nombre: string; campos: Campo[]; pendientes: string[]; confirmaciones: Array<{ campo: string; valor: string; confirmado_por: string; confirmado_en: string }>; resultado?: Resultado | null };

const PERFILES: Record<string, string> = { BODEGA: "Bodega", MANTENIMIENTO: "Mantenimiento", ADMINISTRACION: "Administración" };
const RAZONES: Record<string, { texto: string; clase: string }> = { DENTRO: { texto: "Cumple", clase: "estado" }, FUERA: { texto: "No cumple", clase: "estado estado-alerta" }, REVISAR: { texto: "Revisar", clase: "estado estado-revisar" } };
const perfil = (p: string) => PERFILES[p] ?? p;
const mensaje = (e: unknown) => e instanceof Error ? e.message : "No se pudo completar la operación.";
const plural = (n: number, uno: string, varios: string) => `${n} ${n === 1 ? uno : varios}`;
const GENEROS: Record<string, string> = { F: "Femenino", M: "Masculino", X: "Otro" };
const genero = (c: Extra) => !c.genero ? (c.origen === "CV" ? "Lo indica el CV" : "Sin dato") : `${GENEROS[c.genero]}${c.origen === "NOMBRE" ? " (por el nombre)" : ""}`;
const faltantes = (c: Extra) => { const r = resumenFaltantes(c); return <span className={r.clase}>{r.texto}</span>; };

function requisitos(b: Busqueda) {
  const edad = b.edad_minima != null && b.edad_maxima != null ? `${b.edad_minima} a ${b.edad_maxima} años` : b.edad_minima != null ? `desde ${b.edad_minima} años` : b.edad_maxima != null ? `hasta ${b.edad_maxima} años` : "";
  return [`Experiencia en ${perfil(b.perfil).toLowerCase()}`, edad, b.secundaria_completa ? "secundaria completa" : ""].filter(Boolean).join(" · ");
}

function veredicto(r?: Resultado | null) {
  if (!r) return { texto: "Sin evaluar", clase: "estado estado-neutro" };
  if (r.cumple) return { texto: "Encaja", clase: "estado" };
  if (r.requiere_revision) return { texto: "Revisar a mano", clase: "estado estado-revisar" };
  return { texto: "No encaja", clase: "estado estado-alerta" };
}

function Razones({ razones }: { razones: string[] }): ReactNode {
  return <ul className="razones">{razones.map((r, i) => { const [prefijo, ...resto] = r.split(":"); const tipo = RAZONES[prefijo.trim()]; const texto = (tipo ? resto.join(":") : r).trim().replace(/\b(BODEGA|MANTENIMIENTO|ADMINISTRACION)\b/g, m => perfil(m).toLowerCase()); return <li key={i}>{tipo && <span className={tipo.clase}>{tipo.texto}</span>}<span>{texto.charAt(0).toUpperCase() + texto.slice(1)}</span></li>; })}</ul>;
}

function leerBase64(archivo: File) { return new Promise<string>((ok, mal) => { const l = new FileReader(); l.onerror = mal; l.onload = () => ok(String(l.result).split(",")[1]); l.readAsDataURL(archivo); }); }

type FichaIA = { nombre_completo?: string | null; localidad?: string | null; provincia?: string | null; resumen?: string | null; oficios?: string[]; estudios?: string[]; idiomas?: string[]; experiencia?: Array<{ puesto?: string | null; empresa?: string | null; periodo?: string | null }>; edad?: number | string | null; fecha_nacimiento?: string | null; nivel_estudios?: string | null; telefono?: string | null; email?: string | null };
type EstadoIA = { disponible: boolean; total: number; leidos: number; con_error?: number; en_cola?: number; en_espera?: number; en_pausa?: number; hechos?: number; lote?: number };
type Candidato = { id: string; encaje: "ALTO" | "MEDIO" | "BAJO"; motivos: string[]; faltan: string[]; nombre_archivo: string; nombre?: string | null; localidad?: string | null; resumen?: string | null };
const ENCAJE: Record<string, string> = { ALTO: "Encaja bien", MEDIO: "Puede encajar", BAJO: "Encaja poco" };
const tipoArchivo = (nombre: string, tipo?: "imagen" | "pdf") => /\.png$/i.test(nombre) ? "image/png" : /\.jpe?g$/i.test(nombre) ? "image/jpeg" : /\.webp$/i.test(nombre) ? "image/webp" : tipo === "imagen" ? "image/jpeg" : "application/pdf";

export function SeleccionGestion() {
  const [pestana, setPestana] = useState<"cvs" | "ia" | "busquedas" | "entrevistas" | "revision">("cvs");
  const [refrescarProceso, setRefrescarProceso] = useState(0);
  async function preseleccionar(cv: Cv) { setErrorBusqueda(""); try { await api(`seleccion/busquedas/${busqueda}/proceso/${cv.id}/etapa`, { method: "PUT", body: JSON.stringify({ etapa: "PRESELECCIONADO" }) }); await recargar(busqueda, e => setErrorBusqueda(mensaje(e))); setRefrescarProceso(n => n + 1); } catch (x) { setErrorBusqueda(mensaje(x)); } }
  const [iaEstado, setIaEstado] = useState<EstadoIA | null>(null); const [fichasIA, setFichasIA] = useState<Record<string, FichaIA>>({});
  const [pedido, setPedido] = useState(""); const [candidatos, setCandidatos] = useState<Candidato[] | null>(null); const [sinLeer, setSinLeer] = useState(0); const [buscandoIA, setBuscandoIA] = useState(false); const [errorIA, setErrorIA] = useState(""); const [progresoIA, setProgresoIA] = useState("");
  const [verBajos, setVerBajos] = useState(false); const [incluirMarcados, setIncluirMarcados] = useState(false); const [excluidos, setExcluidos] = useState(0);
  const [marcando, setMarcando] = useState<EstadoCv["estado"] | null>(null); const [errorMarca, setErrorMarca] = useState("");
  async function marcar(e: FormEvent<HTMLFormElement>) { e.preventDefault(); if (!ficha || !marcando) return; setErrorMarca(""); const f = new FormData(e.currentTarget); try { await api(`seleccion/cvs/${ficha.id}/estado`, { method: "PUT", body: JSON.stringify({ estado: marcando, motivo: String(f.get("motivo") || "") }) }); setMarcando(null); await abrir({ id: ficha.id, nombre: ficha.nombre } as Cv); await recargar(busqueda); } catch (x) { setErrorMarca(mensaje(x)); } }
  async function volverADisponible() { if (!ficha) return; try { await api(`seleccion/cvs/${ficha.id}/estado`, { method: "PUT", body: JSON.stringify({ estado: "DISPONIBLE", motivo: "" }) }); await abrir({ id: ficha.id, nombre: ficha.nombre } as Cv); await recargar(busqueda); } catch (x) { setErrorVentana(mensaje(x)); } }
  async function refrescarIA() { try { setIaEstado(await api("seleccion/ia/estado")); setFichasIA(await api("seleccion/ia/fichas")); } catch { setIaEstado(null); } }
  async function releerTodos() { setErrorIA(""); setProgresoIA("Preparando…"); try { const r = await api<{ encolados: number }>("seleccion/ia/releer", { method: "POST" }); setProgresoIA(r.encolados ? "" : "No hay currículums para volver a leer: ya están todos leídos."); await refrescarIA(); } catch (x) { setProgresoIA(""); setErrorIA(mensaje(x)); } }
  const enCola = iaEstado?.en_cola ?? 0;
  const huboCola = useRef(false);
  useEffect(() => { // mientras el servidor lee, se actualiza el avance; al terminar, la lista
    if (enCola > 0) { huboCola.current = true; const t = setTimeout(refrescarIA, 2500); return () => clearTimeout(t); }
    if (huboCola.current) { huboCola.current = false; void recargar(); }
  }, [iaEstado]);
  async function buscarIA(e: FormEvent<HTMLFormElement>) { e.preventDefault(); setErrorIA(""); setBuscandoIA(true); setCandidatos(null); setVerBajos(false); try { const r = await api<{ candidatos: Candidato[]; sin_leer: number }>("seleccion/ia/buscar", { method: "POST", body: JSON.stringify({ pedido, incluir_marcados: incluirMarcados, desde: desde || null, hasta: hasta || null }) }); setCandidatos(r.candidatos); setSinLeer(r.sin_leer); setExcluidos((r as { marcados_excluidos?: number }).marcados_excluidos ?? 0); } catch (x) { setErrorIA(mensaje(x)); } finally { setBuscandoIA(false); } }
  const [busquedas, setBusquedas] = useState<Busqueda[]>([]); const [cvs, setCvs] = useState<Cv[]>([]); const [revision, setRevision] = useState<Cv[]>([]); const [ranking, setRanking] = useState<Cv[]>([]);
  const [busqueda, setBusqueda] = useState(""); const [creando, setCreando] = useState(false); const [ficha, setFicha] = useState<Ficha | null>(null); const [original, setOriginal] = useState(""); const [subiendo, setSubiendo] = useState(false); const [aviso, setAviso] = useState(""); const [cargandoRanking, setCargandoRanking] = useState(false);
  const [error, setError] = useState(""); const [errorCreacion, setErrorCreacion] = useState(""); const [errorBusqueda, setErrorBusqueda] = useState(""); const [errorVentana, setErrorVentana] = useState("");
  const informar = (e: unknown) => setError(mensaje(e));
  const [desde, setDesde] = useState(() => rangoMesActual().desde); const [hasta, setHasta] = useState(() => rangoMesActual().hasta);
  const periodo = (unir: "?" | "&") => { const q = new URLSearchParams(); if (desde) q.set("desde", desde); if (hasta) q.set("hasta", hasta); const t = q.toString(); return t ? `${unir}${t}` : ""; };
  const abierta = busquedas.find(b => b.id === busqueda);
  async function recargar(id = busqueda, avisar: (e: unknown) => void = informar) { try { const [b, c, r, k] = await Promise.all([api<Busqueda[]>("seleccion/busquedas"), api<Cv[]>(`seleccion/cvs${periodo("?")}`), api<Cv[]>(`seleccion/revision${periodo("?")}`), id ? api<Cv[]>(`seleccion/cvs?busqueda_id=${id}${periodo("&")}`) : Promise.resolve([] as Cv[])]); setBusquedas(b); setCvs(c); setRevision(r); setRanking(k); } catch (e) { avisar(e); } }
  useEffect(() => { recargar(); refrescarIA(); }, []);
  useEffect(() => { if (!desde || !hasta || desde <= hasta) recargar(); }, [desde, hasta]);
  function abrirBusqueda(id: string) { setBusqueda(id); setRanking([]); setAviso(""); setErrorBusqueda(""); setCargandoRanking(true); recargar(id, e => setErrorBusqueda(mensaje(e))).finally(() => setCargandoRanking(false)); }
  function cerrarBusqueda() { setBusqueda(""); setRanking([]); setAviso(""); setErrorBusqueda(""); }
  async function crear(e: FormEvent<HTMLFormElement>) { e.preventDefault(); setErrorCreacion(""); const f = Object.fromEntries(new FormData(e.currentTarget)); try { const creada = await api<Busqueda>("seleccion/busquedas", { method: "POST", body: JSON.stringify({ ...f, edad_minima: f.edad_minima ? Number(f.edad_minima) : null, edad_maxima: f.edad_maxima ? Number(f.edad_maxima) : null, secundaria_completa: f.secundaria_completa === "on" }) }); setCreando(false); abrirBusqueda(creada.id); } catch (x) { setErrorCreacion(mensaje(x)); } }
  async function cargar(e: ChangeEvent<HTMLInputElement>, avisar: (e: unknown) => void) {
    const entrada = e.currentTarget; const archivos = entrada.files; if (!archivos?.length) return; setSubiendo(true); setAviso(""); avisar(null);
    try { const lote = await Promise.all(Array.from(archivos).map(async archivo => ({ nombre: archivo.name, contenido_base64: await leerBase64(archivo) }))); const r = await api<{ incorporados?: string[] }>("seleccion/cvs/lote", { method: "POST", body: JSON.stringify({ archivos: lote }) }); const n = r?.incorporados?.length ?? lote.length; setAviso(`${plural(n, "currículum cargado", "currículums cargados")}. ${iaEstado?.disponible ? "La IA los está leyendo; en unos segundos se completan los datos. " : ""}${busqueda ? "Abajo ves cómo quedó cada uno para esta búsqueda." : "Ya los podés ver en la lista."}`); await recargar(busqueda, avisar); void refrescarIA(); }
    catch (x) { avisar(x); } finally { setSubiendo(false); entrada.value = ""; }
  }
  const avisarBusqueda = (e: unknown) => setErrorBusqueda(e ? mensaje(e) : "");
  const avisarPagina = (e: unknown) => setError(e ? mensaje(e) : "");
  const [miniatura, setMiniatura] = useState<{ imagen: string | null; paginas: number | null }>({ imagen: null, paginas: null });
  const pedirFicha = (id: string) => api<Ficha>(`seleccion/cvs/${id}${busqueda ? `?busqueda_id=${busqueda}` : ""}`);
  const lecturaPedida = useRef<string | null>(null); // el CV que ya se mandó a leer al abrir el detalle
  async function abrir(cv: Cv) {
    setErrorVentana(""); let abiertaFicha = Boolean(ficha); const otro = cv.id !== ficha?.id; if (otro) { setOriginal(""); setMiniatura({ imagen: null, paginas: null }); }
    try {
      let datos = await pedirFicha(cv.id);
      if (pedirLectura(datos, lecturaPedida.current)) { // ver no lee: si la IA no lo leyó, se pide una vez con POST
        lecturaPedida.current = datos.id;
        try { await api(`seleccion/cvs/${datos.id}/releer?faltante=true`, { method: "POST" }); datos = await pedirFicha(cv.id); } catch { /* queda como está; se puede volver a leer a mano */ }
      }
      setFicha(datos); abiertaFicha = true;
      if (!otro && original) return;
      const o = await api<{ contenido_base64: string }>(`seleccion/cvs/${cv.id}/original`); setOriginal(urlDeArchivo(o.contenido_base64, tipoArchivo(datos.nombre, datos.tipo)));
      if (datos.tipo !== "imagen") { try { const m = await api<{ contenido_base64: string; paginas: number | null }>(`seleccion/cvs/${cv.id}/miniatura`); setMiniatura({ imagen: `data:image/png;base64,${m.contenido_base64}`, paginas: m.paginas }); } catch { /* sin miniatura: queda el ícono del PDF */ } }
    } catch (x) { if (abiertaFicha) setErrorVentana(mensaje(x)); else if (busqueda) setErrorBusqueda(mensaje(x)); else informar(x); }
  }
  useEffect(() => { // mientras la IA lee este currículum, el detalle se actualiza solo
    if (!ficha || !leyendo(ficha)) return;
    const id = ficha.id; const t = setTimeout(async () => { try { const datos = await pedirFicha(id); setFicha(f => f?.id === id ? datos : f); if (!leyendo(datos)) { void recargar(); void refrescarIA(); } } catch { /* se reintenta al volver a abrir */ } }, 3000);
    return () => clearTimeout(t);
  }, [ficha]);
  async function releerFicha() { if (!ficha) return; setErrorVentana(""); try { await api(`seleccion/cvs/${ficha.id}/releer`, { method: "POST" }); await abrir({ id: ficha.id, nombre: ficha.nombre } as Cv); } catch (x) { setErrorVentana(mensaje(x)); } }
  async function confirmar(c: Campo) { if (!ficha) return; try { await api(`seleccion/cvs/${ficha.id}/campos/${c.nombre}/confirmacion`, { method: "PUT", body: JSON.stringify({ valor: c.valor }) }); await abrir({ id: ficha.id } as Cv); } catch (x) { setErrorVentana(mensaje(x)); } }
  function cerrarFicha() { lecturaPedida.current = null; setFicha(null); setOriginal(""); setMiniatura({ imagen: null, paginas: null }); setErrorVentana(""); }
  const botonReleer = iaEstado && <button className="enlace" disabled={enCola > 0 || progresoIA === "Preparando…"} onClick={releerTodos}>Volver a leer los currículums</button>;
  const avance = progresoLectura(iaEstado) || progresoIA;
  const filasRanking: Array<Cv & { posicion: string }> = ranking.map((c, i) => ({ ...c, posicion: String(i + 1).padStart(3, "0") }));
  const cuenta = { encajan: ranking.filter(c => c.resultado?.cumple).length, revisar: ranking.filter(c => !c.resultado?.cumple && c.resultado?.requiere_revision).length, fuera: ranking.filter(c => c.resultado && !c.resultado.cumple && !c.resultado.requiere_revision).length };
  const botonSubir = (avisar: (e: unknown) => void, primario: boolean) => <label className={`carga${primario ? " carga-primaria" : ""}`} aria-disabled={subiendo}>{subiendo ? "Subiendo y leyendo…" : "Subir currículums (PDF o foto)"}<input type="file" multiple accept="application/pdf,image/png,image/jpeg,image/webp" disabled={subiendo} onChange={e => cargar(e, avisar)} /></label>;
  const verFicha = { clave: "abrir", titulo: "", valor: (f: Cv) => <button onClick={e => { e.stopPropagation(); abrir(f); }}>Ver ficha</button> } as const;
  return <>{error && <ErrorVisible mensaje={error} />}
    <div className="ayuda-contextual"><strong>Cómo funciona:</strong> subí los currículums que recibís (PDF o foto) y quedan guardados. Cuando necesites a alguien, escribí a quién buscás y la IA te propone candidatos explicando por qué. Marcá a quién contrataste o a quién no volver a convocar, así no vuelven a aparecer. La decisión es siempre de RRHH.</div>
    <section className="tarjeta periodo-compacto"><h3>Período de carga</h3>
      <p className="ayuda">Mostrá sólo los currículums que entraron al sistema entre estas fechas, por ejemplo los de esta temporada. Vale para la lista, las búsquedas y la búsqueda con IA.</p>
      <div className="form-linea"><label>Desde<input type="date" value={desde} max={hasta || undefined} onChange={e => setDesde(e.target.value)} /></label><label>Hasta<input type="date" value={hasta} min={desde || undefined} onChange={e => setHasta(e.target.value)} /></label>{(desde !== rangoMesActual().desde || hasta !== rangoMesActual().hasta) && <button onClick={() => { const r = rangoMesActual(); setDesde(r.desde); setHasta(r.hasta); }}>Volver al mes actual</button>}{(desde || hasta) && <button onClick={() => { setDesde(""); setHasta(""); }}>Ver todas las fechas</button>}</div>
      {desde && hasta && desde > hasta && <ErrorVisible mensaje="La fecha «Desde» no puede ser posterior a «Hasta»." />}
    </section>
    <Pestanas activa={pestana} cambiar={setPestana} opciones={[["cvs", "Currículums recibidos"], ["ia", "Buscar con IA"], ["busquedas", "Búsquedas y etapas"], ["entrevistas", "Entrevistas"], ["revision", `Para revisar a mano (${revision.length})`]] as const} />
    {pestana === "cvs" && <>
      <section className="tarjeta"><div className="titulo-fila"><h2>Currículums recibidos</h2>{botonSubir(avisarPagina, false)}</div><p className="ayuda">Todos los currículums cargados. Cada uno se evalúa contra todas las búsquedas abiertas. Tocá uno para ver los datos leídos y el original.</p>
        {iaEstado && <p className="ayuda lectura-ia-estado"><span>{iaEstado.disponible ? `${iaEstado.leidos} de ${iaEstado.total} leídos con IA${iaEstado.con_error ? ` · ${iaEstado.con_error} con error` : ""}.` : "La lectura con IA no está habilitada en este servidor: los datos salen de la lectura automática (texto y OCR)."}</span>{avance ? <span role="status">{avance}</span> : botonReleer}</p>}{errorIA && pestana === "cvs" && <ErrorVisible mensaje={errorIA} />}{!busqueda && aviso && <div className="aviso-exito" role="status">{aviso}</div>}
        {cvs.length ? <Tabla etiqueta="Currículums recibidos" filas={cvs} alElegir={f => abrir(f as Cv)} columnas={[{ clave: "nombre", titulo: "Archivo" }, { clave: "cargado_en", titulo: "Cargado", valor: f => f.cargado_en ? new Date(f.cargado_en).toLocaleDateString("es-AR") : "—" }, { clave: "datos_faltantes", titulo: "Datos faltantes", valor: f => faltantes(f) }, { clave: "genero", titulo: "Género", valor: f => genero(f) }, { clave: "estado", titulo: "Estado", valor: f => <span className={`estado estado-cv-${f.estado?.estado ?? "DISPONIBLE"}`}>{ESTADO_CV[f.estado?.estado ?? "DISPONIBLE"]}</span> }, { clave: "campos", titulo: "Datos leídos", valor: f => f.campos?.length ? f.campos.map(c => campo(c.nombre)).join(", ") : "Ninguno" }, verFicha]} /> : <Vacio>{desde || hasta ? "No hay currículums cargados en ese período." : "Todavía no se cargó ningún currículum. Abrí una búsqueda y tocá «Subir currículums»."}</Vacio>}</section>
    </>}
    {pestana === "ia" && <>
    <section className="tarjeta buscador-ia"><h2>Buscar candidatos</h2>
      <p className="ayuda">Escribí con tus palabras a quién necesitás. La IA lee los currículums cargados y te propone quiénes encajan, explicando por qué. La decisión es siempre de RRHH.</p>
      {iaEstado && !iaEstado.disponible && <p className="ayuda">La lectura con IA no está habilitada en este servidor.</p>}
      <form onSubmit={buscarIA} className="form-buscador"><textarea value={pedido} onChange={e => setPedido(e.target.value)} rows={3} minLength={5} required placeholder="Ej.: Necesito un capataz de finca con experiencia en cosecha que viva cerca de Caucete" /><button className="primario" disabled={buscandoIA || !iaEstado?.disponible}>{buscandoIA ? "Buscando…" : "Buscar candidatos"}</button><label className="casilla"><input type="checkbox" checked={incluirMarcados} onChange={e => setIncluirMarcados(e.target.checked)} /> Incluir también contratados y «no volver a convocar»</label></form>
      {iaEstado && <p className="ayuda lectura-ia-estado"><span>{iaEstado.leidos} de {iaEstado.total} currículums leídos con IA.</span>{avance ? <span role="status">{avance}</span> : iaEstado.disponible && botonReleer}</p>}
      {errorIA && <ErrorVisible mensaje={errorIA} />}
      {candidatos && (candidatos.length ? <><ul className="candidatos">{candidatos.filter(c => verBajos || c.encaje !== "BAJO").map(c => <li key={c.id} className={`candidato encaje-${c.encaje}`} tabIndex={0} onClick={() => abrir({ id: c.id, nombre: c.nombre_archivo } as Cv)} onKeyDown={e => { if (e.key === "Enter") abrir({ id: c.id, nombre: c.nombre_archivo } as Cv); }}>
        <div className="titulo-fila"><strong>{c.nombre || c.nombre_archivo}</strong><span>{(c as Candidato & { estado?: EstadoCv }).estado?.estado && (c as Candidato & { estado?: EstadoCv }).estado?.estado !== "DISPONIBLE" && <span className={`estado estado-cv-${(c as Candidato & { estado?: EstadoCv }).estado?.estado}`}>{ESTADO_CV[(c as Candidato & { estado?: EstadoCv }).estado!.estado]}</span>} <span className={`estado estado-${c.encaje}`}>{ENCAJE[c.encaje]}</span></span></div>
        {(c.localidad || c.resumen) && <p className="ayuda">{[c.localidad, c.resumen].filter(Boolean).join(" · ")}</p>}
        {c.motivos.length > 0 && <ul className="motivos">{c.motivos.map((m, i) => <li key={i} className="cumple">{m}</li>)}</ul>}
        {c.faltan.length > 0 && <ul className="motivos">{c.faltan.map((m, i) => <li key={i} className="falta">{m}</li>)}</ul>}
      </li>)}</ul>{!verBajos && candidatos.some(c => c.encaje === "BAJO") && <button className="enlace" onClick={() => setVerBajos(true)}>Ver también los {candidatos.filter(c => c.encaje === "BAJO").length} que encajan poco</button>}</> : <Vacio>No hay currículums leídos con IA para comparar.</Vacio>)}
      {candidatos && excluidos > 0 && <p className="ayuda">No se tuvieron en cuenta {excluidos} currículums marcados como contratados o «no volver a convocar».</p>}
      {candidatos && sinLeer > 0 && <p className="ayuda">Quedaron {sinLeer} currículums sin leer con IA que no entraron en esta búsqueda.</p>}
    </section>
    </>}
    {pestana === "busquedas" && <>
      <section className="tarjeta"><div className="titulo-fila"><h2>Búsquedas</h2><button className="primario" onClick={() => { setErrorCreacion(""); setCreando(true); }}>Nueva búsqueda</button></div>
        {busquedas.length ? <><p className="ayuda">Tocá una búsqueda para ver el ranking, los postulantes de cada etapa, el link para postularse, las entrevistas y el ingreso.</p><Tabla etiqueta="Búsquedas" filas={busquedas} alElegir={b => abrirBusqueda(b.id)} columnas={[{ clave: "nombre", titulo: "Puesto" }, { clave: "perfil", titulo: "Perfil", valor: b => perfil(b.perfil) }, { clave: "edad_minima", titulo: "Requisitos", valor: b => requisitos(b) }, { clave: "definido_por", titulo: "Abierta por" }, { clave: "definido_en", titulo: "Fecha", valor: b => new Date(b.definido_en).toLocaleDateString("es-AR") }]} /></> : <Vacio>Todavía no hay búsquedas. Tocá «Nueva búsqueda» para definir el puesto y sus requisitos.</Vacio>}</section>
    </>}
    {pestana === "entrevistas" && <AgendaEntrevistas />}
    {pestana === "revision" && <>
      <section className="tarjeta"><div className="titulo-fila"><h2>Para revisar a mano</h2>{revision.length > 0 && <span className="estado estado-revisar">{plural(revision.length, "pendiente", "pendientes")}</span>}</div><p className="ayuda">Currículums en los que ni la IA ni la lectura automática encontraron algún dato. Abrilos y completá la revisión mirando el original.</p>{revision.length ? <Tabla etiqueta="Para revisar a mano" filas={revision} alElegir={f => abrir(f as Cv)} columnas={[{ clave: "nombre", titulo: "Archivo" }, { clave: "campos_pendientes", titulo: "Sin encontrar", valor: f => leyendo(f) ? "Leyendo con IA…" : f.campos_pendientes?.length ? f.campos_pendientes.map(campo).join(", ") : "—" }, verFicha]} /> : <Vacio>No hay currículums pendientes de revisión.</Vacio>}</section>
    </>}
    {creando && <Ventana tamano="chica" titulo="Nueva búsqueda" cerrar={() => setCreando(false)}>{errorCreacion && <ErrorVisible mensaje={errorCreacion} />}<p className="ayuda">Definí el puesto y los requisitos. Después vas a poder subir los currículums y ver quién encaja.</p><form className="form-grid seleccion-form" onSubmit={crear}><label className="campo-ancho">Nombre del puesto<input name="nombre" required placeholder="Ej.: Operario de bodega, vendimia 2027" /></label><label className="campo-ancho">Perfil<select name="perfil">{Object.entries(PERFILES).map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label><label>Edad mínima<input name="edad_minima" type="number" min="0" placeholder="Sin mínimo" /></label><label>Edad máxima<input name="edad_maxima" type="number" min="0" placeholder="Sin máximo" /></label><label className="campo-ancho"><input name="secundaria_completa" type="checkbox" /><span>Exigir secundaria completa</span></label><div className="acciones campo-ancho"><button type="button" onClick={() => setCreando(false)}>Cancelar</button><button className="primario">Crear búsqueda</button></div></form></Ventana>}
    {busqueda && <Ventana tamano="amplia" titulo={abierta ? `Búsqueda: ${abierta.nombre}` : "Búsqueda"} cerrar={cerrarBusqueda}>
      {abierta && <p className="ayuda">{requisitos(abierta)} · abierta por {abierta.definido_por} el {new Date(abierta.definido_en).toLocaleDateString("es-AR")}</p>}
      <ProcesoBusqueda busquedaId={busqueda} refrescar={refrescarProceso} abrirCv={id => void abrir({ id } as Cv)} ranking={<>
      <div className="seleccion-subir">{botonSubir(avisarBusqueda, true)}<p>Podés elegir varios PDF a la vez. El sistema los lee y los ordena según los requisitos de esta búsqueda.</p></div>
      {errorBusqueda && <ErrorVisible mensaje={errorBusqueda} />}{aviso && <div className="aviso-exito" role="status">{aviso}</div>}
      {ranking.length ? <><div className="seleccion-resumen"><span className="estado">{plural(cuenta.encajan, "encaja", "encajan")}</span><span className="estado estado-revisar">{cuenta.revisar} para revisar a mano</span><span className="estado estado-alerta">{plural(cuenta.fuera, "no encaja", "no encajan")}</span></div>
        <p className="preliminar">El orden es una ayuda, no una decisión: se arma con datos leídos automáticamente y todavía sin confirmar. Tocá un currículum para compararlo con el PDF y confirmar los datos.</p>
        <Tabla etiqueta="Ranking de la búsqueda" porPagina={10} filas={filasRanking} alElegir={f => abrir(f)} columnas={[{ clave: "posicion", titulo: "#", valor: f => Number(f.posicion) }, { clave: "nombre", titulo: "Currículum" }, { clave: "resultado", titulo: "Resultado", valor: f => { const v = veredicto(f.resultado); return <span className={v.clase}>{v.texto}</span>; } }, { clave: "motivo", titulo: "Por qué", valor: f => f.resultado?.razones?.length ? <Razones razones={f.resultado.razones} /> : "Sin evaluación" }, { clave: "puntaje", titulo: "Requisitos cumplidos", valor: f => f.resultado ? `${f.resultado.puntaje} de ${f.resultado.razones.length}` : "—" }, { clave: "etapa", titulo: "Proceso", valor: f => f.etapa ? <span className="estado estado-neutro">{NOMBRE_ETAPA[f.etapa]}</span> : f.estado?.estado === "NO_CONVOCAR" ? "—" : <button onClick={e => { e.stopPropagation(); void preseleccionar(f); }}>Preseleccionar</button> }, verFicha]} /></>
        : cargandoRanking ? <Vacio>Cargando los currículums de esta búsqueda…</Vacio> : <Vacio>Todavía no subiste currículums para esta búsqueda. Tocá «Subir currículums».</Vacio>}
      </>} />
    </Ventana>}
    {ficha && <Ventana tamano="amplia" titulo={`Currículum: ${ficha.nombre}`} cerrar={cerrarFicha}><section className={`estado-cv-panel estado-cv-panel-${ficha.estado?.estado ?? "DISPONIBLE"}`}><div><strong>{ESTADO_CV[ficha.estado?.estado ?? "DISPONIBLE"]}</strong>{ficha.estado?.motivo && <span> · {ficha.estado.motivo}</span>}{ficha.estado?.por && <small> — marcado por {ficha.estado.por} el {new Date(ficha.estado.en ?? "").toLocaleDateString("es-AR")}</small>}</div><div className="acciones">{(ficha.estado?.estado ?? "DISPONIBLE") === "DISPONIBLE" ? <><button onClick={() => { setErrorMarca(""); setMarcando("CONTRATADO"); }}>Marcar como contratado</button><button className="peligro" onClick={() => { setErrorMarca(""); setMarcando("NO_CONVOCAR"); }}>No volver a convocar</button></> : <button onClick={volverADisponible}>Volver a disponible</button>}</div></section>{(() => { const aviso = avisoFaltantes(ficha, ficha.error_ia?.error); return aviso ? <div className="aviso-faltantes" role={leyendo(ficha) ? "status" : "alert"}>{aviso}</div> : null; })()}<p className="ayuda">Género: {genero(ficha)}{ficha.cargado_en && ` · Cargado el ${new Date(ficha.cargado_en).toLocaleDateString("es-AR")}`}</p>{(ficha.ficha_ia ?? fichasIA[ficha.id]) && (() => { const f = (ficha.ficha_ia ?? fichasIA[ficha.id])!; return <section className="ficha-ia"><h3>Lo que leyó la IA</h3>{f.resumen && <p>{f.resumen}</p>}<dl className="ficha">{f.nombre_completo && <div><dt>Nombre</dt><dd>{f.nombre_completo}</dd></div>}{f.localidad && <div><dt>Localidad</dt><dd>{f.localidad}</dd></div>}{f.edad != null && f.edad !== "" && <div><dt>Edad</dt><dd>{String(f.edad)}</dd></div>}{f.fecha_nacimiento && <div><dt>Fecha de nacimiento</dt><dd>{f.fecha_nacimiento}</dd></div>}{f.nivel_estudios && <div><dt>Nivel de estudios</dt><dd>{f.nivel_estudios}</dd></div>}{(f.telefono || f.email) && <div><dt>Contacto</dt><dd>{[f.telefono, f.email].filter(Boolean).join(" · ")}</dd></div>}{f.oficios?.length ? <div><dt>Oficios</dt><dd>{f.oficios.join(", ")}</dd></div> : null}{f.estudios?.length ? <div><dt>Estudios</dt><dd>{f.estudios.join(" · ")}</dd></div> : null}{f.idiomas?.length ? <div><dt>Idiomas</dt><dd>{f.idiomas.join(", ")}</dd></div> : null}</dl>{f.experiencia?.length ? <><h4>Experiencia</h4><ul>{f.experiencia.map((x, i) => <li key={i}>{[x.puesto, x.empresa, x.periodo].filter(Boolean).join(" · ")}</li>)}</ul></> : null}<p className="ayuda">Revisalo contra el original antes de decidir.</p></section>; })()}{errorVentana && <ErrorVisible mensaje={errorVentana} />}
      {ficha.resultado && abierta && <div className="ficha-resultado"><div className="titulo-fila"><h3>Para «{abierta.nombre}»</h3>{(() => { const v = veredicto(ficha.resultado); return <span className={v.clase}>{v.texto}</span>; })()}</div><Razones razones={ficha.resultado.razones} /></div>}
      <div className="ficha-doble"><div><p className="ayuda">Compará cada dato con el original y confirmalo. Nada cuenta como confirmado hasta que lo hagas vos.</p>
        <p className="ayuda lectura-ia-estado"><span>{estadoDetalle(ficha)}</span>{!leyendo(ficha) && <button className="enlace" onClick={releerFicha}>Volver a leer este currículum</button>}</p>
        {(() => { const otros = ficha.pendientes.filter(p => !(ficha.datos_faltantes ?? []).includes(p)); return otros.length > 0 && !leyendo(ficha) && (ficha.texto_leido !== false || ficha.lectura_ia === "LEIDO") ? <p className="preliminar">{ficha.motivo_faltantes === "NO_LO_ENCONTRO" ? "Tampoco se encontró" : "Tampoco se pudo leer"}: {otros.map(campo).join(", ")}. Buscalo en el original.</p> : null; })()}
        {ficha.campos.length ? ficha.campos.map(c => { const hecha = ficha.confirmaciones.find(x => x.campo === c.nombre); const fragmento = c.fragmento_fuente ?? c.fragmento; return <article className="campo-extraido" key={c.nombre}><span className="ayuda">{campo(c.nombre)}</span><strong>{c.valor}</strong>{c.origen === "IA" ? <p className="origen">{ORIGEN.IA}{c.otra_lectura ? ` · la lectura automática leyó: “${c.otra_lectura}”` : ""}</p> : fragmento && <p>Leído en el archivo: “{fragmento}”</p>}{hecha ? <span className="estado">Confirmado por {hecha.confirmado_por}</span> : <div className="acciones-inlinea"><span className="estado estado-revisar">Sin confirmar</span><button onClick={() => confirmar(c)}>Confirmar este dato</button></div>}</article>; }) : <Vacio>{leyendo(ficha) ? "La IA está leyendo este currículum; en unos segundos aparecen los datos." : "El sistema todavía no pudo leer datos de este currículum. Miralo en el original o tocá «Volver a leer este currículum»."}</Vacio>}</div>
        {original ? <MiniaturaArchivo archivo={{ nombre: ficha.nombre, tipo: ficha.tipo ?? "pdf", url: original, miniatura: miniatura.imagen, paginas: miniatura.paginas }} /> : <Vacio>Cargando el original…</Vacio>}</div>
    </Ventana>}
  {marcando && ficha && <Ventana tamano="chica" titulo={marcando === "CONTRATADO" ? "Marcar como contratado" : "No volver a convocar"} cerrar={() => setMarcando(null)}>
      <p className="ayuda">{marcando === "CONTRATADO" ? "No va a aparecer en las próximas búsquedas." : "Escribí un motivo laboral concreto (por ejemplo, «abandonó el puesto en la cosecha 2025»). Nunca motivos personales. Queda registrado quién lo marcó y se puede revertir."}</p>
      {errorMarca && <ErrorVisible mensaje={errorMarca} />}
      <form className="form-grid" onSubmit={marcar}><label>{marcando === "CONTRATADO" ? "Puesto en el que entró" : "Motivo laboral"}<input name="motivo" required minLength={marcando === "NO_CONVOCAR" ? 10 : 2} maxLength={500} autoFocus /></label><div className="acciones"><button type="button" onClick={() => setMarcando(null)}>Cancelar</button><button className={marcando === "NO_CONVOCAR" ? "peligro" : "primario"}>Guardar</button></div></form>
    </Ventana>}
  </>;
}
