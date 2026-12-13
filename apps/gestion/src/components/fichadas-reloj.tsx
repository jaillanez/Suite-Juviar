"use client";

import { FormEvent, useEffect, useState } from "react";
import { api, descargarArchivo } from "@/lib/api";
import { rangoMesActual } from "@/lib/fechas";
import { ErrorVisible, Pestanas, Tabla, Vacio } from "./compartidos";

type Columna = { campo: string; titulo: string; encabezado: string };
type SinIdentificar = { fila: number; legajo: string; dni: string; cuil: string; nombre: string; momento: string } & Record<string, unknown>;
type Invalida = { fila: number; motivo: string } & Record<string, unknown>;
type Carga = {
  id: string; empresa: string; archivo: string; subido_por: string; subido_en: string; leidas: number; importadas: number;
  repetidas: number; sin_identificar: number; invalidas: number; tipo_deducido: number; personas: number;
  desde: string | null; hasta: string | null; columnas: Columna[]; fila_titulos: number; avisos: string[];
  detalle_sin_identificar?: SinIdentificar[]; detalle_invalidas?: Invalida[];
} & Record<string, unknown>;
type EstadoEmpresa = { empresa: string; ultima_carga: Carga | null };
type Opcion = { valor: string; titulo: string };
type Parametros = {
  columnas: Record<string, string[]>; palabras_entrada: string[]; palabras_salida: string[]; sin_tipo: string; orden_fecha: string;
  campos: { campo: string; titulo: string }[]; modos_sin_tipo: Opcion[]; ordenes_fecha: Opcion[]; actualizado_por: string | null; actualizado_en: string | null;
};
type ParametrosCruce = { tolerancia_minutos: number; por_defecto: number; maximo: number; actualizado_por: string | null; actualizado_en: string | null };
type FilaCruce = { dictado_id: string; fecha: string; tema: string; horario: string | null; legajo: string; nombre_completo: string; empresa: string; sector: string; estado: string; estado_texto: string; alerta: boolean; fichadas: string } & Record<string, unknown>;
type Cruce = { desde: string; hasta: string; tolerancia_minutos: number; reloj_conectado: boolean; padron_disponible: boolean; padron_sin_permiso: boolean; resumen: Record<string, number>; estados: Record<string, string>; dictados: number; filas: FilaCruce[] };

const EMPRESAS = ["ENAV", "JUVIAR"] as const;
const TOPE_MB = 15;
const texto = (x: unknown) => x instanceof Error ? x.message : "No se pudo completar la operación.";
const momento = (iso: string) => new Date(iso).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" });
const dia = (iso: string | null) => iso ? new Date(`${iso}T12:00:00`).toLocaleDateString("es-AR") : "";
const periodo = (c: Carga) => c.desde ? (c.desde === c.hasta ? dia(c.desde) : `${dia(c.desde)} al ${dia(c.hasta)}`) : "—";

async function base64(archivo: Blob) {
  return new Promise<string>((ok, mal) => { const lector = new FileReader(); lector.onerror = mal; lector.onload = () => ok(String(lector.result).split(",")[1]); lector.readAsDataURL(archivo); });
}

function ResumenCarga({ carga }: { carga: Carga }) {
  const [detalle, setDetalle] = useState<"sin_identificar" | "invalidas" | "avisos">(carga.sin_identificar ? "sin_identificar" : carga.invalidas ? "invalidas" : "avisos");
  const [error, setError] = useState("");
  const sin = carga.detalle_sin_identificar ?? []; const invalidas = carga.detalle_invalidas ?? [];
  return <section className="tarjeta">
    <div className="titulo-fila"><h2>Resultado · {carga.empresa} · «{carga.archivo}»</h2>
      {(carga.sin_identificar + carga.invalidas) > 0 && <button onClick={() => descargarArchivo(`fichadas/importaciones/${carga.id}/problemas.csv`, `fichadas-con-problemas-${carga.empresa}.csv`).catch(x => setError(texto(x)))}>Bajar las filas con problemas (CSV)</button>}</div>
    {error && <ErrorVisible mensaje={error} />}
    <div className="metricas">
      <article><span>Filas leídas</span><strong>{carga.leidas}</strong><small>Títulos en la fila {carga.fila_titulos}</small></article>
      <article><span>Fichadas nuevas</span><strong>{carga.importadas}</strong><small>{carga.personas} persona(s) · {periodo(carga)}</small></article>
      <article><span>Ya estaban</span><strong>{carga.repetidas}</strong><small>No se duplican</small></article>
      <article><span>Sin identificar</span><strong>{carga.sin_identificar}</strong><small>No están en el padrón</small></article>
      <article><span>Con errores</span><strong>{carga.invalidas}</strong><small>No se pudieron leer</small></article>
    </div>
    <Pestanas chica activa={detalle} cambiar={setDetalle} opciones={[["sin_identificar", `Sin identificar (${carga.sin_identificar})`], ["invalidas", `Con errores (${carga.invalidas})`], ["avisos", `Avisos (${carga.avisos.length})`]] as const} />
    {detalle === "sin_identificar" && (sin.length ? <Tabla etiqueta="Fichadas sin identificar" filas={sin} columnas={[{ clave: "fila", titulo: "Fila del Excel" }, { clave: "legajo", titulo: "Legajo" }, { clave: "dni", titulo: "DNI" }, { clave: "cuil", titulo: "CUIL" }, { clave: "nombre", titulo: "Nombre en el reloj" }, { clave: "momento", titulo: "Fecha y hora", valor: f => momento(f.momento) }]} /> : <Vacio>Todas las fichadas se reconocieron.</Vacio>)}
    {detalle === "invalidas" && (invalidas.length ? <Tabla etiqueta="Filas con errores" filas={invalidas} columnas={[{ clave: "fila", titulo: "Fila del Excel" }, { clave: "motivo", titulo: "Qué pasó" }]} /> : <Vacio>No hubo filas con errores.</Vacio>)}
    {detalle === "avisos" && (carga.avisos.length ? <ul>{carga.avisos.map((a, i) => <li key={i}>{a}</li>)}</ul> : <Vacio>Sin avisos.</Vacio>)}
    <p className="ayuda">Columnas reconocidas: {carga.columnas.map(c => `${c.titulo} ← «${c.encabezado}»`).join(" · ")}{carga.tipo_deducido ? ` · ${carga.tipo_deducido} fichada(s) con entrada o salida deducida por el orden del día.` : ""}</p>
  </section>;
}

/** Turnos y permisos → «Fichadas del reloj»: el Excel del reloj de cada empresa alimenta la conciliación. */
export function FichadasReloj() {
  const [estado, setEstado] = useState<EstadoEmpresa[]>([]); const [cargas, setCargas] = useState<Carga[]>([]);
  const [resultado, setResultado] = useState<Carga | null>(null); const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false);
  const [parte, setParte] = useState<"subir" | "historial">("subir");
  async function refrescar() { const [e, c] = await Promise.all([api<EstadoEmpresa[]>("fichadas/estado"), api<Carga[]>("fichadas/importaciones")]); setEstado(e); setCargas(c); }
  useEffect(() => { refrescar().catch(x => setError(texto(x))); }, []);

  async function subir(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setResultado(null);
    const form = e.currentTarget; const f = new FormData(form); const archivo = f.get("archivo") as File | null;
    if (!archivo?.size) { setError("Elegí el Excel del reloj."); return; }
    if (archivo.size > TOPE_MB * 1024 * 1024) { setError(`El archivo pesa más de ${TOPE_MB} MB. Exportá del reloj un período más corto.`); return; }
    setOcupado(true);
    try {
      setResultado(await api<Carga>("fichadas/importar", { method: "POST", body: JSON.stringify({ empresa: f.get("empresa"), nombre_archivo: archivo.name, contenido_base64: await base64(archivo) }) }));
      form.querySelector<HTMLInputElement>("input[type=file]")!.value = "";
      await refrescar();
    } catch (x) { setError(texto(x)); }
    setOcupado(false);
  }

  async function verCarga(c: Carga) { setError(""); try { setResultado(await api<Carga>(`fichadas/importaciones/${c.id}`)); setParte("subir"); } catch (x) { setError(texto(x)); } }

  return <>
    {error && <ErrorVisible mensaje={error} />}
    <div className="metricas">{(estado.length ? estado : EMPRESAS.map(e => ({ empresa: e, ultima_carga: null }))).map(e => <article key={e.empresa}><span>{e.empresa}</span><strong>{e.ultima_carga ? periodo(e.ultima_carga) : "Sin fichadas"}</strong><small>{e.ultima_carga ? `Última carga: ${momento(e.ultima_carga.subido_en)} · ${e.ultima_carga.subido_por}` : "Todavía no se subió el Excel del reloj"}</small></article>)}</div>
    <Pestanas chica activa={parte} cambiar={setParte} opciones={[["subir", "Subir Excel del reloj"], ["historial", `Quién subió qué (${cargas.length})`]] as const} />
    {parte === "subir" && !resultado && <section className="tarjeta">
      <h2>Subir Excel del reloj</h2>
      <p className="ayuda">Exportá del sistema del reloj las fichadas de una empresa y subilas acá. Se reconoce a cada persona por el legajo, el DNI o el CUIL del Excel de Nexus. Podés subir el mismo período más de una vez: lo que ya estaba no se duplica. Las fichadas se usan en la conciliación de turnos y en el cruce con capacitaciones. Los títulos de las columnas se ajustan en Parámetros → Reloj y fichadas.</p>
      <form className="form-grid" onSubmit={subir}>
        <label>Empresa<select name="empresa" defaultValue="ENAV">{EMPRESAS.map(e => <option key={e}>{e}</option>)}</select></label>
        <label>Excel del reloj (.xlsx o .csv)<input name="archivo" type="file" required accept=".xlsx,.csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,text/csv" /><small>El formato viejo .xls no se puede leer: abrilo en Excel y guardalo como .xlsx.</small></label>
        <button className="primario" disabled={ocupado}>{ocupado ? "Leyendo…" : "Subir fichadas"}</button>
      </form>
    </section>}
    {parte === "subir" && resultado && <>
      <div className="acciones"><button onClick={() => setResultado(null)}>Subir otro Excel</button></div>
      <ResumenCarga key={resultado.id} carga={resultado} />
    </>}
    {parte === "historial" && <section className="tarjeta">
      <h2>Cargas del reloj</h2>
      {cargas.length ? <Tabla etiqueta="Cargas del reloj" filas={cargas} alElegir={verCarga} columnas={[{ clave: "subido_en", titulo: "Cuándo", valor: c => momento(c.subido_en) }, { clave: "empresa", titulo: "Empresa" }, { clave: "subido_por", titulo: "Quién" }, { clave: "archivo", titulo: "Archivo" }, { clave: "desde", titulo: "Período", valor: periodo }, { clave: "leidas", titulo: "Leídas" }, { clave: "importadas", titulo: "Nuevas" }, { clave: "repetidas", titulo: "Ya estaban" }, { clave: "sin_identificar", titulo: "Sin identificar" }, { clave: "invalidas", titulo: "Con errores" }]} /> : <Vacio>Todavía no se subió ningún Excel del reloj.</Vacio>}
      {cargas.length > 0 && <p className="ayuda">Tocá una carga para ver el detalle.</p>}
    </section>}
  </>;
}

/** Parámetros → «Reloj y fichadas»: títulos de columna, entrada/salida y la tolerancia del cruce con capacitaciones. */
export function ParametrosFichadas() {
  const [parte, setParte] = useState<"columnas" | "tipo" | "cruce">("columnas");
  const [datos, setDatos] = useState<Parametros | null>(null); const [cruce, setCruce] = useState<ParametrosCruce | null>(null);
  const [error, setError] = useState(""); const [aviso, setAviso] = useState(""); const [ocupado, setOcupado] = useState(false);
  useEffect(() => {
    api<Parametros>("fichadas/parametros").then(setDatos).catch(x => setError(texto(x)));
    api<ParametrosCruce>("capacitaciones/parametros-cruce-reloj").then(setCruce).catch(x => setError(texto(x)));
  }, []);
  const lista = (f: FormData, k: string) => String(f.get(k) || "").split("\n").map(x => x.trim()).filter(Boolean);
  async function guardar(cambios: (f: FormData, d: Parametros) => Partial<Parametros>, e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!datos) return; const f = new FormData(e.currentTarget); setError(""); setAviso(""); setOcupado(true);
    try {
      const cuerpo = { columnas: datos.columnas, palabras_entrada: datos.palabras_entrada, palabras_salida: datos.palabras_salida, sin_tipo: datos.sin_tipo, orden_fecha: datos.orden_fecha, ...cambios(f, datos) };
      setDatos(await api<Parametros>("fichadas/parametros", { method: "PUT", body: JSON.stringify(cuerpo) }));
      setAviso("Guardado. Se usa desde el próximo Excel que se suba.");
    } catch (x) { setError(texto(x)); }
    setOcupado(false);
  }
  async function guardarCruce(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const f = new FormData(e.currentTarget); setError(""); setAviso(""); setOcupado(true);
    try { setCruce(await api<ParametrosCruce>("capacitaciones/parametros-cruce-reloj", { method: "PUT", body: JSON.stringify({ tolerancia_minutos: Number(f.get("tolerancia")) }) })); setAviso("Guardado."); }
    catch (x) { setError(texto(x)); }
    setOcupado(false);
  }
  const ultimo = (por: string | null, en: string | null) => por && en ? <p className="ayuda">Último cambio: {por}, {momento(en)}.</p> : null;
  return <>
    <Pestanas chica activa={parte} cambiar={p => { setParte(p); setAviso(""); }} opciones={[["columnas", "Columnas del Excel"], ["tipo", "Entrada, salida y fechas"], ["cruce", "Cruce con capacitaciones"]] as const} />
    {error && <ErrorVisible mensaje={error} />}
    {parte === "columnas" && (datos ? <section className="tarjeta">
      <h2>Columnas del Excel del reloj</h2>
      <p className="ayuda">Para cada dato, los títulos de columna que puede traer el Excel (uno por renglón). No importan las mayúsculas, las tildes ni el orden de las columnas. Hace falta el legajo (o el DNI o el CUIL) y la fecha con la hora, en una sola columna o en dos.</p>
      <form key={datos.actualizado_en ?? "inicial"} onSubmit={e => guardar(f => ({ columnas: Object.fromEntries(datos.campos.map(c => [c.campo, lista(f, `col-${c.campo}`)])) }), e)}>
        <div className="form-grid">{datos.campos.map(c => <label key={c.campo}>{c.titulo}<textarea name={`col-${c.campo}`} rows={3} defaultValue={(datos.columnas[c.campo] ?? []).join("\n")} /></label>)}</div>
        <div className="acciones"><button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
        {ultimo(datos.actualizado_por, datos.actualizado_en)}
      </form>
    </section> : <p className="ayuda">Cargando…</p>)}
    {parte === "tipo" && (datos ? <section className="tarjeta">
      <h2>Entrada, salida y fechas</h2>
      <form key={datos.actualizado_en ?? "inicial"} onSubmit={e => guardar(f => ({ palabras_entrada: lista(f, "entrada"), palabras_salida: lista(f, "salida"), sin_tipo: String(f.get("sin_tipo")), orden_fecha: String(f.get("orden_fecha")) }), e)}>
        <div className="form-grid">
          <label>Palabras que indican entrada (una por renglón)<textarea name="entrada" rows={5} defaultValue={datos.palabras_entrada.join("\n")} /></label>
          <label>Palabras que indican salida (una por renglón)<textarea name="salida" rows={5} defaultValue={datos.palabras_salida.join("\n")} /></label>
          <label>Si el Excel no dice si es entrada o salida<select name="sin_tipo" defaultValue={datos.sin_tipo}>{datos.modos_sin_tipo.map(m => <option key={m.valor} value={m.valor}>{m.titulo}</option>)}</select></label>
          <label>Fechas escritas como texto<select name="orden_fecha" defaultValue={datos.orden_fecha}>{datos.ordenes_fecha.map(m => <option key={m.valor} value={m.valor}>{m.titulo}</option>)}</select><small>Sólo cuenta cuando el día y el mes pueden confundirse (03/04/2026).</small></label>
        </div>
        <div className="acciones"><button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
        {ultimo(datos.actualizado_por, datos.actualizado_en)}
      </form>
    </section> : <p className="ayuda">Cargando…</p>)}
    {parte === "cruce" && (cruce ? <section className="tarjeta">
      <h2>Cruce de capacitaciones con el reloj</h2>
      <p className="ayuda">En Capacitaciones → Cruce con el reloj se marca a quien figura presente en un dictado pero el reloj no lo muestra en planta en ese horario. La tolerancia perdona llegar unos minutos tarde o irse unos minutos antes.</p>
      <form className="form-grid" key={cruce.actualizado_en ?? "inicial"} onSubmit={guardarCruce}>
        <label>Tolerancia (minutos)<input name="tolerancia" type="number" min={0} max={cruce.maximo} required defaultValue={cruce.tolerancia_minutos} /><small>Por defecto: {cruce.por_defecto} minutos.</small></label>
        <button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button>
      </form>
      {aviso && <p className="aviso-exito">{aviso}</p>}
      {ultimo(cruce.actualizado_por, cruce.actualizado_en)}
    </section> : <p className="ayuda">Cargando…</p>)}
  </>;
}

/** Capacitaciones → «Cruce con el reloj»: asistentes de cada dictado con el semáforo del reloj. */
export function CruceReloj() {
  const inicial = rangoMesActual();
  const [filtro, setFiltro] = useState({ desde: inicial.desde, hasta: inicial.hasta, empresa: "", sector: "", estado: "" });
  const [datos, setDatos] = useState<Cruce | null>(null); const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false);
  const consulta = (f: typeof filtro) => { const q = new URLSearchParams({ desde: f.desde, hasta: f.hasta }); for (const k of ["empresa", "sector", "estado"] as const) if (f[k]) q.set(k, f[k]); return q.toString(); };
  async function buscar(f = filtro) { setError(""); setOcupado(true); try { setDatos(await api<Cruce>(`capacitaciones/cruce-reloj?${consulta(f)}`)); } catch (x) { setError(texto(x)); } setOcupado(false); }
  useEffect(() => { void buscar(); }, []);
  function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const f = new FormData(e.currentTarget);
    // Las fechas nunca quedan vacías: si se borran, vuelve el mes actual.
    const nuevo = { desde: String(f.get("desde") || inicial.desde), hasta: String(f.get("hasta") || inicial.hasta), empresa: String(f.get("empresa") || ""), sector: String(f.get("sector") || "").trim(), estado: String(f.get("estado") || "") };
    setFiltro(nuevo); void buscar(nuevo);
  }
  const estados = datos?.estados ?? { EN_PLANTA: "Estaba en planta", FUERA_DE_HORARIO: "Fichó, pero no estaba en planta en el horario", SIN_FICHADA: "Sin fichada ese día", SIN_DATOS: "Falta subir el reloj de ese día" };
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>Cruce con el reloj</h2><p className="ayuda">Quién figura presente en cada dictado (planilla, QR o tablet) y si el reloj lo muestra en planta en ese horario{datos ? `, con ${datos.tolerancia_minutos} minutos de tolerancia (se cambia en Parámetros → Reloj y fichadas)` : ""}. Las fichadas se suben en Turnos y permisos → Fichadas del reloj.</p></div>
      <span className="acciones-inlinea"><button type="button" onClick={() => descargarArchivo(`capacitaciones/cruce-reloj/excel?${consulta(filtro)}`, `cruce-reloj-${filtro.desde}-${filtro.hasta}.xlsx`).catch(x => setError(texto(x)))}>Exportar a Excel</button><button type="button" onClick={() => descargarArchivo(`capacitaciones/cruce-reloj/csv?${consulta(filtro)}`, `cruce-reloj-${filtro.desde}-${filtro.hasta}.csv`).catch(x => setError(texto(x)))}>CSV</button></span></div>
    {error && <ErrorVisible mensaje={error} />}
    <form className="form-grid" onSubmit={enviar}>
      <label>Desde<input name="desde" type="date" required defaultValue={filtro.desde} /></label>
      <label>Hasta<input name="hasta" type="date" required defaultValue={filtro.hasta} /></label>
      <label>Empresa<select name="empresa" defaultValue={filtro.empresa}><option value="">Todas</option>{EMPRESAS.map(e => <option key={e}>{e}</option>)}</select></label>
      <label>Sector<input name="sector" defaultValue={filtro.sector} placeholder="Todos" /></label>
      <label>Semáforo<select name="estado" defaultValue={filtro.estado}><option value="">Todos</option>{Object.entries(estados).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      <button className="primario" disabled={ocupado}>{ocupado ? "Buscando…" : "Buscar"}</button>
    </form>
    {datos && <>
      <div className="metricas">{Object.entries(estados).map(([k, v]) => <article key={k}><span>{v}</span><strong>{datos.resumen[k] ?? 0}</strong></article>)}</div>
      {!datos.reloj_conectado && <p className="aviso-faltantes" role="note">El reloj no está conectado en este servidor.</p>}
      {datos.padron_sin_permiso && <p className="aviso-faltantes" role="note">Sin acceso a legajos no se ven la empresa ni el sector de cada persona, y esos filtros no se aplican.</p>}
      {datos.filas.length ? <Tabla etiqueta="Cruce de asistencia con el reloj" filas={datos.filas} porPagina={12} columnas={[{ clave: "fecha", titulo: "Fecha", valor: f => dia(f.fecha) }, { clave: "horario", titulo: "Horario", valor: f => f.horario || "Sin horario" }, { clave: "tema", titulo: "Tema" }, { clave: "legajo", titulo: "Legajo" }, { clave: "nombre_completo", titulo: "Persona" }, { clave: "empresa", titulo: "Empresa" }, { clave: "sector", titulo: "Sector" }, { clave: "estado", titulo: "Semáforo", valor: f => <span className={`estado estado-reloj-${f.estado}`}>{f.estado_texto}</span> }, { clave: "fichadas", titulo: "Fichadas del día", valor: f => f.fichadas || "—" }]} /> : <Vacio>{datos.dictados ? "No hay asistentes que coincidan con los filtros." : "No hay dictados en el período."}</Vacio>}
    </>}
  </section>;
}
