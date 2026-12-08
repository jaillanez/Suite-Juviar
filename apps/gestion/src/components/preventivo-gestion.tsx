"use client";

import { useEffect, useState } from "react";
import { abrirArchivo, api } from "@/lib/api";
import { normalizarCodigo } from "@/lib/codigos";
import { hoyLocal, rangoMesActual } from "@/lib/fechas";
import { Confirmacion, ErrorVisible, FormularioVentana as Formulario, Pestanas, Tabla, Vacio } from "./compartidos";
import { EditarKit, leerKits, textoKit } from "./panol-gestion";

type Tipo = { id: string; nombre: string };
type Sector = { id: string; nombre: string; bodega: string; bodega_nombre: string };
export type Estado = "VENCIDA" | "ESTE_MES" | "AL_DIA" | "SIN_HORAS";
type FrecuenciaId = "dias" | "horas" | "ciclos" | "km" | "vendimia";
export type Medidor = "horas" | "ciclos" | "km";
export type Repuesto = { descripcion: string; cantidad: number; costo: number | null };
export type FilaPlan = Record<string, unknown> & {
  tarea_id: string; tarea: string; pasos: string[]; ejemplo: boolean; frecuencia: FrecuenciaId; cada: number | null;
  frecuencia_texto: string; frecuencia_tipo: string; ajustada: boolean; activa: boolean; ultima: string | null;
  ultima_horas: number | null; aplica: boolean; motivo: string; estado: Estado | null; proximo: string | null;
  proximas_horas: number | null; horas_restantes: number | null; dias_restantes: number | null;
  unidad?: string; usado?: number | null; preparar?: boolean;
};
type Vencimiento = FilaPlan & {
  codigo: string; descripcion: string; tipo: string; sector: string; bodega: string; bodega_nombre: string;
  importancia: string; en_taller: boolean; horas_actuales: number | null;
};
type Hecho = Record<string, unknown> & {
  id: string; codigo: string; tarea_id: string | null; tarea_nombre: string; fecha: string; hecho_por: string;
  minutos: number | null; observaciones: string; pasos_hechos: string[]; horas: number | null; repuestos: Repuesto[];
  cargado_por: string; descripcion: string; tipo: string; costo_repuestos: number; fuera_del_plan: boolean;
  pasos_resultado?: PasoHecho[]; cumplimiento?: number | null; con_problemas?: boolean; por_whatsapp?: boolean;
  fotos?: FotoHecho[]; unidad?: string;
};
type FotoHecho = { id: string; tipo: string; paso: string; origen: string };
export type ResultadoPaso = "ok" | "problema" | "no_hecho";
export type PasoHecho = { paso: string; resultado: ResultadoPaso; nota: string };
export const RESULTADOS: [ResultadoPaso, string][] = [["ok", "Bien"], ["problema", "Con problema"], ["no_hecho", "No se hizo"]];
type Tarea = Record<string, unknown> & { id: string; tipo_id: string; nombre: string; frecuencia: FrecuenciaId; cada: number | null; pasos: string[]; ejemplo: boolean; tipo: string; frecuencia_texto: string };
export type PlanEquipo = { codigo: string; descripcion?: string; dado_de_baja: boolean; usa_horometro: boolean; horas_actuales: number | null; medidor?: Medidor; unidad?: string; nombre_medidor?: string; plan: FilaPlan[]; hechos: Hecho[] };
type Usuario = { id: string; nombre: string; email: string; perfil: string };
type Envio = { clave: string; tipo: string; enviado_en: string; destinatarios: string[]; asunto: string; prueba: boolean; actor: string };
type Parametros = {
  vendimia_mes: number; vendimia_dia: number; destinatarios: string[]; dia_resumen: number; aviso_semanal: boolean;
  dia_semanal: number; dias_anticipacion: number; hora_envio: number; actualizado_por: string; actualizado_en: string | null;
  aviso_whatsapp: boolean; hora_whatsapp: number; whatsapp_ia?: boolean; whatsapp_transcripcion?: boolean;
  aviso_uso?: number; recordar_lecturas?: boolean; dias_lecturas?: number;
};

export const ESTADOS_PREVENTIVO: Record<Estado, string> = { VENCIDA: "Vencida", ESTE_MES: "Vence este mes", AL_DIA: "Al día", SIN_HORAS: "Falta la lectura" };
const ORDEN: Record<Estado, number> = { VENCIDA: 0, SIN_HORAS: 1, ESTE_MES: 2, AL_DIA: 3 };
const FRECUENCIAS: Record<FrecuenciaId, string> = {
  dias: "Cada tantos días", horas: "Cada tantas horas de uso (equipos con horómetro)", ciclos: "Cada tantos ciclos (equipos con contador de ciclos)",
  km: "Cada tantos km (equipos con cuentakilómetros)", vendimia: "Una vez por año, antes de la vendimia",
};
export const MEDIDORES: Record<Medidor, { nombre: string; unidad: string; cuanto: string }> = {
  horas: { nombre: "horómetro", unidad: "h", cuanto: "Cada cuántas horas de uso" },
  ciclos: { nombre: "contador de ciclos", unidad: "ciclos", cuanto: "Cada cuántos ciclos" },
  km: { nombre: "cuentakilómetros", unidad: "km", cuanto: "Cada cuántos km" },
};
const porUso = (f: FrecuenciaId): f is Medidor => f === "horas" || f === "ciclos" || f === "km";
const USO_MAXIMO = 1_000_000_000;
const BODEGAS: Record<string, string> = { chimbas: "Chimbas", "media-agua": "Media Agua", lavalle: "Lavalle" };
const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"];
const IMPORTANCIAS: Record<string, string> = { alta: "Alta", media: "Media", baja: "Baja" };
const mensaje = (x: unknown, defecto: string) => x instanceof Error ? x.message : defecto;
const pesos = (v: number) => v.toLocaleString("es-AR", { style: "currency", currency: "ARS" });
export const horas = (v: number) => v.toLocaleString("es-AR", { maximumFractionDigits: 1 });
const momento = (v: string | null) => v ? new Date(v).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" }) : "—";
/** «2026-11-05» → «5/11/2026» sin pasar por la hora (en UTC cambiaría de día). */
export const dia = (v: string | null) => { if (!v) return "—"; const [a, m, d] = v.slice(0, 10).split("-"); return `${Number(d)}/${Number(m)}/${a}`; };
export const puedePlanificar = (perfil: string) => perfil === "SUPERADMIN" || perfil === "ENCARGADO_MANTENIMIENTO";

export function EstadoPreventivo({ estado }: { estado: Estado | null }) {
  if (!estado) return <span className="estado estado-prev-no_aplica">No se usa</span>;
  return <span className={`estado estado-prev-${estado.toLowerCase()}`}>{ESTADOS_PREVENTIVO[estado]}</span>;
}

export function cuando(f: FilaPlan): string {
  if (!f.aplica) return f.motivo;
  if (f.estado === "SIN_HORAS") return "Cargá la lectura del contador";
  if (porUso(f.frecuencia) && f.horas_restantes !== null) {
    const u = f.unidad ?? MEDIDORES[f.frecuencia].unidad;
    const base = f.horas_restantes <= 0 ? `Se pasó ${horas(-f.horas_restantes)} ${u}` : `Faltan ${horas(f.horas_restantes)} ${u}`;
    const fecha = f.proximo && f.horas_restantes > 0 ? `${base} (cerca del ${dia(f.proximo)})` : base;
    return f.preparar ? `${fecha} · va el ${f.usado} %: prepará el kit de repuestos` : fecha;
  }
  if (f.dias_restantes === null) return dia(f.proximo);
  if (f.dias_restantes < 0) return `${dia(f.proximo)} · hace ${-f.dias_restantes} ${f.dias_restantes === -1 ? "día" : "días"}`;
  if (f.dias_restantes === 0) return `${dia(f.proximo)} · hoy`;
  return `${dia(f.proximo)} · en ${f.dias_restantes} ${f.dias_restantes === 1 ? "día" : "días"}`;
}

export const ultimaVez = (f: FilaPlan) => f.ultima ? `${dia(f.ultima)}${f.ultima_horas !== null ? ` · ${horas(f.ultima_horas)} ${f.unidad ?? "h"}` : ""}` : "Nunca";

// --- Repuestos cambiados (sólo registro, sin stock) ----------------------------
export type RepuestoEditable = { descripcion: string; cantidad: string; costo: string };
export const nuevoRepuesto = (): RepuestoEditable => ({ descripcion: "", cantidad: "1", costo: "" });
export function repuestosParaEnviar(lista: RepuestoEditable[]): Repuesto[] {
  return lista.filter(r => r.descripcion.trim()).map(r => ({ descripcion: r.descripcion.trim(), cantidad: Number(r.cantidad) || 1, costo: r.costo.trim() ? Number(r.costo) : null }));
}

export function EditorRepuestos({ repuestos, cambiar, ayuda }: { repuestos: RepuestoEditable[]; cambiar: (r: RepuestoEditable[]) => void; ayuda?: string }) {
  const poner = (i: number, cambio: Partial<RepuestoEditable>) => cambiar(repuestos.map((r, j) => j === i ? { ...r, ...cambio } : r));
  return <fieldset className="franjas"><legend>Repuestos cambiados (opcional)</legend>
    <p className="ayuda">{ayuda ?? "Sólo queda anotado qué se cambió y cuánto costó; no descuenta stock."}</p>
    {repuestos.map((r, i) => <div key={i} className="item-repuesto">
      <input aria-label="Repuesto" placeholder="Repuesto, ej. Sello mecánico 35 mm" maxLength={120} value={r.descripcion} onChange={e => poner(i, { descripcion: e.target.value })} />
      <input aria-label="Cantidad" type="number" min={0.01} step="any" value={r.cantidad} onChange={e => poner(i, { cantidad: e.target.value })} />
      <input aria-label="Costo total ($)" placeholder="Costo $" type="number" min={0} step="0.01" value={r.costo} onChange={e => poner(i, { costo: e.target.value })} />
      <button type="button" aria-label="Quitar" title="Quitar" onClick={() => cambiar(repuestos.filter((_, j) => j !== i))}>✕</button>
    </div>)}
    <button type="button" disabled={repuestos.length >= 30} onClick={() => cambiar([...repuestos, nuevoRepuesto()])}>Agregar repuesto</button>
  </fieldset>;
}

// --- Registrar un mantenimiento hecho ---------------------------------------
export function FormularioMantenimiento({ codigo: codigoFijo, tareaInicial, cerrar, guardado }: { codigo?: string; tareaInicial?: string; cerrar: () => void; guardado: () => void }) {
  const [codigo, setCodigo] = useState(codigoFijo ?? ""); const [plan, setPlan] = useState<PlanEquipo | null>(null); const [errorPlan, setErrorPlan] = useState("");
  const [tarea, setTarea] = useState(tareaInicial ?? ""); const [repuestos, setRepuestos] = useState<RepuestoEditable[]>([]);
  const [equipos, setEquipos] = useState<{ codigo: string; descripcion: string }[]>([]);
  useEffect(() => {
    if (codigoFijo) return;
    api<{ codigo: string; descripcion: string; estado: string }[]>("activos/equipos")
      .then(l => setEquipos(l.filter(e => e.estado !== "DE_BAJA"))).catch(() => setEquipos([]));
  }, [codigoFijo]);
  useEffect(() => {
    const buscado = normalizarCodigo(codigo);
    setPlan(null); setErrorPlan("");
    if (!/^[A-Z]{2,5}-\d{1,6}$/.test(buscado)) return;
    let vigente = true;
    api<PlanEquipo>(`activos/equipos/${encodeURIComponent(buscado)}/preventivo`)
      .then(p => { if (vigente) { setPlan(p); setTarea(t => t && (t === "otro" || p.plan.some(f => f.tarea_id === t && f.aplica)) ? t : ""); } })
      .catch(x => { if (vigente) setErrorPlan(mensaje(x, "No se encontró el equipo.")); });
    return () => { vigente = false; };
  }, [codigo]);
  const elegida = plan?.plan.find(f => f.tarea_id === tarea);
  const [pasos, setPasos] = useState<Record<string, PasoHecho>>({});
  const [personal, setPersonal] = useState<string[]>([]); const [quien, setQuien] = useState("");
  useEffect(() => { api<string[]>("activos/preventivo/personal").then(setPersonal).catch(() => setPersonal([])); }, []);
  useEffect(() => { setPasos({}); }, [tarea, plan]);
  const marcarPaso = (paso: string, cambio: Partial<PasoHecho>) =>
    setPasos(actual => ({ ...actual, [paso]: { ...(actual[paso] ?? { paso, resultado: "ok", nota: "" }), ...cambio } }));
  return <Formulario titulo="Registrar mantenimiento hecho" boton="Guardar" tamano="ancha" cerrar={cerrar} enviar={async f => {
    if (!plan) throw new Error("Elegí un equipo válido.");
    if (!tarea) throw new Error("Elegí qué tarea se hizo.");
    const pendiente = elegida?.pasos.find(p => !pasos[p]);
    if (pendiente) throw new Error(`Marcá cómo terminó cada paso. Falta: «${pendiente}».`);
    const sinNota = elegida?.pasos.find(p => pasos[p]?.resultado === "problema" && !pasos[p].nota.trim());
    if (sinNota) throw new Error(`Contá qué problema hubo en «${sinNota}».`);
    const horasCargadas = String(f.get("horas") || "").trim(); const minutos = String(f.get("minutos") || "").trim();
    await api("activos/preventivo/hechos", { method: "POST", body: JSON.stringify({
      codigo: plan.codigo, tarea_id: tarea === "otro" ? null : tarea, otro: f.get("otro") ?? "", fecha: f.get("fecha") || hoyLocal(),
      hecho_por: f.get("hecho_por"), minutos: minutos ? Number(minutos) : null, observaciones: f.get("observaciones") ?? "",
      pasos_resultado: tarea === "otro" ? [] : (elegida?.pasos ?? []).map(p => pasos[p]), horas: horasCargadas ? Number(horasCargadas) : null, repuestos: repuestosParaEnviar(repuestos),
    }) });
    guardado();
  }}>
    {codigoFijo ? <p className="ayuda">Equipo {codigoFijo}.</p>
      : <label>Equipo<input value={codigo} onChange={e => setCodigo(e.target.value.toUpperCase())} onBlur={() => setCodigo(c => normalizarCodigo(c))} required maxLength={20} autoFocus placeholder="Escaneá, escribí (ej. BOM-1) o elegí de la lista" autoComplete="off" list="equipos-preventivo" /></label>}
    {!codigoFijo && <datalist id="equipos-preventivo">{equipos.map(e => <option key={e.codigo} value={e.codigo}>{e.descripcion}</option>)}</datalist>}
    {errorPlan && <ErrorVisible mensaje={errorPlan} />}
    {plan && <>
      <label>Qué se hizo<select value={tarea} onChange={e => setTarea(e.target.value)} required>
        <option value="" disabled>Elegí la tarea</option>
        {plan.plan.filter(t => t.aplica).map(t => <option key={t.tarea_id} value={t.tarea_id}>{t.tarea} ({t.frecuencia_texto.toLowerCase()})</option>)}
        <option value="otro">Otro trabajo (fuera del plan)</option>
      </select></label>
      {tarea === "otro" && <label>Contá qué trabajo se hizo<input name="otro" required maxLength={200} /></label>}
      {elegida && elegida.pasos.length > 0 && <fieldset className="franjas"><legend>Cómo terminó cada paso</legend>
        <button type="button" onClick={() => elegida.pasos.forEach(p => marcarPaso(p, { resultado: "ok", nota: "" }))}>Todo bien</button>
        {elegida.pasos.map(p => <div key={p} className="paso-resultado">
          <span>{p}</span>
          <div className="opciones-paso" role="radiogroup" aria-label={p}>
            {RESULTADOS.map(([valor, texto]) => <label key={valor} className={`opcion-paso opcion-${valor}`}>
              <input type="radio" name={`paso-${p}`} checked={pasos[p]?.resultado === valor} onChange={() => marcarPaso(p, { resultado: valor })} /> {texto}</label>)}
          </div>
          {pasos[p] && pasos[p].resultado !== "ok" && <input aria-label={`Qué pasó en ${p}`} maxLength={300} value={pasos[p].nota}
            onChange={e => marcarPaso(p, { nota: e.target.value })} required={pasos[p].resultado === "problema"}
            placeholder={pasos[p].resultado === "problema" ? "Contá qué problema hubo" : "Por qué no se hizo (opcional)"} />}
        </div>)}
      </fieldset>}
      <div className="campos-en-linea">
        <label>Fecha<input name="fecha" type="date" required defaultValue={hoyLocal()} max={hoyLocal()} /></label>
        {personal.length > 0 && <label>Quién lo hizo<select value={quien} onChange={e => setQuien(e.target.value)} required>
          <option value="" disabled>Elegí la persona</option>
          {personal.map(n => <option key={n} value={n}>{n}</option>)}
          <option value="__otra">Otra persona (escribir el nombre)</option>
        </select></label>}
        {personal.length > 0 && quien !== "__otra" ? <input type="hidden" name="hecho_por" value={quien} />
          : <label>{personal.length ? "Nombre de quien lo hizo" : "Quién lo hizo"}<input name="hecho_por" required maxLength={120} /></label>}
        <label>Tiempo (minutos)<input name="minutos" type="number" min={1} max={10000} /></label>
        {plan.usa_horometro && <label>Lectura del {plan.nombre_medidor ?? "horómetro"} ({plan.unidad ?? "h"}){elegida?.frecuencia === (plan.medidor ?? "horas") ? "" : " (opcional)"}<input name="horas" type="number" min={0} step="any" required={elegida?.frecuencia === (plan.medidor ?? "horas")} placeholder={plan.horas_actuales !== null ? `Última: ${horas(plan.horas_actuales)}` : ""} /></label>}
      </div>
      <label>Observaciones<textarea name="observaciones" maxLength={1000} rows={3} /></label>
      <EditorRepuestos repuestos={repuestos} cambiar={setRepuestos} />
    </>}
  </Formulario>;
}

// --- Plan de un equipo (pestaña de la ficha) ---------------------------------
export function PlanDelEquipo({ codigo, perfil, cambio }: { codigo: string; perfil: string; cambio: () => void }) {
  const [plan, setPlan] = useState<PlanEquipo | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [registrar, setRegistrar] = useState<string | null>(null); const [ajustar, setAjustar] = useState<FilaPlan | null>(null);
  const [frecuencia, setFrecuencia] = useState<"" | FrecuenciaId>("");
  const planificar = puedePlanificar(perfil);
  const ruta = `activos/equipos/${encodeURIComponent(codigo)}/preventivo`;
  async function cargar() { try { setPlan(await api<PlanEquipo>(ruta)); setError(""); } catch (x) { setError(mensaje(x, "No se pudo leer el plan del equipo.")); } }
  useEffect(() => { void cargar(); }, [codigo]);
  async function hecho(texto: string) { setRegistrar(null); setAjustar(null); setAviso(texto); await cargar(); cambio(); }
  if (error) return <ErrorVisible mensaje={error} />;
  if (!plan) return <p className="ayuda">Cargando…</p>;
  return <>
    {aviso && <p className="aviso-exito">{aviso}</p>}
    <div className="titulo-fila"><p className="ayuda">Las tareas salen del plan de su tipo de equipo. {planificar ? "Podés no usar una tarea en este equipo o cambiarle la frecuencia." : "El Encargado de Mantenimiento puede ajustarlas para este equipo."}</p>
      {!plan.dado_de_baja && <button className="primario" onClick={() => { setAviso(""); setRegistrar(""); }}>Registrar mantenimiento</button>}</div>
    {plan.plan.length ? <Tabla etiqueta="Plan de mantenimiento del equipo" porPagina={20} filas={plan.plan} columnas={[
      { clave: "tarea", titulo: "Tarea", valor: f => <>{f.tarea}{f.ejemplo && <span className="marca-ejemplo">Ejemplo</span>}</> },
      { clave: "frecuencia_texto", titulo: "Frecuencia", valor: f => f.ajustada ? <>{f.frecuencia_texto} <small className="ayuda">(propia; el tipo: {f.frecuencia_tipo.toLowerCase()})</small></> : f.frecuencia_texto },
      { clave: "ultima", titulo: "Última vez", valor: ultimaVez },
      { clave: "proximo", titulo: "Próxima", valor: cuando },
      { clave: "estado", titulo: "Estado", valor: f => <EstadoPreventivo estado={f.estado} /> },
      { clave: "tarea_id", titulo: "", valor: f => <div className="acciones-fila">
        {f.aplica && !plan.dado_de_baja && <button onClick={() => { setAviso(""); setRegistrar(f.tarea_id); }}>Registrar</button>}
        {planificar && <button onClick={() => { setAviso(""); setFrecuencia(f.ajustada ? f.frecuencia : ""); setAjustar(f); }}>Ajustar</button>}
      </div> },
    ]} /> : <Vacio>Su tipo de equipo todavía no tiene plan. Se arma en Preventivo → Plan por tipo.</Vacio>}
    <h3>Historial de mantenimientos</h3>
    <TablaHechos hechos={plan.hechos} />
    {registrar !== null && <FormularioMantenimiento codigo={plan.codigo} tareaInicial={registrar || undefined} cerrar={() => setRegistrar(null)} guardado={() => void hecho("Mantenimiento registrado.")} />}
    {ajustar && <Formulario titulo={`Ajustar «${ajustar.tarea}» para ${plan.codigo}`} boton="Guardar" cerrar={() => setAjustar(null)} enviar={async f => {
      const cada = String(f.get("cada") || "").trim();
      await api(`${ruta}/${ajustar.tarea_id}`, { method: "PUT", body: JSON.stringify({ activa: f.get("activa") === "on", frecuencia: frecuencia || null, cada: frecuencia && frecuencia !== "vendimia" && cada ? Number(cada) : null }) });
      await hecho("Ajuste guardado.");
    }}>
      <label className="tilde"><input type="checkbox" name="activa" defaultChecked={ajustar.activa} /> Usar esta tarea en este equipo</label>
      <label>Frecuencia<select value={frecuencia} onChange={e => setFrecuencia(e.target.value as "" | FrecuenciaId)}>
        <option value="">La del tipo: {ajustar.frecuencia_tipo.toLowerCase()}</option>
        {Object.entries(FRECUENCIAS).map(([id, n]) => <option key={id} value={id}>{n}</option>)}
      </select></label>
      {frecuencia && frecuencia !== "vendimia" && <label>{frecuencia === "dias" ? "Cada cuántos días" : MEDIDORES[frecuencia].cuanto}<input name="cada" type="number" min={1} max={frecuencia === "dias" ? 3650 : USO_MAXIMO} required defaultValue={ajustar.ajustada && ajustar.frecuencia === frecuencia ? ajustar.cada ?? "" : ""} /></label>}
      {(ajustar.ajustada || !ajustar.activa) && <button type="button" onClick={async () => { await api(`${ruta}/${ajustar.tarea_id}`, { method: "DELETE" }); await hecho("Vuelve a usar el plan del tipo."); }}>Volver a lo del tipo</button>}
    </Formulario>}
  </>;
}

function TablaHechos({ hechos, alBorrar, alElegir }: { hechos: Hecho[]; alBorrar?: (h: Hecho) => void; alElegir?: (h: Hecho) => void }) {
  if (!hechos.length) return <Vacio>Todavía no se registró ningún mantenimiento.</Vacio>;
  return <Tabla etiqueta="Mantenimientos hechos" porPagina={15} filas={hechos} alElegir={alElegir} columnas={[
    { clave: "fecha", titulo: "Fecha", valor: h => dia(h.fecha) },
    { clave: "codigo", titulo: "Equipo", valor: h => `${h.codigo}${h.descripcion ? ` · ${h.descripcion}` : ""}` },
    { clave: "tarea_nombre", titulo: "Qué se hizo", valor: h => <>{h.tarea_nombre}{h.fuera_del_plan && <small className="ayuda"> (fuera del plan)</small>}{h.cumplimiento != null ? <span className={`estado ${h.con_problemas ? "estado-alerta" : "estado-ok"}`} title={(h.pasos_resultado ?? []).filter(p => p.resultado !== "ok").map(p => `${p.paso}: ${p.resultado === "problema" ? "con problema" : "no se hizo"}${p.nota ? ` (${p.nota})` : ""}`).join("\n")}> {h.cumplimiento} %{h.con_problemas ? " · con problemas" : ""}</span>
      : h.pasos_hechos.length > 0 && <small className="ayuda"> · {h.pasos_hechos.length} pasos</small>}
      {(h.pasos_resultado ?? []).filter(p => p.resultado !== "ok").map(p => <small key={p.paso} className="ayuda paso-con-problema">{p.resultado === "problema" ? "⚠" : "✕"} {p.paso}{p.nota ? `: ${p.nota}` : ""}</small>)}</> },
    { clave: "hecho_por", titulo: "Quién", valor: h => <>{h.hecho_por}{h.por_whatsapp && <small className="estado estado-ok" title="Lo cargó la persona desde WhatsApp y lo confirmó"> por WhatsApp</small>}</> },
    { clave: "minutos", titulo: "Tiempo", valor: h => h.minutos ? `${h.minutos} min` : "—" },
    { clave: "horas", titulo: "Contador", valor: h => h.horas !== null ? `${horas(h.horas)} ${h.unidad ?? "h"}` : "—" },
    { clave: "repuestos", titulo: "Repuestos", valor: h => h.repuestos.length ? `${h.repuestos.map(r => `${r.cantidad} × ${r.descripcion}`).join(", ")}${h.costo_repuestos ? ` · ${pesos(h.costo_repuestos)}` : ""}` : "—" },
    { clave: "observaciones", titulo: "Observaciones", valor: h => h.observaciones || "—" },
    { clave: "fotos", titulo: "Fotos", valor: h => (h.fotos ?? []).length ? <span className="acciones-fila">{(h.fotos ?? []).map((f, i) => <button key={f.id} className="boton-chico" title={`${f.paso ? `Paso «${f.paso}»` : "Del trabajo"}${f.origen === "whatsapp" ? " · llegó por WhatsApp" : f.origen === "celular" ? " · sacada con el celular" : ""}`}
      onClick={e => { e.stopPropagation(); void abrirArchivo(`activos/preventivo/hechos/${h.id}/fotos/${f.id}`).catch(() => null); }}>{f.paso ? `${f.paso.slice(0, 18)}` : `Foto ${i + 1}`}</button>)}</span> : "—" },
    ...(alBorrar ? [{ clave: "id" as const, titulo: "", valor: (h: Hecho) => <button className="peligro" onClick={e => { e.stopPropagation(); alBorrar(h); }}>Borrar</button> }] : []),
  ]} />;
}

// --- Pestaña «Preventivo» ----------------------------------------------------
export function PreventivoGestion({ perfil, tipos, sectores, abrirEquipo }: { perfil: string; tipos: Tipo[]; sectores: Sector[]; abrirEquipo: (codigo: string) => void }) {
  const [vista, setVista] = useState<"vencimientos" | "hechos" | "plan">("vencimientos");
  return <>
    <Pestanas opciones={[["vencimientos", "Vencimientos"], ["hechos", "Hechos"], ["plan", "Plan por tipo"]] as const} activa={vista} cambiar={setVista} />
    {vista === "vencimientos" && <Vencimientos tipos={tipos} sectores={sectores} abrirEquipo={abrirEquipo} />}
    {vista === "hechos" && <Hechos perfil={perfil} abrirEquipo={abrirEquipo} />}
    {vista === "plan" && <PlanPorTipo perfil={perfil} tipos={tipos} />}
  </>;
}

function Vencimientos({ tipos, sectores, abrirEquipo }: { tipos: Tipo[]; sectores: Sector[]; abrirEquipo: (codigo: string) => void }) {
  const [filas, setFilas] = useState<Vencimiento[] | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [bodega, setBodega] = useState(""); const [sector, setSector] = useState(""); const [tipo, setTipo] = useState(""); const [estado, setEstado] = useState("pendientes");
  const [registrar, setRegistrar] = useState<{ codigo?: string; tarea?: string } | null>(null);
  async function cargar() {
    const filtros = new URLSearchParams();
    if (bodega) filtros.set("bodega", bodega); if (sector) filtros.set("sector_id", sector); if (tipo) filtros.set("tipo_id", tipo);
    try { setFilas(await api<Vencimiento[]>(`activos/preventivo/vencimientos?${filtros}`)); setError(""); }
    catch (x) { setFilas([]); setError(mensaje(x, "No se pudieron leer los vencimientos.")); }
  }
  useEffect(() => { void cargar(); }, [bodega, sector, tipo]);
  const todas = filas ?? [];
  const visibles = todas.filter(f => estado === "" || (estado === "pendientes" ? f.estado !== "AL_DIA" : f.estado === estado));
  const cuenta = (e: Estado) => todas.filter(f => f.estado === e).length;
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>Mantenimiento preventivo</h2><p className="ayuda">Qué tareas del plan están vencidas o vencen pronto en cada equipo. Tocá una fila para abrir el equipo.</p></div>
      <button className="primario" onClick={() => { setAviso(""); setRegistrar({}); }}>Registrar mantenimiento</button></div>
    {aviso && <p className="aviso-exito">{aviso}</p>}
    {filas && <div className="resumen-preventivo">
      <button className={`estado estado-prev-vencida${estado === "VENCIDA" ? " elegido" : ""}`} onClick={() => setEstado("VENCIDA")}>{cuenta("VENCIDA")} vencidas</button>
      <button className={`estado estado-prev-este_mes${estado === "ESTE_MES" ? " elegido" : ""}`} onClick={() => setEstado("ESTE_MES")}>{cuenta("ESTE_MES")} vencen este mes</button>
      {cuenta("SIN_HORAS") > 0 && <button className={`estado estado-prev-sin_horas${estado === "SIN_HORAS" ? " elegido" : ""}`} onClick={() => setEstado("SIN_HORAS")}>{cuenta("SIN_HORAS")} sin lectura del contador</button>}
      <button className={`estado estado-prev-al_dia${estado === "AL_DIA" ? " elegido" : ""}`} onClick={() => setEstado("AL_DIA")}>{cuenta("AL_DIA")} al día</button>
    </div>}
    <div className="barra-filtros">
      <label>Mostrar<select value={estado} onChange={e => setEstado(e.target.value)}><option value="pendientes">Vencidas y próximas</option>{Object.entries(ESTADOS_PREVENTIVO).map(([id, n]) => <option key={id} value={id}>{n}</option>)}<option value="">Todas</option></select></label>
      <label>Bodega<select value={bodega} onChange={e => { setBodega(e.target.value); setSector(""); }}><option value="">Todas</option>{Object.entries(BODEGAS).map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
      <label>Sector<select value={sector} onChange={e => setSector(e.target.value)}><option value="">Todos</option>{sectores.filter(s => !bodega || s.bodega === bodega).map(s => <option key={s.id} value={s.id}>{bodega ? s.nombre : `${s.nombre} · ${s.bodega_nombre}`}</option>)}</select></label>
      <label>Tipo<select value={tipo} onChange={e => setTipo(e.target.value)}><option value="">Todos</option>{tipos.map(t => <option key={t.id} value={t.id}>{t.nombre}</option>)}</select></label>
    </div>
    {error && <ErrorVisible mensaje={error} />}
    {!filas ? <p className="ayuda">Cargando…</p> : !todas.length ? <Vacio>No hay tareas de mantenimiento para estos equipos. El plan se arma en «Plan por tipo».</Vacio>
      : !visibles.length ? <Vacio>Nada en este estado.</Vacio> :
      <Tabla etiqueta="Vencimientos de mantenimiento" porPagina={20} alElegir={f => abrirEquipo(f.codigo)}
        filas={visibles.map(f => ({ ...f, orden: `${ORDEN[f.estado ?? "AL_DIA"]}-${f.proximo ?? "9999"}` }))} columnas={[
          { clave: "orden", titulo: "Estado", valor: f => <EstadoPreventivo estado={f.estado} /> },
          { clave: "codigo", titulo: "Equipo", valor: f => <>{f.codigo} · {f.descripcion}{f.importancia && <small className="ayuda"> · importancia {IMPORTANCIAS[f.importancia]?.toLowerCase()}</small>}</> },
          { clave: "tarea", titulo: "Tarea", valor: f => <>{f.tarea}{f.ejemplo && <span className="marca-ejemplo">Ejemplo</span>}</> },
          { clave: "frecuencia_texto", titulo: "Frecuencia" },
          { clave: "ultima", titulo: "Última vez", valor: ultimaVez },
          { clave: "proximo", titulo: "Próxima", valor: cuando },
          { clave: "sector", titulo: "Lugar", valor: f => f.en_taller ? "En taller externo" : `${f.sector} · ${f.bodega_nombre}` },
          { clave: "tarea_id", titulo: "", valor: f => <button onClick={e => { e.stopPropagation(); setAviso(""); setRegistrar({ codigo: f.codigo, tarea: f.tarea_id }); }}>Registrar</button> },
        ]} />}
    {registrar && <FormularioMantenimiento codigo={registrar.codigo} tareaInicial={registrar.tarea} cerrar={() => setRegistrar(null)} guardado={() => { setRegistrar(null); setAviso("Mantenimiento registrado."); void cargar(); }} />}
  </section>;
}

function Hechos({ perfil, abrirEquipo }: { perfil: string; abrirEquipo: (codigo: string) => void }) {
  const inicial = rangoMesActual();
  const [desde, setDesde] = useState(inicial.desde); const [hasta, setHasta] = useState(inicial.hasta);
  const [hechos, setHechos] = useState<Hecho[] | null>(null); const [error, setError] = useState("");
  const [nuevo, setNuevo] = useState(false); const [borrando, setBorrando] = useState<Hecho | null>(null);
  async function cargar() {
    try { setHechos(await api<Hecho[]>(`activos/preventivo/hechos?desde=${desde}&hasta=${hasta}`)); setError(""); }
    catch (x) { setHechos([]); setError(mensaje(x, "No se pudieron leer los mantenimientos.")); }
  }
  useEffect(() => { if (desde && hasta) void cargar(); }, [desde, hasta]);
  const costo = (hechos ?? []).reduce((s, h) => s + h.costo_repuestos, 0);
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>Mantenimientos hechos</h2><p className="ayuda">Todo lo que se registró, con quién lo hizo y los repuestos que se cambiaron.</p></div>
      <button className="primario" onClick={() => setNuevo(true)}>Registrar mantenimiento</button></div>
    <div className="barra-filtros">
      <label>Desde<input type="date" value={desde} max={hasta} onChange={e => setDesde(e.target.value || inicial.desde)} /></label>
      <label>Hasta<input type="date" value={hasta} min={desde} onChange={e => setHasta(e.target.value || inicial.hasta)} /></label>
      {hechos && <p className="ayuda">{hechos.length} mantenimientos · repuestos {pesos(costo)}</p>}
    </div>
    {error && <ErrorVisible mensaje={error} />}
    {!hechos ? <p className="ayuda">Cargando…</p> : <TablaHechos hechos={hechos} alElegir={h => abrirEquipo(h.codigo)} alBorrar={puedePlanificar(perfil) ? setBorrando : undefined} />}
    {nuevo && <FormularioMantenimiento cerrar={() => setNuevo(false)} guardado={() => { setNuevo(false); void cargar(); }} />}
    <Confirmacion abierto={borrando !== null} titulo="Borrar registro" detalle={`Se borra «${borrando?.tarea_nombre}» del ${dia(borrando?.fecha ?? null)} en ${borrando?.codigo}. El vencimiento se vuelve a calcular sin él.`} cancelar={() => setBorrando(null)} confirmar={async () => {
      const h = borrando!; setBorrando(null);
      try { await api(`activos/preventivo/hechos/${h.id}`, { method: "DELETE" }); await cargar(); } catch (x) { setError(mensaje(x, "No se pudo borrar.")); }
    }} />
  </section>;
}

function PlanPorTipo({ perfil, tipos }: { perfil: string; tipos: Tipo[] }) {
  const planificar = puedePlanificar(perfil);
  const [tipo, setTipo] = useState(tipos[0]?.id ?? ""); const [tareas, setTareas] = useState<Tarea[] | null>(null);
  const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [editando, setEditando] = useState<Tarea | "nueva" | null>(null); const [borrando, setBorrando] = useState<Tarea | null>(null); const [ejemplo, setEjemplo] = useState(false);
  const [frecuencia, setFrecuencia] = useState<FrecuenciaId>("dias");
  // Kit del pañol de cada tarea (lo ve y lo arma quien planifica o gestiona el pañol).
  const [kits, setKits] = useState<Awaited<ReturnType<typeof leerKits>> | null>(null); const [kitDe, setKitDe] = useState<Tarea | null>(null);
  useEffect(() => { if (!tipo && tipos[0]) setTipo(tipos[0].id); }, [tipos]);
  async function cargar() {
    try { setTareas(await api<Tarea[]>("activos/preventivo/tareas")); setError(""); } catch (x) { setTareas([]); setError(mensaje(x, "No se pudo leer el plan.")); }
    leerKits().then(setKits).catch(() => setKits(null));
  }
  useEffect(() => { void cargar(); }, []);
  const propias = (tareas ?? []).filter(t => t.tipo_id === tipo);
  const cuantas = (id: string) => (tareas ?? []).filter(t => t.tipo_id === id).length;
  const abrir = (t: Tarea | "nueva") => { setAviso(""); setFrecuencia(t === "nueva" ? "dias" : t.frecuencia); setEditando(t); };
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>Plan por tipo de equipo</h2><p className="ayuda">Las tareas de cada tipo valen para todos sus equipos. En la ficha de cada equipo se puede no usar una tarea o cambiarle la frecuencia.</p></div>
      {planificar && <div className="acciones"><button onClick={() => setEjemplo(true)} disabled={!tipos.length}>Cargar plan de ejemplo</button><button className="primario" disabled={!tipo} onClick={() => abrir("nueva")}>Nueva tarea</button></div>}</div>
    {!planificar && <p className="ayuda">El plan lo arma el Encargado de Mantenimiento.</p>}
    {aviso && <p className="aviso-exito">{aviso}</p>}
    {error && <ErrorVisible mensaje={error} />}
    {!tipos.length ? <Vacio>Primero cargá los tipos de equipo.</Vacio> : <>
      <div className="barra-filtros"><label>Tipo de equipo<select value={tipo} onChange={e => setTipo(e.target.value)}>{tipos.map(t => <option key={t.id} value={t.id}>{t.nombre} ({cuantas(t.id)})</option>)}</select></label></div>
      {!tareas ? <p className="ayuda">Cargando…</p> : propias.length ? <Tabla etiqueta="Tareas del plan" porPagina={20} filas={propias} alElegir={planificar ? abrir : undefined} columnas={[
        { clave: "nombre", titulo: "Tarea", valor: t => <>{t.nombre}{t.ejemplo && <span className="marca-ejemplo" title="Cargada como ejemplo: revisala, cambiala o borrala">Ejemplo</span>}</> },
        { clave: "frecuencia_texto", titulo: "Frecuencia" },
        { clave: "pasos", titulo: "Pasos", valor: t => t.pasos.length ? <ul className="pasos-lista">{t.pasos.map(p => <li key={p}>{p}</li>)}</ul> : "—" },
        ...(kits ? [{ clave: "cada" as const, titulo: "Kit del pañol", valor: (t: Tarea) => textoKit(kits[t.id]) || "—" }] : []),
        ...(planificar ? [{ clave: "id" as const, titulo: "", valor: (t: Tarea) => <div className="acciones-fila"><button onClick={e => { e.stopPropagation(); abrir(t); }}>Editar</button><button onClick={e => { e.stopPropagation(); setAviso(""); setKitDe(t); }}>Kit</button><button className="peligro" onClick={e => { e.stopPropagation(); setBorrando(t); }}>Borrar</button></div> }] : []),
      ]} /> : <Vacio>Este tipo todavía no tiene tareas.</Vacio>}
    </>}
    {editando && <Formulario titulo={editando === "nueva" ? "Nueva tarea" : `Editar «${editando.nombre}»`} boton="Guardar" tamano="ancha" cerrar={() => setEditando(null)} enviar={async f => {
      const cuerpo = JSON.stringify({ tipo_id: editando === "nueva" ? tipo : editando.tipo_id, nombre: f.get("nombre"), frecuencia, cada: frecuencia === "vendimia" ? null : Number(f.get("cada")),
        pasos: String(f.get("pasos") || "").split("\n").map(p => p.trim()).filter(Boolean) });
      await (editando === "nueva" ? api("activos/preventivo/tareas", { method: "POST", body: cuerpo }) : api(`activos/preventivo/tareas/${editando.id}`, { method: "PUT", body: cuerpo }));
      setEditando(null); setAviso("Tarea guardada."); await cargar();
    }}>
      <label>Nombre de la tarea<input name="nombre" required maxLength={120} autoFocus defaultValue={editando === "nueva" ? "" : editando.nombre} placeholder="Revisión semanal de la bomba" /></label>
      <label>Frecuencia<select value={frecuencia} onChange={e => setFrecuencia(e.target.value as FrecuenciaId)}>{Object.entries(FRECUENCIAS).map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
      {frecuencia === "vendimia" ? <p className="ayuda">Se pide una vez por año, antes de la fecha de vendimia que figura en Parámetros.</p>
        : <label>{frecuencia === "dias" ? "Cada cuántos días" : MEDIDORES[frecuencia].cuanto}<input name="cada" type="number" min={1} max={frecuencia === "dias" ? 3650 : USO_MAXIMO} required defaultValue={editando !== "nueva" && editando.frecuencia === frecuencia ? editando.cada ?? "" : ""} /></label>}
      {porUso(frecuencia) && <p className="ayuda">Sólo se pide en los equipos que tienen {MEDIDORES[frecuencia].nombre} (se marca en la ficha del equipo). Se avisa al llegar al porcentaje del ciclo que se elige en Parámetros.</p>}
      <label>Pasos para tildar (uno por renglón, opcional)<textarea name="pasos" rows={6} defaultValue={editando === "nueva" ? "" : editando.pasos.join("\n")} placeholder={"Revisar pérdidas\nEngrasar rodamientos"} /></label>
      {editando !== "nueva" && editando.ejemplo && <p className="ayuda">Al guardarla deja de figurar como ejemplo.</p>}
    </Formulario>}
    {kitDe && <EditarKit tarea={kitDe} kit={kits?.[kitDe.id]} cerrar={() => setKitDe(null)} guardado={() => { setKitDe(null); setAviso("Kit guardado."); void cargar(); }} />}
    <Confirmacion abierto={borrando !== null} titulo="Borrar tarea" detalle={`Se borra «${borrando?.nombre}» del plan de todos los equipos del tipo. Lo que ya se registró como hecho queda en el historial.`} cancelar={() => setBorrando(null)} confirmar={async () => {
      const t = borrando!; setBorrando(null);
      try { await api(`activos/preventivo/tareas/${t.id}`, { method: "DELETE" }); setAviso("Tarea borrada."); await cargar(); } catch (x) { setError(mensaje(x, "No se pudo borrar.")); }
    }} />
    {ejemplo && <Formulario titulo="Cargar plan de ejemplo" boton="Cargar" cerrar={() => setEjemplo(false)} enviar={async () => {
      const r = await api<{ creadas: number; por_tipo: Record<string, number>; sin_ejemplo: string[] }>("activos/preventivo/plan-de-ejemplo", { method: "POST" });
      setEjemplo(false); await cargar();
      setAviso(r.creadas ? `Se cargaron ${r.creadas} tareas de ejemplo (${Object.entries(r.por_tipo).map(([t, n]) => `${t}: ${n}`).join(", ")}).${r.sin_ejemplo.length ? ` Sin ejemplo para: ${r.sin_ejemplo.join(", ")}.` : ""}` : "No había tareas nuevas para agregar: ya estaban cargadas o no hay ejemplos para estos tipos.");
    }}>
      <p>Agrega tareas de ejemplo pensadas para una bodega (bombas, moledoras y despalilladoras, prensas, equipos de frío, compresores, autoelevadores, tableros eléctricos y otros) a los tipos de equipo que ya existen, según su nombre.</p>
      <p className="ayuda">No toca ni repite las tareas que ya están cargadas. Quedan marcadas «Ejemplo» para que las revises: se pueden cambiar o borrar.</p>
    </Formulario>}
  </section>;
}

// --- Tarjeta de Parámetros ---------------------------------------------------
export function ParametrosPreventivo() {
  const [datos, setDatos] = useState<Parametros | null>(null); const [usuarios, setUsuarios] = useState<Usuario[]>([]); const [envios, setEnvios] = useState<Envio[]>([]);
  const [error, setError] = useState(""); const [aviso, setAviso] = useState(""); const [ocupado, setOcupado] = useState("");
  const [seccion, setSeccion] = useState<"mail" | "whatsapp" | "uso">("mail");
  async function cargar() {
    try {
      const [p, u, e] = await Promise.all([api<Parametros>("activos/parametros-preventivo"), api<Usuario[]>("activos/parametros-preventivo/usuarios"), api<Envio[]>("activos/parametros-preventivo/envios")]);
      setDatos(p); setUsuarios(u); setEnvios(e);
    } catch (x) { setError(mensaje(x, "No se pudieron leer los parámetros de mantenimiento.")); }
  }
  useEffect(() => { void cargar(); }, []);
  async function guardar(f: FormData) {
    setOcupado("guardar"); setError(""); setAviso("");
    try {
      setDatos(await api<Parametros>("activos/parametros-preventivo", { method: "PUT", body: JSON.stringify({
        vendimia_mes: Number(f.get("vendimia_mes")), vendimia_dia: Number(f.get("vendimia_dia")), destinatarios: f.getAll("destinatarios").map(String),
        dia_resumen: Number(f.get("dia_resumen")), aviso_semanal: f.get("aviso_semanal") === "on", dia_semanal: Number(f.get("dia_semanal")),
        dias_anticipacion: Number(f.get("dias_anticipacion")), hora_envio: Number(f.get("hora_envio")),
        aviso_whatsapp: f.get("aviso_whatsapp") === "on", hora_whatsapp: Number(f.get("hora_whatsapp")),
        aviso_uso: Number(f.get("aviso_uso")), recordar_lecturas: f.get("recordar_lecturas") === "on", dias_lecturas: Number(f.get("dias_lecturas")),
      }) }));
      setAviso("Guardado.");
    } catch (x) { setError(mensaje(x, "No se pudo guardar.")); }
    setOcupado("");
  }
  async function avisoWhatsapp() {
    setOcupado("whatsapp"); setError(""); setAviso("");
    try { await api("activos/parametros-preventivo/whatsapp-ahora", { method: "POST" }); setAviso("Aviso de esta semana encolado para el personal de Mantenimiento."); await cargar(); }
    catch (x) { setError(mensaje(x, "No se pudo mandar el aviso por WhatsApp.")); }
    setOcupado("");
  }
  async function enviar(tipo: "mensual" | "semanal") {
    setOcupado(tipo); setError(""); setAviso("");
    try {
      const e = await api<Envio>("activos/parametros-preventivo/enviar-ahora", { method: "POST", body: JSON.stringify({ tipo }) });
      setAviso(`Enviado a ${e.destinatarios.join(", ")}.`); await cargar();
    } catch (x) { setError(mensaje(x, "No se pudo enviar.")); }
    setOcupado("");
  }
  return <section className="tarjeta">
    <h2>Mantenimiento preventivo: vendimia, avisos y contadores de uso</h2>
    {error && <ErrorVisible mensaje={error} />}
    <Pestanas chica opciones={[["mail", "Vendimia y mail"], ["whatsapp", "WhatsApp"], ["uso", "Contadores y aviso por uso"]] as const} activa={seccion} cambiar={setSeccion} />
    {datos && <form className="formulario-ventana" onSubmit={e => { e.preventDefault(); void guardar(new FormData(e.currentTarget)); }}>
      {/* Las tres partes quedan en el formulario (ocultas) para que «Guardar» mande todo. */}
      <div hidden={seccion !== "mail"} className="formulario-ventana">
      <fieldset className="franjas"><legend>Fecha de vendimia</legend>
        <p className="ayuda">Las tareas «antes de vendimia» se piden una vez por año, antes de esta fecha.</p>
        <div className="campos-en-linea">
          <label>Día<input name="vendimia_dia" type="number" min={1} max={31} required defaultValue={datos.vendimia_dia} /></label>
          <label>Mes<select name="vendimia_mes" defaultValue={datos.vendimia_mes}>{MESES.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}</select></label>
        </div>
      </fieldset>
      <fieldset className="franjas"><legend>Quién recibe los avisos</legend>
        {usuarios.length ? usuarios.map(u => <label key={u.id} className="tilde"><input type="checkbox" name="destinatarios" value={u.id} defaultChecked={datos.destinatarios.includes(u.id)} /> {u.nombre} <small className="ayuda">{u.email}</small></label>)
          : <p className="ayuda">No hay usuarios activos con mail. Se cargan en Usuarios.</p>}
      </fieldset>
      <fieldset className="franjas"><legend>Cuándo</legend>
        <div className="campos-en-linea">
          <label>Día del mes del resumen mensual<input name="dia_resumen" type="number" min={1} max={28} required defaultValue={datos.dia_resumen} /></label>
          <label>A partir de la hora<input name="hora_envio" type="number" min={0} max={23} required defaultValue={datos.hora_envio} /></label>
        </div>
        <label className="tilde"><input type="checkbox" name="aviso_semanal" defaultChecked={datos.aviso_semanal} /> Mandar también un aviso semanal</label>
        <div className="campos-en-linea">
          <label>Día del aviso semanal<select name="dia_semanal" defaultValue={datos.dia_semanal}>{DIAS.map((d, i) => <option key={d} value={i}>{d}</option>)}</select></label>
          <label>Días de anticipación<input name="dias_anticipacion" type="number" min={1} max={60} required defaultValue={datos.dias_anticipacion} /></label>
        </div>
        <p className="ayuda">El resumen mensual trae lo vencido, lo que vence en el mes, los equipos que están en un taller externo hace más de los días máximos de los remitos y lo que se gastó el mes anterior. El aviso semanal trae lo que vence en los días de anticipación. Los dos suman las tareas por uso que llegaron al porcentaje de aviso y los contadores que hay que leer. Cada uno sale una sola vez; si ese día el sistema estuvo apagado, sale apenas vuelve.</p>
      </fieldset>
      </div>
      <div hidden={seccion !== "whatsapp"} className="formulario-ventana">
      <fieldset className="franjas"><legend>WhatsApp del personal de Mantenimiento</legend>
        <label className="tilde"><input type="checkbox" name="aviso_whatsapp" defaultChecked={datos.aviso_whatsapp} /> Los lunes, mandarle por WhatsApp a cada persona de Mantenimiento lo vencido y lo que vence en la semana en su bodega</label>
        <div className="campos-en-linea">
          <label>A partir de la hora<input name="hora_whatsapp" type="number" min={0} max={23} required defaultValue={datos.hora_whatsapp} /></label>
        </div>
        <p className="ayuda">Quién es de Mantenimiento (y de qué bodega) se marca en «Personal en el bot». Sale una vez por semana, sólo el lunes; «Mandar el aviso por WhatsApp ahora» manda el de esta semana y no se repite. Para que llegue aunque la persona no haya escrito en las últimas 24 horas, Meta tiene que aprobar la plantilla «mantenimiento_semanal».</p>
        <p className="ayuda">Trabajo hecho por WhatsApp: {datos.whatsapp_ia ? "lo interpreta la IA (DeepSeek)" : "sin IA cargada: se interpreta con reglas simples"} · {datos.whatsapp_transcripcion ? "los audios se pasan a texto" : "falta la clave para pasar los audios a texto: el bot pide que lo escriban"}.</p>
      </fieldset>
      </div>
      <div hidden={seccion !== "uso"} className="formulario-ventana">
      <fieldset className="franjas"><legend>Tareas por uso (horas, ciclos o km)</legend>
        <div className="campos-en-linea">
          <label>Avisar al llegar al (% del ciclo)<input name="aviso_uso" type="number" min={50} max={99} required defaultValue={datos.aviso_uso ?? 90} /></label>
        </div>
        <p className="ayuda">Por ejemplo, con 90 % una tarea «cada 1.000.000 ciclos» se avisa a los 900.000 ciclos: figura como «vence este mes» y el aviso dice que se prepare el kit de repuestos de la tarea.</p>
      </fieldset>
      <fieldset className="franjas"><legend>Recordatorio para leer los contadores</legend>
        <label className="tilde"><input type="checkbox" name="recordar_lecturas" defaultChecked={datos.recordar_lecturas ?? true} /> Pedir la lectura de los equipos con horómetro, contador de ciclos o cuentakilómetros</label>
        <div className="campos-en-linea">
          <label>Cada cuántos días<input name="dias_lecturas" type="number" min={1} max={90} required defaultValue={datos.dias_lecturas ?? 7} /></label>
        </div>
        <p className="ayuda">Los equipos en planta a los que no se les cargó la lectura en esos días salen en el aviso semanal, en el resumen mensual y en el WhatsApp de los lunes. La lectura se carga en la ficha, con el celular (leyendo el QR del equipo) o por WhatsApp (por ejemplo «PRE-0001 contador 1.250.000»).</p>
      </fieldset>
      </div>
      <div className="acciones">
        <button className="primario" disabled={!!ocupado}>{ocupado === "guardar" ? "Guardando…" : "Guardar"}</button>
        <button type="button" disabled={!!ocupado} onClick={() => void enviar("mensual")}>{ocupado === "mensual" ? "Enviando…" : "Enviar resumen ahora"}</button>
        <button type="button" disabled={!!ocupado} onClick={() => void enviar("semanal")}>{ocupado === "semanal" ? "Enviando…" : "Enviar aviso semanal ahora"}</button>
        <button type="button" disabled={!!ocupado} onClick={() => void avisoWhatsapp()}>{ocupado === "whatsapp" ? "Enviando…" : "Mandar el aviso por WhatsApp ahora"}</button>
        {aviso && <span className="ayuda">{aviso}</span>}
      </div>
      <p className="ayuda">«Enviar ahora» sirve para probar: le llega a la gente elegida (guardá antes) y no cuenta como el envío del mes o la semana. Sale por la casilla de correo de RRHH cargada más arriba.</p>
      {datos.actualizado_por && <p className="ayuda">Último cambio: {datos.actualizado_por}, {momento(datos.actualizado_en)}.</p>}
      {envios.length > 0 && <details><summary>Últimos envíos ({envios.length})</summary><ul className="pasos-lista">{envios.map(e => <li key={e.clave}>{momento(e.enviado_en)} · {e.asunto} · {e.destinatarios.join(", ")}{e.prueba ? ` · prueba de ${e.actor}` : ""}</li>)}</ul></details>}
    </form>}
  </section>;
}
