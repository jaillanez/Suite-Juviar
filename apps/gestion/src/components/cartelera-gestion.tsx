"use client";

// Cartelera del personal (infra/056): RRHH publica avisos que le llegan a cada persona por WhatsApp
// o por mail (uno por persona) y ve quién confirmó que los leyó.

import { FormEvent, useEffect, useState } from "react";
import { abrirArchivo, api, descargarArchivo } from "@/lib/api";
import { fechaLocal, hoyLocal, rangoMesActual } from "@/lib/fechas";
import { Confirmacion, ErrorVisible, Pestanas, Tabla, Vacio, Ventana } from "./compartidos";

type Resumen = { destinatarios: number; por_whatsapp: number; por_mail: number; sin_contacto: number; enviados: number; en_espera: number; errores: number; entregados: number; leidos: number; pendientes: number };
type Aviso = Record<string, unknown> & {
  id: string; titulo: string; texto: string; remitente: string; desde: string; hasta: string; pide_confirmacion: boolean;
  adjunto_nombre: string | null; adjunto_tipo: string | null; creado_por: string; creado_en: string; estado: "vigente" | "programado" | "vencido" | "dado_de_baja";
  en_dmz: boolean; error_dmz: string | null; resumen: Resumen;
};
type Destinatario = Record<string, unknown> & {
  legajo: string; empresa: string; nombre: string; sector: string; puesto: string; canal: "whatsapp" | "mail" | "sin_contacto";
  celular: string; correo: string | null; estado: string; enviado_en: string | null; entregado_en: string | null; leido_en: string | null; leido_por: string | null; error: string | null;
};
type Detalle = Aviso & { destinatarios: Destinatario[] };
type Opciones = { empresas: string[]; sectores: string[]; puestos: string[] };
type Persona = { clave: string; legajo: string; empresa: string; nombre: string; sector: string; puesto: string };
type VistaPrevia = { total: number; por_whatsapp: number; por_mail: number; sin_contacto: number };
type Parametros = { canal_preferido: "whatsapp" | "mail"; tope_whatsapp_hora: number; tope_mail_hora: number; adjunto_max_mb: number; remitente: string; dias_vigencia: number; url_enlace: string; actualizado_por: string | null; actualizado_en: string | null };

const ESTADOS_AVISO: Record<Aviso["estado"], string> = { vigente: "Vigente", programado: "Empieza más adelante", vencido: "Vencido", dado_de_baja: "Dado de baja" };
const ESTADOS: Record<string, string> = { por_enviar: "Por enviar", en_cola: "En la cola del WhatsApp", enviado: "Enviado", error: "No salió", cancelado: "No se mandó", sin_contacto: "Sin celular ni mail" };
const CANALES: Record<string, string> = { whatsapp: "WhatsApp", mail: "Mail", sin_contacto: "Sin contacto" };
const texto = (x: unknown, defecto = "No se pudo completar la operación.") => x instanceof Error ? x.message : defecto;
const momento = (v: string | null | undefined) => v ? new Date(v).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" }) : "—";
const dia = (v: string) => new Date(`${v}T12:00:00`).toLocaleDateString("es-AR");
const sumarDias = (base: string, dias: number) => { const d = new Date(`${base}T12:00:00`); d.setDate(d.getDate() + dias); return fechaLocal(d); };

async function base64(archivo: Blob) {
  return new Promise<string>((ok, mal) => { const lector = new FileReader(); lector.onerror = mal; lector.onload = () => ok(String(lector.result).split(",")[1]); lector.readAsDataURL(archivo); });
}

/** Lista de casillas para elegir varios valores (empresas, sectores o puestos). */
function Elegir({ titulo, valores, elegidos, cambiar }: { titulo: string; valores: string[]; elegidos: string[]; cambiar: (v: string[]) => void }) {
  if (!valores.length) return null;
  return <fieldset className="contactos-lista"><legend>{titulo}</legend>
    {valores.map(v => <label key={v} className="casilla"><input type="checkbox" checked={elegidos.includes(v)}
      onChange={e => cambiar(e.target.checked ? [...elegidos, v] : elegidos.filter(x => x !== v))} />{v}</label>)}
  </fieldset>;
}

function NuevoAviso({ cerrar, publicado }: { cerrar: () => void; publicado: (a: Aviso) => void }) {
  const [parte, setParte] = useState<"aviso" | "destinatarios">("aviso");
  const [parametros, setParametros] = useState<Parametros | null>(null); const [opciones, setOpciones] = useState<Opciones>({ empresas: [], sectores: [], puestos: [] });
  const [titulo, setTitulo] = useState(""); const [cuerpo, setCuerpo] = useState(""); const [archivo, setArchivo] = useState<File | null>(null);
  const [desde, setDesde] = useState(hoyLocal()); const [hasta, setHasta] = useState(hoyLocal()); const [pide, setPide] = useState(true);
  const [todos, setTodos] = useState(true); const [empresas, setEmpresas] = useState<string[]>([]); const [sectores, setSectores] = useState<string[]>([]); const [puestos, setPuestos] = useState<string[]>([]);
  const [sueltas, setSueltas] = useState<Persona[]>([]); const [busqueda, setBusqueda] = useState(""); const [encontradas, setEncontradas] = useState<Persona[]>([]);
  const [vista, setVista] = useState<VistaPrevia | null>(null); const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false);

  useEffect(() => {
    api<Parametros>("cartelera/parametros").then(p => { setParametros(p); setHasta(sumarDias(hoyLocal(), p.dias_vigencia)); }).catch(x => setError(texto(x)));
    api<Opciones>("cartelera/opciones").then(setOpciones).catch(x => setError(texto(x)));
  }, []);
  const criterios = { todos, empresas: todos ? [] : empresas, sectores: todos ? [] : sectores, puestos: todos ? [] : puestos, personas: todos ? [] : sueltas.map(p => p.clave) };
  const claveCriterios = JSON.stringify(criterios);
  // Cuántos lo van a recibir: se recalcula cada vez que cambia a quién le llega.
  useEffect(() => {
    const vacio = !todos && !empresas.length && !sectores.length && !puestos.length && !sueltas.length;
    if (vacio) { setVista(null); return; }
    const espera = setTimeout(() => {
      api<VistaPrevia>("cartelera/vista-previa", { method: "POST", body: claveCriterios }).then(setVista).catch(x => { setVista(null); setError(texto(x)); });
    }, 300);
    return () => clearTimeout(espera);
  }, [claveCriterios]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (busqueda.trim().length < 2) { setEncontradas([]); return; }
    const espera = setTimeout(() => { api<Persona[]>(`cartelera/personas?q=${encodeURIComponent(busqueda.trim())}`).then(setEncontradas).catch(() => setEncontradas([])); }, 300);
    return () => clearTimeout(espera);
  }, [busqueda]);

  async function publicar(e: FormEvent) {
    e.preventDefault(); setError("");
    if (titulo.trim().length < 3 || !cuerpo.trim()) { setParte("aviso"); setError("Completá el título y el texto del aviso."); return; }
    if (archivo && parametros && archivo.size > parametros.adjunto_max_mb * 1024 * 1024) { setParte("aviso"); setError(`El adjunto pesa más de ${parametros.adjunto_max_mb} MB.`); return; }
    if (!vista?.total) { setParte("destinatarios"); setError("Elegí a quién le llega el aviso."); return; }
    setOcupado(true);
    try {
      const adjunto = archivo ? { nombre: archivo.name, contenido_base64: await base64(archivo) } : null;
      publicado(await api<Aviso>("cartelera/avisos", { method: "POST", body: JSON.stringify({ titulo, texto: cuerpo, desde, hasta, pide_confirmacion: pide, criterios, adjunto }) }));
    } catch (x) { setError(texto(x, "No se pudo publicar.")); }
    setOcupado(false);
  }

  return <Ventana titulo="Nuevo aviso" tamano="amplia" cerrar={cerrar}><form className="formulario-ventana" onSubmit={publicar}>
    <Pestanas chica activa={parte} cambiar={setParte} opciones={[["aviso", "Aviso"], ["destinatarios", "A quién le llega"]] as const} />
    {error && <ErrorVisible mensaje={error} />}
    {parte === "aviso" && <div className="form-grid">
      <label>Título<input value={titulo} onChange={e => setTitulo(e.target.value)} required minLength={3} maxLength={120} placeholder="Cambio de horario del comedor" /></label>
      <label style={{ gridColumn: "1 / -1" }}>Texto<textarea value={cuerpo} onChange={e => setCuerpo(e.target.value)} required maxLength={4000} rows={7} /></label>
      <label>Adjunto <span className="ayuda">(opcional: PDF o imagen, hasta {parametros?.adjunto_max_mb ?? 5} MB)</span><input type="file" accept="application/pdf,image/jpeg,image/png,image/webp" onChange={e => setArchivo(e.target.files?.[0] ?? null)} /></label>
      <label>Vigente desde<input type="date" required value={desde} min={hoyLocal()} onChange={e => setDesde(e.target.value || hoyLocal())} /></label>
      <label>Vigente hasta<input type="date" required value={hasta} min={desde} onChange={e => setHasta(e.target.value || desde)} /></label>
      <label className="casilla"><input type="checkbox" checked={pide} onChange={e => setPide(e.target.checked)} />Pedir confirmación de lectura («Leído» en WhatsApp o «Ya lo leí» en el enlace)</label>
      <p className="ayuda" style={{ gridColumn: "1 / -1" }}>Sale desde el primer día de la vigencia. El enlace personal muestra el aviso completo con el adjunto hasta el último día; después deja de mostrarse.</p>
    </div>}
    {parte === "destinatarios" && <div className="form-grid">
      <label className="casilla"><input type="radio" name="quienes" checked={todos} onChange={() => setTodos(true)} />Todo el personal</label>
      <label className="casilla"><input type="radio" name="quienes" checked={!todos} onChange={() => setTodos(false)} />Elegir por empresa, sector, puesto o personas</label>
      {!todos && <>
        <Elegir titulo="Empresa" valores={opciones.empresas} elegidos={empresas} cambiar={setEmpresas} />
        <Elegir titulo="Sector" valores={opciones.sectores} elegidos={sectores} cambiar={setSectores} />
        <Elegir titulo="Puesto" valores={opciones.puestos} elegidos={puestos} cambiar={setPuestos} />
        <div style={{ gridColumn: "1 / -1" }}>
          <label>Sumar personas sueltas<input value={busqueda} onChange={e => setBusqueda(e.target.value)} placeholder="Apellido o legajo" /></label>
          {encontradas.filter(p => !sueltas.some(s => s.clave === p.clave)).map(p => <button type="button" key={p.clave} onClick={() => { setSueltas([...sueltas, p]); setBusqueda(""); }}>+ {p.nombre} ({p.legajo} · {p.empresa})</button>)}
          {sueltas.map(p => <button type="button" key={p.clave} onClick={() => setSueltas(sueltas.filter(s => s.clave !== p.clave))} aria-label={`Quitar a ${p.nombre}`}>✕ {p.nombre} ({p.legajo})</button>)}
        </div>
        <p className="ayuda" style={{ gridColumn: "1 / -1" }}>Si elegís empresa, sector y puesto, le llega a quien cumple los tres (dentro de cada uno, cualquiera de los marcados). Las personas sueltas se suman siempre.</p>
      </>}
    </div>}
    <p className="aviso-exito" role="status">{vista ? `Lo van a recibir ${vista.total} personas: ${vista.por_whatsapp} por WhatsApp, ${vista.por_mail} por mail${vista.sin_contacto ? ` y ${vista.sin_contacto} sin celular ni mail (no les llega)` : ""}.` : "Elegí a quién le llega para ver cuántas personas lo reciben."}</p>
    <div className="acciones"><button type="button" onClick={cerrar}>Cancelar</button><button className="primario" disabled={ocupado || !vista?.total}>{ocupado ? "Publicando…" : "Publicar"}</button></div>
  </form></Ventana>;
}

function VentanaAviso({ id, cerrar, cambio }: { id: string; cerrar: () => void; cambio: () => void }) {
  const [aviso, setAviso] = useState<Detalle | null>(null); const [error, setError] = useState(""); const [exito, setExito] = useState("");
  const [preguntar, setPreguntar] = useState<"reenviar" | "baja" | null>(null);
  async function cargar() { try { setAviso(await api<Detalle>(`cartelera/avisos/${id}`)); } catch (x) { setError(texto(x)); } }
  useEffect(() => { void cargar(); }, [id]); // eslint-disable-line react-hooks/exhaustive-deps
  async function hacer(accion: "reenviar" | "baja") {
    setPreguntar(null); setError(""); setExito("");
    try {
      if (accion === "reenviar") { const r = await api<{ reenviados: number }>(`cartelera/avisos/${id}/reenviar`, { method: "POST" }); setExito(`Se vuelve a mandar a ${r.reenviados} personas.`); }
      else { await api(`cartelera/avisos/${id}/baja`, { method: "POST" }); setExito("El aviso quedó dado de baja."); }
      await cargar(); cambio();
    } catch (x) { setError(texto(x)); }
  }
  if (!aviso) return <Ventana titulo="Aviso" cerrar={cerrar}>{error ? <ErrorVisible mensaje={error} /> : <p className="ayuda">Cargando…</p>}</Ventana>;
  const r = aviso.resumen; const vigente = aviso.estado === "vigente";
  return <Ventana titulo={aviso.titulo} tamano="amplia" cerrar={cerrar}>
    {error && <ErrorVisible mensaje={error} />}
    {exito && <p className="aviso-exito">{exito}</p>}
    {aviso.error_dmz && <ErrorVisible mensaje={aviso.error_dmz} />}
    <dl className="ficha">
      <div><dt>Estado</dt><dd>{ESTADOS_AVISO[aviso.estado]}</dd></div>
      <div><dt>Vigencia</dt><dd>{dia(aviso.desde)} al {dia(aviso.hasta)}</dd></div>
      <div><dt>Publicó</dt><dd>{aviso.creado_por} · {momento(aviso.creado_en)}</dd></div>
      <div><dt>Destinatarios</dt><dd>{r.destinatarios} ({r.por_whatsapp} WhatsApp · {r.por_mail} mail · {r.sin_contacto} sin contacto)</dd></div>
      <div><dt>Enviados</dt><dd>{r.enviados}{r.en_espera ? ` · ${r.en_espera} esperando` : ""}{r.errores ? ` · ${r.errores} no salieron` : ""}</dd></div>
      <div><dt>Entregados</dt><dd>{r.entregados} <span className="ayuda">(sólo lo informa WhatsApp)</span></dd></div>
      <div><dt>Leídos</dt><dd>{r.leidos}</dd></div>
      <div><dt>Pendientes</dt><dd>{aviso.pide_confirmacion ? r.pendientes : "No pide confirmación"}</dd></div>
    </dl>
    <div className="acciones">
      {aviso.adjunto_tipo && <button onClick={() => void abrirArchivo(`cartelera/avisos/${id}/adjunto`)}>Ver adjunto</button>}
      <button onClick={() => void descargarArchivo(`cartelera/avisos/${id}/csv`, `cartelera_${aviso.desde}.csv`).catch(x => setError(texto(x)))}>Exportar CSV</button>
      {vigente && <button onClick={() => setPreguntar("reenviar")}>Reenviar a los pendientes</button>}
      {aviso.estado !== "dado_de_baja" && aviso.estado !== "vencido" && <button className="peligro" onClick={() => setPreguntar("baja")}>Dar de baja</button>}
    </div>
    <Tabla etiqueta="Personas del aviso" filas={aviso.destinatarios} porPagina={12} columnas={[
      { clave: "nombre", titulo: "Persona", valor: d => `${d.nombre} (${d.legajo} · ${d.empresa})` },
      { clave: "sector", titulo: "Sector y puesto", valor: d => [d.sector, d.puesto].filter(Boolean).join(" · ") || "—" },
      { clave: "canal", titulo: "Canal", valor: d => d.canal === "whatsapp" ? `WhatsApp ${d.celular}` : d.canal === "mail" ? `Mail ${d.correo ?? ""}` : CANALES[d.canal] },
      { clave: "estado", titulo: "Envío", valor: d => `${ESTADOS[d.estado] ?? d.estado}${d.enviado_en ? ` · ${momento(d.enviado_en)}` : ""}${d.error ? ` · ${d.error}` : ""}` },
      { clave: "entregado_en", titulo: "Entregado", valor: d => momento(d.entregado_en) },
      { clave: "leido_en", titulo: "Leído", valor: d => d.leido_en ? `${momento(d.leido_en)} · ${d.leido_por === "whatsapp" ? "WhatsApp" : "enlace"}` : "—" },
    ]} />
    <Confirmacion abierto={preguntar === "reenviar"} titulo="¿Reenviar a los pendientes?" detalle="Le vuelve a llegar a quien todavía no lo leyó, con un enlace nuevo (el anterior deja de servir). Sale respetando el tope por hora." confirmar={() => void hacer("reenviar")} cancelar={() => setPreguntar(null)} />
    <Confirmacion abierto={preguntar === "baja"} titulo="¿Dar de baja el aviso?" detalle="El enlace deja de mostrarlo, ya no se puede confirmar y lo que todavía no salió no se manda." confirmar={() => void hacer("baja")} cancelar={() => setPreguntar(null)} />
  </Ventana>;
}

/** WhatsApp del personal → «Cartelera». */
export function CarteleraGestion() {
  const [rango, setRango] = useState(rangoMesActual()); const [avisos, setAvisos] = useState<Aviso[] | null>(null); const [error, setError] = useState("");
  const [nuevo, setNuevo] = useState(false); const [abierto, setAbierto] = useState<string | null>(null);
  async function cargar() {
    try { setAvisos(await api<Aviso[]>(`cartelera/avisos?desde=${rango.desde}&hasta=${rango.hasta}`)); setError(""); }
    catch (x) { setAvisos([]); setError(texto(x, "No se pudieron leer los avisos.")); }
  }
  useEffect(() => { void cargar(); }, [rango]); // eslint-disable-line react-hooks/exhaustive-deps
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>Cartelera</h2><p className="ayuda">Avisos para el personal: a cada persona le llega por WhatsApp (si tiene el celular en «Personal en el bot») o por mail, con un enlace personal para ver el aviso completo y confirmar que lo leyó. Los recibos de sueldo no van acá (los hace Nexus).</p></div>
      <button className="primario" onClick={() => setNuevo(true)}>Nuevo aviso</button></div>
    <div className="barra-filtros">
      <label>Desde<input type="date" required value={rango.desde} onChange={e => setRango(r => ({ ...r, desde: e.target.value || rangoMesActual().desde }))} /></label>
      <label>Hasta<input type="date" required value={rango.hasta} onChange={e => setRango(r => ({ ...r, hasta: e.target.value || rangoMesActual().hasta }))} /></label>
    </div>
    {error && <ErrorVisible mensaje={error} />}
    {!avisos ? <p className="ayuda">Cargando…</p> : !avisos.length ? <Vacio>No hay avisos en ese período.</Vacio> :
      <Tabla etiqueta="Avisos de la cartelera" filas={avisos} porPagina={12} alElegir={a => setAbierto(a.id)} columnas={[
        { clave: "creado_en", titulo: "Publicado", valor: a => momento(a.creado_en) },
        { clave: "titulo", titulo: "Título" },
        { clave: "desde", titulo: "Vigencia", valor: a => `${dia(a.desde)} al ${dia(a.hasta)}` },
        { clave: "estado", titulo: "Estado", valor: a => ESTADOS_AVISO[a.estado] },
        { clave: "resumen", titulo: "Enviados", valor: a => `${a.resumen.enviados} de ${a.resumen.destinatarios - a.resumen.sin_contacto}` },
        { clave: "en_dmz", titulo: "Entregados", valor: a => String(a.resumen.entregados) },
        { clave: "pide_confirmacion", titulo: "Leídos", valor: a => String(a.resumen.leidos) },
        { clave: "remitente", titulo: "Pendientes", valor: a => a.pide_confirmacion ? String(a.resumen.pendientes) : "—" },
      ]} />}
    {nuevo && <NuevoAviso cerrar={() => setNuevo(false)} publicado={a => { setNuevo(false); setAbierto(a.id); void cargar(); }} />}
    {abierto && <VentanaAviso id={abierto} cerrar={() => setAbierto(null)} cambio={() => void cargar()} />}
  </section>;
}

/** Parámetros → «Cartelera». */
export function ParametrosCartelera() {
  const [p, setP] = useState<Parametros | null>(null); const [error, setError] = useState(""); const [exito, setExito] = useState(""); const [ocupado, setOcupado] = useState(false);
  useEffect(() => { api<Parametros>("cartelera/parametros").then(setP).catch(x => setError(texto(x))); }, []);
  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const f = new FormData(e.currentTarget); setError(""); setExito(""); setOcupado(true);
    try {
      setP(await api<Parametros>("cartelera/parametros", { method: "PUT", body: JSON.stringify({
        canal_preferido: f.get("canal"), tope_whatsapp_hora: Number(f.get("tope_whatsapp")), tope_mail_hora: Number(f.get("tope_mail")),
        adjunto_max_mb: Number(f.get("adjunto")), remitente: f.get("remitente"), dias_vigencia: Number(f.get("dias")), url_enlace: f.get("url") }) }));
      setExito("Parámetros guardados.");
    } catch (x) { setError(texto(x)); }
    setOcupado(false);
  }
  if (!p) return error ? <ErrorVisible mensaje={error} /> : <p className="ayuda">Cargando…</p>;
  return <section className="tarjeta">
    <h2>Cartelera del personal</h2>
    {error && <ErrorVisible mensaje={error} />}
    {exito && <p className="aviso-exito">{exito}</p>}
    <form className="form-grid" onSubmit={guardar}>
      <label>Si tiene celular y mail, le llega por<select name="canal" defaultValue={p.canal_preferido}><option value="whatsapp">WhatsApp</option><option value="mail">Mail</option></select></label>
      <label>Tope de WhatsApp por hora<input name="tope_whatsapp" type="number" min={1} max={2000} required defaultValue={p.tope_whatsapp_hora} /></label>
      <label>Tope de mails por hora<input name="tope_mail" type="number" min={1} max={500} required defaultValue={p.tope_mail_hora} /></label>
      <label>Tamaño máximo del adjunto (MB)<input name="adjunto" type="number" min={1} max={10} required defaultValue={p.adjunto_max_mb} /></label>
      <label>Firma de los avisos<input name="remitente" required minLength={2} maxLength={60} defaultValue={p.remitente} /></label>
      <label>Vigencia que se propone (días)<input name="dias" type="number" min={0} max={365} required defaultValue={p.dias_vigencia} /></label>
      <label>Dirección del enlace personal<input name="url" type="url" required maxLength={200} defaultValue={p.url_enlace} /></label>
      <button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button>
    </form>
    <p className="ayuda">Lo que pasa del tope sale en la hora siguiente. La firma va en el WhatsApp («Aviso de …») y en el mail. La dirección del enlace tiene que coincidir con la del botón de la plantilla aviso_cartelera de Meta.</p>
    {p.actualizado_en && <p className="ayuda">Modificado por {p.actualizado_por} el {momento(p.actualizado_en)}</p>}
  </section>;
}
