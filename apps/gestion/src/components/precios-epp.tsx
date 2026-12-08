"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, descargarArchivo } from "@/lib/api";
import { hoyLocal, rangoMesActual } from "@/lib/fechas";
import { ErrorVisible, FormularioVentana, Tabla, Vacio, Ventana } from "./compartidos";

type Fila = Record<string, unknown> & { codigo: string; nombre: string; activo: boolean; precio: string | null; desde: string | null; cargado_por: string | null; proximo: { precio: string; desde: string } | null; historial: number; sin_precio: boolean };
type Listado = { fecha: string; filas: Fila[]; sin_precio: number; puede_gestionar: boolean };
type Registro = Record<string, unknown> & { id: string; precio: string; desde: string; cargado_por: string; cargado_en: string; origen: string; archivo: string | null; anulado_por: string | null; anulado_en: string | null };
type Historial = { codigo: string; nombre: string; precios: Registro[] };
type Valida = Record<string, unknown> & { fila: number; codigo: string; nombre: string; precio: string; desde: string; precio_anterior: string | null };
type ErrorFila = Record<string, unknown> & { fila: number; texto: string; motivo: string };
type Previa = { codigo: string | null; listo: boolean; encabezados: string[]; columnas: Record<string, number>; fila_titulos: number; validas: Valida[]; errores: ErrorFila[]; mensaje: string | null };
type Parametros = { tamano_maximo_mb: number; filas_maximas: number; dias_futuro: number; por_defecto: { tamano_maximo_mb: number; filas_maximas: number; dias_futuro: number }; actualizado_por: string | null; actualizado_en: string | null };
type Costo = Record<string, unknown> & { clave: string; nombre: string; empresa: string; entregas: number; unidades: number; costo: number; unidades_sin_precio: number; articulos_sin_precio: string[]; completo: boolean };
type Costos = { filas: Costo[]; total: number; unidades_sin_precio: number; articulos_sin_precio: string[]; marca: string | null };

const CAMPOS: Array<[string, string]> = [["codigo", "Código"], ["nombre", "Artículo"], ["precio", "Precio"], ["desde", "Rige desde"]];
const texto = (x: unknown) => x instanceof Error ? x.message : "No se pudo completar la operación.";
export const pesos = (valor: number | string) => Number(valor).toLocaleString("es-AR", { style: "currency", currency: "ARS", minimumFractionDigits: 2 });
const fecha = (iso: string) => iso.split("-").reverse().join("/");
const SinPrecio = () => <span className="estado estado-alerta">Sin precio</span>;

function leerBase64(archivo: File): Promise<string> {
  return new Promise((ok, mal) => { const l = new FileReader(); l.onerror = mal; l.onload = () => ok(String(l.result).split(",")[1] ?? ""); l.readAsDataURL(archivo); });
}

/** Carga de un precio a mano: artículo, precio y fecha desde la que rige (hoy por defecto). */
function CargarPrecio({ filas, codigo, cerrar, guardado }: { filas: Fila[]; codigo?: string; cerrar: () => void; guardado: () => Promise<void> }) {
  return <FormularioVentana titulo="Cargar precio" boton="Guardar" cerrar={cerrar} enviar={async f => {
    await api("rrhh-epp-precios", { method: "POST", body: JSON.stringify({ codigo: f.get("codigo"), precio: String(f.get("precio") || "").trim(), desde: f.get("desde") }) });
    await guardado();
  }}>
    <div className="form-grid">
      <label>Artículo<select name="codigo" required defaultValue={codigo ?? ""}><option value="" disabled>Elegí el artículo</option>{filas.filter(f => f.activo).map(f => <option key={f.codigo} value={f.codigo}>{f.nombre} · {f.codigo}</option>)}</select></label>
      <label>Precio por unidad ($)<input name="precio" required inputMode="decimal" placeholder="Por ejemplo 12.500,00" /></label>
      <label>Rige desde<input name="desde" type="date" required defaultValue={hoyLocal()} /></label>
    </div>
    <p className="ayuda">Las entregas desde esa fecha se valorizan con este precio. Las anteriores siguen con el precio que regía ese día.</p>
  </FormularioVentana>;
}

/** Subida de la lista de precios: vista previa, columnas elegibles y confirmación. */
function SubirPrecios({ cerrar, guardado }: { cerrar: () => void; guardado: (cargados: number) => Promise<void> }) {
  const [archivo, setArchivo] = useState<File | null>(null); const [desde, setDesde] = useState(hoyLocal());
  const [previa, setPrevia] = useState<Previa | null>(null); const [columnas, setColumnas] = useState<Record<string, number>>({});
  const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false);
  async function revisar(elegidas?: Record<string, number>) {
    if (!archivo) { setError("Elegí el archivo."); return; }
    setError(""); setOcupado(true);
    try {
      const datos = await api<Previa>("rrhh-epp-precios/vista-previa", { method: "POST", body: JSON.stringify({ nombre_archivo: archivo.name, contenido_base64: await leerBase64(archivo), desde, columnas: elegidas ?? null }) });
      setPrevia(datos); setColumnas(datos.columnas);
    } catch (x) { setError(texto(x)); setPrevia(null); }
    setOcupado(false);
  }
  async function confirmar() {
    if (!previa?.codigo) return; setOcupado(true); setError("");
    try { const r = await api<{ cargados: number }>("rrhh-epp-precios/confirmar", { method: "POST", body: JSON.stringify({ codigo: previa.codigo }) }); await guardado(r.cargados); }
    catch (x) { setError(texto(x)); }
    setOcupado(false);
  }
  return <Ventana titulo="Subir lista de precios" tamano="amplia" cerrar={cerrar}>
    {error && <ErrorVisible mensaje={error} />}
    <p className="ayuda">Excel (.xlsx) o CSV con una fila por artículo: el código o el nombre del artículo, el precio y, si querés, la fecha desde la que rige. Si no trae fecha, se usa la de abajo. Nada se guarda hasta que confirmes.</p>
    <div className="form-linea">
      <label>Archivo<input type="file" accept=".xlsx,.csv,.txt" onChange={e => { setArchivo(e.target.files?.[0] ?? null); setPrevia(null); }} /></label>
      <label>Rige desde (si el archivo no trae fecha)<input type="date" value={desde} required onChange={e => setDesde(e.target.value)} /></label>
      <button className="primario" disabled={ocupado || !archivo} onClick={() => revisar()}>{ocupado ? "Revisando…" : "Ver vista previa"}</button>
    </div>
    {previa && <>
      <h3>Columnas</h3>
      <p className="ayuda">Títulos en la fila {previa.fila_titulos}. Si alguna columna no es la correcta, elegila y volvé a revisar.</p>
      <div className="form-linea">
        {CAMPOS.map(([campo, titulo]) => <label key={campo}>{titulo}<select value={columnas[campo] ?? -1} onChange={e => setColumnas(c => ({ ...c, [campo]: Number(e.target.value) }))}><option value={-1}>(no está)</option>{previa.encabezados.map((h, i) => <option key={i} value={i}>{h || `Columna ${i + 1}`}</option>)}</select></label>)}
        <button disabled={ocupado} onClick={() => revisar(columnas)}>Revisar con estas columnas</button>
      </div>
      {previa.mensaje && <p className="aviso-faltantes" role="note">{previa.mensaje}</p>}
      {previa.validas.length > 0 && <><h3>Se van a cargar {previa.validas.length} precios</h3><Tabla etiqueta="Precios a cargar" porPagina={8} filas={previa.validas} columnas={[
        { clave: "fila", titulo: "Fila" }, { clave: "nombre", titulo: "Artículo", valor: v => `${v.nombre} · ${v.codigo}` },
        { clave: "precio", titulo: "Precio", valor: v => pesos(v.precio) }, { clave: "desde", titulo: "Rige desde", valor: v => fecha(v.desde) },
        { clave: "precio_anterior", titulo: "Precio que regía", valor: v => v.precio_anterior ? pesos(v.precio_anterior) : <SinPrecio /> },
      ]} /></>}
      {previa.errores.length > 0 && <><h3>{previa.errores.length} filas no se pueden cargar</h3><Tabla etiqueta="Filas con error" porPagina={6} filas={previa.errores} columnas={[{ clave: "fila", titulo: "Fila" }, { clave: "texto", titulo: "Artículo" }, { clave: "motivo", titulo: "Motivo" }]} /></>}
      <div className="acciones"><button onClick={cerrar}>Cancelar</button><button className="primario" disabled={ocupado || !previa.codigo} onClick={confirmar}>Confirmar y cargar {previa.validas.length} precios</button></div>
    </>}
  </Ventana>;
}

/** Gestión → EPP → «Precios»: precio vigente de cada artículo, historial y carga. */
export function PreciosEpp() {
  const [datos, setDatos] = useState<Listado | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [cargando, setCargando] = useState<{ codigo?: string } | null>(null); const [subiendo, setSubiendo] = useState(false);
  const [historial, setHistorial] = useState<Historial | null>(null);
  const cargar = useCallback(async () => setDatos(await api<Listado>("rrhh-epp-precios")), []);
  useEffect(() => { cargar().catch(x => setError(texto(x))); }, [cargar]);
  async function verHistorial(codigo: string) { setError(""); try { setHistorial(await api<Historial>(`rrhh-epp-precios/articulos/${encodeURIComponent(codigo)}`)); } catch (x) { setError(texto(x)); } }
  async function anular(r: Registro) {
    if (!historial) return;
    try { await api(`rrhh-epp-precios/${r.id}/anular`, { method: "POST" }); await verHistorial(historial.codigo); await cargar(); } catch (x) { setError(texto(x)); }
  }
  if (!datos) return error ? <ErrorVisible mensaje={error} /> : <p className="ayuda">Cargando…</p>;
  return <section className="tarjeta">
    <div className="titulo-fila"><h2>Precios de los artículos</h2>{datos.puede_gestionar && <div className="acciones"><button onClick={() => setSubiendo(true)}>Subir Excel o CSV</button><button className="primario" onClick={() => setCargando({})}>Cargar precio</button></div>}</div>
    {error && <ErrorVisible mensaje={error} />}
    {aviso && <div className="aviso-exito" role="status">{aviso}</div>}
    {datos.sin_precio > 0 && <p className="aviso-faltantes" role="note">{datos.sin_precio} artículos activos todavía no tienen precio. Sus entregas figuran «sin precio» en los costos y no suman.</p>}
    <p className="ayuda">Precio vigente hoy. Tocá un artículo para ver su historial.</p>
    {datos.filas.length ? <Tabla etiqueta="Precios de EPP" porPagina={12} filas={datos.filas} alElegir={f => void verHistorial(f.codigo)} columnas={[
      { clave: "nombre", titulo: "Artículo", valor: f => `${f.nombre}${f.activo ? "" : " (baja)"}` }, { clave: "codigo", titulo: "Código" },
      { clave: "precio", titulo: "Precio vigente", valor: f => f.precio ? pesos(f.precio) : <SinPrecio /> },
      { clave: "desde", titulo: "Desde", valor: f => f.desde ? fecha(f.desde) : "—" },
      { clave: "proximo", titulo: "Próximo", valor: f => f.proximo ? `${pesos(f.proximo.precio)} desde ${fecha(f.proximo.desde)}` : "—" },
    ]} /> : <Vacio>El catálogo de EPP no tiene artículos.</Vacio>}
    {cargando && <CargarPrecio filas={datos.filas} {...cargando} cerrar={() => setCargando(null)} guardado={async () => { setCargando(null); setAviso("Precio guardado."); await cargar(); }} />}
    {subiendo && <SubirPrecios cerrar={() => setSubiendo(false)} guardado={async n => { setSubiendo(false); setAviso(`Se cargaron ${n} precios.`); await cargar(); }} />}
    {historial && <Ventana titulo={historial.nombre} cerrar={() => setHistorial(null)}>
      {datos.puede_gestionar && <div className="acciones"><button className="primario" onClick={() => { setCargando({ codigo: historial.codigo }); setHistorial(null); }}>Cargar precio nuevo</button></div>}
      {historial.precios.length ? <Tabla etiqueta="Historial de precios" filas={historial.precios} columnas={[
        { clave: "desde", titulo: "Rige desde", valor: r => fecha(r.desde) }, { clave: "precio", titulo: "Precio", valor: r => pesos(r.precio) },
        { clave: "origen", titulo: "Cómo", valor: r => r.origen === "ARCHIVO" ? `Archivo ${r.archivo ?? ""}` : "A mano" }, { clave: "cargado_por", titulo: "Cargó" },
        { clave: "anulado_en", titulo: "Estado", valor: r => r.anulado_en ? `Anulado por ${r.anulado_por}` : datos.puede_gestionar ? <button onClick={() => void anular(r)}>Anular</button> : "Vigente" },
      ]} /> : <Vacio>Todavía no tiene precios cargados.</Vacio>}
    </Ventana>}
  </section>;
}

/** Analítica → «Costos»: costo acumulado por persona, sector o centro de costos, con CSV. */
export function CostosEpp() {
  const [filtros, setFiltros] = useState(() => ({ ...rangoMesActual(), por: "persona", empresa: "" }));
  const [datos, setDatos] = useState<Costos | null>(null); const [error, setError] = useState("");
  const consulta = useCallback((f = filtros) => new URLSearchParams(Object.entries(f).filter(([, v]) => v)), [filtros]);
  useEffect(() => { setError(""); api<Costos>(`epp-analitica/costos?${consulta()}`).then(setDatos).catch(x => setError(texto(x))); }, [consulta]);
  function filtrar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const f = new FormData(e.currentTarget);
    setFiltros({ desde: String(f.get("desde") || rangoMesActual().desde), hasta: String(f.get("hasta") || hoyLocal()), por: String(f.get("por") || "persona"), empresa: String(f.get("empresa") || "") });
  }
  async function exportar() { setError(""); try { await descargarArchivo(`epp-analitica/costos/exportar?${consulta()}`, `costos-epp-${filtros.por}-${filtros.desde}-${filtros.hasta}.csv`); } catch (x) { setError(texto(x)); } }
  const titulo = filtros.por === "persona" ? "Persona" : filtros.por === "sector" ? "Sector" : "Centro de costos";
  return <section className="tarjeta">
    <h2>Costo acumulado de EPP</h2>
    <p className="ayuda">Cada entrega se valoriza con el precio que regía el día de la entrega. Lo que no tiene precio no suma: se cuenta aparte como «sin precio». El centro de costos sale del Excel de Nexus.</p>
    <form className="form-linea filtros-envolventes" onSubmit={filtrar}>
      <label>Desde<input name="desde" type="date" required defaultValue={filtros.desde} /></label>
      <label>Hasta<input name="hasta" type="date" required defaultValue={filtros.hasta} /></label>
      <label>Ver por<select name="por" defaultValue={filtros.por}><option value="persona">Persona</option><option value="sector">Sector</option><option value="centro_costos">Centro de costos</option></select></label>
      <label>Empresa<select name="empresa" defaultValue={filtros.empresa}><option value="">Todas</option><option>ENAV</option><option>JUVIAR</option></select></label>
      <button className="primario">Ver</button>
      <button type="button" onClick={exportar} disabled={!datos?.filas.length}>Exportar CSV</button>
    </form>
    {error && <ErrorVisible mensaje={error} />}
    {datos && <>
      {datos.marca && <p className="preliminar">{datos.marca}</p>}
      <div className="metricas">
        <article><span>Costo del período</span><strong>{pesos(datos.total)}</strong><small>{datos.unidades_sin_precio ? `Sin contar ${datos.unidades_sin_precio} unidades sin precio` : "Todas las entregas tienen precio"}</small></article>
        <article><span>Artículos sin precio</span><strong>{datos.articulos_sin_precio.length}</strong><small>{datos.articulos_sin_precio.length ? "Cargalos en EPP → Precios" : "Ninguno"}</small></article>
      </div>
      {datos.filas.length ? <Tabla etiqueta="Costo acumulado" porPagina={12} filas={datos.filas} columnas={[
        { clave: "nombre", titulo, valor: c => filtros.por === "centro_costos" ? c.nombre : `${c.nombre} · ${c.clave}` }, { clave: "empresa", titulo: "Empresa" },
        { clave: "entregas", titulo: "Entregas" }, { clave: "unidades", titulo: "Unidades" },
        { clave: "costo", titulo: "Costo", valor: c => pesos(c.costo) },
        { clave: "unidades_sin_precio", titulo: "Sin precio", valor: c => c.completo ? "—" : <span title={c.articulos_sin_precio.join(", ")}><SinPrecio /> {c.unidades_sin_precio} u.</span> },
      ]} /> : <Vacio>No hay entregas en ese período.</Vacio>}
    </>}
  </section>;
}

/** Parámetros → «Precios de EPP»: tamaño del archivo, tope de filas y cuánto adelante puede regir un precio. */
export function ParametrosPreciosEpp() {
  const [datos, setDatos] = useState<Parametros | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  useEffect(() => { api<Parametros>("rrhh-epp-precios/parametros").then(setDatos).catch(x => setError(texto(x))); }, []);
  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setAviso(""); const f = new FormData(e.currentTarget);
    try { setDatos(await api<Parametros>("rrhh-epp-precios/parametros", { method: "PUT", body: JSON.stringify({ tamano_maximo_mb: Number(f.get("tamano")), filas_maximas: Number(f.get("filas")), dias_futuro: Number(f.get("dias")) }) })); setAviso("Guardado."); }
    catch (x) { setError(texto(x)); }
  }
  if (!datos) return error ? <ErrorVisible mensaje={error} /> : <p className="ayuda">Cargando…</p>;
  return <section className="tarjeta">
    <h2>Precios de EPP</h2>
    <p className="ayuda">Límites de la lista de precios que suben Compras y RRHH en EPP → Precios.</p>
    {error && <ErrorVisible mensaje={error} />}
    <form key={datos.actualizado_en ?? "inicial"} onSubmit={guardar}>
      <div className="form-grid">
        <label>Tamaño máximo del archivo (MB)<input name="tamano" type="number" min={1} max={20} required defaultValue={datos.tamano_maximo_mb} /><small>Por defecto, {datos.por_defecto.tamano_maximo_mb}.</small></label>
        <label>Filas máximas por archivo<input name="filas" type="number" min={10} max={50000} required defaultValue={datos.filas_maximas} /><small>Por defecto, {datos.por_defecto.filas_maximas}.</small></label>
        <label>Un precio puede regir hasta cuántos días adelante<input name="dias" type="number" min={0} max={730} required defaultValue={datos.dias_futuro} /><small>Por defecto, {datos.por_defecto.dias_futuro}.</small></label>
      </div>
      <div className="acciones"><button className="primario">Guardar</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
      {datos.actualizado_por && datos.actualizado_en && <p className="ayuda">Último cambio: {datos.actualizado_por}, {new Date(datos.actualizado_en).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" })}.</p>}
    </form>
  </section>;
}
