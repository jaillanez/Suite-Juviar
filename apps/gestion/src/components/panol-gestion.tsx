"use client";

import { useEffect, useState } from "react";
import { api, descargarArchivo } from "@/lib/api";
import { normalizarCodigo } from "@/lib/codigos";
import { hoyLocal, rangoMesActual } from "@/lib/fechas";
import { ErrorVisible, FormularioVentana as Formulario, Pestanas, Tabla, Vacio, Ventana } from "./compartidos";

// --- Permisos (espejo de los perfiles del servidor) ---------------------------
/** Ingresos, ajustes, entregas y catálogo: el pañolero y el Encargado de Mantenimiento. */
export const puedeGestionarPanol = (perfil: string) => ["SUPERADMIN", "PANOL", "ENCARGADO_MANTENIMIENTO"].includes(perfil);
/** Piden vales: Mantenimiento y el Encargado. */
export const puedePedirPanol = (perfil: string) => ["SUPERADMIN", "MANTENIMIENTO", "ENCARGADO_MANTENIMIENTO"].includes(perfil);
/** Ven el stock y lo que hay que reponer (también Compras). */
export const puedeVerPanol = (perfil: string) => puedeGestionarPanol(perfil) || puedePedirPanol(perfil) || perfil === "COMPRAS";

const BODEGAS: Record<string, string> = { chimbas: "Chimbas", "media-agua": "Media Agua", lavalle: "Lavalle" };
const mensaje = (x: unknown, defecto: string) => x instanceof Error ? x.message : defecto;
const pesos = (v: number | null | undefined) => v == null ? "—" : v.toLocaleString("es-AR", { style: "currency", currency: "ARS" });
const numero = (v: number | null | undefined) => v == null ? "—" : v.toLocaleString("es-AR", { maximumFractionDigits: 3 });
const momento = (v: string | null) => v ? new Date(v).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" }) : "—";

export type Insumo = { id: string; codigo: string; nombre: string; unidad: string; stock_minimo: number; ubicacion: string; activo: boolean; texto: string; actualizado_por: string; actualizado_en: string | null };
type FilaStock = Insumo & { stock: Record<string, number>; total: number; ultimo_precio: number | null; en_minimo: string[] };
type Movimiento = Record<string, unknown> & { id: string; numero: number; tipo: string; tipo_texto: string; fecha: string; actor: string; bodega_nombre: string; insumo_codigo: string; insumo_nombre: string; unidad: string; cantidad: number; stock_resultante: number; precio_unitario: number | null; importe: number | null; vale: string; codigo: string; ot: string; remito: string; orden_compra: string; motivo: string };
type ItemVale = { insumo_id: string; codigo: string; nombre: string; unidad: string; cantidad: number; entregada: number | null; devuelta: number; consumida: number; precio_unitario: number | null; costo: number | null; sin_stock: boolean; stock_actual: number | null; alcanza: boolean | null };
export type Vale = Record<string, unknown> & { id: string; vale: string; numero: number; estado: "pendiente" | "entregado" | "anulado"; estado_texto: string; bodega: string; bodega_nombre: string; codigo: string; descripcion: string; ot: string; orden_id: string; origen: string; nota: string; items: ItemVale[]; pedido_por: string; pedido_en: string; entregado_por: string; entregado_en: string | null; anulado_por: string; anulado_motivo: string; costo: number; sin_stock: boolean };
type Reponer = Insumo & { bodega: string; bodega_nombre: string; stock_actual: number; faltan: number; consumo_30_dias: number; ultimo_precio: number | null; pedido_en_vales: number };

export function leerInsumos(incluirBajas = false): Promise<Insumo[]> {
  return api<Insumo[]>(`activos/panol/insumos?incluir_bajas=${incluirBajas}`);
}

// --- Renglones de insumos (vale, kit, salida al cerrar una OT) ----------------------
export type RenglonEditable = { insumo_id: string; cantidad: string };
export const renglonesParaEnviar = (lista: RenglonEditable[]) => lista.filter(r => r.insumo_id && Number(r.cantidad) > 0).map(r => ({ insumo_id: r.insumo_id, cantidad: Number(r.cantidad) }));

export function EditorPanol({ insumos, renglones, cambiar, titulo = "Insumos del pañol", ayuda }: { insumos: Insumo[]; renglones: RenglonEditable[]; cambiar: (r: RenglonEditable[]) => void; titulo?: string; ayuda?: string }) {
  const poner = (i: number, cambio: Partial<RenglonEditable>) => cambiar(renglones.map((r, j) => j === i ? { ...r, ...cambio } : r));
  return <fieldset className="franjas"><legend>{titulo}</legend>
    {ayuda && <p className="ayuda">{ayuda}</p>}
    {!insumos.length && <p className="ayuda">El catálogo del pañol todavía no tiene insumos.</p>}
    {renglones.map((r, i) => <div key={i} className="item-panol">
      <select aria-label="Insumo" value={r.insumo_id} onChange={e => poner(i, { insumo_id: e.target.value })}>
        <option value="">Elegí el insumo</option>
        {insumos.map(x => <option key={x.id} value={x.id}>{x.codigo} · {x.nombre} ({x.unidad})</option>)}
      </select>
      <input aria-label="Cantidad" type="number" min={0.001} step="any" value={r.cantidad} onChange={e => poner(i, { cantidad: e.target.value })} />
      <button type="button" aria-label="Quitar" title="Quitar" onClick={() => cambiar(renglones.filter((_, j) => j !== i))}>✕</button>
    </div>)}
    <button type="button" disabled={!insumos.length || renglones.length >= 30} onClick={() => cambiar([...renglones, { insumo_id: "", cantidad: "1" }])}>Agregar insumo</button>
  </fieldset>;
}

function EstadoVale({ vale }: { vale: Vale }) {
  return <span className={`estado estado-vale-${vale.estado}`}>{vale.estado_texto}</span>;
}

const textoItems = (v: Vale) => v.items.map(i => `${numero(i.entregada ?? i.cantidad)} ${i.unidad} ${i.nombre}`).join(", ");

// --- Pedir un vale -------------------------------------------------------------------
/** Pedir al pañol para una OT (el equipo sale de la OT) o para un equipo. */
export function PedirVale({ codigo, ordenId, ot, cerrar, guardado }: { codigo?: string; ordenId?: string; ot?: string; cerrar: () => void; guardado: (v: Vale) => void }) {
  const [insumos, setInsumos] = useState<Insumo[]>([]); const [renglones, setRenglones] = useState<RenglonEditable[]>([{ insumo_id: "", cantidad: "1" }]);
  const [equipos, setEquipos] = useState<{ codigo: string; descripcion: string; estado: string }[]>([]);
  useEffect(() => {
    leerInsumos().then(setInsumos).catch(() => setInsumos([]));
    if (!codigo && !ordenId) api<{ codigo: string; descripcion: string; estado: string }[]>("activos/equipos").then(l => setEquipos(l.filter(e => e.estado !== "DE_BAJA"))).catch(() => setEquipos([]));
  }, [codigo, ordenId]);
  return <Formulario titulo={ot ? `Pedir al pañol para la ${ot}` : "Pedir al pañol (vale de consumo)"} boton="Pedir" tamano="ancha" cerrar={cerrar} enviar={async f => {
    const items = renglonesParaEnviar(renglones);
    if (!items.length) throw new Error("Agregá al menos un insumo con su cantidad.");
    guardado(await api<Vale>("activos/panol/vales", { method: "POST", body: JSON.stringify({
      codigo: codigo ?? (ordenId ? "" : normalizarCodigo(String(f.get("codigo") || ""))), orden_id: ordenId ?? "", bodega: f.get("bodega") || "", items, nota: f.get("nota") || "" }) }));
  }}>
    {ot ? <p className="ayuda">{ot}{codigo ? ` · equipo ${codigo}` : ""}.</p> : codigo ? <p className="ayuda">Equipo {codigo}.</p> : <>
      <label>Equipo<input name="codigo" required maxLength={20} autoFocus autoComplete="off" list="equipos-vale" placeholder="Escaneá, escribí (ej. BOM-1) o elegí de la lista" /></label>
      <datalist id="equipos-vale">{equipos.map(e => <option key={e.codigo} value={e.codigo}>{e.descripcion}</option>)}</datalist>
    </>}
    <label>Pañol de<select name="bodega" defaultValue=""><option value="">La bodega del equipo</option>{Object.entries(BODEGAS).map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
    <EditorPanol insumos={insumos} renglones={renglones} cambiar={setRenglones} titulo="Qué necesitás" />
    <label>Nota (opcional)<input name="nota" maxLength={300} placeholder="Para el lunes a primera hora…" /></label>
    <p className="ayuda">Lo entrega el pañol. Lo entregado suma a los gastos del equipo y de su centro de costos.</p>
  </Formulario>;
}

// --- Ventana de un vale --------------------------------------------------------------
export function VentanaVale({ vale: inicial, perfil, cerrar, cambio }: { vale: Vale; perfil: string; cerrar: () => void; cambio: () => void }) {
  const [vale, setVale] = useState(inicial); const [accion, setAccion] = useState<"entregar" | "anular" | "devolver" | null>(null);
  const gestiona = puedeGestionarPanol(perfil); const ruta = `activos/panol/vales/${vale.id}`;
  async function recargar() { setVale(await api<Vale>(ruta)); setAccion(null); cambio(); }
  return <Ventana titulo={`${vale.vale} · ${vale.codigo} ${vale.descripcion}`} tamano="ancha" cerrar={cerrar}>
    <div className="cabecera-ficha"><EstadoVale vale={vale} /><span className="ayuda">Pedido por {vale.pedido_por} · {momento(vale.pedido_en)}{vale.origen === "celular" ? " · desde el celular" : vale.origen === "preventivo" ? " · kit del preventivo (automático)" : vale.origen === "ot" ? " · al cerrar la OT" : ""}</span></div>
    <div className="acciones acciones-ficha">
      {gestiona && vale.estado === "pendiente" && <button className="primario" onClick={() => setAccion("entregar")}>Entregar</button>}
      {vale.estado === "pendiente" && (gestiona || puedePedirPanol(perfil)) && <button className="peligro" onClick={() => setAccion("anular")}>Anular</button>}
      {gestiona && vale.estado === "entregado" && vale.items.some(i => i.consumida > 0) && <button onClick={() => setAccion("devolver")}>Registrar devolución</button>}
    </div>
    {vale.sin_stock && vale.estado === "pendiente" && <p className="aviso-error">Hay insumos sin stock suficiente en {vale.bodega_nombre}.</p>}
    <dl className="ficha">
      <div><dt>Pañol</dt><dd>{vale.bodega_nombre}</dd></div>
      <div><dt>Para</dt><dd>{vale.ot ? `${vale.ot} · ` : ""}{vale.codigo}</dd></div>
      {vale.nota && <div className="ficha-ancha"><dt>Nota</dt><dd>{vale.nota}</dd></div>}
      {vale.entregado_en && <div><dt>Entregado</dt><dd>{vale.entregado_por} · {momento(vale.entregado_en)}</dd></div>}
      {vale.estado === "entregado" && <div><dt>Costo al equipo</dt><dd>{pesos(vale.costo)}</dd></div>}
      {vale.estado === "anulado" && <div className="ficha-ancha"><dt>Anulado</dt><dd>{vale.anulado_motivo} · {vale.anulado_por}</dd></div>}
    </dl>
    <Tabla etiqueta="Insumos del vale" filas={vale.items as unknown as Record<string, unknown>[]} porPagina={30} claseFila={i => i.alcanza === false ? "fila-alerta" : ""} columnas={[
      { clave: "codigo", titulo: "Código" }, { clave: "nombre", titulo: "Insumo" },
      { clave: "cantidad", titulo: "Pedido", valor: i => `${numero(i.cantidad as number)} ${i.unidad}` },
      ...(vale.estado === "pendiente" ? [{ clave: "stock_actual" as const, titulo: "Hay en el pañol", valor: (i: Record<string, unknown>) => numero(i.stock_actual as number | null) }]
        : [{ clave: "entregada" as const, titulo: "Entregado", valor: (i: Record<string, unknown>) => numero(i.entregada as number | null) },
          { clave: "devuelta" as const, titulo: "Devuelto", valor: (i: Record<string, unknown>) => numero(i.devuelta as number) },
          { clave: "costo" as const, titulo: "Costo", valor: (i: Record<string, unknown>) => i.precio_unitario == null && vale.estado === "entregado" ? "Sin precio de ingreso" : pesos(i.costo as number | null) }]),
    ]} />
    {accion === "entregar" && <Formulario titulo={`Entregar ${vale.vale}`} boton="Entregar" cerrar={() => setAccion(null)} enviar={async f => {
      await api(`${ruta}/entregar`, { method: "POST", body: JSON.stringify({ items: vale.items.map(i => ({ insumo_id: i.insumo_id, cantidad: Number(f.get(i.insumo_id) ?? i.cantidad) })) }) });
      await recargar();
    }}>
      <p className="ayuda">Cargá lo que entregás de cada insumo (0 si no va). Descuenta stock y el costo es el último precio de ingreso.</p>
      {vale.items.map(i => <label key={i.insumo_id}>{i.codigo} · {i.nombre} ({i.unidad}) — hay {numero(i.stock_actual)}<input name={i.insumo_id} type="number" min={0} max={i.cantidad} step="any" required defaultValue={i.cantidad} /></label>)}
    </Formulario>}
    {accion === "anular" && <Formulario titulo={`Anular ${vale.vale}`} boton="Anular" cerrar={() => setAccion(null)} enviar={async f => {
      await api(`${ruta}/anular`, { method: "POST", body: JSON.stringify({ motivo: f.get("motivo") }) }); await recargar();
    }}><label>Motivo<input name="motivo" required maxLength={300} autoFocus placeholder="Ya no hace falta, se pidió de más…" /></label></Formulario>}
    {accion === "devolver" && <Formulario titulo={`Devolución del ${vale.vale}`} boton="Registrar" cerrar={() => setAccion(null)} enviar={async f => {
      await api(`${ruta}/devolver`, { method: "POST", body: JSON.stringify({ insumo_id: f.get("insumo_id"), cantidad: Number(f.get("cantidad")), motivo: f.get("motivo") || "" }) }); await recargar();
    }}>
      <label>Insumo<select name="insumo_id" required>{vale.items.filter(i => i.consumida > 0).map(i => <option key={i.insumo_id} value={i.insumo_id}>{i.codigo} · {i.nombre} (hasta {numero(i.consumida)} {i.unidad})</option>)}</select></label>
      <label>Cantidad que vuelve<input name="cantidad" type="number" min={0.001} step="any" required /></label>
      <label>Motivo (opcional)<input name="motivo" maxLength={300} placeholder="Sobró, no se usó…" /></label>
      <p className="ayuda">Vuelve al stock y se descuenta del gasto del equipo al mismo precio.</p>
    </Formulario>}
  </Ventana>;
}

// --- Pantalla del pañol --------------------------------------------------------------
type Seccion = "stock" | "movimientos" | "vales" | "reponer" | "catalogo";

export function PanolGestion({ perfil }: { perfil: string }) {
  const gestiona = puedeGestionarPanol(perfil); const pide = puedePedirPanol(perfil);
  const opciones = ([["stock", "Stock"], ["movimientos", "Movimientos"], ["vales", "Vales pendientes"], ["reponer", "Para reponer"], ["catalogo", "Catálogo"]] as const)
    .filter(([id]) => id === "stock" || id === "reponer" || (id === "vales" && (gestiona || pide)) || ((id === "movimientos" || id === "catalogo") && gestiona));
  const [seccion, setSeccion] = useState<Seccion>(gestiona ? "vales" : "stock");
  return <>
    <Pestanas chica opciones={opciones} activa={seccion} cambiar={setSeccion} />
    {seccion === "stock" && <Stock perfil={perfil} />}
    {seccion === "movimientos" && gestiona && <Movimientos />}
    {seccion === "vales" && (gestiona || pide) && <Vales perfil={perfil} />}
    {seccion === "reponer" && <ParaReponer />}
    {seccion === "catalogo" && gestiona && <Catalogo />}
  </>;
}

function Stock({ perfil }: { perfil: string }) {
  const gestiona = puedeGestionarPanol(perfil);
  const [datos, setDatos] = useState<FilaStock[] | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [accion, setAccion] = useState<"ingreso" | "ajuste" | null>(null);
  const [renglones, setRenglones] = useState<{ insumo_id: string; cantidad: string; precio: string }[]>([]);
  const [ajusteInsumo, setAjusteInsumo] = useState(""); const [ajusteBodega, setAjusteBodega] = useState("chimbas");
  async function cargar() {
    try { setDatos((await api<{ insumos: FilaStock[] }>("activos/panol/stock")).insumos); setError(""); } catch (x) { setDatos([]); setError(mensaje(x, "No se pudo leer el stock del pañol.")); }
  }
  useEffect(() => { void cargar(); }, []);
  const activos = (datos ?? []).filter(i => i.activo);
  const poner = (i: number, c: Partial<{ insumo_id: string; cantidad: string; precio: string }>) => setRenglones(l => l.map((r, j) => j === i ? { ...r, ...c } : r));
  const elegido = activos.find(i => i.id === ajusteInsumo);
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>Stock del pañol</h2><p className="ayuda">Cuánto hay de cada insumo en cada bodega. En amarillo, lo que llegó al mínimo.</p></div>
      {gestiona && <div className="acciones"><button onClick={() => { setAviso(""); setAjusteInsumo(""); setAccion("ajuste"); }} disabled={!activos.length}>Ajuste por inventario</button><button className="primario" disabled={!activos.length} onClick={() => { setAviso(""); setRenglones([{ insumo_id: "", cantidad: "1", precio: "" }]); setAccion("ingreso"); }}>Ingreso</button></div>}</div>
    {aviso && <p className="aviso-exito">{aviso}</p>}
    {error && <ErrorVisible mensaje={error} />}
    {!datos ? <p className="ayuda">Cargando…</p> : datos.length ? <Tabla etiqueta="Stock del pañol" filas={datos} porPagina={20} claseFila={i => i.en_minimo.length ? "fila-alerta" : ""} columnas={[
      { clave: "codigo", titulo: "Código" },
      { clave: "nombre", titulo: "Insumo", valor: i => <>{i.nombre}{!i.activo && <small> (de baja)</small>}{i.ubicacion && <><br /><small>{i.ubicacion}</small></>}</> },
      ...Object.entries(BODEGAS).map(([id, n]) => ({ clave: "stock" as const, titulo: n, valor: (i: FilaStock) => id in i.stock ? `${numero(i.stock[id])}${i.en_minimo.includes(id) ? " ⚠" : ""}` : "—" })),
      { clave: "total", titulo: "Total", valor: i => `${numero(i.total)} ${i.unidad}` },
      { clave: "stock_minimo", titulo: "Mínimo", valor: i => i.stock_minimo ? numero(i.stock_minimo) : "Sin mínimo" },
      { clave: "ultimo_precio", titulo: "Último precio", valor: i => pesos(i.ultimo_precio) },
    ]} /> : <Vacio>Todavía no hay insumos en el catálogo del pañol.</Vacio>}
    {accion === "ingreso" && <Formulario titulo="Ingreso al pañol" boton="Registrar ingreso" tamano="ancha" cerrar={() => setAccion(null)} enviar={async f => {
      const items = renglones.filter(r => r.insumo_id && Number(r.cantidad) > 0).map(r => ({ insumo_id: r.insumo_id, cantidad: Number(r.cantidad), precio_unitario: r.precio.trim() ? Number(r.precio) : null }));
      if (!items.length) throw new Error("Agregá al menos un insumo con su cantidad.");
      await api("activos/panol/ingresos", { method: "POST", body: JSON.stringify({ bodega: f.get("bodega"), remito: f.get("remito") || "", orden_compra: f.get("orden_compra") || "", items }) });
      setAccion(null); setAviso("Ingreso registrado."); await cargar();
    }}>
      <div className="campos-en-linea">
        <label>Bodega<select name="bodega" required defaultValue="chimbas">{Object.entries(BODEGAS).map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
        <label>Remito (opcional)<input name="remito" maxLength={40} /></label>
        <label>Orden de compra (opcional)<input name="orden_compra" maxLength={40} /></label>
      </div>
      <fieldset className="franjas"><legend>Qué entra</legend>
        <p className="ayuda">El precio unitario es opcional: el último que se cargue es el que se usa para el costo de lo que sale.</p>
        {renglones.map((r, i) => <div key={i} className="item-repuesto">
          <select aria-label="Insumo" value={r.insumo_id} onChange={e => poner(i, { insumo_id: e.target.value })}><option value="">Elegí el insumo</option>{activos.map(x => <option key={x.id} value={x.id}>{x.codigo} · {x.nombre} ({x.unidad})</option>)}</select>
          <input aria-label="Cantidad" type="number" min={0.001} step="any" value={r.cantidad} onChange={e => poner(i, { cantidad: e.target.value })} />
          <input aria-label="Precio unitario ($)" placeholder="Precio $" type="number" min={0} step="0.01" value={r.precio} onChange={e => poner(i, { precio: e.target.value })} />
          <button type="button" aria-label="Quitar" title="Quitar" onClick={() => setRenglones(renglones.filter((_, j) => j !== i))}>✕</button>
        </div>)}
        <button type="button" disabled={renglones.length >= 50} onClick={() => setRenglones([...renglones, { insumo_id: "", cantidad: "1", precio: "" }])}>Agregar insumo</button>
      </fieldset>
    </Formulario>}
    {accion === "ajuste" && <Formulario titulo="Ajuste por inventario" boton="Ajustar" cerrar={() => setAccion(null)} enviar={async f => {
      await api("activos/panol/ajustes", { method: "POST", body: JSON.stringify({ bodega: ajusteBodega, insumo_id: ajusteInsumo, contado: Number(f.get("contado")), motivo: f.get("motivo") }) });
      setAccion(null); setAviso("Ajuste registrado."); await cargar();
    }}>
      <label>Bodega<select value={ajusteBodega} onChange={e => setAjusteBodega(e.target.value)}>{Object.entries(BODEGAS).map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
      <label>Insumo<select required value={ajusteInsumo} onChange={e => setAjusteInsumo(e.target.value)}><option value="">Elegí el insumo</option>{activos.map(x => <option key={x.id} value={x.id}>{x.codigo} · {x.nombre}</option>)}</select></label>
      {elegido && <p className="ayuda">Hoy figura {numero(elegido.stock[ajusteBodega] ?? 0)} {elegido.unidad} en {BODEGAS[ajusteBodega]}.</p>}
      <label>Lo que se contó<input name="contado" type="number" min={0} step="any" required /></label>
      <label>Motivo<input name="motivo" required maxLength={300} placeholder="Inventario mensual, rotura, vencido…" /></label>
    </Formulario>}
  </section>;
}

function Movimientos() {
  const [rango, setRango] = useState(rangoMesActual);
  const [bodega, setBodega] = useState(""); const [tipo, setTipo] = useState(""); const [insumo, setInsumo] = useState("");
  const [insumos, setInsumos] = useState<Insumo[]>([]);
  const [filas, setFilas] = useState<Movimiento[] | null>(null); const [error, setError] = useState("");
  const consulta = () => { const q = new URLSearchParams({ desde: rango.desde, hasta: rango.hasta }); if (bodega) q.set("bodega", bodega); if (tipo) q.set("tipo", tipo); if (insumo) q.set("insumo_id", insumo); return q; };
  useEffect(() => { leerInsumos(true).then(setInsumos).catch(() => setInsumos([])); }, []);
  useEffect(() => {
    api<Movimiento[]>(`activos/panol/movimientos?${consulta()}`).then(f => { setFilas(f); setError(""); }).catch(x => { setFilas([]); setError(mensaje(x, "No se pudieron leer los movimientos.")); });
  }, [rango, bodega, tipo, insumo]);
  async function exportar() {
    try { await descargarArchivo(`activos/panol/movimientos.csv?${consulta()}`, `panol_movimientos_${rango.desde}_${rango.hasta}.csv`); } catch (x) { setError(mensaje(x, "No se pudo exportar.")); }
  }
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>Movimientos del pañol</h2><p className="ayuda">Cada ingreso, entrega de vale, ajuste y devolución, con quién y cuándo.</p></div>
      <button onClick={() => void exportar()}>Exportar CSV</button></div>
    {error && <ErrorVisible mensaje={error} />}
    <div className="barra-filtros">
      <label>Desde<input type="date" required value={rango.desde} max={rango.hasta} onChange={e => e.target.value && setRango({ ...rango, desde: e.target.value })} /></label>
      <label>Hasta<input type="date" required value={rango.hasta} min={rango.desde} max={hoyLocal()} onChange={e => e.target.value && setRango({ ...rango, hasta: e.target.value })} /></label>
      <label>Bodega<select value={bodega} onChange={e => setBodega(e.target.value)}><option value="">Todas</option>{Object.entries(BODEGAS).map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
      <label>Movimiento<select value={tipo} onChange={e => setTipo(e.target.value)}><option value="">Todos</option><option value="ingreso">Ingresos</option><option value="egreso">Egresos (vales)</option><option value="ajuste">Ajustes</option><option value="devolucion">Devoluciones</option></select></label>
      <label>Insumo<select value={insumo} onChange={e => setInsumo(e.target.value)}><option value="">Todos</option>{insumos.map(i => <option key={i.id} value={i.id}>{i.codigo} · {i.nombre}</option>)}</select></label>
    </div>
    {!filas ? <p className="ayuda">Cargando…</p> : filas.length ? <Tabla etiqueta="Movimientos del pañol" filas={filas} porPagina={20} columnas={[
      { clave: "numero", titulo: "N.º" },
      { clave: "fecha", titulo: "Cuándo", valor: m => <>{momento(m.fecha)}<br /><small>{m.actor}</small></> },
      { clave: "tipo_texto", titulo: "Movimiento" },
      { clave: "bodega_nombre", titulo: "Bodega" },
      { clave: "insumo_codigo", titulo: "Insumo", valor: m => <>{m.insumo_codigo}<br /><small>{m.insumo_nombre}</small></> },
      { clave: "cantidad", titulo: "Cantidad", valor: m => `${m.cantidad > 0 ? "+" : ""}${numero(m.cantidad)} ${m.unidad}` },
      { clave: "stock_resultante", titulo: "Queda", valor: m => numero(m.stock_resultante) },
      { clave: "importe", titulo: "Importe", valor: m => pesos(m.importe) },
      { clave: "motivo", titulo: "Detalle", valor: m => [m.vale, m.ot, m.codigo, m.remito && `Remito ${m.remito}`, m.orden_compra && `OC ${m.orden_compra}`, m.motivo].filter(Boolean).join(" · ") || "—" },
    ]} /> : <Vacio>No hay movimientos con estos filtros.</Vacio>}
  </section>;
}

function Vales({ perfil }: { perfil: string }) {
  const pide = puedePedirPanol(perfil);
  const hoy = hoyLocal();
  const [estado, setEstado] = useState<"pendiente" | "entregado" | "anulado" | "">("pendiente"); const [rango, setRango] = useState(rangoMesActual);
  const [vales, setVales] = useState<Vale[] | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [nuevo, setNuevo] = useState(false); const [abierto, setAbierto] = useState<Vale | null>(null);
  async function cargar() {
    const q = new URLSearchParams({ desde: rango.desde, hasta: rango.hasta }); if (estado) q.set("estado", estado);
    try { setVales(await api<Vale[]>(`activos/panol/vales?${q}`)); setError(""); } catch (x) { setVales([]); setError(mensaje(x, "No se pudieron leer los vales.")); }
  }
  useEffect(() => { void cargar(); }, [estado, rango]);
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>Vales de consumo</h2><p className="ayuda">Los pide Mantenimiento (también desde el celular) para una OT o un equipo y los entrega el pañol. Los del kit del preventivo se arman solos.</p></div>
      {pide && <button className="primario" onClick={() => { setAviso(""); setNuevo(true); }}>Pedir al pañol</button>}</div>
    {aviso && <p className="aviso-exito">{aviso}</p>}
    {error && <ErrorVisible mensaje={error} />}
    <div className="barra-filtros">
      <label>Estado<select value={estado} onChange={e => setEstado(e.target.value as typeof estado)}><option value="pendiente">Pendientes de entrega</option><option value="entregado">Entregados</option><option value="anulado">Anulados</option><option value="">Todos</option></select></label>
      <label>Desde<input type="date" required value={rango.desde} max={rango.hasta} disabled={estado === "pendiente"} onChange={e => e.target.value && setRango({ ...rango, desde: e.target.value })} /></label>
      <label>Hasta<input type="date" required value={rango.hasta} min={rango.desde} max={hoy} disabled={estado === "pendiente"} onChange={e => e.target.value && setRango({ ...rango, hasta: e.target.value })} /></label>
    </div>
    {estado === "pendiente" && <p className="ayuda">Los pendientes se muestran todos, sin importar la fecha del pedido.</p>}
    {!vales ? <p className="ayuda">Cargando…</p> : vales.length ? <Tabla etiqueta="Vales de consumo" filas={vales} porPagina={15} alElegir={setAbierto} claseFila={v => v.sin_stock && v.estado === "pendiente" ? "fila-alerta" : ""} columnas={[
      { clave: "vale", titulo: "Vale" },
      { clave: "estado", titulo: "Estado", valor: v => <><EstadoVale vale={v} />{v.sin_stock && v.estado === "pendiente" && <><br /><small>Falta stock</small></>}</> },
      { clave: "codigo", titulo: "Para", valor: v => <>{v.ot ? `${v.ot} · ` : ""}{v.codigo}<br /><small>{v.descripcion}</small></> },
      { clave: "bodega_nombre", titulo: "Pañol" },
      { clave: "items", titulo: "Insumos", valor: textoItems },
      { clave: "pedido_por", titulo: "Pidió", valor: v => <>{v.pedido_por}<br /><small>{momento(v.pedido_en)}</small></> },
    ]} /> : <Vacio>No hay vales con estos filtros.</Vacio>}
    {nuevo && <PedirVale cerrar={() => setNuevo(false)} guardado={v => { setNuevo(false); setAviso(`Se pidió el ${v.vale}.${v.sin_stock ? " Ojo: no alcanza el stock de algún insumo." : ""}`); setEstado("pendiente"); void cargar(); }} />}
    {abierto && <VentanaVale key={abierto.id} vale={abierto} perfil={perfil} cerrar={() => setAbierto(null)} cambio={() => void cargar()} />}
  </section>;
}

function ParaReponer() {
  const [filas, setFilas] = useState<Reponer[] | null>(null); const [error, setError] = useState("");
  useEffect(() => { api<Reponer[]>("activos/panol/para-reponer").then(setFilas).catch(x => { setFilas([]); setError(mensaje(x, "No se pudo leer la lista para reponer.")); }); }, []);
  return <section className="tarjeta">
    <h2>Para reponer</h2>
    <p className="ayuda">Insumos que llegaron al stock mínimo (o quedaron debajo) en alguna bodega. Cuando pasa, se le avisa a Compras por mail (se elige en Parámetros → Pañol). Es un aviso: no es un pedido.</p>
    {error && <ErrorVisible mensaje={error} />}
    {!filas ? <p className="ayuda">Cargando…</p> : filas.length ? <Tabla etiqueta="Insumos para reponer" filas={filas} porPagina={20} columnas={[
      { clave: "codigo", titulo: "Código" }, { clave: "nombre", titulo: "Insumo" }, { clave: "bodega_nombre", titulo: "Bodega" },
      { clave: "stock_actual", titulo: "Hay", valor: f => `${numero(f.stock_actual)} ${f.unidad}` },
      { clave: "stock_minimo", titulo: "Mínimo", valor: f => numero(f.stock_minimo) },
      { clave: "consumo_30_dias", titulo: "Consumo 30 días", valor: f => numero(f.consumo_30_dias) },
      { clave: "pedido_en_vales", titulo: "En vales pendientes", valor: f => numero(f.pedido_en_vales) },
      { clave: "ultimo_precio", titulo: "Último precio", valor: f => pesos(f.ultimo_precio) },
    ]} /> : <Vacio>No hay nada para reponer.</Vacio>}
  </section>;
}

function Catalogo() {
  const [insumos, setInsumos] = useState<Insumo[] | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [editando, setEditando] = useState<Insumo | "nuevo" | null>(null);
  async function cargar() { try { setInsumos(await leerInsumos(true)); setError(""); } catch (x) { setInsumos([]); setError(mensaje(x, "No se pudo leer el catálogo.")); } }
  useEffect(() => { void cargar(); }, []);
  async function cambiarEstado(i: Insumo, activo: boolean) {
    setError("");
    try {
      if (activo) await api(`activos/panol/insumos/${i.id}`, { method: "PUT", body: JSON.stringify({ codigo: i.codigo, nombre: i.nombre, unidad: i.unidad, stock_minimo: i.stock_minimo, ubicacion: i.ubicacion, activo: true }) });
      else await api(`activos/panol/insumos/${i.id}`, { method: "DELETE" });
      setAviso(activo ? `${i.codigo} vuelve a estar activo.` : `${i.codigo} quedó de baja: ya no se ofrece, pero su historia se sigue viendo.`); await cargar();
    } catch (x) { setError(mensaje(x, "No se pudo guardar.")); }
  }
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>Catálogo del pañol</h2><p className="ayuda">Insumos y repuestos críticos. El stock mínimo se controla en cada bodega donde el insumo tiene movimientos.</p></div>
      <button className="primario" onClick={() => { setAviso(""); setEditando("nuevo"); }}>Nuevo insumo</button></div>
    {aviso && <p className="aviso-exito">{aviso}</p>}
    {error && <ErrorVisible mensaje={error} />}
    {!insumos ? <p className="ayuda">Cargando…</p> : insumos.length ? <Tabla etiqueta="Catálogo del pañol" filas={insumos} porPagina={20} claseFila={i => i.activo ? "" : "contacto-inactivo"} columnas={[
      { clave: "codigo", titulo: "Código" }, { clave: "nombre", titulo: "Nombre" }, { clave: "unidad", titulo: "Unidad" },
      { clave: "stock_minimo", titulo: "Mínimo", valor: i => i.stock_minimo ? numero(i.stock_minimo) : "Sin mínimo" },
      { clave: "ubicacion", titulo: "Ubicación", valor: i => i.ubicacion || "—" },
      { clave: "activo", titulo: "Estado", valor: i => i.activo ? "Activo" : "De baja" },
      { clave: "id", titulo: "", valor: i => <div className="acciones-fila"><button onClick={() => { setAviso(""); setEditando(i); }}>Editar</button>{i.activo ? <button className="peligro" onClick={() => void cambiarEstado(i, false)}>Dar de baja</button> : <button onClick={() => void cambiarEstado(i, true)}>Reactivar</button>}</div> },
    ]} /> : <Vacio>El catálogo está vacío. Cargá los insumos con «Nuevo insumo».</Vacio>}
    {editando && <Formulario titulo={editando === "nuevo" ? "Nuevo insumo" : `Editar ${editando.codigo}`} boton="Guardar" cerrar={() => setEditando(null)} enviar={async f => {
      const cuerpo = JSON.stringify({ codigo: f.get("codigo"), nombre: f.get("nombre"), unidad: f.get("unidad"), stock_minimo: Number(f.get("stock_minimo") || 0), ubicacion: f.get("ubicacion") || "", activo: editando === "nuevo" ? true : editando.activo });
      await (editando === "nuevo" ? api("activos/panol/insumos", { method: "POST", body: cuerpo }) : api(`activos/panol/insumos/${editando.id}`, { method: "PUT", body: cuerpo }));
      setEditando(null); setAviso("Insumo guardado."); await cargar();
    }}>
      <label>Código<input name="codigo" required maxLength={30} autoFocus defaultValue={editando === "nuevo" ? "" : editando.codigo} placeholder="SELLO-35" /></label>
      <label>Nombre<input name="nombre" required maxLength={120} defaultValue={editando === "nuevo" ? "" : editando.nombre} placeholder="Sello mecánico 35 mm" /></label>
      <div className="campos-en-linea">
        <label>Unidad<input name="unidad" required maxLength={20} list="unidades-panol" defaultValue={editando === "nuevo" ? "unidad" : editando.unidad} /></label>
        <label>Stock mínimo<input name="stock_minimo" type="number" min={0} step="any" defaultValue={editando === "nuevo" ? 0 : editando.stock_minimo} /></label>
      </div>
      <datalist id="unidades-panol"><option value="unidad" /><option value="litro" /><option value="kg" /><option value="metro" /><option value="juego" /></datalist>
      <label>Ubicación (opcional)<input name="ubicacion" maxLength={80} defaultValue={editando === "nuevo" ? "" : editando.ubicacion} placeholder="Estante 3, cajón B" /></label>
      <p className="ayuda">Con mínimo 0 no se avisa a Compras.</p>
    </Formulario>}
  </section>;
}

// --- Kit de una tarea del preventivo ---------------------------------------------------
type Kit = { tarea_id: string; items: { insumo_id: string; cantidad: number; codigo: string; nombre: string; unidad: string; activo: boolean }[] };
export function leerKits(): Promise<Record<string, Kit>> { return api<Record<string, Kit>>("activos/panol/kits"); }
export const textoKit = (k?: Kit) => k?.items.length ? k.items.map(i => `${i.cantidad} ${i.unidad} ${i.nombre}`).join(", ") : "";

export function EditarKit({ tarea, kit, cerrar, guardado }: { tarea: { id: string; nombre: string }; kit?: Kit; cerrar: () => void; guardado: () => void }) {
  const [insumos, setInsumos] = useState<Insumo[]>([]);
  const [renglones, setRenglones] = useState<RenglonEditable[]>(kit?.items.map(i => ({ insumo_id: i.insumo_id, cantidad: String(i.cantidad) })) ?? []);
  useEffect(() => { leerInsumos().then(setInsumos).catch(() => setInsumos([])); }, []);
  return <Formulario titulo={`Kit del pañol: ${tarea.nombre}`} boton="Guardar kit" tamano="ancha" cerrar={cerrar} enviar={async () => {
    await api(`activos/panol/kits/${tarea.id}`, { method: "PUT", body: JSON.stringify({ items: renglonesParaEnviar(renglones) }) }); guardado();
  }}>
    <EditorPanol insumos={insumos} renglones={renglones} cambiar={setRenglones} titulo="Insumos que lleva el servicio" ayuda="Cuando un equipo llega al porcentaje del ciclo elegido en Parámetros, se arma solo el pedido de este kit al pañol de su bodega (o sólo se avisa, según Parámetros → Pañol). Sin insumos, la tarea queda sin kit." />
  </Formulario>;
}

// --- Parámetros ----------------------------------------------------------------------
type ParametrosPanolDatos = { permitir_negativo: boolean; canal_reposicion: "mail" | "ninguno"; destinatarios: string[]; kit_modo: "pedido" | "aviso"; compras: string[]; actualizado_por: string; actualizado_en: string | null };
type Usuario = { id: string; nombre: string; email: string; perfil: string };

export function ParametrosPanol() {
  const [datos, setDatos] = useState<ParametrosPanolDatos | null>(null); const [usuarios, setUsuarios] = useState<Usuario[]>([]);
  const [canal, setCanal] = useState<"mail" | "ninguno">("mail"); const [error, setError] = useState(""); const [aviso, setAviso] = useState(""); const [ocupado, setOcupado] = useState(false);
  useEffect(() => {
    Promise.all([api<ParametrosPanolDatos>("activos/parametros-panol"), api<Usuario[]>("activos/parametros-preventivo/usuarios")])
      .then(([p, u]) => { setDatos(p); setCanal(p.canal_reposicion); setUsuarios(u); })
      .catch(x => setError(mensaje(x, "No se pudieron leer los parámetros del pañol.")));
  }, []);
  async function guardar(f: FormData) {
    setOcupado(true); setError(""); setAviso("");
    try {
      setDatos(await api<ParametrosPanolDatos>("activos/parametros-panol", { method: "PUT", body: JSON.stringify({
        permitir_negativo: f.get("permitir_negativo") === "on", canal_reposicion: canal, destinatarios: f.getAll("destinatarios"), kit_modo: f.get("kit_modo") }) }));
      setAviso("Guardado.");
    } catch (x) { setError(mensaje(x, "No se pudo guardar.")); }
    setOcupado(false);
  }
  return <section className="tarjeta">
    <h2>Pañol de Mantenimiento</h2>
    {error && <ErrorVisible mensaje={error} />}
    {datos && <form className="formulario-ventana" onSubmit={e => { e.preventDefault(); void guardar(new FormData(e.currentTarget)); }}>
      <label className="tilde"><input type="checkbox" name="permitir_negativo" defaultChecked={datos.permitir_negativo} /> Permitir que el stock quede negativo (si no, no se entrega lo que no hay)</label>
      <label>Kit del preventivo, al llegar al porcentaje del ciclo<select name="kit_modo" defaultValue={datos.kit_modo}><option value="pedido">Armar solo el pedido al pañol</option><option value="aviso">Sólo avisar</option></select></label>
      <label>Aviso para reponer (insumo en el mínimo o kit sin stock)<select value={canal} onChange={e => setCanal(e.target.value as "mail" | "ninguno")}><option value="mail">Por mail</option><option value="ninguno">Sin aviso (sólo la lista «Para reponer»)</option></select></label>
      <fieldset className="franjas" hidden={canal !== "mail"}><legend>Quién recibe el mail</legend>
        <p className="ayuda">Sin nadie tildado, les llega a los usuarios con perfil de Compras{datos.compras.length ? ` (hoy: ${datos.compras.join(", ")})` : ""}. El mail sale por la casilla de correo cargada en Parámetros.</p>
        {usuarios.length ? usuarios.map(u => <label key={u.id} className="tilde"><input type="checkbox" name="destinatarios" value={u.id} defaultChecked={datos.destinatarios.includes(u.id)} /> {u.nombre} <small className="ayuda">{u.email}</small></label>)
          : <p className="ayuda">No hay usuarios activos con mail. Se cargan en Usuarios.</p>}
      </fieldset>
      <div className="acciones"><button className="primario" disabled={ocupado}>Guardar</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
      {datos.actualizado_por && <p className="ayuda">Último cambio: {datos.actualizado_por}, {momento(datos.actualizado_en)}.</p>}
    </form>}
  </section>;
}
