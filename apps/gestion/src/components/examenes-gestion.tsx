"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { fechaCorta } from "@/lib/asistencia-qr";
import { hoyLocal } from "@/lib/fechas";
import { ErrorVisible, FormularioVentana, Tabla, Vacio } from "./compartidos";

type Estado = "VENCIDO" | "POR_VENCER" | "AL_DIA" | "SIN_REGISTRO";
type Examen = { examen: string; frecuencia_meses: number; motivos: string[]; ultimo: string | null; cuenta_desde: "ULTIMO_EXAMEN" | "INGRESO" | null; vence_el: string | null; dias: number | null; estado: Estado; estado_texto: string };
type Fila = Examen & { legajo: string; nombre_completo: string; empresa: string; sector: string; puesto: string; categoria: string } & Record<string, unknown>;
type Vencimientos = { filas: Fila[]; resumen: Partial<Record<Estado, number>>; dias_aviso: number; sectores: string[]; sin_reglas?: boolean };
type Realizado = { id: string; examen: string; fecha: string; observacion: string; cargado_por: string } & Record<string, unknown>;
type DePersona = { legajo: string; nombre_completo: string; dias_aviso: number; examenes: Examen[]; realizados: Realizado[] };
type Regla = { id: string | null; criterio: string; valor: string; examen: string; frecuencia_meses: number; ejemplo: boolean };
type Parametros = { dias_aviso: number; dias_aviso_por_defecto: number; reglas: Regla[]; criterios: { codigo: string; titulo: string }[]; actualizado_por: string | null; actualizado_en: string | null };

const texto = (x: unknown) => x instanceof Error ? x.message : "No se pudo completar la operación.";
const CLASE: Record<Estado, string> = { VENCIDO: "estado estado-vencida", SIN_REGISTRO: "estado estado-alerta", POR_VENCER: "estado estado-revisar", AL_DIA: "estado" };
const chip = (e: Examen) => <span className={CLASE[e.estado]}>{e.estado_texto}</span>;
const vence = (e: Examen) => e.vence_el ? `${fechaCorta(e.vence_el)}${e.cuenta_desde === "INGRESO" ? " (desde el ingreso)" : ""}` : "—";

/** Alta de un examen hecho: sólo el nombre y la fecha, nunca el resultado. */
function RegistrarExamen({ legajo, examen, cerrar, guardado }: { legajo?: string; examen?: string; cerrar: () => void; guardado: () => Promise<void> }) {
  return <FormularioVentana titulo="Registrar examen hecho" boton="Registrar" cerrar={cerrar} enviar={async f => {
    await api("salud/examenes/realizados", { method: "POST", body: JSON.stringify({ legajo: String(f.get("legajo") || "").trim(), examen: String(f.get("examen") || "").trim(), fecha: f.get("fecha"), observacion: String(f.get("observacion") || "") }) });
    await guardado();
  }}>
    <div className="form-grid">
      <label>Legajo<input name="legajo" required defaultValue={legajo} readOnly={Boolean(legajo)} /></label>
      <label>Examen<input name="examen" required maxLength={120} defaultValue={examen} placeholder="Como figura en la tabla de Parámetros" /></label>
      <label>Fecha en que se hizo<input name="fecha" type="date" required max={hoyLocal()} defaultValue={hoyLocal()} /></label>
      <label>Observación (sin resultados)<input name="observacion" maxLength={300} /></label>
    </div>
    <p className="ayuda">Se guarda sólo qué examen se hizo y cuándo. El resultado queda en el servicio médico o en la ART.</p>
  </FormularioVentana>;
}

/** Pestaña «Exámenes periódicos» (Legajos y Salud): qué le toca a cada persona y qué vence. */
export function ExamenesPeriodicos({ puedeRegistrar = true }: { puedeRegistrar?: boolean }) {
  const [datos, setDatos] = useState<Vencimientos | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [filtros, setFiltros] = useState({ empresa: "", sector: "", estado: "" }); const [registrando, setRegistrando] = useState<{ legajo?: string; examen?: string } | null>(null);
  const cargar = useCallback(async (f = filtros) => { const q = new URLSearchParams(Object.entries(f).filter(([, v]) => v)); setDatos(await api<Vencimientos>(`salud/examenes?${q}`)); }, [filtros]);
  useEffect(() => { cargar().catch(x => setError(texto(x))); }, [cargar]);
  function filtrar(e: FormEvent<HTMLFormElement>) { e.preventDefault(); setError(""); const f = new FormData(e.currentTarget); setFiltros({ empresa: String(f.get("empresa") || ""), sector: String(f.get("sector") || ""), estado: String(f.get("estado") || "") }); }
  const r = datos?.resumen ?? {};
  return <>
    {error && <ErrorVisible mensaje={error} />}
    {aviso && <div className="aviso-exito" role="status">{aviso}</div>}
    {datos && <div className="metricas">
      <article><span>Vencidos</span><strong>{r.VENCIDO ?? 0}</strong><small>Ya pasó la fecha</small></article>
      <article><span>Por vencer</span><strong>{r.POR_VENCER ?? 0}</strong><small>En los próximos {datos.dias_aviso} días</small></article>
      <article><span>Sin examen registrado</span><strong>{r.SIN_REGISTRO ?? 0}</strong><small>No hay examen ni fecha de ingreso</small></article>
      <article><span>Al día</span><strong>{r.AL_DIA ?? 0}</strong><small>&nbsp;</small></article>
    </div>}
    <section className="tarjeta">
      <div className="titulo-fila"><h2>Exámenes periódicos de la ART</h2>{puedeRegistrar && <button className="primario" onClick={() => setRegistrando({})}>Registrar examen hecho</button>}</div>
      {datos?.sin_reglas && <p className="aviso-faltantes" role="note">Todavía no hay riesgos cargados (sólo los ejemplos, que no se aplican a nadie). Cargalos en Parámetros → Exámenes periódicos.</p>}
      <form className="form-grid" onSubmit={filtrar}>
        <label>Empresa<select name="empresa" defaultValue={filtros.empresa}><option value="">Todas</option><option>ENAV</option><option>JUVIAR</option></select></label>
        <label>Sector<select name="sector" defaultValue={filtros.sector}><option value="">Todos</option>{(datos?.sectores ?? []).map(s => <option key={s}>{s}</option>)}</select></label>
        <label>Estado<select name="estado" defaultValue={filtros.estado}><option value="">Todos</option><option value="VENCIDO">Vencidos</option><option value="POR_VENCER">Por vencer</option><option value="SIN_REGISTRO">Sin examen registrado</option><option value="AL_DIA">Al día</option></select></label>
        <button>Aplicar filtros</button>
      </form>
      {!datos ? <p className="ayuda">Cargando…</p> : datos.filas.length ? <Tabla etiqueta="Vencimientos de exámenes periódicos" porPagina={12} filas={datos.filas} columnas={[
        { clave: "nombre_completo", titulo: "Persona", valor: f => `${f.nombre_completo} · ${f.legajo}` }, { clave: "empresa", titulo: "Empresa" }, { clave: "sector", titulo: "Sector" }, { clave: "puesto", titulo: "Puesto" },
        { clave: "examen", titulo: "Examen", valor: f => `${f.examen} · cada ${f.frecuencia_meses} meses` }, { clave: "ultimo", titulo: "Último", valor: f => f.ultimo ? fechaCorta(f.ultimo) : "—" },
        { clave: "vence_el", titulo: "Vence", valor: vence }, { clave: "estado", titulo: "Estado", valor: chip },
        ...(puedeRegistrar ? [{ clave: "accion" as const, titulo: "", valor: (f: Fila) => <button onClick={() => setRegistrando({ legajo: f.legajo, examen: f.examen })}>Registrar</button> }] : []),
      ]} /> : <Vacio>No hay exámenes para esos filtros.</Vacio>}
    </section>
    {registrando && <RegistrarExamen {...registrando} cerrar={() => setRegistrando(null)} guardado={async () => { setRegistrando(null); setAviso("Examen registrado."); await cargar(); }} />}
  </>;
}

/** Sub-pestaña de la ficha del legajo. */
export function ExamenesDeLegajo({ legajo }: { legajo: string }) {
  const [datos, setDatos] = useState<DePersona | null>(null); const [error, setError] = useState(""); const [registrando, setRegistrando] = useState<string | null>(null);
  const cargar = useCallback(async () => setDatos(await api<DePersona>(`salud/examenes/personas/${encodeURIComponent(legajo)}`)), [legajo]);
  useEffect(() => { cargar().catch(x => setError(texto(x))); }, [cargar]);
  if (error) return <ErrorVisible mensaje={error} />;
  if (!datos) return <p className="ayuda">Cargando…</p>;
  return <>
    <p className="ayuda">Según la tabla de riesgos de Parámetros (por puesto, sector o categoría). Se avisa {datos.dias_aviso} días antes del vencimiento.</p>
    {datos.examenes.length ? <Tabla etiqueta="Exámenes que le corresponden" filas={datos.examenes as Array<Examen & Record<string, unknown>>} columnas={[
      { clave: "examen", titulo: "Examen" }, { clave: "frecuencia_meses", titulo: "Cada", valor: e => `${e.frecuencia_meses} meses` }, { clave: "motivos", titulo: "Por", valor: e => e.motivos.join(" · ") },
      { clave: "ultimo", titulo: "Último", valor: e => e.ultimo ? fechaCorta(e.ultimo) : "—" }, { clave: "vence_el", titulo: "Vence", valor: vence }, { clave: "estado", titulo: "Estado", valor: chip },
      { clave: "dias", titulo: "", valor: e => <button onClick={() => setRegistrando(e.examen)}>Registrar</button> },
    ]} /> : <Vacio>Por su puesto, sector y categoría no le corresponde ningún examen periódico.</Vacio>}
    {datos.realizados.length > 0 && <><h3>Exámenes registrados</h3><Tabla etiqueta="Exámenes registrados" filas={datos.realizados} columnas={[{ clave: "fecha", titulo: "Fecha", valor: r => fechaCorta(r.fecha) }, { clave: "examen", titulo: "Examen" }, { clave: "observacion", titulo: "Observación", valor: r => r.observacion || "—" }, { clave: "cargado_por", titulo: "Cargó" }]} /></>}
    {registrando !== null && <RegistrarExamen legajo={legajo} examen={registrando} cerrar={() => setRegistrando(null)} guardado={async () => { setRegistrando(null); await cargar(); }} />}
  </>;
}

/** Parámetros → «Exámenes periódicos»: tabla de riesgos y días de aviso. */
export function ParametrosExamenes() {
  const [datos, setDatos] = useState<Parametros | null>(null); const [reglas, setReglas] = useState<Regla[]>([]);
  const [error, setError] = useState(""); const [aviso, setAviso] = useState(""); const [ocupado, setOcupado] = useState(false);
  function mostrar(p: Parametros) { setDatos(p); setReglas(p.reglas); }
  useEffect(() => { api<Parametros>("salud/examenes/parametros").then(mostrar).catch(x => setError(texto(x))); }, []);
  const cambiar = (i: number, cambio: Partial<Regla>) => setReglas(lista => lista.map((r, j) => j === i ? { ...r, ...cambio } : r));
  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setAviso(""); setOcupado(true);
    try {
      mostrar(await api<Parametros>("salud/examenes/parametros", { method: "PUT", body: JSON.stringify({ dias_aviso: Number(new FormData(e.currentTarget).get("dias")), reglas }) }));
      setAviso("Guardado.");
    } catch (x) { setError(texto(x)); }
    setOcupado(false);
  }
  if (!datos) return error ? <ErrorVisible mensaje={error} /> : <p className="ayuda">Cargando…</p>;
  return <section className="tarjeta">
    <h2>Exámenes periódicos de la ART</h2>
    <p className="ayuda">Cada fila dice qué examen le corresponde a quien tenga ese puesto, sector o categoría, y cada cuántos meses. El nombre tiene que coincidir con el del Excel de Nexus (no importan mayúsculas ni tildes). Las filas marcadas como ejemplo no se aplican a nadie: borralas o desmarcalas cuando cargues las reales.</p>
    {error && <ErrorVisible mensaje={error} />}
    <form key={datos.actualizado_en ?? "inicial"} onSubmit={guardar}>
      <div className="form-grid"><label>Avisar con cuántos días de anticipación<input name="dias" type="number" min={1} max={365} required defaultValue={datos.dias_aviso} /><small>Por defecto, {datos.dias_aviso_por_defecto}.</small></label></div>
      <div className="tabla-scroll"><table><thead><tr><th>Por</th><th>Puesto, sector o categoría</th><th>Examen</th><th>Cada (meses)</th><th>Ejemplo</th><th></th></tr></thead><tbody>
        {reglas.map((r, i) => <tr key={r.id ?? `nueva-${i}`}>
          <td><select aria-label="Por" value={r.criterio} onChange={e => cambiar(i, { criterio: e.target.value })}>{datos.criterios.map(c => <option key={c.codigo} value={c.codigo}>{c.titulo}</option>)}</select></td>
          <td><input aria-label="Puesto, sector o categoría" required maxLength={120} value={r.valor} onChange={e => cambiar(i, { valor: e.target.value })} /></td>
          <td><input aria-label="Examen" required maxLength={120} value={r.examen} onChange={e => cambiar(i, { examen: e.target.value })} /></td>
          <td><input aria-label="Cada cuántos meses" type="number" min={1} max={120} required value={r.frecuencia_meses} onChange={e => cambiar(i, { frecuencia_meses: Number(e.target.value) })} /></td>
          <td><input aria-label="Es ejemplo" type="checkbox" checked={r.ejemplo} onChange={e => cambiar(i, { ejemplo: e.target.checked })} /></td>
          <td><button type="button" onClick={() => setReglas(lista => lista.filter((_, j) => j !== i))}>Quitar</button></td>
        </tr>)}
      </tbody></table></div>
      {!reglas.length && <Vacio>La tabla está vacía: a nadie le corresponde un examen periódico.</Vacio>}
      <div className="acciones"><button type="button" onClick={() => setReglas(lista => [...lista, { id: null, criterio: "PUESTO", valor: "", examen: "", frecuencia_meses: 12, ejemplo: false }])}>Agregar fila</button><button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
      {datos.actualizado_por && datos.actualizado_en && <p className="ayuda">Último cambio: {datos.actualizado_por}, {new Date(datos.actualizado_en).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" })}.</p>}
    </form>
  </section>;
}
