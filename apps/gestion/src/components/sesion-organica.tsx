"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Confirmacion, ErrorVisible, Pestanas } from "./compartidos";

export type EstadoOrganica = {
  recibe: boolean; abierta: boolean; origen: "manual" | "franja" | null; desde: string | null; hasta: string | null;
  abierta_por: string | null; abierta_desde: "guardia" | "bascula" | null; prioridad: boolean;
  quien_abre: QuienAbre; modo_franjas: Modo; cosecha_cerrada?: boolean; cosecha_cerrada_en?: string | null;
};
type QuienAbre = "guardia" | "bascula" | "ambos";
type Modo = "manual" | "fijas";
type Franja = { dia: number; desde: string; hasta: string };
type Parametros = { recibe_organica: boolean; quien_abre: QuienAbre; modo_franjas: Modo; inicio_cosecha: string | null; dias_prioridad: number; actualizado_por: string | null; actualizado_en: string | null };
type Sesion = { abierta_en: string; abierta_por: string; abierta_desde: string; cerrada_en: string | null; cerrada_por: string | null; cerrada_desde: string | null };
type Cierre = { id: number; temporada: number; cerrada_en: string; cerrada_por: string; cerrada_desde: string; reabierta_en: string | null; reabierta_por: string | null; turnos: number; ofertas: number };
type Sede = { sede: string; nombre: string; parametros: Parametros; franjas: Franja[]; estado: EstadoOrganica | null; sesiones: Sesion[]; cierres: Cierre[] };
type Afectados = { turnos: number; ofertas: number; productores: number; cerrada: boolean };

const DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"];
const QUIEN: Record<QuienAbre, string> = { guardia: "La guardia", bascula: "Báscula", ambos: "La guardia o Báscula" };
const DESDE: Record<string, string> = { guardia: "guardia", bascula: "Báscula", parametro: "cambio de parámetros", cierre_cosecha: "cierre de la cosecha orgánica", bodega: "la bodega" };
const fechaLarga = (v: string | null | undefined) => v ? new Date(v).toLocaleDateString("es-AR", { day: "2-digit", month: "2-digit", year: "numeric" }) : "";

function detalleCierre(a: Afectados | null) {
  if (!a) return "Leyendo qué pasa a convencional…";
  const partes = [`${a.turnos} ${a.turnos === 1 ? "turno orgánico" : "turnos orgánicos"}`, `${a.ofertas} ${a.ofertas === 1 ? "oferta orgánica" : "ofertas orgánicas"}`];
  return `Pasan a convencional ${partes.join(" y ")} de ${a.productores} ${a.productores === 1 ? "productor" : "productores"}, y a cada uno le llega un WhatsApp para que confirme. No se abre más la sesión orgánica hasta que la bodega la reabra.`;
}

/** Botón «Cerrar cosecha orgánica» con la pregunta (cuántos turnos y ofertas pasan a convencional). */
export function CerrarCosecha({ sede, hecho }: { sede: string; hecho: () => void }) {
  const [afectados, setAfectados] = useState<Afectados | null>(null); const [preguntando, setPreguntando] = useState(false);
  const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false);
  async function preguntar() {
    setError(""); setAfectados(null); setPreguntando(true);
    try { setAfectados(await api<Afectados>(`fila-organica/${sede}/cosecha`)); } catch (x) { setPreguntando(false); setError(x instanceof Error ? x.message : "No se pudo leer."); }
  }
  async function cerrar() {
    setPreguntando(false); setOcupado(true); setError("");
    try { await api(`fila-organica/${sede}/cosecha/cerrar`, { method: "POST" }); hecho(); }
    catch (x) { setError(x instanceof Error ? x.message : "No se pudo cerrar la cosecha orgánica."); }
    setOcupado(false);
  }
  return <>
    <button className="peligro" disabled={ocupado} onClick={preguntar}>Cerrar cosecha orgánica</button>
    {error && <ErrorVisible mensaje={error} />}
    <Confirmacion abierto={preguntando && !!afectados} cancelar={() => setPreguntando(false)} confirmar={cerrar}
      titulo="¿Cerrar la cosecha orgánica de la temporada?" detalle={detalleCierre(afectados)} />
  </>;
}

const hora = (v: string | null) => v ? new Date(v).toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }) : "";
const fechaHora = (v: string | null) => v ? new Date(v).toLocaleString("es-AR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }) : "";

/** Aviso de la sesión de una bodega en el tablero de la fila; Báscula la abre y la cierra desde acá. */
export function ControlOrganica({ sede, estado, puedeOperar, cambio }: { sede: string; estado: EstadoOrganica | null | undefined; puedeOperar: boolean; cambio: () => void }) {
  const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false); const [preguntando, setPreguntando] = useState(false);
  if (estado?.cosecha_cerrada) return <div className="sesion-organica" role="status"><strong>Cosecha orgánica cerrada</strong>
    <span>Desde el {fechaLarga(estado.cosecha_cerrada_en)} toda la uva se recibe como convencional. La reabre la bodega desde Turnos de cosecha.</span></div>;
  if (!estado?.recibe) return null;
  const opera = puedeOperar && estado.modo_franjas === "manual" && estado.quien_abre !== "guardia";
  const cierraCosecha = puedeOperar && estado.quien_abre !== "guardia";
  async function cambiar() {
    const abrir = !estado!.abierta;
    setPreguntando(false); setOcupado(true); setError("");
    try { await api(`fila-organica/${sede}/${abrir ? "abrir" : "cerrar"}`, { method: "POST" }); cambio(); }
    catch (x) { setError(x instanceof Error ? x.message : "No se pudo cambiar la sesión."); }
    setOcupado(false);
  }
  return <div className={`sesion-organica${estado.abierta ? " abierta" : ""}`} role="status">
    <strong>{estado.abierta ? "Sesión orgánica abierta" : "Sesión convencional"}</strong>
    <span>{estado.abierta
      ? `Desde las ${hora(estado.desde)}${estado.hasta ? ` hasta las ${hora(estado.hasta)}` : ""}${estado.abierta_desde ? ` · la abrió ${DESDE[estado.abierta_desde]}` : ""}. Sólo entra uva orgánica certificada.`
      : "La uva orgánica que entre ahora se recibe como convencional."}</span>
    {estado.prioridad && <span>Primeros días de cosecha: la orgánica va primero en la fila.</span>}
    {estado.modo_franjas === "fijas" && <span className="ayuda">Sigue las franjas horarias fijas.</span>}
    {opera && <button className={estado.abierta ? "peligro" : "primario"} disabled={ocupado} onClick={() => setPreguntando(true)}>{estado.abierta ? "Cerrar sesión orgánica" : "Abrir sesión orgánica"}</button>}
    {!opera && estado.modo_franjas === "manual" && <span className="ayuda">La abre y la cierra {QUIEN[estado.quien_abre].toLowerCase()}.</span>}
    {cierraCosecha && <CerrarCosecha sede={sede} hecho={cambio} />}
    {error && <ErrorVisible mensaje={error} />}
    <Confirmacion abierto={preguntando} cancelar={() => setPreguntando(false)} confirmar={cambiar}
      titulo={estado.abierta ? "¿Cerrar la sesión orgánica?" : "¿Abrir la sesión orgánica?"}
      detalle={estado.abierta ? "Vuelve a entrar uva convencional." : "Mientras esté abierta no se llama ni pasa a báscula uva convencional."} />
  </div>;
}

/** Parámetros de la sesión orgánica de cada bodega (pestaña de Turnos de cosecha). */
export function ConfigOrganica() {
  const [sedes, setSedes] = useState<Sede[] | null>(null); const [error, setError] = useState(""); const [sede, setSede] = useState("chimbas");
  const leer = useCallback(() => api<{ sedes: Sede[] }>("fila-organica").then((d) => { setSedes(d.sedes); setError(""); })
    .catch((x) => setError(x instanceof Error ? x.message : "No se pudo leer la configuración.")), []);
  useEffect(() => { leer(); }, [leer]);
  if (error && !sedes) return <ErrorVisible mensaje={error} />;
  if (!sedes) return <section className="tarjeta"><p className="ayuda">Leyendo la configuración…</p></section>;
  const elegida = sedes.find((s) => s.sede === sede) ?? sedes[0];
  return <div className="config-organica">
    <Pestanas chica activa={elegida.sede} cambiar={setSede} opciones={sedes.map((s) => [s.sede, s.nombre] as const)} />
    <ConfigSede key={elegida.sede} sede={elegida} guardado={leer} />
  </div>;
}

function ConfigSede({ sede, guardado }: { sede: Sede; guardado: () => void }) {
  const p = sede.parametros;
  const [recibe, setRecibe] = useState(p.recibe_organica); const [quien, setQuien] = useState<QuienAbre>(p.quien_abre);
  const [modo, setModo] = useState<Modo>(p.modo_franjas); const [inicio, setInicio] = useState(p.inicio_cosecha ?? "");
  const [dias, setDias] = useState(String(p.dias_prioridad));
  const [franjas, setFranjas] = useState<Franja[]>(sede.franjas.map((f) => ({ ...f, desde: f.desde.slice(0, 5), hasta: f.hasta.slice(0, 5) })));
  const [mensaje, setMensaje] = useState(""); const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false);

  function cambiarFranja(i: number, cambio: Partial<Franja>) { setFranjas((fs) => fs.map((f, j) => j === i ? { ...f, ...cambio } : f)); }
  async function guardar() {
    setOcupado(true); setError(""); setMensaje("");
    try {
      await api(`fila-organica/${sede.sede}`, { method: "PUT", body: JSON.stringify({
        recibe_organica: recibe, quien_abre: quien, modo_franjas: modo, inicio_cosecha: inicio || null,
        dias_prioridad: Number(dias), franjas: modo === "fijas" ? franjas : [],
      }) });
      setMensaje("Guardado."); guardado();
    } catch (x) { setError(x instanceof Error ? x.message : "No se pudo guardar."); }
    setOcupado(false);
  }
  return <article className="tarjeta">
    <header className="titulo-fila"><h2>{sede.nombre}</h2>{sede.estado?.recibe && <span className={`estado-camion ${sede.estado.abierta ? "estado-llamado" : ""}`}>{sede.estado.abierta ? "Sesión orgánica abierta" : "Sesión convencional"}</span>}</header>
    <label className="casilla"><input type="checkbox" checked={recibe} onChange={(e) => setRecibe(e.target.checked)} /> Esta bodega recibe uva orgánica</label>
    {recibe && <div className="campos-organica">
      <label>Quién abre y cierra la sesión orgánica<select value={quien} onChange={(e) => setQuien(e.target.value as QuienAbre)}>
        <option value="ambos">La guardia o Báscula</option><option value="guardia">Sólo la guardia</option><option value="bascula">Sólo Báscula</option></select></label>
      <label>Franjas horarias<select value={modo} onChange={(e) => setModo(e.target.value as Modo)}>
        <option value="manual">Se abren y cierran en el momento</option><option value="fijas">Fijas por día de la semana</option></select></label>
      {modo === "fijas" && <fieldset className="franjas"><legend>Horarios de sesión orgánica</legend>
        {franjas.length === 0 && <p className="ayuda">Sin franjas: la sesión orgánica no se abre nunca.</p>}
        {franjas.map((f, i) => <div key={i} className="franja-organica">
          <select aria-label="Día" value={f.dia} onChange={(e) => cambiarFranja(i, { dia: Number(e.target.value) })}>{DIAS.map((d, j) => <option key={d} value={j + 1}>{d}</option>)}</select>
          <input aria-label="Desde" type="time" value={f.desde} onChange={(e) => cambiarFranja(i, { desde: e.target.value })} />
          <input aria-label="Hasta" type="time" value={f.hasta} onChange={(e) => cambiarFranja(i, { hasta: e.target.value })} />
          <button type="button" aria-label="Quitar franja" title="Quitar franja" onClick={() => setFranjas((fs) => fs.filter((_, j) => j !== i))}>✕</button>
        </div>)}
        <button type="button" onClick={() => setFranjas((fs) => [...fs, { dia: Math.min((fs.at(-1)?.dia ?? 0) + 1, 7), desde: fs.at(-1)?.desde ?? "08:00", hasta: fs.at(-1)?.hasta ?? "13:00" }])}>Agregar franja</button>
      </fieldset>}
      <label>Primer día de cosecha<input type="date" value={inicio} onChange={(e) => setInicio(e.target.value)} /></label>
      <label>Días en que la orgánica va primero en la fila<input type="number" min="0" max="120" value={dias} onChange={(e) => setDias(e.target.value)} /></label>
    </div>}
    {error && <ErrorVisible mensaje={error} />}
    <div className="acciones"><button className="primario" disabled={ocupado} onClick={guardar}>Guardar</button>{mensaje && <span className="ayuda">{mensaje}</span>}</div>
    {p.actualizado_por && <p className="ayuda">Último cambio: {p.actualizado_por}, {fechaHora(p.actualizado_en)}.</p>}
    <CosechaOrganica sede={sede} cambio={guardado} />
    {sede.sesiones.length > 0 && <details><summary>Últimas sesiones</summary><ul className="lista-simple">{sede.sesiones.map((x) =>
      <li key={x.abierta_en}>{fechaHora(x.abierta_en)} abrió {DESDE[x.abierta_desde] ?? x.abierta_desde} ({x.abierta_por}){x.cerrada_en ? ` · cerró ${DESDE[x.cerrada_desde ?? ""] ?? x.cerrada_desde} a las ${hora(x.cerrada_en)}` : " · sigue abierta"}</li>)}</ul></details>}
  </article>;
}

/** Cierre de la cosecha orgánica de la temporada en una bodega: cerrar o reabrir (sólo la bodega reabre). */
function CosechaOrganica({ sede, cambio }: { sede: Sede; cambio: () => void }) {
  const [reabriendo, setReabriendo] = useState(false); const [error, setError] = useState("");
  const vigente = sede.cierres.find((c) => !c.reabierta_en);
  if (!sede.parametros.recibe_organica && !vigente) return null;
  async function reabrir() {
    setReabriendo(false); setError("");
    try { await api(`fila-organica/${sede.sede}/cosecha/reabrir`, { method: "POST" }); cambio(); }
    catch (x) { setError(x instanceof Error ? x.message : "No se pudo reabrir."); }
  }
  return <fieldset className="franjas"><legend>Cosecha orgánica de la temporada</legend>
    {vigente ? <>
      <p><strong>Cerrada</strong> el {fechaLarga(vigente.cerrada_en)} por {vigente.cerrada_por} ({DESDE[vigente.cerrada_desde] ?? vigente.cerrada_desde}). Pasaron a convencional {vigente.turnos} turnos y {vigente.ofertas} ofertas. Lo nuevo de esta bodega entra como convencional.</p>
      <button onClick={() => setReabriendo(true)}>Reabrir cosecha orgánica</button>
    </> : <>
      <p className="ayuda">Al terminar la orgánica, cerrala: los turnos y ofertas orgánicos que quedan pasan a convencional y se le avisa a cada productor para que confirme. Se puede reabrir.</p>
      <CerrarCosecha sede={sede.sede} hecho={cambio} />
    </>}
    {error && <ErrorVisible mensaje={error} />}
    {sede.cierres.some((c) => c.reabierta_en) && <details><summary>Cierres anteriores</summary><ul className="lista-simple">{sede.cierres.filter((c) => c.reabierta_en).map((c) =>
      <li key={c.id}>Cerrada el {fechaLarga(c.cerrada_en)} por {c.cerrada_por} · reabierta el {fechaLarga(c.reabierta_en)} por {c.reabierta_por}</li>)}</ul></details>}
    <Confirmacion abierto={reabriendo} cancelar={() => setReabriendo(false)} confirmar={reabrir}
      titulo="¿Reabrir la cosecha orgánica?"
      detalle="Vuelven a orgánico los turnos y ofertas que pasaron a convencional con el cierre (si no se descargaron y el certificado sigue vigente). Las respuestas que faltan se anulan." />
  </fieldset>;
}
