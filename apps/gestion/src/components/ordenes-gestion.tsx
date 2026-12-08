"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { normalizarCodigo } from "@/lib/codigos";
import { hoyLocal, rangoMesActual } from "@/lib/fechas";
import { Confirmacion, ErrorVisible, FormularioVentana as Formulario, Pestanas, Tabla, Vacio, Ventana } from "./compartidos";
import { dia, EditorRepuestos, repuestosParaEnviar, type Repuesto, type RepuestoEditable } from "./preventivo-gestion";
import { EditorPanol, leerInsumos, PedirVale, puedePedirPanol, renglonesParaEnviar, VentanaVale, type Insumo, type RenglonEditable, type Vale } from "./panol-gestion";

// --- Permisos (espejo de los perfiles del servidor) ---------------------------
/** Tipean la Orden de Compra de una OTT: Compras y Mantenimiento. */
export const puedeCargarOC = (perfil: string) => ["SUPERADMIN", "COMPRAS", "MANTENIMIENTO", "ENCARGADO_MANTENIMIENTO"].includes(perfil);
/** Aprueban, rechazan y cierran las órdenes de trabajo internas: el jefe de Mantenimiento. */
export const puedeAprobarOT = (perfil: string) => perfil === "SUPERADMIN" || perfil === "ENCARGADO_MANTENIMIENTO";

const mensaje = (x: unknown, defecto: string) => x instanceof Error ? x.message : defecto;
const pesos = (v: number) => v.toLocaleString("es-AR", { style: "currency", currency: "ARS" });
const momento = (v: string | null) => v ? new Date(v).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" }) : "—";
const duracion = (minutos: number) => { const h = Math.floor(minutos / 60), m = minutos % 60; return !minutos ? "—" : [h && `${h} h`, m && `${m} min`].filter(Boolean).join(" "); };
const fechaDe = (v: string) => v.slice(0, 10);

// --- Centros de costos ---------------------------------------------------------
export type CentroCosto = { id: string; codigo: string; nombre: string; activo: boolean; texto: string; actualizado_por: string; actualizado_en: string | null };
export const SIN_CENTRO = "sin";

export function leerCentros(): Promise<CentroCosto[]> {
  return api<CentroCosto[]>("activos/centros-costo");
}

/** Elegir el centro de costos de un equipo: sólo los activos, salvo el que ya tenía. */
export function SelectorCentro({ centros, actual = "" }: { centros: CentroCosto[]; actual?: string }) {
  const opciones = centros.filter(c => c.activo || c.id === actual);
  return <label>Centro de costos<select name="centro_costo_id" defaultValue={actual}>
    <option value="">Sin centro de costos</option>
    {opciones.map(c => <option key={c.id} value={c.id}>{c.texto}{c.activo ? "" : " (de baja)"}</option>)}
  </select>{!centros.length && <small className="ayuda">Los centros de costos se cargan en Parámetros.</small>}</label>;
}

/** Filtro de listados: todos, uno, o los que no tienen centro. */
export function FiltroCentro({ centros, valor, cambiar }: { centros: CentroCosto[]; valor: string; cambiar: (v: string) => void }) {
  return <label>Centro de costos<select value={valor} onChange={e => cambiar(e.target.value)}>
    <option value="">Todos</option>
    {centros.map(c => <option key={c.id} value={c.id}>{c.texto}{c.activo ? "" : " (de baja)"}</option>)}
    <option value={SIN_CENTRO}>Sin centro de costos</option>
  </select></label>;
}

function Rango({ desde, hasta, cambiar, deshabilitado }: { desde: string; hasta: string; cambiar: (d: string, h: string) => void; deshabilitado?: boolean }) {
  return <>
    <label>Desde<input type="date" required value={desde} max={hasta} disabled={deshabilitado} onChange={e => e.target.value && cambiar(e.target.value, hasta)} /></label>
    <label>Hasta<input type="date" required value={hasta} min={desde} max={hoyLocal()} disabled={deshabilitado} onChange={e => e.target.value && cambiar(desde, e.target.value)} /></label>
  </>;
}

/** Parámetros → Centros de costos: alta, edición y baja lógica (sin lista precargada). */
export function ParametrosCentros() {
  const [centros, setCentros] = useState<CentroCosto[] | null>(null); const [error, setError] = useState("");
  const [editando, setEditando] = useState<CentroCosto | "nuevo" | null>(null); const [bajando, setBajando] = useState<CentroCosto | null>(null);
  const cargar = () => leerCentros().then(setCentros).catch(x => setError(mensaje(x, "No se pudieron leer los centros de costos.")));
  useEffect(() => { void cargar(); }, []);
  async function guardar(codigo: string, nombre: string, centro: CentroCosto | null, activo = true) {
    const cuerpo = JSON.stringify({ codigo, nombre, activo });
    await (centro ? api(`activos/centros-costo/${centro.id}`, { method: "PUT", body: cuerpo }) : api("activos/centros-costo", { method: "POST", body: cuerpo }));
  }
  async function cambiarEstado(centro: CentroCosto, activo: boolean) {
    setError("");
    try {
      if (activo) await guardar(centro.codigo, centro.nombre, centro, true);
      else await api(`activos/centros-costo/${centro.id}`, { method: "DELETE" });
      await cargar();
    } catch (x) { setError(mensaje(x, "No se pudo guardar.")); }
  }
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>Centros de costos</h2><p className="ayuda">Cada equipo lleva su centro de costos; los gastos de Mantenimiento se agrupan por centro. Un centro dado de baja deja de ofrecerse para los equipos, pero los que ya lo tienen lo siguen mostrando.</p></div>
      <button className="primario" onClick={() => setEditando("nuevo")}>Nuevo centro</button></div>
    {error && <ErrorVisible mensaje={error} />}
    {!centros ? !error && <p className="ayuda">Cargando…</p> : centros.length ? <Tabla etiqueta="Centros de costos" filas={centros} porPagina={15} columnas={[
      { clave: "codigo", titulo: "Código" },
      { clave: "nombre", titulo: "Nombre" },
      { clave: "activo", titulo: "Estado", valor: c => c.activo ? "Activo" : "De baja" },
      { clave: "id", titulo: "", valor: c => <div className="acciones-fila">
        <button onClick={() => setEditando(c)}>Editar</button>
        {c.activo ? <button className="peligro" onClick={() => setBajando(c)}>Dar de baja</button> : <button onClick={() => void cambiarEstado(c, true)}>Volver a activar</button>}
      </div> },
    ]} /> : <Vacio>Todavía no hay centros de costos cargados.</Vacio>}
    {editando && <Formulario titulo={editando === "nuevo" ? "Nuevo centro de costos" : `Editar ${editando.codigo}`} boton="Guardar" cerrar={() => setEditando(null)} enviar={async f => {
      const centro = editando === "nuevo" ? null : editando;
      await guardar(String(f.get("codigo") || ""), String(f.get("nombre") || ""), centro, centro?.activo ?? true); setEditando(null); await cargar();
    }}>
      <label>Código<input name="codigo" required maxLength={20} defaultValue={editando === "nuevo" ? "" : editando.codigo} autoFocus style={{ textTransform: "uppercase" }} /></label>
      <label>Nombre<input name="nombre" required maxLength={120} defaultValue={editando === "nuevo" ? "" : editando.nombre} /></label>
    </Formulario>}
    <Confirmacion abierto={bajando !== null} titulo="Dar de baja" detalle={`«${bajando?.texto}» deja de ofrecerse para los equipos. No se borra: los equipos que ya lo tienen lo siguen mostrando y se puede volver a activar.`} cancelar={() => setBajando(null)} confirmar={() => { const c = bajando!; setBajando(null); void cambiarEstado(c, false); }} />
  </section>;
}

// --- Orden de Compra en la OTT ---------------------------------------------------
export type DatosOC = {
  id: string; ott: string; oc_numero: string; oc_importe: number | null; oc_por: string; oc_en: string | null;
  tiene_oc?: boolean; oc_aviso?: boolean; oc_aviso_texto?: string; porcentaje_oc?: number;
};

/** La OC de una OTT en una celda: número e importe, o «Sin OC», con el aviso si el costo se aleja. */
export function TextoOC({ r }: { r: DatosOC }) {
  if (!r.oc_numero) return <span className="estado estado-equipo-en_taller">Sin OC</span>;
  return <span title={r.oc_por ? `Cargada por ${r.oc_por} · ${momento(r.oc_en)}` : undefined}>
    OC {r.oc_numero}{r.oc_importe != null ? ` · ${pesos(r.oc_importe)}` : ""}
    {r.oc_aviso && <><br /><small className="texto-alerta" role="alert">⚠ {r.oc_aviso_texto}</small></>}
  </span>;
}

export function FormularioOC({ reparacion, cerrar, guardado }: { reparacion: DatosOC & { taller?: string; motivo?: string }; cerrar: () => void; guardado: () => void }) {
  return <Formulario titulo={`Orden de compra · ${reparacion.ott || "reparación"}`} boton="Guardar" cerrar={cerrar} enviar={async f => {
    await api(`activos/reparaciones/${reparacion.id}/oc`, { method: "PUT", body: JSON.stringify({ numero: f.get("numero"), importe: Number(f.get("importe")) }) });
    guardado();
  }}>
    {reparacion.taller && <p className="ayuda">{reparacion.taller} · {reparacion.motivo}</p>}
    <p className="ayuda">Compras carga la OC en Oracle; acá se escribe el número y el importe para controlarla contra lo que cobre el taller.</p>
    <label>Número de la OC<input name="numero" required maxLength={40} autoFocus defaultValue={reparacion.oc_numero} /></label>
    <label>Importe de la OC ($)<input name="importe" type="number" min={0.01} step="0.01" required defaultValue={reparacion.oc_importe ?? ""} /></label>
  </Formulario>;
}

type FilaOTT = DatosOC & Record<string, unknown> & {
  codigo: string; descripcion: string; taller: string; motivo: string; salida_en: string; regreso_en: string | null;
  costo: number | null; abierta: boolean; centro_costo: string;
};

/** Pestaña «Órdenes de taller»: todas las OTT con su OC, para Mantenimiento y para Compras. */
export function OrdenesTaller({ perfil, abrirEquipo }: { perfil: string; abrirEquipo?: (codigo: string) => void }) {
  const [rango, setRango] = useState(rangoMesActual); const [sinOC, setSinOC] = useState(false); const [centro, setCentro] = useState("");
  const [centros, setCentros] = useState<CentroCosto[]>([]); const [filas, setFilas] = useState<FilaOTT[] | null>(null);
  const [error, setError] = useState(""); const [cargando, setCargando] = useState<FilaOTT | null>(null); const [aviso, setAviso] = useState("");
  const cargarOC = puedeCargarOC(perfil);
  async function cargar() {
    const filtros = new URLSearchParams({ desde: rango.desde, hasta: rango.hasta });
    if (sinOC) filtros.set("sin_oc", "true");
    if (centro) filtros.set("centro_costo", centro);
    try { setFilas(await api<FilaOTT[]>(`activos/ordenes-taller?${filtros}`)); setError(""); } catch (x) { setFilas([]); setError(mensaje(x, "No se pudieron leer las órdenes de taller.")); }
  }
  useEffect(() => { leerCentros().then(setCentros).catch(() => setCentros([])); }, []);
  useEffect(() => { void cargar(); }, [rango, sinOC, centro]);
  const sinOcCantidad = filas?.filter(f => !f.oc_numero).length ?? 0;
  const conAviso = filas?.filter(f => f.oc_aviso).length ?? 0;
  return <section className="tarjeta">
    <h2>Órdenes de taller (OTT)</h2>
    <p className="ayuda">Cada salida a un taller externo. Compras carga la orden de compra en Oracle y acá se escribe el número y el importe. Si lo que cobró el taller se aleja de la OC más que el porcentaje de Parámetros, la OTT avisa.{cargarOC ? " Tocá una fila para cargar o corregir la OC." : ""}</p>
    {aviso && <p className="aviso-exito">{aviso}</p>}
    {error && <ErrorVisible mensaje={error} />}
    <div className="barra-filtros">
      <Rango desde={rango.desde} hasta={rango.hasta} cambiar={(desde, hasta) => setRango({ desde, hasta })} />
      <FiltroCentro centros={centros} valor={centro} cambiar={setCentro} />
      <label className="tilde"><input type="checkbox" checked={sinOC} onChange={e => setSinOC(e.target.checked)} /> Sólo las que no tienen OC</label>
    </div>
    {filas && filas.length > 0 && <p className="ayuda">{filas.length} {filas.length === 1 ? "orden" : "órdenes"} · {sinOcCantidad} sin OC{conAviso ? ` · ${conAviso} con diferencia contra la OC` : ""}</p>}
    {!filas ? <p className="ayuda">Cargando…</p> : filas.length ? <Tabla etiqueta="Órdenes de taller" filas={filas} porPagina={15} alElegir={cargarOC ? setCargando : abrirEquipo ? f => abrirEquipo(f.codigo) : undefined} columnas={[
      { clave: "ott", titulo: "OTT" },
      { clave: "codigo", titulo: "Equipo", valor: f => <>{f.codigo}<br /><small>{f.descripcion}</small></> },
      { clave: "centro_costo", titulo: "Centro de costos", valor: f => f.centro_costo || "—" },
      { clave: "taller", titulo: "Taller", valor: f => <>{f.taller}<br /><small>{f.motivo}</small></> },
      { clave: "salida_en", titulo: "Salió", valor: f => dia(fechaDe(f.salida_en)) },
      { clave: "regreso_en", titulo: "Volvió", valor: f => f.regreso_en ? dia(fechaDe(f.regreso_en)) : "En el taller" },
      { clave: "costo", titulo: "Costo", valor: f => f.costo == null ? "—" : pesos(f.costo) },
      { clave: "oc_numero", titulo: "Orden de compra", valor: f => <TextoOC r={f} /> },
    ]} /> : <Vacio>{sinOC ? "No hay órdenes de taller sin OC en esas fechas." : "No hay órdenes de taller en esas fechas."}</Vacio>}
    {cargando && <FormularioOC reparacion={cargando} cerrar={() => setCargando(null)} guardado={() => { setCargando(null); setAviso("Orden de compra guardada."); void cargar(); }} />}
  </section>;
}

// --- Gastos por centro de costos -----------------------------------------------
type TotalCentro = { centro_costo_id: string; centro_costo: string; codigo: string; activo: boolean; equipos: number; taller: number; repuestos: number; minutos: number; mano_de_obra: number; total: number };
type GastoEquipo = { codigo: string; descripcion: string; estado: string; centro_costo_id: string; centro_costo: string; taller: number; repuestos: number; minutos: number; mano_de_obra: number; total: number; trabajos: number };
type GastosCentro = { desde: string; hasta: string; costo_hora: number | null; centros: TotalCentro[]; equipos: GastoEquipo[]; total: number };

/** Pestaña «Gastos»: lo gastado en el período por centro de costos y por equipo. */
export function GastosPorCentro({ abrirEquipo }: { abrirEquipo: (codigo: string) => void }) {
  const [rango, setRango] = useState(rangoMesActual); const [centro, setCentro] = useState(""); const [vista, setVista] = useState<"centros" | "equipos">("centros");
  const [centros, setCentros] = useState<CentroCosto[]>([]); const [datos, setDatos] = useState<GastosCentro | null>(null); const [error, setError] = useState("");
  useEffect(() => { leerCentros().then(setCentros).catch(() => setCentros([])); }, []);
  useEffect(() => {
    const filtros = new URLSearchParams({ desde: rango.desde, hasta: rango.hasta });
    if (centro) filtros.set("centro_costo", centro);
    setDatos(null);
    api<GastosCentro>(`activos/costos/por-centro?${filtros}`).then(d => { setDatos(d); setError(""); }).catch(x => setError(mensaje(x, "No se pudieron leer los gastos.")));
  }, [rango, centro]);
  return <section className="tarjeta">
    <h2>Gastos por centro de costos</h2>
    <p className="ayuda">Lo gastado en las fechas elegidas: talleres externos, repuestos y{datos?.costo_hora ? "" : ","} tiempo de trabajo propio{datos?.costo_hora ? "" : " (con importe sólo si el costo de la hora está cargado en Parámetros)"}. Cada equipo suma a su centro de costos.</p>
    {error && <ErrorVisible mensaje={error} />}
    <div className="barra-filtros">
      <Rango desde={rango.desde} hasta={rango.hasta} cambiar={(desde, hasta) => setRango({ desde, hasta })} />
      <FiltroCentro centros={centros} valor={centro} cambiar={setCentro} />
    </div>
    <Pestanas chica opciones={[["centros", "Total por centro"], ["equipos", "Por equipo"]] as const} activa={vista} cambiar={setVista} />
    {!datos ? !error && <p className="ayuda">Cargando…</p> : <>
      <p><strong>Total del período: {pesos(datos.total)}</strong></p>
      {vista === "centros" && (datos.centros.length ? <Tabla etiqueta="Total por centro de costos" filas={datos.centros as Array<TotalCentro & Record<string, unknown>>} porPagina={15} alElegir={t => { setCentro(t.centro_costo_id || SIN_CENTRO); setVista("equipos"); }} columnas={[
        { clave: "centro_costo", titulo: "Centro de costos", valor: t => `${t.centro_costo}${t.activo ? "" : " (de baja)"}` },
        { clave: "equipos", titulo: "Equipos", valor: t => String(t.equipos) },
        { clave: "taller", titulo: "Talleres", valor: t => pesos(t.taller) },
        { clave: "repuestos", titulo: "Repuestos", valor: t => pesos(t.repuestos) },
        { clave: "minutos", titulo: "Tiempo propio", valor: t => duracion(t.minutos) },
        { clave: "mano_de_obra", titulo: "Mano de obra", valor: t => datos.costo_hora ? pesos(t.mano_de_obra) : "—" },
        { clave: "total", titulo: "Total", valor: t => <strong>{pesos(t.total)}</strong> },
      ]} /> : <Vacio>No hay gastos en esas fechas.</Vacio>)}
      {vista === "equipos" && (datos.equipos.length ? <Tabla etiqueta="Gastos por equipo" filas={datos.equipos as Array<GastoEquipo & Record<string, unknown>>} porPagina={15} alElegir={e => abrirEquipo(e.codigo)} columnas={[
        { clave: "centro_costo", titulo: "Centro de costos", valor: e => e.centro_costo || "Sin centro" },
        { clave: "codigo", titulo: "Equipo", valor: e => <>{e.codigo}<br /><small>{e.descripcion}</small></> },
        { clave: "trabajos", titulo: "Trabajos", valor: e => String(e.trabajos) },
        { clave: "taller", titulo: "Talleres", valor: e => pesos(e.taller) },
        { clave: "repuestos", titulo: "Repuestos", valor: e => pesos(e.repuestos) },
        { clave: "minutos", titulo: "Tiempo propio", valor: e => duracion(e.minutos) },
        { clave: "total", titulo: "Total", valor: e => <strong>{pesos(e.total)}</strong> },
      ]} /> : <Vacio>No hay gastos en esas fechas.</Vacio>)}
    </>}
  </section>;
}

// --- Órdenes de trabajo internas (OT) ---------------------------------------------
/** Pedida sin señal en el celular y enviada después: se muestran las dos horas. */
const llegoSinSenal = (o: { pedida_en: string; recibida_en?: unknown }) =>
  typeof o.recibida_en === "string" && Date.parse(o.recibida_en) - Date.parse(o.pedida_en) > 5 * 60_000;
type EstadoOT = "pedida" | "aprobada" | "en_curso" | "cerrada" | "rechazada";
export type OrdenTrabajo = Record<string, unknown> & {
  id: string; ot: string; numero: number; codigo: string; descripcion: string; pedido: string; pedida_por: string; pedida_en: string;
  origen: "gestion" | "celular"; estado: EstadoOT; estado_texto: string; aprobada_por: string; aprobada_en: string | null; asignada_a: string;
  iniciada_por: string; iniciada_en: string | null; rechazo_motivo: string; rechazada_por: string; rechazada_en: string | null;
  cerrada_por: string; cerrada_en: string | null; fecha_trabajo: string | null; trabajo_realizado: string; aviso: string;
  minutos: number | null; hecho_por: string; repuestos: Repuesto[]; costo_repuestos: number;
  vales: Vale[]; costo_panol: number;
};
const ESTADOS_OT: Array<[EstadoOT | "abiertas" | "", string]> = [["abiertas", "Abiertas (pedidas, aprobadas y en curso)"], ["pedida", "Pedidas"], ["aprobada", "Aprobadas"], ["en_curso", "En curso"], ["cerrada", "Cerradas"], ["rechazada", "Rechazadas"], ["", "Todas"]];

export function EstadoOrden({ estado, texto }: { estado: EstadoOT; texto: string }) {
  return <span className={`estado estado-ot-${estado}`}>{texto}</span>;
}

/** Pedir una OT: cualquiera con acceso a Mantenimiento. */
export function PedirOrden({ codigo: codigoFijo, cerrar, guardado }: { codigo?: string; cerrar: () => void; guardado: (ot: OrdenTrabajo) => void }) {
  const [equipos, setEquipos] = useState<{ codigo: string; descripcion: string; estado: string }[]>([]);
  useEffect(() => { if (!codigoFijo) api<{ codigo: string; descripcion: string; estado: string }[]>("activos/equipos").then(l => setEquipos(l.filter(e => e.estado !== "DE_BAJA"))).catch(() => setEquipos([])); }, [codigoFijo]);
  return <Formulario titulo="Pedir orden de trabajo" boton="Pedir" tamano="ancha" cerrar={cerrar} enviar={async f => {
    guardado(await api<OrdenTrabajo>("activos/ordenes-trabajo", { method: "POST", body: JSON.stringify({ codigo: codigoFijo ?? normalizarCodigo(String(f.get("codigo") || "")), pedido: f.get("pedido") }) }));
  }}>
    {codigoFijo ? <p className="ayuda">Equipo {codigoFijo}.</p> : <>
      <label>Equipo<input name="codigo" required maxLength={20} autoFocus autoComplete="off" list="equipos-ot" placeholder="Escaneá, escribí (ej. BOM-1) o elegí de la lista" /></label>
      <datalist id="equipos-ot">{equipos.map(e => <option key={e.codigo} value={e.codigo}>{e.descripcion}</option>)}</datalist>
    </>}
    <label>Qué hay que hacer o qué le pasa<textarea name="pedido" required maxLength={500} rows={3} autoFocus={Boolean(codigoFijo)} placeholder="Pierde aceite por el sello, hace ruido al arrancar…" /></label>
    <p className="ayuda">Le llega un aviso al jefe de Mantenimiento para que la apruebe.</p>
  </Formulario>;
}

function VentanaOrden({ orden: inicial, perfil, cerrar, cambio }: { orden: OrdenTrabajo; perfil: string; cerrar: () => void; cambio: () => void }) {
  const [orden, setOrden] = useState(inicial); const [accion, setAccion] = useState<"aprobar" | "rechazar" | "cerrar" | "vale" | null>(null);
  const [insumos, setInsumos] = useState<Insumo[]>([]); const [delPanol, setDelPanol] = useState<RenglonEditable[]>([]); const [vale, setVale] = useState<Vale | null>(null);
  const [error, setError] = useState(""); const [repuestos, setRepuestos] = useState<RepuestoEditable[]>([]);
  const [personal, setPersonal] = useState<string[]>([]); const [quien, setQuien] = useState("");
  const jefe = puedeAprobarOT(perfil);
  useEffect(() => { api<string[]>("activos/preventivo/personal").then(setPersonal).catch(() => setPersonal([])); }, []);
  const ruta = `activos/ordenes-trabajo/${orden.id}`;
  async function recargar() { setOrden(await api<OrdenTrabajo>(ruta)); cambio(); }
  async function hacer(sufijo: string, cuerpo: unknown = {}) {
    const nueva = await api<OrdenTrabajo>(`${ruta}/${sufijo}`, { method: "POST", body: JSON.stringify(cuerpo) });
    setOrden(nueva); setAccion(null); cambio();
  }
  async function empezar() { setError(""); try { await hacer("empezar"); } catch (x) { setError(mensaje(x, "No se pudo guardar.")); } }
  return <Ventana titulo={`${orden.ot} · ${orden.codigo} ${orden.descripcion}`} tamano="ancha" cerrar={cerrar}>
    {error && <ErrorVisible mensaje={error} />}
    <div className="cabecera-ficha"><EstadoOrden estado={orden.estado} texto={orden.estado_texto} /><span className="ayuda">Pedida por {orden.pedida_por} · {momento(orden.pedida_en)}{orden.origen === "celular" ? " · desde el celular" : ""}{llegoSinSenal(orden) ? ` · sin señal, llegó ${momento(String(orden.recibida_en))}` : ""}</span></div>
    <div className="acciones acciones-ficha">
      {jefe && orden.estado === "pedida" && <button className="primario" onClick={() => setAccion("aprobar")}>Aprobar</button>}
      {jefe && (orden.estado === "pedida" || orden.estado === "aprobada") && <button className="peligro" onClick={() => setAccion("rechazar")}>Rechazar</button>}
      {orden.estado === "aprobada" && <button onClick={() => void empezar()}>Empezar (en curso)</button>}
      {puedePedirPanol(perfil) && ["pedida", "aprobada", "en_curso"].includes(orden.estado) && <button onClick={() => setAccion("vale")}>Pedir al pañol</button>}
      {jefe && (orden.estado === "aprobada" || orden.estado === "en_curso") && <button className="primario" onClick={() => { setRepuestos([]); setDelPanol([]); leerInsumos().then(setInsumos).catch(() => setInsumos([])); setAccion("cerrar"); }}>Cerrar con horas y repuestos</button>}
    </div>
    {!jefe && orden.estado === "pedida" && <p className="ayuda">La aprueba o la rechaza el jefe de Mantenimiento.</p>}
    <dl className="ficha">
      <div className="ficha-ancha"><dt>Pedido</dt><dd className="texto-libre">{orden.pedido}</dd></div>
      <div><dt>Aviso al jefe</dt><dd>{orden.aviso || "—"}</dd></div>
      {orden.aprobada_en && <div><dt>Aprobada</dt><dd>{orden.aprobada_por} · {momento(orden.aprobada_en)}{orden.asignada_a ? ` · la hace ${orden.asignada_a}` : ""}</dd></div>}
      {orden.iniciada_en && <div><dt>Empezada</dt><dd>{orden.iniciada_por} · {momento(orden.iniciada_en)}</dd></div>}
      {orden.estado === "rechazada" && <div className="ficha-ancha"><dt>Rechazada</dt><dd>{orden.rechazo_motivo} · {orden.rechazada_por} · {momento(orden.rechazada_en)}</dd></div>}
      {orden.estado === "cerrada" && <>
        <div><dt>Cerrada</dt><dd>{orden.cerrada_por} · {momento(orden.cerrada_en)}</dd></div>
        <div><dt>Hecha por</dt><dd>{orden.hecho_por || "—"} · {dia(orden.fecha_trabajo)}</dd></div>
        <div><dt>Tiempo</dt><dd>{orden.minutos ? duracion(orden.minutos) : "Sin tiempo anotado"}</dd></div>
        <div><dt>Repuestos</dt><dd>{orden.repuestos.length ? orden.repuestos.map(r => `${r.cantidad} × ${r.descripcion}${r.costo != null ? ` (${pesos(r.costo)})` : ""}`).join(", ") : "—"}</dd></div>
        <div className="ficha-ancha"><dt>Trabajo realizado</dt><dd className="texto-libre">{orden.trabajo_realizado}</dd></div>
      </>}
      {orden.vales.length > 0 && <div className="ficha-ancha"><dt>Del pañol{orden.costo_panol ? ` (${pesos(orden.costo_panol)})` : ""}</dt><dd>
        <ul className="pasos-lista">{orden.vales.map(v => <li key={v.id}><button type="button" className="enlace" onClick={() => setVale(v)}>{v.vale}</button> · {v.estado_texto} · {v.items.map(i => `${i.entregada ?? i.cantidad} ${i.unidad} ${i.nombre}`).join(", ")}</li>)}</ul>
      </dd></div>}
    </dl>
    {accion === "vale" && <PedirVale ordenId={orden.id} ot={orden.ot} codigo={orden.codigo} cerrar={() => setAccion(null)} guardado={() => { setAccion(null); void recargar(); }} />}
    {vale && <VentanaVale vale={vale} perfil={perfil} cerrar={() => setVale(null)} cambio={() => void recargar()} />}
    {accion === "aprobar" && <Formulario titulo={`Aprobar ${orden.ot}`} boton="Aprobar" cerrar={() => setAccion(null)} enviar={async f => { await hacer("aprobar", { asignada_a: f.get("asignada_a") || "" }); }}>
      <label>Quién la va a hacer (opcional)<input name="asignada_a" maxLength={120} list="personal-ot" autoFocus /></label>
      <datalist id="personal-ot">{personal.map(n => <option key={n} value={n} />)}</datalist>
    </Formulario>}
    {accion === "rechazar" && <Formulario titulo={`Rechazar ${orden.ot}`} boton="Rechazar" cerrar={() => setAccion(null)} enviar={async f => { await hacer("rechazar", { motivo: f.get("motivo") }); }}>
      <label>Motivo<input name="motivo" required maxLength={300} autoFocus placeholder="Ya se arregló, no corresponde a Mantenimiento…" /></label>
    </Formulario>}
    {accion === "cerrar" && <Formulario titulo={`Cerrar ${orden.ot}`} boton="Cerrar la orden" tamano="ancha" cerrar={() => setAccion(null)} enviar={async f => {
      const minutos = String(f.get("minutos") || "").trim();
      await hacer("cerrar", { fecha: f.get("fecha") || hoyLocal(), hecho_por: f.get("hecho_por"), trabajo_realizado: f.get("trabajo_realizado"), minutos: minutos ? Number(minutos) : null, repuestos: repuestosParaEnviar(repuestos), panol: renglonesParaEnviar(delPanol), bodega_panol: f.get("bodega_panol") || "" });
    }}>
      <label>Trabajo realizado<textarea name="trabajo_realizado" required maxLength={1000} rows={3} autoFocus /></label>
      <div className="campos-en-linea">
        <label>Fecha<input name="fecha" type="date" required defaultValue={hoyLocal()} max={hoyLocal()} /></label>
        {personal.length > 0 && <label>Quién lo hizo<select value={quien} onChange={e => setQuien(e.target.value)} required>
          <option value="" disabled>Elegí la persona</option>
          {personal.map(n => <option key={n} value={n}>{n}</option>)}
          <option value="__otra">Otra persona (escribir el nombre)</option>
        </select></label>}
        {personal.length > 0 && quien !== "__otra" ? <input type="hidden" name="hecho_por" value={quien} />
          : <label>{personal.length ? "Nombre de quien lo hizo" : "Quién lo hizo"}<input name="hecho_por" required maxLength={120} defaultValue={orden.asignada_a} /></label>}
        <label>Tiempo (minutos)<input name="minutos" type="number" min={1} max={10000} /></label>
      </div>
      <EditorPanol insumos={insumos} renglones={delPanol} cambiar={setDelPanol} titulo="Repuestos que salen del pañol (opcional)" ayuda="Descuentan stock y suman al equipo al último precio de ingreso. Lo que ya se entregó con un vale de esta OT no se vuelve a cargar." />
      {delPanol.length > 0 && <label>Pañol de<select name="bodega_panol" defaultValue=""><option value="">La bodega del equipo</option><option value="chimbas">Chimbas</option><option value="media-agua">Media Agua</option><option value="lavalle">Lavalle</option></select></label>}
      <EditorRepuestos repuestos={repuestos} cambiar={setRepuestos} ayuda="Repuestos que no salen del pañol (comprados aparte): sólo queda anotado qué se cambió y cuánto costó; no descuenta stock." />
      <p className="ayuda">Queda como trabajo hecho en planta del equipo: el tiempo y los repuestos suman a sus gastos.</p>
    </Formulario>}
  </Ventana>;
}

/** Pestaña «Órdenes de trabajo»: pedirlas, aprobarlas, empezarlas y cerrarlas. */
export function OrdenesTrabajo({ perfil }: { perfil: string }) {
  const [estado, setEstado] = useState<EstadoOT | "abiertas" | "">("abiertas"); const [rango, setRango] = useState(rangoMesActual);
  const [ordenes, setOrdenes] = useState<OrdenTrabajo[] | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [nueva, setNueva] = useState(false); const [abierta, setAbierta] = useState<OrdenTrabajo | null>(null);
  async function cargar() {
    const filtros = new URLSearchParams({ desde: rango.desde, hasta: rango.hasta });
    if (estado) filtros.set("estado", estado);
    try { setOrdenes(await api<OrdenTrabajo[]>(`activos/ordenes-trabajo?${filtros}`)); setError(""); } catch (x) { setOrdenes([]); setError(mensaje(x, "No se pudieron leer las órdenes de trabajo.")); }
  }
  useEffect(() => { void cargar(); }, [estado, rango]);
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>Órdenes de trabajo internas (OT)</h2><p className="ayuda">Las pide cualquiera de Mantenimiento (también desde el celular). Las aprueba, rechaza y cierra el jefe de Mantenimiento. Al cerrarla se cargan las horas y los repuestos, que suman a los gastos del equipo.</p></div>
      <button className="primario" onClick={() => { setAviso(""); setNueva(true); }}>Pedir orden de trabajo</button></div>
    {aviso && <p className="aviso-exito">{aviso}</p>}
    {error && <ErrorVisible mensaje={error} />}
    <div className="barra-filtros">
      <label>Estado<select value={estado} onChange={e => setEstado(e.target.value as EstadoOT | "abiertas" | "")}>{ESTADOS_OT.map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
      <Rango desde={rango.desde} hasta={rango.hasta} deshabilitado={estado === "abiertas"} cambiar={(desde, hasta) => setRango({ desde, hasta })} />
    </div>
    {estado === "abiertas" && <p className="ayuda">Las abiertas se muestran todas, sin importar la fecha del pedido, para que no quede ninguna sin atender.</p>}
    {!ordenes ? <p className="ayuda">Cargando…</p> : ordenes.length ? <Tabla etiqueta="Órdenes de trabajo" filas={ordenes} porPagina={15} alElegir={setAbierta} columnas={[
      { clave: "ot", titulo: "OT" },
      { clave: "estado", titulo: "Estado", valor: o => <EstadoOrden estado={o.estado} texto={o.estado_texto} /> },
      { clave: "codigo", titulo: "Equipo", valor: o => <>{o.codigo}<br /><small>{o.descripcion}</small></> },
      { clave: "pedido", titulo: "Pedido" },
      { clave: "pedida_por", titulo: "Pidió", valor: o => <>{o.pedida_por}<br /><small>{momento(o.pedida_en)}</small></> },
      { clave: "asignada_a", titulo: "La hace", valor: o => o.hecho_por || o.asignada_a || "—" },
    ]} /> : <Vacio>No hay órdenes de trabajo con estos filtros.</Vacio>}
    {nueva && <PedirOrden cerrar={() => setNueva(false)} guardado={ot => { setNueva(false); setAviso(`Se pidió la ${ot.ot}. ${ot.aviso}`); setEstado("abiertas"); void cargar(); }} />}
    {abierta && <VentanaOrden key={abierta.id} orden={abierta} perfil={perfil} cerrar={() => setAbierta(null)} cambio={() => void cargar()} />}
  </section>;
}

// --- Parámetros: aviso de OT nueva -------------------------------------------------
type ParametrosOT = { canal: "mail" | "whatsapp" | "ninguno"; destinatarios: string[]; telefonos: string[]; jefes: string[]; actualizado_por: string; actualizado_en: string | null };
type Usuario = { id: string; nombre: string; email: string; perfil: string };
type Celular = { telefono: string; nombre: string; bodega: string | null };

export function ParametrosOrdenes() {
  const [datos, setDatos] = useState<ParametrosOT | null>(null); const [usuarios, setUsuarios] = useState<Usuario[]>([]); const [celulares, setCelulares] = useState<Celular[]>([]);
  const [canal, setCanal] = useState<ParametrosOT["canal"]>("mail"); const [error, setError] = useState(""); const [aviso, setAviso] = useState(""); const [ocupado, setOcupado] = useState(false);
  useEffect(() => {
    Promise.all([api<ParametrosOT>("activos/parametros-ordenes"), api<Usuario[]>("activos/parametros-preventivo/usuarios"), api<Celular[]>("activos/parametros-ordenes/celulares")])
      .then(([p, u, c]) => { setDatos(p); setCanal(p.canal); setUsuarios(u); setCelulares(c); })
      .catch(x => setError(mensaje(x, "No se pudieron leer los parámetros de las órdenes de trabajo.")));
  }, []);
  async function guardar(f: FormData) {
    setOcupado(true); setError(""); setAviso("");
    try {
      setDatos(await api<ParametrosOT>("activos/parametros-ordenes", { method: "PUT", body: JSON.stringify({ canal, destinatarios: f.getAll("destinatarios"), telefonos: f.getAll("telefonos") }) }));
      setAviso("Guardado.");
    } catch (x) { setError(mensaje(x, "No se pudo guardar.")); }
    setOcupado(false);
  }
  return <section className="tarjeta">
    <h2>Órdenes de trabajo: aviso al jefe</h2>
    <p className="ayuda">Cuando alguien pide una orden de trabajo, le llega un aviso al jefe de Mantenimiento para que la apruebe o la rechace.</p>
    {error && <ErrorVisible mensaje={error} />}
    {datos && <form className="formulario-ventana" onSubmit={e => { e.preventDefault(); void guardar(new FormData(e.currentTarget)); }}>
      <label>Por dónde<select value={canal} onChange={e => setCanal(e.target.value as ParametrosOT["canal"])}>
        <option value="mail">Por mail</option><option value="whatsapp">Por WhatsApp</option><option value="ninguno">Sin aviso</option>
      </select></label>
      <fieldset className="franjas" hidden={canal !== "mail"}><legend>Quién recibe el mail</legend>
        <p className="ayuda">Sin nadie tildado, le llega a los usuarios con perfil de Encargado de Mantenimiento{datos.jefes.length ? ` (hoy: ${datos.jefes.join(", ")})` : ""}. El mail sale por la casilla de correo cargada en Parámetros.</p>
        {usuarios.length ? usuarios.map(u => <label key={u.id} className="tilde"><input type="checkbox" name="destinatarios" value={u.id} defaultChecked={datos.destinatarios.includes(u.id)} /> {u.nombre} <small className="ayuda">{u.email}</small></label>)
          : <p className="ayuda">No hay usuarios activos con mail. Se cargan en Usuarios.</p>}
      </fieldset>
      <fieldset className="franjas" hidden={canal !== "whatsapp"}><legend>A qué celular</legend>
        <p className="ayuda">Los celulares marcados como Mantenimiento en «Personal en el bot». Para que llegue aunque la persona no haya escrito en las últimas 24 horas, Meta tiene que aprobar la plantilla «orden_trabajo_nueva».</p>
        {celulares.length ? celulares.map(c => <label key={c.telefono} className="tilde"><input type="checkbox" name="telefonos" value={c.telefono} defaultChecked={datos.telefonos.includes(c.telefono)} /> {c.nombre} <small className="ayuda">{c.telefono}</small></label>)
          : <p className="ayuda">No hay celulares de Mantenimiento cargados (o no hay conexión con el bot).</p>}
      </fieldset>
      <div className="acciones"><button className="primario" disabled={ocupado}>Guardar</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
      {datos.actualizado_por && <p className="ayuda">Último cambio: {datos.actualizado_por}, {momento(datos.actualizado_en)}.</p>}
    </form>}
  </section>;
}
