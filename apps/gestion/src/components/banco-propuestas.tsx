"use client";

// Banco de horas → «Propuestas de capacitación»: horas a favor que la suite calcula con el reloj
// (capacitación fuera del turno y feriados en cosecha). Nada se acredita hasta que RRHH aprueba.
// Parámetros → «Horas por capacitación».
import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, descargarArchivo } from "@/lib/api";
import { hoyLocal, rangoMesActual } from "@/lib/fechas";
import { ErrorVisible, FormularioVentana, Pestanas, Vacio } from "./compartidos";

type Propuesta = { id: string; origen: string; origen_texto: string; empresa: string; legajo: string; nombre: string; sector: string; fecha: string; tema: string; horario: string; turno: string; fichadas: string; minutos_detectados: number; minutos: number; multiplicador: number; horas: number; tope_aplicado?: boolean; estado: "PROPUESTA" | "APROBADA" | "RECHAZADA"; estado_texto: string; resuelta_por: string | null; motivo_rechazo: string | null; aviso: string; anulada_en_banco: boolean };
type Omision = { motivo: string; texto: string; cantidad: number };
type Resumen = { nuevas: number; actualizadas: number; quitadas: number; tolerancia_minutos: number; capacitaciones_activas: boolean; feriados_activos: boolean; omitidas: Omision[] };
type Resultado = { aprobadas?: number; rechazadas?: number; errores: { id: string; legajo?: string; mensaje: string }[] };
type Parametros = { activo: boolean; temas_excluidos: string[]; redondeo_minutos: number; redondeo_modo: string; minimo_minutos: number; multiplicador: number; tope_horas_dia: number | null; dia_sin_turno_es_franco: boolean; feriados_activo: boolean; feriados: string[]; cosecha_desde: string; cosecha_hasta: string; multiplicador_feriado: number; actualizado_por: string | null; actualizado_en: string | null; temas: { id: string; nombre: string }[]; tolerancia_minutos: number; modos_redondeo: { valor: string; titulo: string }[]; por_defecto: Record<string, unknown> };

const RUTA = "banco-horas-capacitacion";
const POR_PAGINA = 20;
const horas = (valor: number) => `${String(valor).replace(".", ",")} h`;
const dia = (valor: string | null | undefined) => valor ? valor.slice(0, 10).split("-").reverse().join("/") : "—";
const texto = (x: unknown) => x instanceof Error ? x.message : "No se pudo completar la operación.";
const consulta = (datos: Record<string, string>) => new URLSearchParams(Object.entries(datos).filter(p => Boolean(p[1]))).toString();
const ESTADOS = [["PROPUESTA", "Pendientes"], ["APROBADA", "Aprobadas"], ["RECHAZADA", "Rechazadas"], ["", "Todas"]] as const;

export function PropuestasCapacitacion() {
  const [filtro, setFiltro] = useState({ ...rangoMesActual(), empresa: "", estado: "PROPUESTA", origen: "" });
  const [filas, setFilas] = useState<Propuesta[]>([]); const [resumen, setResumen] = useState<Resumen | null>(null);
  const [seleccion, setSeleccion] = useState<string[]>([]); const [pagina, setPagina] = useState(1);
  const [rechazando, setRechazando] = useState<string[] | null>(null);
  const [error, setError] = useState(""); const [mensaje, setMensaje] = useState(""); const [ocupado, setOcupado] = useState(false);

  const listar = useCallback(async () => {
    setFilas(await api<Propuesta[]>(`${RUTA}/propuestas?${consulta(filtro)}`)); setSeleccion([]); setPagina(1);
  }, [filtro]);
  // Cada búsqueda vuelve a mirar el reloj del período: no duplica, actualiza las pendientes.
  const buscar = useCallback(async () => {
    setOcupado(true); setError("");
    try { setResumen(await api<Resumen>(`${RUTA}/recalcular?${consulta({ desde: filtro.desde, hasta: filtro.hasta })}`, { method: "POST" })); await listar(); }
    catch (x) { setError(texto(x)); }
    setOcupado(false);
  }, [filtro, listar]);
  useEffect(() => { void buscar(); }, [buscar]);

  function filtrar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const f = new FormData(e.currentTarget); const v = (k: string) => String(f.get(k) || "");
    setMensaje(""); setFiltro({ desde: v("desde") || rangoMesActual().desde, hasta: v("hasta") || hoyLocal(), empresa: v("empresa"), estado: v("estado"), origen: v("origen") });
  }
  function informar(r: Resultado, hecho: string) {
    const fallas = r.errores.map(x => `${x.legajo ? `Legajo ${x.legajo}: ` : ""}${x.mensaje}`);
    setMensaje(hecho); setError(fallas.length ? `No se pudieron resolver ${fallas.length}: ${fallas.join(" · ")}` : "");
  }
  async function aprobar(ids: string[]) {
    setOcupado(true); setMensaje("");
    try { const r = await api<Resultado>(`${RUTA}/propuestas/aprobar`, { method: "POST", body: JSON.stringify({ ids }) }); await listar(); informar(r, `${r.aprobadas ?? 0} aprobada(s): las horas ya están en el banco.`); }
    catch (x) { setError(texto(x)); }
    setOcupado(false);
  }
  async function rechazar(f: FormData) {
    if (!rechazando) return;
    const r = await api<Resultado>(`${RUTA}/propuestas/rechazar`, { method: "POST", body: JSON.stringify({ ids: rechazando, motivo: String(f.get("motivo") || "") }) });
    setRechazando(null); await listar(); informar(r, `${r.rechazadas ?? 0} rechazada(s).`);
  }
  async function reabrir(id: string) {
    try { await api(`${RUTA}/propuestas/${id}/reabrir`, { method: "POST" }); await listar(); setMensaje("Volvió a pendiente."); }
    catch (x) { setError(texto(x)); }
  }

  const pendientes = filas.filter(p => p.estado === "PROPUESTA");
  const paginas = Math.max(1, Math.ceil(filas.length / POR_PAGINA));
  const visibles = filas.slice((pagina - 1) * POR_PAGINA, pagina * POR_PAGINA);
  const todasVisibles = visibles.filter(p => p.estado === "PROPUESTA").map(p => p.id);
  const omitidas = resumen?.omitidas.reduce((n, o) => n + o.cantidad, 0) ?? 0;

  return <>
    {error && <ErrorVisible mensaje={error} />}{mensaje && <div className="aviso-exito" role="status">{mensaje}</div>}
    <p className="ayuda">La suite cruza cada capacitación con el turno de la persona y las fichadas del reloj, y propone las horas que estuvo en planta fuera de su turno{resumen?.feriados_activos ? ", y los feriados trabajados en cosecha" : ""}. Nada entra al banco hasta que RRHH lo aprueba. Las reglas (redondeo, mínimo, tope) están en Parámetros → Horas por capacitación.</p>
    <form className="form-grid" onSubmit={filtrar}>
      <label>Desde<input name="desde" type="date" defaultValue={filtro.desde} required /></label>
      <label>Hasta<input name="hasta" type="date" defaultValue={filtro.hasta} required /></label>
      <label>Empresa<select name="empresa" defaultValue={filtro.empresa}><option value="">Todas</option><option>ENAV</option><option>JUVIAR</option></select></label>
      <label>Estado<select name="estado" defaultValue={filtro.estado}>{ESTADOS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>
      <label>Origen<select name="origen" defaultValue={filtro.origen}><option value="">Todos</option><option value="CAPACITACION">Capacitación fuera del turno</option><option value="FERIADO">Feriado trabajado en cosecha</option></select></label>
      <button className="primario" disabled={ocupado}>{ocupado ? "Buscando…" : "Buscar"}</button>
      <button type="button" onClick={() => descargarArchivo(`${RUTA}/propuestas/excel?${consulta(filtro)}`, `propuestas-horas-${filtro.desde}-${filtro.hasta}.xlsx`).catch(x => setError(texto(x)))}>Exportar a Excel</button>
    </form>
    {resumen && <p className="ayuda">
      {resumen.capacitaciones_activas ? `Tolerancia del reloj: ${resumen.tolerancia_minutos} min. ` : "Las propuestas por capacitación están apagadas en Parámetros. "}
      {resumen.nuevas > 0 && `${resumen.nuevas} nueva(s). `}{resumen.actualizadas > 0 && `${resumen.actualizadas} actualizada(s) con fichadas nuevas. `}{resumen.quitadas > 0 && `${resumen.quitadas} pendiente(s) que ya no corresponden se quitaron. `}
      {omitidas > 0 && <span title={resumen.omitidas.map(o => `${o.texto}: ${o.cantidad}`).join("\n")}>{omitidas} caso(s) sin propuesta: {resumen.omitidas.map(o => `${o.texto.toLowerCase()} (${o.cantidad})`).join("; ")}.</span>}
    </p>}
    {filas.length ? <>
      <div className="tabla-contenedor"><div className="tabla-scroll"><table><thead><tr>
        <th><input type="checkbox" aria-label="Seleccionar las pendientes de esta página" disabled={!todasVisibles.length} checked={todasVisibles.length > 0 && todasVisibles.every(id => seleccion.includes(id))} onChange={e => setSeleccion(e.target.checked ? [...new Set([...seleccion, ...todasVisibles])] : seleccion.filter(id => !todasVisibles.includes(id)))} /></th>
        <th>Fecha</th><th>Persona</th><th>Empresa</th><th>Capacitación</th><th>Turno</th><th>Fichadas</th><th>Horas</th><th>Estado</th><th>Acción</th>
      </tr></thead><tbody>{visibles.map(p => <tr key={p.id}>
        <td>{p.estado === "PROPUESTA" && <input type="checkbox" aria-label={`Seleccionar ${p.legajo} ${dia(p.fecha)}`} checked={seleccion.includes(p.id)} onChange={e => setSeleccion(e.target.checked ? [...seleccion, p.id] : seleccion.filter(x => x !== p.id))} />}</td>
        <td>{dia(p.fecha)}</td>
        <td>{p.nombre}<br /><small>Legajo {p.legajo} · {p.sector}</small></td>
        <td>{p.empresa}</td>
        <td>{p.origen === "FERIADO" ? "Feriado trabajado en cosecha" : <>{p.tema}<br /><small>{p.horario}</small></>}</td>
        <td>{p.turno || "—"}</td>
        <td><small>{p.fichadas || "—"}</small></td>
        <td><strong>{horas(p.horas)}</strong><br /><small>{p.minutos_detectados} min en planta{p.multiplicador !== 1 ? ` · ×${String(p.multiplicador).replace(".", ",")}` : ""}{p.tope_aplicado ? " · con tope del día" : ""}</small>{p.aviso && <><br /><small className="estado estado-revisar">{p.aviso}</small></>}</td>
        <td>{p.estado_texto}{p.anulada_en_banco && " (anulada en el banco)"}{p.resuelta_por && <><br /><small>{p.resuelta_por}</small></>}{p.motivo_rechazo && <><br /><small>{p.motivo_rechazo}</small></>}</td>
        <td>{p.estado === "PROPUESTA" ? <div className="acciones-inlinea"><button className="primario" disabled={ocupado} onClick={() => void aprobar([p.id])}>Aprobar</button><button disabled={ocupado} onClick={() => setRechazando([p.id])}>Rechazar</button></div>
          : p.estado === "RECHAZADA" ? <button onClick={() => void reabrir(p.id)}>Volver a pendiente</button> : "—"}</td>
      </tr>)}</tbody></table></div>
        <nav className="paginacion" aria-label="Paginación"><button disabled={pagina === 1} onClick={() => setPagina(pagina - 1)}>Anterior</button><span>Página {pagina} de {paginas} · {filas.length} propuestas</span><button disabled={pagina === paginas} onClick={() => setPagina(pagina + 1)}>Siguiente</button></nav>
      </div>
      {pendientes.length > 0 && <div className="acciones lote">
        <button className="primario" disabled={!seleccion.length || ocupado} onClick={() => void aprobar(seleccion)}>Aprobar {seleccion.length} seleccionada(s)</button>
        <button disabled={!seleccion.length || ocupado} onClick={() => setRechazando(seleccion)}>Rechazar {seleccion.length} seleccionada(s)</button>
        <button disabled={ocupado} onClick={() => setSeleccion(pendientes.map(p => p.id))}>Seleccionar las {pendientes.length} pendientes</button>
      </div>}
    </> : <Vacio>{ocupado ? "Buscando en el reloj…" : "No hay propuestas en este período."}</Vacio>}
    {rechazando && <FormularioVentana titulo={rechazando.length > 1 ? `Rechazar ${rechazando.length} propuestas` : "Rechazar propuesta"} boton="Rechazar" cerrar={() => setRechazando(null)} enviar={rechazar}>
      <p>No se acredita nada. Queda registrado quién la rechazó y por qué; no se vuelve a proponer.</p>
      <label>Motivo<input name="motivo" required maxLength={300} autoFocus /></label>
    </FormularioVentana>}
  </>;
}

export function ParametrosCreditosCapacitacion() {
  const [parte, setParte] = useState<"capacitacion" | "feriados">("capacitacion");
  const [datos, setDatos] = useState<Parametros | null>(null);
  const [error, setError] = useState(""); const [aviso, setAviso] = useState(""); const [ocupado, setOcupado] = useState(false);
  useEffect(() => { api<Parametros>(`${RUTA}/parametros`).then(setDatos).catch(x => setError(texto(x))); }, []);
  async function guardar(cuerpo: Record<string, unknown>) {
    setOcupado(true); setError(""); setAviso("");
    try { setDatos(await api<Parametros>(`${RUTA}/parametros`, { method: "PUT", body: JSON.stringify(cuerpo) })); setAviso("Guardado. Se usa desde la próxima búsqueda de propuestas."); }
    catch (x) { setError(texto(x)); }
    setOcupado(false);
  }
  const numero = (f: FormData, k: string) => Number(String(f.get(k) || "").replace(",", "."));
  const ultimo = datos?.actualizado_por ? <p className="ayuda">Último cambio: {datos.actualizado_por}, {dia(datos.actualizado_en)}.</p> : null;
  return <>
    <Pestanas chica activa={parte} cambiar={p => { setParte(p); setAviso(""); }} opciones={[["capacitacion", "Capacitación fuera del turno"], ["feriados", "Feriados en cosecha"]] as const} />
    {error && <ErrorVisible mensaje={error} />}
    {!datos ? <p className="ayuda">Cargando…</p> : parte === "capacitacion" ? <section className="tarjeta">
      <h2>Horas por capacitación fuera del turno</h2>
      <p className="ayuda">Cuenta el tiempo del dictado fuera del turno de la persona en que el reloj la muestra en planta, con la tolerancia de Parámetros → Reloj y fichadas (hoy {datos.tolerancia_minutos} min). RRHH aprueba cada propuesta en Turnos y permisos → Banco de horas.</p>
      <form key={datos.actualizado_en ?? "inicial"} onSubmit={e => { e.preventDefault(); const f = new FormData(e.currentTarget); const tope = String(f.get("tope") || "").trim();
        void guardar({ activo: f.get("activo") === "si", redondeo_minutos: numero(f, "redondeo"), redondeo_modo: String(f.get("modo")), minimo_minutos: numero(f, "minimo"), multiplicador: numero(f, "multiplicador"), tope_horas_dia: tope ? numero(f, "tope") : null, dia_sin_turno_es_franco: f.get("franco") === "si", temas_excluidos: f.getAll("excluido").map(String) }); }}>
        <div className="form-grid">
          <label>Proponer horas por capacitación<select name="activo" defaultValue={datos.activo ? "si" : "no"}><option value="si">Sí</option><option value="no">No</option></select></label>
          <label>Redondear de a (minutos)<select name="redondeo" defaultValue={datos.redondeo_minutos}>{[1, 5, 10, 15, 30, 60].map(n => <option key={n} value={n}>{n === 1 ? "Sin redondeo" : n}</option>)}</select></label>
          <label>Cómo se redondea<select name="modo" defaultValue={datos.redondeo_modo}>{datos.modos_redondeo.map(m => <option key={m.valor} value={m.valor}>{m.titulo}</option>)}</select></label>
          <label>Mínimo para acreditar (minutos)<input name="minimo" type="number" min={0} max={480} required defaultValue={datos.minimo_minutos} /></label>
          <label>Multiplicador<input name="multiplicador" type="number" min={0.5} max={3} step={0.25} required defaultValue={datos.multiplicador} /><small>1 = una hora de capacitación, una hora a favor.</small></label>
          <label>Tope de horas por día<input name="tope" type="number" min={0.25} max={24} step={0.25} defaultValue={datos.tope_horas_dia ?? ""} placeholder="Vacío: sin tope" /></label>
          <label>Día sin turno en el cronograma<select name="franco" defaultValue={datos.dia_sin_turno_es_franco ? "si" : "no"}><option value="si">Es franco (si tiene turnos esa semana): cuenta todo</option><option value="no">No proponer</option></select></label>
        </div>
        <fieldset className="franjas"><legend>Temas que no suman horas</legend>
          {datos.temas.length ? datos.temas.map(t => <label key={t.id}><input type="checkbox" name="excluido" value={t.id} defaultChecked={datos.temas_excluidos.includes(t.id)} /> {t.nombre}</label>) : <span className="ayuda">Todavía no hay temas cargados.</span>}
        </fieldset>
        <p className="ayuda">Por defecto: todas las capacitaciones, de a 15 minutos hacia abajo, mínimo 30 minutos, ×1 y sin tope.</p>
        <div className="acciones"><button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
        {ultimo}
      </form>
    </section> : <section className="tarjeta">
      <h2>Feriados trabajados en cosecha</h2>
      <p className="ayuda">Si está prendido, la suite propone todo el tiempo en planta según el reloj en cada feriado cargado acá que caiga en la temporada de cosecha. Usa el mismo redondeo, mínimo y tope que las capacitaciones. Viene apagado: la suite no tiene la lista de feriados hasta que RRHH la carga.</p>
      <form key={datos.actualizado_en ?? "inicial"} onSubmit={e => { e.preventDefault(); const f = new FormData(e.currentTarget);
        void guardar({ feriados_activo: f.get("activo") === "si", feriados: String(f.get("feriados") || "").split(/\s+/).map(x => x.trim()).filter(Boolean), cosecha_desde: String(f.get("desde") || ""), cosecha_hasta: String(f.get("hasta") || ""), multiplicador_feriado: numero(f, "multiplicador") }); }}>
        <div className="form-grid">
          <label>Proponer horas por feriados<select name="activo" defaultValue={datos.feriados_activo ? "si" : "no"}><option value="no">No</option><option value="si">Sí</option></select></label>
          <label>La cosecha empieza (mes-día)<input name="desde" pattern="\d{2}-\d{2}" required defaultValue={datos.cosecha_desde} placeholder="01-15" /></label>
          <label>La cosecha termina (mes-día)<input name="hasta" pattern="\d{2}-\d{2}" required defaultValue={datos.cosecha_hasta} placeholder="04-30" /></label>
          <label>Multiplicador del feriado<input name="multiplicador" type="number" min={0.5} max={3} step={0.25} required defaultValue={datos.multiplicador_feriado} /></label>
          <label>Feriados (uno por renglón, año-mes-día)<textarea name="feriados" rows={6} defaultValue={datos.feriados.join("\n")} placeholder="2027-02-08" /></label>
        </div>
        <div className="acciones"><button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
        {ultimo}
      </form>
    </section>}
  </>;
}
