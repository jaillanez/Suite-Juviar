"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, descargarArchivo } from "@/lib/api";
import { rangoMesActual } from "@/lib/fechas";
import { Confirmacion, ErrorVisible, Pestanas, Vacio } from "./compartidos";
import { CerrarCosecha } from "./sesion-organica";

/* Fase 3 de la fila de uva (infra/052): censo de viñedos, órdenes de compra, excesos del INV,
   parámetros de la fila (lagares, cupo orgánico, ventana del número), °Brix y reporte. */

const kg = (n: number) => `${Number(n).toLocaleString("es-AR")} kg`;
const mensaje = (x: unknown) => x instanceof Error ? x.message : "No se pudo completar.";
const NOMBRE_CAMPO: Record<string, string> = { cuit: "CUIT", razonsocial: "Razón social", vinedo: "N.º de viñedo", kg_maximo: "Kilos máximos", numero: "N.º de orden de compra", descripcion: "Descripción del producto" };
const SEDES = [["chimbas", "Chimbas"], ["lavalle", "Lavalle"], ["media-agua", "Media Agua"]] as const;

function leerBase64(archivo: File): Promise<string> {
  return new Promise((ok, mal) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1] ?? ""); r.onerror = () => mal(new Error("No se pudo leer el archivo.")); r.readAsDataURL(archivo); });
}

// --- Subir una planilla (censo u órdenes de compra) ------------------------------------------

type Lectura = {
  encabezados: string[]; campos: string[]; mapeo: Record<string, number>; faltan: string[]; total: number;
  muestra: Record<string, unknown>[]; errores: { fila: number; motivo: string }[]; cantidad_errores: number; avisos: string[];
  temporada: number; kg?: number; productores?: number; organicas?: number; productores_organicos?: number; palabras?: string[];
};

function SubirPlanilla({ tipo, temporada, listo }: { tipo: "censo" | "ordenes-compra"; temporada: number; listo: (texto: string) => void }) {
  const [archivo, setArchivo] = useState<{ nombre: string; base64: string } | null>(null);
  const [mapeo, setMapeo] = useState<Record<string, number> | null>(null); const [previa, setPrevia] = useState<Lectura | null>(null);
  const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false); const [confirmando, setConfirmando] = useState(false);
  const ruta = `turnos-bodega/${tipo}`;
  async function revisar(a: { nombre: string; base64: string }, m: Record<string, number> | null) {
    setError(""); setOcupado(true);
    try { const p = await api<Lectura>(`${ruta}/vista-previa`, { method: "POST", body: JSON.stringify({ nombre: a.nombre, contenido_base64: a.base64, mapeo: m, temporada }) }); setPrevia(p); setMapeo(p.mapeo); }
    catch (x) { setError(mensaje(x)); setPrevia(null); }
    setOcupado(false);
  }
  async function elegir(e: FormEvent<HTMLInputElement>) {
    const f = e.currentTarget.files?.[0]; if (!f) return;
    if (f.size > 10 * 1024 * 1024) { setError("La planilla es demasiado grande (más de 10 MB)."); return; }
    const a = { nombre: f.name, base64: await leerBase64(f) }; setArchivo(a); setMapeo(null); await revisar(a, null);
  }
  function cambiarColumna(campo: string, valor: string) {
    if (!archivo || !mapeo) return; const m = { ...mapeo }; if (valor === "") delete m[campo]; else m[campo] = Number(valor);
    setMapeo(m); void revisar(archivo, m);
  }
  async function guardar() {
    if (!archivo) return; setConfirmando(false); setOcupado(true); setError("");
    try {
      const r = await api<Record<string, number>>(ruta, { method: "POST", body: JSON.stringify({ nombre: archivo.nombre, contenido_base64: archivo.base64, mapeo, temporada }) });
      setArchivo(null); setPrevia(null); setMapeo(null);
      listo(tipo === "censo" ? `Censo ${temporada} reemplazado: ${r.filas} viñedos de ${r.productores} productores (${kg(r.kg)}).${r.salteadas ? ` Quedaron afuera ${r.salteadas} filas con errores.` : ""}`
        : `Órdenes de compra cargadas: ${r.ordenes}, de las cuales ${r.organicas} son orgánicas (${r.productores_organicos} productores).${r.salteadas ? ` Quedaron afuera ${r.salteadas} filas con errores.` : ""}`);
    } catch (x) { setError(mensaje(x)); }
    setOcupado(false);
  }
  const puedeGuardar = previa && !previa.faltan.length && previa.total > 0 && !ocupado;
  const columnas = previa ? previa.campos.filter((c) => previa.muestra.some((m) => c in m)) : [];
  return <div className="subir-planilla">
    <label>{tipo === "censo" ? "Subir censo (Excel)" : "Subir órdenes de compra (Excel)"}<input type="file" accept=".xlsx,.xlsm,.csv" onChange={elegir} disabled={ocupado} /></label>
    <p className="ayuda">{tipo === "censo" ? "El Excel que se baja de Oracle con el CUIT, el número de viñedo y los kilos máximos. Reemplaza todo el censo de la temporada." : "Las órdenes de compra de uva. Las que dicen «orgánica» en la descripción dejan al productor como orgánico de la temporada."}</p>
    {error && <ErrorVisible mensaje={error} />}
    {ocupado && <p className="ayuda">Leyendo la planilla…</p>}
    {previa && <>
      <h3>Columnas de la planilla</h3>
      <div className="form-grid">{previa.campos.map((c) => <label key={c}>{NOMBRE_CAMPO[c] ?? c}<select value={mapeo?.[c] ?? ""} onChange={(e) => cambiarColumna(c, e.target.value)}><option value="">— Sin columna —</option>{previa.encabezados.map((h, i) => <option key={i} value={i}>{h || `Columna ${i + 1}`}</option>)}</select></label>)}</div>
      {previa.faltan.length > 0 && <p className="estado estado-alerta" role="alert">Falta elegir la columna de: {previa.faltan.map((c) => NOMBRE_CAMPO[c] ?? c).join(", ")}.</p>}
      <div className="metricas">
        <article><span>Filas que entran</span><strong>{previa.total.toLocaleString("es-AR")}</strong><small>Temporada {previa.temporada}</small></article>
        {previa.kg != null && <article><span>Kilos del censo</span><strong>{kg(previa.kg)}</strong><small>{previa.productores} productores</small></article>}
        {previa.organicas != null && <article><span>Orgánicas</span><strong>{previa.organicas}</strong><small>{previa.productores_organicos} productores · palabras: {previa.palabras?.join(", ")}</small></article>}
        <article><span>Con errores</span><strong>{previa.cantidad_errores}</strong><small>quedan afuera</small></article>
      </div>
      {previa.muestra.length > 0 && <div className="tabla-scroll"><table><thead><tr>{columnas.map((c) => <th key={c}>{NOMBRE_CAMPO[c] ?? c}</th>)}{previa.organicas != null && <th>Orgánica</th>}</tr></thead><tbody>
        {previa.muestra.map((m, i) => <tr key={i}>{columnas.map((c) => <td key={c}>{c === "kg_maximo" ? kg(Number(m[c])) : String(m[c] ?? "")}</td>)}{previa.organicas != null && <td>{m.organica ? "Sí" : "No"}</td>}</tr>)}
      </tbody></table></div>}
      {previa.errores.length > 0 && <details><summary>Filas con errores ({previa.cantidad_errores})</summary><ul>{previa.errores.map((e) => <li key={e.fila}>Fila {e.fila}: {e.motivo}</li>)}</ul></details>}
      {previa.avisos.length > 0 && <details><summary>Avisos ({previa.avisos.length})</summary><ul>{previa.avisos.map((a, i) => <li key={i}>{a}</li>)}</ul></details>}
      <div className="acciones"><button onClick={() => { setArchivo(null); setPrevia(null); }}>Descartar</button><button className="primario" disabled={!puedeGuardar} onClick={() => tipo === "censo" ? setConfirmando(true) : void guardar()}>{tipo === "censo" ? `Reemplazar el censo ${previa.temporada}` : "Cargar órdenes de compra"}</button></div>
    </>}
    <Confirmacion abierto={confirmando} cancelar={() => setConfirmando(false)} confirmar={() => void guardar()} titulo={`¿Reemplazar el censo ${previa?.temporada ?? ""}?`} detalle={`Se borra el censo cargado de esa temporada y quedan los ${previa?.total ?? 0} viñedos de esta planilla.`} />
  </div>;
}

// --- Pestaña «Censo y órdenes de compra» de Turnos de cosecha --------------------------------

type Censo = { temporada: number; resumen: { vinedos: number; productores: number; kg: number; cargado_en: string | null; cargado_por: string | null; archivo: string | null }; filas: { cuit: string; productor: string | null; vinedo: string; kg_maximo: number }[] };
type Ordenes = { temporada: number; resumen: { ordenes: number; organicas: number; productores_organicos: number; cargada_en: string | null }; filas: { cuit: string; productor: string | null; numero: string; descripcion: string; organica: boolean; origen: string }[] };
type Control = { cuit: string; productor: string | null; vinedo: string; censo_kg: number | null; ofrecido_kg: number; ingresado_kg: number; comprometido_kg: number; limite_kg: number | null; exceso_kg: number | null };
type Excesos = { temporada: number; tolerancia: number; excesos: Control[]; sin_censo: Control[] };

const temporadaActual = () => { const d = new Date(); return d.getMonth() >= 5 ? d.getFullYear() + 1 : d.getFullYear(); };
const fechaHora = (v: string | null) => v ? new Date(v).toLocaleString("es-AR", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }) : "";

export function CensoYOrdenes() {
  const [vista, setVista] = useState<"censo" | "ordenes" | "excesos">("censo"); const [temporada, setTemporada] = useState(temporadaActual());
  const [aviso, setAviso] = useState(""); const [vuelta, setVuelta] = useState(0);
  const listo = (t: string) => { setAviso(t); setVuelta((v) => v + 1); };
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>Censo de viñedos y órdenes de compra</h2><p className="ayuda">El censo del INV limita los kilos de cada viñedo (sólo se avisa, no se bloquea). Las órdenes de compra marcan la uva orgánica.</p></div>
      <label>Temporada<input type="number" min="2000" max="2100" value={temporada} onChange={(e) => setTemporada(Number(e.target.value) || temporadaActual())} /></label></div>
    <Pestanas chica activa={vista} cambiar={setVista} opciones={[["censo", "Censo"], ["ordenes", "Órdenes de compra"], ["excesos", "Excesos del INV"]] as const} />
    {aviso && <div className="aviso-exito" role="status">{aviso}</div>}
    {vista === "censo" && <VistaCenso temporada={temporada} vuelta={vuelta} listo={listo} />}
    {vista === "ordenes" && <VistaOrdenes temporada={temporada} vuelta={vuelta} listo={listo} />}
    {vista === "excesos" && <VistaExcesos temporada={temporada} />}
  </section>;
}

function VistaCenso({ temporada, vuelta, listo }: { temporada: number; vuelta: number; listo: (t: string) => void }) {
  const [datos, setDatos] = useState<Censo | null>(null); const [q, setQ] = useState(""); const [error, setError] = useState("");
  useEffect(() => { const r = setTimeout(() => api<Censo>(`turnos-bodega/censo?temporada=${temporada}&q=${encodeURIComponent(q.trim())}`).then((d) => { setDatos(d); setError(""); }).catch((x) => setError(mensaje(x))), 250); return () => clearTimeout(r); }, [temporada, q, vuelta]);
  return <>
    {error && <ErrorVisible mensaje={error} />}
    {datos && <div className="metricas"><article><span>Viñedos</span><strong>{datos.resumen.vinedos.toLocaleString("es-AR")}</strong><small>{datos.resumen.productores} productores</small></article><article><span>Kilos del censo</span><strong>{kg(datos.resumen.kg)}</strong><small>{datos.resumen.archivo ?? "Sin censo cargado"}</small></article><article><span>Cargado</span><strong>{datos.resumen.cargado_en ? fechaHora(datos.resumen.cargado_en) : "—"}</strong><small>{datos.resumen.cargado_por ?? ""}</small></article></div>}
    <SubirPlanilla tipo="censo" temporada={temporada} listo={listo} />
    <h3>Buscar en el censo</h3>
    <label>Productor, CUIT o viñedo<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Escribí al menos 2 letras" /></label>
    {datos?.filas.length ? <div className="tabla-scroll"><table><thead><tr><th>Productor</th><th>CUIT</th><th>Viñedo</th><th>Kilos máximos</th></tr></thead><tbody>{datos.filas.map((f) => <tr key={`${f.cuit}-${f.vinedo}`}><td>{f.productor ?? "—"}</td><td>{f.cuit}</td><td>{f.vinedo}</td><td>{kg(f.kg_maximo)}</td></tr>)}</tbody></table></div> : q.trim().length >= 2 ? <Vacio>No hay viñedos que coincidan.</Vacio> : null}
  </>;
}

function VistaOrdenes({ temporada, vuelta, listo }: { temporada: number; vuelta: number; listo: (t: string) => void }) {
  const [datos, setDatos] = useState<Ordenes | null>(null); const [error, setError] = useState(""); const [errorManual, setErrorManual] = useState("");
  useEffect(() => { api<Ordenes>(`turnos-bodega/ordenes-compra?temporada=${temporada}`).then((d) => { setDatos(d); setError(""); }).catch((x) => setError(mensaje(x))); }, [temporada, vuelta]);
  async function manual(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setErrorManual(""); const form = e.currentTarget; const f = new FormData(form);
    try { await api("turnos-bodega/ordenes-compra/manual", { method: "POST", body: JSON.stringify({ cuit: String(f.get("cuit")).replace(/\D/g, ""), numero: f.get("numero"), descripcion: f.get("descripcion"), temporada }) }); form.reset(); listo("Orden de compra cargada."); }
    catch (x) { setErrorManual(mensaje(x)); }
  }
  return <>
    {error && <ErrorVisible mensaje={error} />}
    {datos && <div className="metricas"><article><span>Órdenes de compra</span><strong>{datos.resumen.ordenes}</strong><small>{datos.resumen.cargada_en ? `Última carga ${fechaHora(datos.resumen.cargada_en)}` : "Sin cargar"}</small></article><article><span>Orgánicas</span><strong>{datos.resumen.organicas}</strong><small>{datos.resumen.productores_organicos} productores</small></article></div>}
    <SubirPlanilla tipo="ordenes-compra" temporada={temporada} listo={listo} />
    <details><summary>Cargar una orden de compra a mano</summary>
      <form className="form-grid" onSubmit={manual}>{errorManual && <ErrorVisible mensaje={errorManual} />}<label>CUIT<input name="cuit" required inputMode="numeric" pattern="[0-9-]{11,13}" /></label><label>N.º de orden<input name="numero" required maxLength={40} /></label><label className="campo-ancho">Descripción del producto<input name="descripcion" required maxLength={500} /></label><div className="acciones"><button className="primario">Cargar</button></div></form>
    </details>
    <h3>Órdenes orgánicas</h3>
    {datos?.filas.length ? <div className="tabla-scroll"><table><thead><tr><th>Productor</th><th>CUIT</th><th>N.º</th><th>Descripción</th><th>De dónde</th></tr></thead><tbody>{datos.filas.map((f) => <tr key={`${f.cuit}-${f.numero}`}><td>{f.productor ?? "—"}</td><td>{f.cuit}</td><td>{f.numero}</td><td>{f.descripcion}</td><td>{{ oracle: "Oracle", excel: "Excel", manual: "A mano" }[f.origen] ?? f.origen}</td></tr>)}</tbody></table></div> : <Vacio>Todavía no hay órdenes de compra orgánicas en esta temporada.</Vacio>}
  </>;
}

function VistaExcesos({ temporada }: { temporada: number }) {
  const [datos, setDatos] = useState<Excesos | null>(null); const [error, setError] = useState("");
  useEffect(() => { api<Excesos>(`turnos-bodega/censo/excesos?temporada=${temporada}`).then((d) => { setDatos(d); setError(""); }).catch((x) => setError(mensaje(x))); }, [temporada]);
  if (error) return <ErrorVisible mensaje={error} />;
  if (!datos) return <p className="ayuda">Calculando…</p>;
  return <>
    <p className="ayuda">Ofrecido más ingresado de cada viñedo, en todas las plantas, contra el censo{datos.tolerancia ? ` más ${datos.tolerancia} %` : ""}. Es sólo un aviso: la bodega decide si asigna.</p>
    {datos.excesos.length ? <div className="tabla-scroll"><table><thead><tr><th>Productor</th><th>Viñedo</th><th>Censo</th><th>Ofrecido</th><th>Ingresado</th><th>Exceso INV</th></tr></thead><tbody>{datos.excesos.map((c) => <tr key={`${c.cuit}-${c.vinedo}`} className="fila-alerta"><td>{c.productor ?? c.cuit}</td><td>{c.vinedo}</td><td>{kg(c.censo_kg ?? 0)}</td><td>{kg(c.ofrecido_kg)}</td><td>{kg(c.ingresado_kg)}</td><td><span className="estado estado-alerta">{kg(c.exceso_kg ?? 0)}</span></td></tr>)}</tbody></table></div> : <Vacio>Ningún viñedo se pasa del censo.</Vacio>}
    {datos.sin_censo.length > 0 && <details><summary>Ofertas con un viñedo que no está en el censo ({datos.sin_censo.length})</summary><ul>{datos.sin_censo.map((c) => <li key={`${c.cuit}-${c.vinedo}`}>{c.productor ?? c.cuit} · viñedo {c.vinedo} · ofrece {kg(c.ofrecido_kg)}</li>)}</ul></details>}
  </>;
}

// --- Gestión → Parámetros → Fila de uva -------------------------------------------------------

type Lagar = { numero: number; origen: "propia" | "terceros"; destino: "vino" | "mosto" | "ambos" };
type Planta = { sede: string; nombre: string; recibe_organica: boolean; cupo_organica_kg: number | null; lagares: Lagar[]; lagares_por_defecto: boolean; actualizado_por: string | null; actualizado_en: string | null };
type General = { tolerancia_inv: number; ventana_orden_horas: number; ventana_orden_modo: "horas" | "dia"; palabras_organica: string[]; cuits_finca_propia: string[]; actualizado_por: string | null; actualizado_en: string | null };

export function ParametrosFilaUva() {
  const [datos, setDatos] = useState<{ general: General; plantas: Planta[] } | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [sede, setSede] = useState(""); const [vistaPlanta, setVistaPlanta] = useState<"lagares" | "patente">("lagares");
  const leer = useCallback(() => api<{ general: General; plantas: Planta[] }>("fila-parametros").then((d) => { setDatos(d); setError(""); }).catch((x) => setError(mensaje(x))), []);
  useEffect(() => { void leer(); }, [leer]);
  async function guardarGeneral(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setAviso(""); const f = new FormData(e.currentTarget);
    const lista = (n: string) => String(f.get(n) ?? "").split(/[,\n;]+/).map((x) => x.trim()).filter(Boolean);
    try { await api("fila-parametros", { method: "PUT", body: JSON.stringify({ tolerancia_inv: Number(f.get("tolerancia")), ventana_orden_horas: Number(f.get("horas")), ventana_orden_modo: f.get("modo"), palabras_organica: lista("palabras"), cuits_finca_propia: lista("cuits") }) }); setAviso("Parámetros de la fila guardados."); await leer(); }
    catch (x) { setError(mensaje(x)); }
  }
  if (!datos) return error ? <ErrorVisible mensaje={error} /> : <section className="tarjeta"><p className="ayuda">Leyendo los parámetros…</p></section>;
  const g = datos.general; const planta = datos.plantas.find((p) => p.sede === sede) ?? datos.plantas[0];
  return <>
    {error && <ErrorVisible mensaje={error} />}{aviso && <div className="aviso-exito" role="status">{aviso}</div>}
    <section className="tarjeta"><h2>Fila de uva</h2>
      <form className="form-grid" onSubmit={guardarGeneral} key={g.actualizado_en ?? "inicial"}>
        <label>Tolerancia del INV sobre el censo (%)<input name="tolerancia" type="number" min="0" max="100" required defaultValue={g.tolerancia_inv} /></label>
        <label>Horas que vale el número de orden<input name="horas" type="number" min="1" max="168" required defaultValue={g.ventana_orden_horas} /></label>
        <label>Cómo se cuenta la ventana<select name="modo" defaultValue={g.ventana_orden_modo}><option value="horas">Horas corridas desde que lo pide</option><option value="dia">Hasta el final del día del turno</option></select></label>
        <label className="campo-ancho">Palabras que marcan una orden de compra como orgánica (separadas por coma)<input name="palabras" required defaultValue={g.palabras_organica.join(", ")} /></label>
        <label className="campo-ancho">CUIT de las fincas propias (van a sus lagares; separados por coma)<input name="cuits" defaultValue={g.cuits_finca_propia.join(", ")} placeholder="Ninguno" /></label>
        <div className="acciones"><button className="primario">Guardar</button></div>
      </form>
      {g.actualizado_por && <p className="ayuda">Modificado por {g.actualizado_por} el {fechaHora(g.actualizado_en)}</p>}
    </section>
    <section className="tarjeta"><h2>Por planta</h2>
      <Pestanas chica activa={planta.sede} cambiar={setSede} opciones={datos.plantas.map((p) => [p.sede, p.nombre] as const)} />
      <Pestanas chica activa={vistaPlanta} cambiar={setVistaPlanta} opciones={[["lagares", "Orgánica y lagares"], ["patente", "Lectura de patente"]] as const} />
      {vistaPlanta === "lagares"
        ? <EditarPlanta key={`${planta.sede}-${planta.actualizado_en ?? ""}`} planta={planta} listo={(t) => { setAviso(t); void leer(); }} />
        : <LectorPatente key={planta.sede} sede={planta.sede} listo={setAviso} />}
    </section>
  </>;
}

function EditarPlanta({ planta, listo }: { planta: Planta; listo: (t: string) => void }) {
  const [lagares, setLagares] = useState<Lagar[]>(planta.lagares); const [recibe, setRecibe] = useState(planta.recibe_organica);
  const [cupo, setCupo] = useState(planta.cupo_organica_kg ? String(planta.cupo_organica_kg) : ""); const [error, setError] = useState("");
  const cambiar = (i: number, x: Partial<Lagar>) => setLagares((ls) => ls.map((l, j) => j === i ? { ...l, ...x } : l));
  async function guardar() {
    setError("");
    try { await api(`fila-parametros/plantas/${planta.sede}`, { method: "PUT", body: JSON.stringify({ recibe_organica: recibe, cupo_organica_kg: cupo ? Number(cupo) : null, lagares }) }); listo(`${planta.nombre}: parámetros guardados.`); }
    catch (x) { setError(mensaje(x)); }
  }
  return <div>
    {error && <ErrorVisible mensaje={error} />}
    <div className="form-grid">
      <label className="casilla"><input type="checkbox" checked={recibe} onChange={(e) => setRecibe(e.target.checked)} /> Recibe uva orgánica</label>
      <label>Cupo de kilos orgánicos de la temporada<input type="number" min="1" step="1000" value={cupo} onChange={(e) => setCupo(e.target.value)} placeholder="Sin cupo" disabled={!recibe} /></label>
    </div>
    <p className="ayuda">Al llegar al cupo, Báscula ve el aviso en la fila y puede cerrar la cosecha orgánica.{planta.lagares_por_defecto ? " Los lagares son los de fábrica: guardalos para que queden propios de esta planta." : ""}</p>
    <h3>Lagares</h3>
    <div className="tabla-scroll"><table><thead><tr><th>N.º</th><th>Uva de</th><th>Para</th><th></th></tr></thead><tbody>
      {lagares.map((l, i) => <tr key={i}>
        <td><input aria-label="Número de lagar" type="number" min="1" max="99" value={l.numero} onChange={(e) => cambiar(i, { numero: Number(e.target.value) })} /></td>
        <td><select aria-label="Uva de" value={l.origen} onChange={(e) => cambiar(i, { origen: e.target.value as Lagar["origen"] })}><option value="propia">Finca propia</option><option value="terceros">Terceros</option></select></td>
        <td><select aria-label="Para" value={l.destino} onChange={(e) => cambiar(i, { destino: e.target.value as Lagar["destino"] })}><option value="vino">Vino</option><option value="mosto">Mosto</option><option value="ambos">Vino o mosto</option></select></td>
        <td><button onClick={() => setLagares((ls) => ls.filter((_, j) => j !== i))} disabled={lagares.length <= 1}>Quitar</button></td>
      </tr>)}
    </tbody></table></div>
    <div className="acciones"><button onClick={() => setLagares((ls) => [...ls, { numero: Math.max(0, ...ls.map((l) => l.numero)) + 1, origen: "terceros", destino: "ambos" }])} disabled={lagares.length >= 30}>Agregar lagar</button><button className="primario" onClick={guardar}>Guardar {planta.nombre}</button></div>
    {planta.actualizado_por && <p className="ayuda">Modificado por {planta.actualizado_por} el {fechaHora(planta.actualizado_en)}</p>}
  </div>;
}

// Lectura de la patente con la cámara de la tablet del portón (infra/060).
type Lector = { sede: string; nombre: string; activo: boolean; confianza_minima: number; candidatos: number; por_defecto: boolean; actualizado_por: string | null; actualizado_en: string | null };

function LectorPatente({ sede, listo }: { sede: string; listo: (t: string) => void }) {
  const [lector, setLector] = useState<Lector | null>(null); const [error, setError] = useState("");
  const leer = useCallback(() => api<Lector[]>("fila-parametros/lector-patente").then((xs) => { setLector(xs.find((x) => x.sede === sede) ?? null); setError(""); }).catch((x) => setError(mensaje(x))), [sede]);
  useEffect(() => { void leer(); }, [leer]);
  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); const f = new FormData(e.currentTarget);
    try { await api(`fila-parametros/plantas/${sede}/lector-patente`, { method: "PUT", body: JSON.stringify({ activo: f.get("activo") === "on", confianza_minima: Number(f.get("confianza")), candidatos: Number(f.get("candidatos")) }) }); listo(`${lector?.nombre ?? sede}: lectura de patente guardada.`); await leer(); }
    catch (x) { setError(mensaje(x)); }
  }
  if (!lector) return error ? <ErrorVisible mensaje={error} /> : <p className="ayuda">Leyendo…</p>;
  return <div>
    {error && <ErrorVisible mensaje={error} />}
    <p className="ayuda">El guardia toca «Leer patente», apunta la tablet a la patente y la consola le propone el camión de hoy que coincide. Él siempre confirma. Si la lectura es dudosa, ve los camiones parecidos y sigue con el QR o la lista. La foto no se guarda.</p>
    <form className="form-grid" onSubmit={guardar} key={lector.actualizado_en ?? "inicial"}>
      <label className="casilla"><input name="activo" type="checkbox" defaultChecked={lector.activo} /> La guardia puede leer la patente con la cámara</label>
      <label>Confianza mínima para proponer un camión (%)<input name="confianza" type="number" min="0" max="100" required defaultValue={lector.confianza_minima} /></label>
      <label>Camiones parecidos a mostrar<input name="candidatos" type="number" min="1" max="10" required defaultValue={lector.candidatos} /></label>
      <div className="acciones"><button className="primario">Guardar {lector.nombre}</button></div>
    </form>
    {lector.por_defecto ? <p className="ayuda">Son los valores de fábrica: guardalos para que queden propios de esta planta.</p>
      : lector.actualizado_por && <p className="ayuda">Modificado por {lector.actualizado_por} el {fechaHora(lector.actualizado_en)}</p>}
  </div>;
}

// --- °Brix en Recepción, cupo orgánico y reporte en la Fila ----------------------------------

export function CargarBrix({ viaje, brix, listo }: { viaje: number; brix: number | null; listo: () => void }) {
  const [valor, setValor] = useState(brix != null ? String(brix) : ""); const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false);
  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setOcupado(true);
    try { await api(`recepcion-datos/camiones/${viaje}/brix`, { method: "PUT", body: JSON.stringify({ brix: Number(valor.replace(",", ".")) }) }); listo(); }
    catch (x) { setError(mensaje(x)); }
    setOcupado(false);
  }
  return <form className="form-linea cargar-brix" onSubmit={guardar}><label>°Brix<input inputMode="decimal" pattern="[0-9]{1,2}([.,][0-9])?" required value={valor} onChange={(e) => setValor(e.target.value)} placeholder="22,5" /></label><button disabled={ocupado}>{brix != null ? "Corregir" : "Guardar"}</button>{error && <ErrorVisible mensaje={error} />}</form>;
}

export type CupoOrganica = { cupo_kg: number; ingresado_kg: number; alcanzado: boolean };

export function AvisoCupoOrganica({ sede, cupo, cerrada, puedeOperar, cambio }: { sede: string; cupo: CupoOrganica | null | undefined; cerrada: boolean; puedeOperar: boolean; cambio: () => void }) {
  if (!cupo || cerrada) return null;
  if (!cupo.alcanzado) return <p className="ayuda">Cupo orgánico: {kg(cupo.ingresado_kg)} de {kg(cupo.cupo_kg)}.</p>;
  return <div className="sesion-organica" role="alert"><strong>Se llegó al cupo de uva orgánica</strong>
    <span>Entraron {kg(cupo.ingresado_kg)} de {kg(cupo.cupo_kg)}. Se puede cerrar la cosecha orgánica: lo que queda pasa a convencional.</span>
    {puedeOperar && <CerrarCosecha sede={sede} hecho={cambio} />}</div>;
}

export function ReporteDescargas() {
  const [rango, setRango] = useState(rangoMesActual()); const [sede, setSede] = useState(""); const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false);
  async function bajar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setOcupado(true);
    const q = new URLSearchParams({ desde: rango.desde, hasta: rango.hasta }); if (sede) q.set("sede", sede);
    try { await descargarArchivo(`fila-tablero/reporte-descargas?${q}`, `descargas_${rango.desde}_${rango.hasta}.csv`); } catch (x) { setError(mensaje(x)); }
    setOcupado(false);
  }
  return <section className="tarjeta"><h2>Reporte de descargas</h2><p className="ayuda">Cada camión descargado con su número de orden, viñedo, kilos, azúcar, °Brix de báscula, destino y lagar. Se abre en Excel.</p>
    {error && <ErrorVisible mensaje={error} />}
    <form className="form-grid" onSubmit={bajar}>
      <label>Desde<input type="date" required value={rango.desde} onChange={(e) => setRango((r) => ({ ...r, desde: e.target.value || rangoMesActual().desde }))} /></label>
      <label>Hasta<input type="date" required value={rango.hasta} onChange={(e) => setRango((r) => ({ ...r, hasta: e.target.value || rangoMesActual().hasta }))} /></label>
      <label>Bodega<select value={sede} onChange={(e) => setSede(e.target.value)}><option value="">Todas</option>{SEDES.map(([v, n]) => <option key={v} value={v}>{n}</option>)}</select></label>
      <div className="acciones"><button className="primario" disabled={ocupado}>{ocupado ? "Preparando…" : "Descargar"}</button></div>
    </form>
  </section>;
}
