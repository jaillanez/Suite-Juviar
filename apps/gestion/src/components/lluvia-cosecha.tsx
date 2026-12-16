"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Confirmacion, ErrorVisible, Pestanas, Vacio } from "./compartidos";
import { ParametrosZonasYPedidos, PedidosProductores, ZonasProductores, useZonas } from "./lluvia-zonas";

type TurnoPlan = { turno_id: number; cuit: string; productor: string; camiones: number; kg: number; organica: boolean; fecha_nueva: string | null; dia_nuevo: string | null };
type DiaPlan = { fecha: string; dia: string; capacidad_kg: number | null; reservado_kg: number; movidos_kg: number; libre_despues_kg: number | null };
type Plan = { fecha: string; dia: string; estrategia: string; dias_maximos: number; zonas: string[]; sin_zona: { cuit: string; productor: string }[]; turnos: TurnoPlan[]; dias: DiaPlan[]; sin_lugar: number; quedan: { turno_id: number; productor: string; camiones: number; camiones_usados: number }[] };
type Reprogramacion = { id: number; fecha: string; dia: string; estrategia: string; origen: string; zonas: string[] | null; creada_por: string; creada_en: string; deshecha_por: string | null; deshecha_en: string | null; turnos: number; sin_lugar: number; se_puede_deshacer: boolean; por_que_no: string | null };
type TurnoConf = { id: number; fecha: string; camiones: number; estado: string };
type Respuesta = { id: number; clientecuit: string; productor: string; motivo: string; motivo_texto: string; detalle: string; estado: string; estado_texto: string; respondido_por: string | null; respondido_en: string | null; resuelta_por: string | null; resuelta_en: string | null; creado_en: string; avisos: number; avisos_enviados: number; turnos: TurnoConf[] };
type Respuestas = { confirmaciones: Respuesta[]; resumen: Record<string, number> };
type ParametroSede = { sede: string; nombre: string; estrategia: "repartir" | "siguiente_dia"; dias_maximos: number; actualizado_por: string | null; actualizado_en: string | null };
type Parametros = { estrategias: Record<string, string>; sedes: ParametroSede[] };

const SEDES = [["chimbas", "Chimbas"], ["lavalle", "Lavalle"], ["media-agua", "Media Agua"]] as const;
const ESTRATEGIAS: Record<string, string> = { repartir: "Repartir en los próximos días con cupo", siguiente_dia: "Correr todo al día siguiente hábil con cupo" };
const ESTADO_CLASE: Record<string, string> = { confirmado: "estado-regularizado", no_puede: "estado-alerta", sin_lugar: "estado-alerta", pendiente: "estado-revisar", anulada: "estado-neutro" };
const toneladas = (n: number | null) => n == null ? "—" : `${(n / 1000).toLocaleString("es-AR", { maximumFractionDigits: 1 })} t`;
const fechaHora = (v: string | null) => v ? new Date(v).toLocaleString("es-AR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }) : "";
const fechaCorta = (f: string) => new Date(`${f.slice(0, 10)}T12:00:00`).toLocaleDateString("es-AR", { weekday: "short", day: "2-digit", month: "2-digit" });
const mensaje = (x: unknown) => x instanceof Error ? x.message : "No se pudo completar.";
const local = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const hoy = () => local(new Date());
const primeroDelMes = () => { const d = new Date(); return local(new Date(d.getFullYear(), d.getMonth(), 1)); };
const celular = (actor: string | null) => actor?.startsWith("whatsapp:") ? `+${actor.slice(9)}` : actor ?? "";

type Vista = "lluvia" | "pedidos" | "zonas" | "respuestas" | "parametros";

/** «Lluvia y avisos» de Turnos de cosecha: día de lluvia (toda la planta o por zona), pedidos de los
 * productores por el bot, zonas de cada productor, respuestas y parámetros. Cada cosa en su pestaña. */
export function LluviaYAvisos() {
  const [vista, setVista] = useState<Vista>("lluvia");
  const [sede, setSede] = useState("chimbas");
  const [sinRevisar, setSinRevisar] = useState(0);
  useEffect(() => {
    api<{ sin_revisar: number }>(`turnos-bodega/lluvia/pedidos?sede=${sede}&vista=sin_revisar`).then((d) => setSinRevisar(d.sin_revisar)).catch(() => setSinRevisar(0));
  }, [sede, vista]);
  const pedidos = sinRevisar ? `Pedidos de productores (${sinRevisar})` : "Pedidos de productores";
  return <>
    <section className="tarjeta titulo-fila">
      <label>Bodega<select value={sede} onChange={(e) => setSede(e.target.value)}>{SEDES.map(([v, n]) => <option key={v} value={v}>{n}</option>)}</select></label>
      <Pestanas chica activa={vista} cambiar={setVista} opciones={[["lluvia", "Día de lluvia"], ["pedidos", pedidos], ["zonas", "Zonas de productores"], ["respuestas", "Respuestas de productores"], ["parametros", "Parámetros"]] as const} />
    </section>
    {vista === "lluvia" ? <DiaDeLluvia key={sede} sede={sede} />
      : vista === "pedidos" ? <PedidosProductores key={sede} sede={sede} alCambiar={setSinRevisar} />
      : vista === "zonas" ? <ZonasProductores />
      : vista === "respuestas" ? <RespuestasProductores key={sede} sede={sede} />
      : <Parametros sede={sede} />}
  </>;
}

function Parametros({ sede }: { sede: string }) {
  const [vista, setVista] = useState<"bodega" | "zonas">("bodega");
  return <>
    <section className="tarjeta"><Pestanas chica activa={vista} cambiar={setVista} opciones={[["bodega", "Día de lluvia de esta bodega"], ["zonas", "Zonas y pedidos por el bot"]] as const} /></section>
    {vista === "bodega" ? <ParametrosLluvia sede={sede} /> : <ParametrosZonasYPedidos />}
  </>;
}

function DiaDeLluvia({ sede }: { sede: string }) {
  const [fecha, setFecha] = useState(hoy()); const [plan, setPlan] = useState<Plan | null>(null);
  const [historial, setHistorial] = useState<Reprogramacion[]>([]); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [ocupado, setOcupado] = useState(false); const [preguntando, setPreguntando] = useState(false); const [deshaciendo, setDeshaciendo] = useState<Reprogramacion | null>(null);
  const [alcance, setAlcance] = useState<"planta" | "zona">("planta"); const [zonas, setZonas] = useState<string[]>([]);
  const listaZonas = useZonas();
  const zonasPedidas = alcance === "zona" ? zonas : [];

  const leerHistorial = useCallback(() => api<Reprogramacion[]>(`turnos-bodega/lluvia/historial?sede=${sede}`).then(setHistorial).catch((x) => setError(mensaje(x))), [sede]);
  useEffect(() => { leerHistorial(); }, [leerHistorial]);

  async function verPlan() {
    setError(""); setAviso(""); setPlan(null);
    if (alcance === "zona" && zonas.length === 0) { setError("Elegí al menos una zona."); return; }
    setOcupado(true);
    try { setPlan(await api<Plan>("turnos-bodega/lluvia/vista-previa", { method: "POST", body: JSON.stringify({ sede, fecha: fecha || hoy(), zonas: zonasPedidas }) })); }
    catch (x) { setError(mensaje(x)); }
    setOcupado(false);
  }
  async function confirmar() {
    setPreguntando(false); setOcupado(true); setError("");
    try {
      const r = await api<{ movidos: number; sin_lugar: number }>("turnos-bodega/lluvia", { method: "POST", body: JSON.stringify({ sede, fecha: plan?.fecha ?? fecha, zonas: plan?.zonas ?? zonasPedidas }) });
      setAviso(`Listo: ${r.movidos} ${r.movidos === 1 ? "turno pasó" : "turnos pasaron"} a otro día${r.sin_lugar ? ` y ${r.sin_lugar} quedaron para reasignar` : ""}. Se avisa a cada productor por WhatsApp.`);
      setPlan(null); await leerHistorial();
    } catch (x) { setError(mensaje(x)); }
    setOcupado(false);
  }
  async function deshacer() {
    const r = deshaciendo; setDeshaciendo(null); if (!r) return; setError("");
    try { await api(`turnos-bodega/lluvia/${r.id}/deshacer?sede=${sede}`, { method: "POST" }); setAviso(`Se deshizo la reprogramación del ${r.dia}: los turnos volvieron a su día.`); await leerHistorial(); }
    catch (x) { setError(mensaje(x)); }
  }

  return <>
    {error && <ErrorVisible mensaje={error} />}
    {aviso && <div className="aviso-exito" role="status">{aviso}</div>}
    <section className="tarjeta">
      <p className="ayuda">Elegí el día que llueve: los turnos de ese día que todavía no entraron pasan a los días siguientes sin pasarse de la capacidad de ninguno y sin domingos. Si llueve sólo en algunas zonas, elegí «Sólo algunas zonas». Antes de confirmar ves cómo queda.</p>
      <div className="form-linea">
        <label>Día de lluvia<input type="date" value={fecha} min={hoy()} required onChange={(e) => { setFecha(e.target.value || hoy()); setPlan(null); }} /></label>
        <label>Dónde llueve<select value={alcance} onChange={(e) => { setAlcance(e.target.value as "planta" | "zona"); setPlan(null); }}><option value="planta">En toda la zona de la planta</option><option value="zona">Sólo algunas zonas</option></select></label>
        <button className="primario" disabled={ocupado} onClick={verPlan}>{ocupado && !plan ? "Calculando…" : "Ver cómo quedaría"}</button>
      </div>
      {alcance === "zona" && <div className="casillas-en-linea" role="group" aria-label="Zonas donde llueve"><span>Zonas donde llueve:</span>
        {listaZonas.map((z) => <label key={z} className="casilla"><input type="checkbox" checked={zonas.includes(z)} onChange={(e) => { setZonas(e.target.checked ? [...zonas, z] : zonas.filter((x) => x !== z)); setPlan(null); }} />{z}</label>)}
      </div>}
    </section>

    {plan && <section className="tarjeta">
      <header className="titulo-fila"><h2>{plan.dia[0].toUpperCase() + plan.dia.slice(1)}{plan.zonas.length ? ` · ${plan.zonas.join(", ")}` : ""}</h2><span className="ayuda">{ESTRATEGIAS[plan.estrategia] ?? plan.estrategia} · hasta {plan.dias_maximos} días hábiles</span></header>
      {plan.sin_zona.length > 0 && <p className="estado estado-revisar">Sin zona ese día (no se mueven): {plan.sin_zona.map((s) => s.productor).join(", ")}. Ponéles la zona en «Zonas de productores» y volvé a calcular.</p>}
      {plan.turnos.length === 0 ? <Vacio>{plan.zonas.length ? "Ese día no hay turnos para mover en esas zonas." : "Ese día no tiene turnos para mover."}</Vacio> : <>
        {plan.sin_lugar > 0 && <p className="estado estado-alerta">{plan.sin_lugar} {plan.sin_lugar === 1 ? "turno no entra" : "turnos no entran"} en los próximos {plan.dias_maximos} días hábiles: se suspenden y quedan en «Respuestas de productores» para reasignar.</p>}
        <div className="tabla-scroll"><table><thead><tr><th>Productor</th><th>Camiones</th><th>Kilos</th><th>Orgánica</th><th>Pasa al</th></tr></thead><tbody>
          {plan.turnos.map((t) => <tr key={t.turno_id}><td><strong>{t.productor}</strong></td><td>{t.camiones}</td><td>{toneladas(t.kg)}</td><td>{t.organica ? "Sí" : "No"}</td><td>{t.dia_nuevo ?? <span className="estado estado-alerta">Sin lugar</span>}</td></tr>)}
        </tbody></table></div>
        <details><summary>Cupo de cada día</summary><div className="tabla-scroll"><table><thead><tr><th>Día</th><th>Capacidad</th><th>Ya reservado</th><th>Se suma</th><th>Libre después</th></tr></thead><tbody>
          {plan.dias.map((d) => <tr key={d.fecha}><td>{d.dia}</td><td>{d.capacidad_kg == null ? "Sin definir" : toneladas(d.capacidad_kg)}</td><td>{toneladas(d.reservado_kg)}</td><td>{d.movidos_kg ? toneladas(d.movidos_kg) : "—"}</td><td>{toneladas(d.libre_despues_kg)}</td></tr>)}
        </tbody></table></div></details>
        {plan.quedan.length > 0 && <p className="ayuda">No se mueven porque ya descargaron camiones ese día: {plan.quedan.map((q) => `${q.productor} (${q.camiones_usados}/${q.camiones})`).join(", ")}.</p>}
        <div className="acciones"><button onClick={() => setPlan(null)}>Cancelar</button><button className="primario" disabled={ocupado} onClick={() => setPreguntando(true)}>Confirmar día de lluvia</button></div>
      </>}
    </section>}

    <section className="tarjeta">
      <h2>Últimas reprogramaciones</h2>
      {historial.length === 0 ? <Vacio>Todavía no hubo días de lluvia en esta bodega.</Vacio> :
        <ul className="lista-simple">{historial.map((r) => <li key={r.id}>
          <strong>{r.dia}</strong>{r.zonas?.length ? ` · ${r.zonas.join(", ")}` : " · toda la planta"} · {r.turnos} {r.turnos === 1 ? "turno" : "turnos"}{r.sin_lugar ? ` (${r.sin_lugar} sin lugar)` : ""} · {r.creada_por}, {fechaHora(r.creada_en)}
          {r.deshecha_en ? <span className="ayuda"> · deshecha por {r.deshecha_por}, {fechaHora(r.deshecha_en)}</span>
            : r.se_puede_deshacer ? <> <button onClick={() => setDeshaciendo(r)}>Deshacer</button></> : <span className="ayuda"> · {r.por_que_no}</span>}
        </li>)}</ul>}
    </section>

    <Confirmacion abierto={preguntando} cancelar={() => setPreguntando(false)} confirmar={confirmar}
      titulo="¿Confirmar el día de lluvia?"
      detalle={plan ? `${plan.turnos.length - plan.sin_lugar} turnos pasan a otro día${plan.sin_lugar ? ` y ${plan.sin_lugar} se suspenden` : ""}. A cada productor le llega un WhatsApp para que confirme.` : ""} />
    <Confirmacion abierto={!!deshaciendo} cancelar={() => setDeshaciendo(null)} confirmar={deshacer}
      titulo="¿Deshacer el día de lluvia?"
      detalle="Los turnos vuelven a su día. A quien ya le llegó el aviso se le avisa que queda como estaba." />
  </>;
}

function RespuestasProductores({ sede }: { sede: string }) {
  const [vista, setVista] = useState<"reasignar" | "todas">("reasignar"); const [desde, setDesde] = useState(primeroDelMes());
  const [datos, setDatos] = useState<Respuestas | null>(null); const [error, setError] = useState(""); const [resolviendo, setResolviendo] = useState<Respuesta | null>(null);

  const leer = useCallback(() => api<Respuestas>(`turnos-bodega/confirmaciones?sede=${sede}&vista=${vista}&desde=${desde || primeroDelMes()}`)
    .then((d) => { setDatos(d); setError(""); }).catch((x) => setError(mensaje(x))), [sede, vista, desde]);
  useEffect(() => { leer(); }, [leer]);

  async function resolver() {
    const r = resolviendo; setResolviendo(null); if (!r) return;
    try { await api(`turnos-bodega/confirmaciones/${r.id}/resuelta?sede=${sede}`, { method: "POST" }); await leer(); }
    catch (x) { setError(mensaje(x)); }
  }
  const resumen = datos?.resumen ?? {};
  return <>
    {error && <ErrorVisible mensaje={error} />}
    <section className="tarjeta">
      <div className="titulo-fila">
        <Pestanas chica activa={vista} cambiar={setVista} opciones={[["reasignar", "Productores que no pueden"], ["todas", "Todas las respuestas"]] as const} />
        <label>Desde<input type="date" value={desde} max={hoy()} required onChange={(e) => setDesde(e.target.value || primeroDelMes())} /></label>
      </div>
      <div className="metricas"><article><span>Confirmaron</span><strong>{resumen.confirmado ?? 0}</strong></article><article><span>Sin respuesta</span><strong>{resumen.pendiente ?? 0}</strong></article><article><span>No pueden</span><strong>{resumen.no_puede ?? 0}</strong></article><article><span>Sin lugar</span><strong>{resumen.sin_lugar ?? 0}</strong></article></div>
      {vista === "reasignar" && <p className="ayuda">Productores que contestaron «No puedo» y turnos que no entraron en ningún día. Reasignalos desde el Calendario y marcalos como resueltos.</p>}
      {!datos ? <p className="ayuda">Leyendo…</p> : datos.confirmaciones.length === 0 ? <Vacio>{vista === "reasignar" ? "No hay productores para reasignar." : "No hay avisos en esas fechas."}</Vacio> :
        <div className="tabla-scroll"><table><thead><tr><th>Productor</th><th>Por</th><th>Qué se le pidió</th><th>Turnos</th><th>Respuesta</th><th>Aviso</th><th></th></tr></thead><tbody>
          {datos.confirmaciones.map((c) => <tr key={c.id}>
            <td><strong>{c.productor}</strong><br /><small>CUIT {c.clientecuit}</small></td>
            <td>{c.motivo_texto}</td>
            <td>{c.detalle}</td>
            <td>{c.turnos.length ? c.turnos.map((t) => <div key={t.id}>{fechaCorta(t.fecha)} · {t.camiones} {t.camiones === 1 ? "camión" : "camiones"}{t.estado === "cancelado" ? " (suspendido)" : ""}</div>) : "—"}</td>
            <td><span className={`estado ${ESTADO_CLASE[c.estado] ?? ""}`}>{c.estado_texto}</span>{c.respondido_en && <><br /><small>{celular(c.respondido_por)}, {fechaHora(c.respondido_en)}</small></>}</td>
            <td>{c.avisos === 0 ? <small>Sin celulares para avisar</small> : <small>{c.avisos_enviados}/{c.avisos} enviados</small>}</td>
            <td>{c.resuelta_en ? <small>Resuelto por {c.resuelta_por}</small> : (c.estado === "no_puede" || c.estado === "sin_lugar") ? <button onClick={() => setResolviendo(c)}>Ya lo reasigné</button> : null}</td>
          </tr>)}
        </tbody></table></div>}
    </section>
    <Confirmacion abierto={!!resolviendo} cancelar={() => setResolviendo(null)} confirmar={resolver}
      titulo="¿Ya lo reasignaste?" detalle={resolviendo ? `${resolviendo.productor} sale de la lista de productores para reasignar.` : ""} />
  </>;
}

function ParametrosLluvia({ sede }: { sede: string }) {
  const [datos, setDatos] = useState<Parametros | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [estrategia, setEstrategia] = useState<"repartir" | "siguiente_dia">("repartir"); const [dias, setDias] = useState("6");
  useEffect(() => {
    api<Parametros>("turnos-bodega/lluvia/parametros").then((d) => {
      setDatos(d); const p = d.sedes.find((s) => s.sede === sede);
      if (p) { setEstrategia(p.estrategia); setDias(String(p.dias_maximos)); }
    }).catch((x) => setError(mensaje(x)));
  }, [sede]);
  async function guardar() {
    setError(""); setAviso("");
    try { await api(`turnos-bodega/lluvia/parametros/${sede}`, { method: "PUT", body: JSON.stringify({ estrategia, dias_maximos: Number(dias) }) }); setAviso("Guardado."); }
    catch (x) { setError(mensaje(x)); }
  }
  const p = datos?.sedes.find((s) => s.sede === sede);
  return <section className="tarjeta">
    {error && <ErrorVisible mensaje={error} />}
    <div className="form-grid">
      <label>Qué hacer con los turnos de un día de lluvia<select value={estrategia} onChange={(e) => setEstrategia(e.target.value as "repartir" | "siguiente_dia")}>
        <option value="repartir">{ESTRATEGIAS.repartir}</option><option value="siguiente_dia">{ESTRATEGIAS.siguiente_dia}</option></select></label>
      <label>Buscar lugar en los próximos (días hábiles)<input type="number" min="1" max="30" value={dias} onChange={(e) => setDias(e.target.value)} /></label>
    </div>
    <p className="ayuda">«Repartir»: cada turno va al primer día que tiene lugar para él, primero la orgánica y después en el orden en que se anotaron. «Correr todo»: todos juntos al primer día con lugar para todos; si no hay, se llena cada día en orden. Lo que no entra en esos días se suspende y queda para reasignar.</p>
    <div className="acciones"><button className="primario" onClick={guardar}>Guardar</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
    {p?.actualizado_por && <p className="ayuda">Último cambio: {p.actualizado_por}, {fechaHora(p.actualizado_en)}.</p>}
  </section>;
}
