"use client";

import { FormEvent, ReactNode, useEffect, useState } from "react";
import { api, descargarArchivo } from "@/lib/api";
import { hoyLocal, rangoMesActual } from "@/lib/fechas";
import { ESTADO_ENTREVISTA, ETAPAS, type Etapa, NOMBRE_ETAPA, contarPorEtapa, cuandoEntrevista, etapasDestino, sumarDias } from "@/lib/seleccion-proceso";
import { ErrorVisible, Pestanas, Tabla, Vacio, Ventana } from "./compartidos";

type Resultado = { cumple?: boolean; requiere_revision?: boolean; puntaje: number; razones: string[] };
type Fila = Record<string, unknown> & { cv_id: string; nombre: string; etapa: Etapa; etapa_desde: string; motivo: string; por: string; origen_nombre: string; ingreso_en: string; resultado?: Resultado | null; proxima_entrevista?: { fecha: string; hora: string; estado: string } | null; evaluacion_promedio?: number | null; ingreso?: { hechos: number; total: number } | null; estado_global: string; borrado: boolean; postulo_por_link: boolean };
type Entrevistador = { nombre: string; usuario?: string; telefono?: string };
type Evaluacion = { puntajes: Record<string, number>; promedio: number | null; recomienda: boolean; comentario: string; por: string; en: string; via: string };
type Entrevista = Record<string, unknown> & { id: string; busqueda_id: string; cv_id: string; fecha: string; hora: string; lugar: string; estado: string; entrevistador: Entrevistador; nombre: string; busqueda: string; historial: Array<{ estado: string; por: string; en: string; detalle: string }>; evaluacion: Evaluacion | null };
type Aviso = { tipo: string; en: string; estado: string; detalle: string; envio?: string };
type Item = { clave: string; texto: string; enlace: string | null; hecho: boolean; por: string | null; en: string | null; nota: string };
type Ingreso = Record<string, unknown> & { cv_id: string; nombre: string; items: Item[] };
type Detalle = Fila & { historial: Array<{ anterior: string | null; etapa: string; motivo: string; por: string; en: string }>; postulacion: { nombre: string; telefono: string; correo: string; en: string; consentimiento_en: string; respuestas: Array<{ pregunta: string; respuesta: string }> } | null; telefono: string | null; dado_de_baja: boolean; no_avisar: boolean; entrevistas: Entrevista[]; ingreso: { items: Item[] } | null; avisos: Aviso[] };
type Pregunta = { id: string; texto: string; tipo: "SI_NO" | "OPCION" | "TEXTO"; opciones: string[]; obligatoria: boolean; esperadas: string[]; peso: number; excluyente: boolean };
type Link = { configurado: boolean; activo: boolean; vence: string; preguntas: Pregunta[]; ponderar: boolean; url: string | null; qr_svg: string | null; vigente?: boolean; actualizado_por?: string; actualizado_en?: string };
type Metricas = { busqueda: string; postulantes: number; contratados: number; por_origen: Array<{ nombre: string; cantidad: number }>; por_etapa: Array<{ etapa: string; nombre: string; cantidad: number }>; dias_hasta_contratar: { promedio: number | null; minimo: number | null; maximo: number | null }; dias_desde_apertura: { promedio: number | null }; entrevistas: number; evaluaciones: number };

const mensaje = (e: unknown) => e instanceof Error ? e.message : "No se pudo completar la operación.";
const fecha = (v?: string | null) => v ? new Date(v).toLocaleDateString("es-AR") : "—";
const fechaHora = (v?: string | null) => v ? new Date(v).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" }) : "—";
const TIPO_AVISO: Record<string, string> = { recibido: "Postulación recibida", entrevista: "Citación a entrevista", recordatorio: "Recordatorio", no_seleccionado: "No seleccionado", evaluacion: "Enlace de evaluación" };
const ESTADO_AVISO: Record<string, string> = { encolado: "En la cola del WhatsApp", omitido: "No se mandó", no_salio: "No salió" };
const ENVIO: Record<string, string> = { enviado: "Enviado", fallo: "Falló", pendiente: "Pendiente" };

function veredicto(r?: Resultado | null) {
  if (!r) return <span className="estado estado-neutro">Sin evaluar</span>;
  if (r.cumple) return <span className="estado">Encaja · {r.puntaje}</span>;
  if (r.requiere_revision) return <span className="estado estado-revisar">Revisar · {r.puntaje}</span>;
  return <span className="estado estado-alerta">No encaja · {r.puntaje}</span>;
}

/** Pantalla de una búsqueda: el ranking de CV y una pestaña por etapa, más link, evaluaciones, ingreso y métricas. */
export function ProcesoBusqueda({ busquedaId, ranking, abrirCv, refrescar }: { busquedaId: string; ranking: ReactNode; abrirCv: (id: string) => void; refrescar: number }) {
  const [pestana, setPestana] = useState<string>("ranking");
  const [filas, setFilas] = useState<Fila[]>([]); const [error, setError] = useState(""); const [abierto, setAbierto] = useState<string | null>(null);
  async function cargar() { try { setFilas(await api<Fila[]>(`seleccion/busquedas/${busquedaId}/proceso`)); } catch (x) { setError(mensaje(x)); } }
  useEffect(() => { void cargar(); }, [busquedaId, refrescar]);
  const cuenta = contarPorEtapa(filas);
  const opciones = [["ranking", "Ranking de CV"], ...ETAPAS.map(e => [e, `${NOMBRE_ETAPA[e]} (${cuenta[e]})`] as const), ["link", "Link y preguntas"], ["evaluaciones", "Evaluaciones"], ["ingreso", "Ingreso"], ["metricas", "Métricas"]] as const;
  return <>
    <Pestanas chica opciones={opciones as unknown as ReadonlyArray<readonly [string, string]>} activa={pestana} cambiar={setPestana} />
    {error && <ErrorVisible mensaje={error} />}
    {pestana === "ranking" && ranking}
    {(ETAPAS as readonly string[]).includes(pestana) && <EtapaTabla etapa={pestana as Etapa} filas={filas.filter(f => f.etapa === pestana)} abrir={setAbierto} />}
    {pestana === "link" && <LinkBusqueda busquedaId={busquedaId} />}
    {pestana === "evaluaciones" && <Evaluaciones busquedaId={busquedaId} />}
    {pestana === "ingreso" && <Ingresos busquedaId={busquedaId} />}
    {pestana === "metricas" && <MetricasBusqueda busquedaId={busquedaId} />}
    {abierto && <FichaProceso busquedaId={busquedaId} cvId={abierto} cerrar={() => setAbierto(null)} abrirCv={abrirCv} alCambiar={cargar} />}
  </>;
}

function EtapaTabla({ etapa, filas, abrir }: { etapa: Etapa; filas: Fila[]; abrir: (id: string) => void }) {
  const ayuda: Record<Etapa, string> = {
    NUEVO: "Se postularon por el link o los sumaste desde el ranking. Revisalos y preseleccioná o descartá.",
    PRESELECCIONADO: "Los que querés entrevistar. Abrí cada uno para citarlo: le llega el aviso por WhatsApp.",
    ENTREVISTA: "Citados a entrevista. Ves si confirmaron y la evaluación de quien entrevistó.",
    OFERTA: "A quienes les ofreciste el puesto.",
    CONTRATADO: "Ingresaron. Seguí los pasos del ingreso en la pestaña «Ingreso».",
    DESCARTADO: "No siguen en esta búsqueda, con el motivo. Si el aviso está prendido, se les avisó con un mensaje cordial.",
  };
  return <section className="tarjeta"><p className="ayuda">{ayuda[etapa]}</p>
    {filas.length ? <Tabla etiqueta={`Postulantes en ${NOMBRE_ETAPA[etapa]}`} filas={filas} alElegir={f => abrir(f.cv_id)} columnas={[
      { clave: "nombre", titulo: "Postulante", valor: f => <>{f.nombre}{f.estado_global === "NO_CONVOCAR" && <span className="estado estado-alerta"> No volver a convocar</span>}</> },
      { clave: "origen_nombre", titulo: "Llegó por" },
      { clave: "resultado", titulo: "Ranking", valor: f => veredicto(f.resultado) },
      { clave: "etapa_desde", titulo: "Desde", valor: f => fecha(f.etapa_desde) },
      ...(etapa === "ENTREVISTA" ? [{ clave: "proxima_entrevista" as const, titulo: "Entrevista", valor: (f: Fila) => f.proxima_entrevista ? `${cuandoEntrevista(f.proxima_entrevista.fecha, f.proxima_entrevista.hora)} · ${ESTADO_ENTREVISTA[f.proxima_entrevista.estado] ?? f.proxima_entrevista.estado}` : "Sin citar" }, { clave: "evaluacion_promedio" as const, titulo: "Evaluación", valor: (f: Fila) => f.evaluacion_promedio != null ? `${f.evaluacion_promedio} de 5` : "—" }] : []),
      ...(etapa === "DESCARTADO" ? [{ clave: "motivo" as const, titulo: "Motivo" }] : []),
      ...(etapa === "CONTRATADO" ? [{ clave: "ingreso" as const, titulo: "Ingreso", valor: (f: Fila) => f.ingreso ? `${f.ingreso.hechos} de ${f.ingreso.total} pasos` : "—" }] : []),
      { clave: "por", titulo: "Movido por" },
    ]} /> : <Vacio>No hay postulantes en esta etapa.</Vacio>}
  </section>;
}

function FichaProceso({ busquedaId, cvId, cerrar, abrirCv, alCambiar }: { busquedaId: string; cvId: string; cerrar: () => void; abrirCv: (id: string) => void; alCambiar: () => Promise<void> }) {
  const [d, setD] = useState<Detalle | null>(null); const [error, setError] = useState(""); const [exito, setExito] = useState("");
  const [pestana, setPestana] = useState<"resumen" | "entrevistas" | "avisos">("resumen");
  const [destino, setDestino] = useState<Etapa | "">(""); const [citar, setCitar] = useState<Entrevista | "nueva" | null>(null); const [evaluar, setEvaluar] = useState<Entrevista | null>(null);
  const base = `seleccion/busquedas/${busquedaId}/proceso/${cvId}`;
  async function cargar() { try { setD(await api<Detalle>(base)); } catch (x) { setError(mensaje(x)); } }
  useEffect(() => { void cargar(); }, [cvId]);
  async function hacer(accion: () => Promise<unknown>, ok: string) { setError(""); setExito(""); try { await accion(); setExito(ok); await cargar(); await alCambiar(); } catch (x) { setError(mensaje(x)); } }
  function mover(e: FormEvent<HTMLFormElement>) { e.preventDefault(); const f = new FormData(e.currentTarget); void hacer(() => api(`${base}/etapa`, { method: "PUT", body: JSON.stringify({ etapa: destino, motivo: String(f.get("motivo") || ""), avisar: f.get("avisar") === "on" }) }), `Pasó a ${NOMBRE_ETAPA[destino as Etapa]}.`).then(() => setDestino("")); }
  function contacto(e: FormEvent<HTMLFormElement>) { e.preventDefault(); const f = new FormData(e.currentTarget); void hacer(() => api(`${base}/contacto`, { method: "PUT", body: JSON.stringify({ telefono: String(f.get("telefono") || ""), no_avisar: f.get("no_avisar") === "on" }) }), "Contacto guardado."); }
  async function enlace(en: Entrevista, whatsapp: boolean) { setError(""); setExito(""); try { const r = await api<{ url: string; aviso: Aviso | null }>(`seleccion/entrevistas/${en.id}/enlace-evaluacion`, { method: "POST", body: JSON.stringify({ enviar_whatsapp: whatsapp }) }); await navigator.clipboard?.writeText(r.url).catch(() => undefined); setExito(whatsapp ? `Enlace enviado por WhatsApp (${ESTADO_AVISO[r.aviso?.estado ?? ""] ?? "revisá los avisos"}). También quedó copiado.` : `Enlace copiado: ${r.url}`); await cargar(); } catch (x) { setError(mensaje(x)); } }
  if (!d) return <Ventana titulo="Postulante" cerrar={cerrar} tamano="amplia">{error ? <ErrorVisible mensaje={error} /> : <Vacio>Cargando…</Vacio>}</Ventana>;
  return <Ventana titulo={`${d.nombre} · ${NOMBRE_ETAPA[d.etapa]}`} cerrar={cerrar} tamano="amplia">
    {error && <ErrorVisible mensaje={error} />}{exito && <div className="aviso-exito" role="status">{exito}</div>}
    <Pestanas chica opciones={[["resumen", "Resumen y etapa"], ["entrevistas", `Entrevistas (${d.entrevistas.length})`], ["avisos", `Avisos por WhatsApp (${d.avisos.length})`]] as const} activa={pestana} cambiar={setPestana} />
    {pestana === "resumen" && <div className="ficha-doble"><div>
      <dl className="ficha"><div><dt>Etapa</dt><dd>{NOMBRE_ETAPA[d.etapa]} desde el {fecha(d.etapa_desde)} ({d.por}){d.motivo ? ` · ${d.motivo}` : ""}</dd></div><div><dt>Llegó por</dt><dd>{d.origen_nombre ?? d.origen}</dd></div>{d.postulacion && <><div><dt>Se postuló</dt><dd>{fechaHora(d.postulacion.en)} · aceptó el uso de sus datos</dd></div>{d.postulacion.correo && <div><dt>Correo</dt><dd>{d.postulacion.correo}</dd></div>}</>}</dl>
      {d.postulacion?.respuestas.length ? <><h4>Respuestas a las preguntas</h4><ul className="razones">{d.postulacion.respuestas.map((r, i) => <li key={i}><span>{r.pregunta}</span> <strong>{r.respuesta}</strong></li>)}</ul></> : null}
      {d.resultado && <><h4>Por qué está en ese lugar del ranking</h4><ul className="razones">{(d.resultado as Resultado).razones.map((r, i) => <li key={i}>{r}</li>)}</ul></>}
      {!d.borrado && <button onClick={() => abrirCv(cvId)}>Ver el currículum</button>}
      <h4>Historial</h4><ul className="razones">{d.historial.map((h, i) => <li key={i}>{fechaHora(h.en)} · {h.anterior ? `${NOMBRE_ETAPA[h.anterior as Etapa]} → ` : ""}{NOMBRE_ETAPA[h.etapa as Etapa]}{h.motivo ? ` (${h.motivo})` : ""} · {h.por}</li>)}</ul>
    </div><div>
      <section className="tarjeta"><h3>Mover de etapa</h3><form className="form-grid" onSubmit={mover}>
        <label>Pasar a<select value={destino} onChange={e => setDestino(e.target.value as Etapa)} required><option value="">Elegí…</option>{etapasDestino(d.etapa).map(e => <option key={e} value={e}>{NOMBRE_ETAPA[e]}</option>)}</select></label>
        {destino === "DESCARTADO" && <label className="campo-ancho">Motivo (obligatorio)<input name="motivo" required minLength={5} maxLength={500} placeholder="Ej.: no tiene disponibilidad en el turno noche" /></label>}
        {destino === "DESCARTADO" && <label className="casilla campo-ancho"><input type="checkbox" name="avisar" defaultChecked /> Avisarle por WhatsApp con un mensaje cordial</label>}
        <div className="acciones campo-ancho"><button className={destino === "DESCARTADO" ? "peligro" : "primario"} disabled={!destino}>Mover</button>{(d.etapa === "NUEVO" || d.etapa === "PRESELECCIONADO") && <button type="button" onClick={() => { setPestana("entrevistas"); setCitar("nueva"); }}>Citar a entrevista</button>}</div>
      </form></section>
      <section className="tarjeta"><h3>Contacto para los avisos</h3>{d.dado_de_baja && <p className="estado estado-alerta">Pidió no recibir más mensajes (BAJA).</p>}<form className="form-grid" onSubmit={contacto}>
        <label>Celular<input name="telefono" inputMode="tel" defaultValue={d.telefono ?? ""} placeholder="Código de área y número, sin 0 ni 15" /></label>
        <label className="casilla"><input type="checkbox" name="no_avisar" defaultChecked={d.no_avisar} /> No mandarle avisos</label>
        <button>Guardar</button></form></section>
    </div></div>}
    {pestana === "entrevistas" && <section>
      <div className="titulo-fila"><h3>Entrevistas</h3>{d.etapa !== "CONTRATADO" && d.etapa !== "DESCARTADO" && <button className="primario" onClick={() => setCitar("nueva")}>Citar a entrevista</button>}</div>
      {d.entrevistas.length ? d.entrevistas.map(en => <article key={en.id} className="tarjeta">
        <div className="titulo-fila"><strong>{cuandoEntrevista(en.fecha, en.hora)} · {en.lugar}</strong><span className={`estado${en.estado === "PIDE_OTRO_HORARIO" ? " estado-revisar" : en.estado === "CANCELADA" || en.estado === "NO_ASISTIO" ? " estado-alerta" : ""}`}>{ESTADO_ENTREVISTA[en.estado] ?? en.estado}</span></div>
        <p className="ayuda">Entrevista: {en.entrevistador.nombre}{en.entrevistador.usuario ? ` (${en.entrevistador.usuario})` : ""}{en.entrevistador.telefono ? ` · ${en.entrevistador.telefono}` : ""}</p>
        {en.evaluacion ? <p><strong>Evaluación: {en.evaluacion.promedio} de 5 · {en.evaluacion.recomienda ? "Lo recomienda" : "No lo recomienda"}</strong>{en.evaluacion.comentario && ` · «${en.evaluacion.comentario}»`}</p> : <p className="ayuda">Sin evaluación todavía.</p>}
        <div className="acciones">
          {["CITADA", "CONFIRMADA", "PIDE_OTRO_HORARIO"].includes(en.estado) && <><button onClick={() => setCitar(en)}>Reprogramar</button><button onClick={() => void hacer(() => api(`seleccion/entrevistas/${en.id}/estado`, { method: "PUT", body: JSON.stringify({ estado: "REALIZADA" }) }), "Marcada como realizada.")}>Se hizo</button><button onClick={() => void hacer(() => api(`seleccion/entrevistas/${en.id}/estado`, { method: "PUT", body: JSON.stringify({ estado: "NO_ASISTIO" }) }), "Marcada: no vino.")}>No vino</button><button className="peligro" onClick={() => void hacer(() => api(`seleccion/entrevistas/${en.id}/estado`, { method: "PUT", body: JSON.stringify({ estado: "CANCELADA" }) }), "Entrevista cancelada.")}>Cancelar</button></>}
          {!en.evaluacion && <><button onClick={() => void enlace(en, false)}>Copiar enlace de evaluación</button>{en.entrevistador.telefono && <button onClick={() => void enlace(en, true)}>Mandar enlace por WhatsApp</button>}<button onClick={() => setEvaluar(en)}>Cargar evaluación acá</button></>}
        </div>
      </article>) : <Vacio>Todavía no se lo citó.</Vacio>}
    </section>}
    {pestana === "avisos" && (d.avisos.length ? <Tabla etiqueta="Avisos" filas={d.avisos as unknown as Array<Record<string, unknown> & Aviso>} columnas={[{ clave: "en", titulo: "Cuándo", valor: a => fechaHora(a.en) }, { clave: "tipo", titulo: "Aviso", valor: a => TIPO_AVISO[a.tipo] ?? a.tipo }, { clave: "estado", titulo: "Estado", valor: a => a.envio ? ENVIO[a.envio] : ESTADO_AVISO[a.estado] ?? a.estado }, { clave: "detalle", titulo: "Detalle" }]} /> : <Vacio>No se le mandó ningún aviso.</Vacio>)}
    {citar && <Citar busquedaId={busquedaId} cvId={cvId} entrevista={citar === "nueva" ? null : citar} cerrar={() => setCitar(null)} listo={async t => { setCitar(null); setExito(t); await cargar(); await alCambiar(); }} />}
    {evaluar && <EvaluarEnGestion entrevista={evaluar} cerrar={() => setEvaluar(null)} listo={async () => { setEvaluar(null); setExito("Evaluación guardada."); await cargar(); await alCambiar(); }} />}
  </Ventana>;
}

function Citar({ busquedaId, cvId, entrevista, cerrar, listo }: { busquedaId: string; cvId: string; entrevista: Entrevista | null; cerrar: () => void; listo: (texto: string) => Promise<void> }) {
  const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false);
  async function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setOcupado(true); const f = new FormData(e.currentTarget);
    const cuerpo = { cv_id: cvId, fecha: f.get("fecha"), hora: f.get("hora"), lugar: f.get("lugar"), avisar: f.get("avisar") === "on", entrevistador: { nombre: f.get("entrevistador"), usuario: f.get("usuario") || "", telefono: f.get("telefono_entrevistador") || "" } };
    try { await api(entrevista ? `seleccion/entrevistas/${entrevista.id}` : `seleccion/busquedas/${busquedaId}/entrevistas`, { method: entrevista ? "PUT" : "POST", body: JSON.stringify(cuerpo) }); await listo(entrevista ? "Entrevista reprogramada." : "Entrevista agendada."); }
    catch (x) { setError(mensaje(x)); } finally { setOcupado(false); }
  }
  return <Ventana titulo={entrevista ? "Reprogramar entrevista" : "Citar a entrevista"} cerrar={cerrar} tamano="chica">
    {error && <ErrorVisible mensaje={error} />}
    <form className="form-grid" onSubmit={enviar}>
      <label>Fecha<input name="fecha" type="date" required min={hoyLocal()} defaultValue={entrevista?.fecha ?? hoyLocal()} /></label>
      <label>Hora<input name="hora" type="time" required defaultValue={entrevista?.hora ?? "09:00"} /></label>
      <label className="campo-ancho">Lugar<input name="lugar" required minLength={3} maxLength={200} defaultValue={entrevista?.lugar ?? ""} placeholder="Ej.: Oficina de RRHH, planta Chimbas" /></label>
      <label>Quién entrevista<input name="entrevistador" required minLength={2} maxLength={120} defaultValue={entrevista?.entrevistador.nombre ?? ""} placeholder="Nombre o puesto" /></label>
      <label>Usuario de Gestión (si tiene)<input name="usuario" maxLength={120} defaultValue={entrevista?.entrevistador.usuario ?? ""} /></label>
      <label>Celular de quien entrevista (para mandarle el enlace)<input name="telefono_entrevistador" inputMode="tel" maxLength={40} placeholder="Opcional" /></label>
      <label className="casilla campo-ancho"><input type="checkbox" name="avisar" defaultChecked /> Avisarle al postulante por WhatsApp (con «Confirmo» / «Necesito otro horario»)</label>
      <div className="acciones campo-ancho"><button type="button" onClick={cerrar}>Cancelar</button><button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button></div>
    </form>
  </Ventana>;
}

/** Puntajes de 1 a 5 por criterio, comentario y si lo recomienda (lo usan Gestión y la página pública). */
export function FormularioEvaluacion({ criterios, enviar, boton = "Guardar evaluación" }: { criterios: string[]; enviar: (cuerpo: { puntajes: Record<string, number>; comentario: string; recomienda: boolean | null }) => Promise<void>; boton?: string }) {
  const [puntajes, setPuntajes] = useState<Record<string, number>>({}); const [recomienda, setRecomienda] = useState<boolean | null>(null);
  const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false);
  async function alEnviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError("");
    if (criterios.some(c => !puntajes[c])) { setError("Poné un puntaje de 1 a 5 en cada punto."); return; }
    if (recomienda === null) { setError("Indicá si lo recomendás."); return; }
    setOcupado(true);
    try { await enviar({ puntajes, comentario: String(new FormData(e.currentTarget).get("comentario") || ""), recomienda }); } catch (x) { setError(mensaje(x)); } finally { setOcupado(false); }
  }
  return <form className="form-evaluacion" onSubmit={alEnviar}>
    {error && <ErrorVisible mensaje={error} />}
    {criterios.map(c => <fieldset key={c} className="puntaje"><legend>{c}</legend><div className="acciones-inlinea">{[1, 2, 3, 4, 5].map(n => <label key={n} className="casilla"><input type="radio" name={`p-${c}`} checked={puntajes[c] === n} onChange={() => setPuntajes(p => ({ ...p, [c]: n }))} /> {n}</label>)}</div></fieldset>)}
    <p className="ayuda">1 = muy por debajo de lo que se busca · 5 = excelente.</p>
    <fieldset className="puntaje"><legend>¿Lo recomendás para el puesto?</legend><div className="acciones-inlinea"><label className="casilla"><input type="radio" name="recomienda" checked={recomienda === true} onChange={() => setRecomienda(true)} /> Sí</label><label className="casilla"><input type="radio" name="recomienda" checked={recomienda === false} onChange={() => setRecomienda(false)} /> No</label></div></fieldset>
    <label>Comentario (opcional)<textarea name="comentario" rows={3} maxLength={2000} placeholder="Lo más importante de la entrevista. Sólo lo laboral." /></label>
    <button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : boton}</button>
  </form>;
}

function EvaluarEnGestion({ entrevista, cerrar, listo }: { entrevista: Entrevista; cerrar: () => void; listo: () => Promise<void> }) {
  const [criterios, setCriterios] = useState<string[] | null>(null);
  useEffect(() => { api<{ criterios_evaluacion: string[] }>("seleccion/proceso/parametros").then(p => setCriterios(p.criterios_evaluacion)).catch(() => setCriterios([])); }, []);
  return <Ventana titulo={`Evaluación · ${entrevista.nombre}`} cerrar={cerrar} tamano="chica">
    {!criterios ? <Vacio>Cargando…</Vacio> : <FormularioEvaluacion criterios={criterios} enviar={async c => { await api(`seleccion/entrevistas/${entrevista.id}/evaluacion`, { method: "POST", body: JSON.stringify(c) }); await listo(); }} />}
  </Ventana>;
}

function LinkBusqueda({ busquedaId }: { busquedaId: string }) {
  const [link, setLink] = useState<Link | null>(null); const [preguntas, setPreguntas] = useState<Pregunta[]>([]);
  const [error, setError] = useState(""); const [exito, setExito] = useState("");
  const ruta = `seleccion/busquedas/${busquedaId}/link`;
  function tomar(l: Link) { setLink(l); setPreguntas(l.preguntas); }
  useEffect(() => { api<Link>(ruta).then(tomar).catch(x => setError(mensaje(x))); }, [busquedaId]);
  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setExito(""); const f = new FormData(e.currentTarget);
    try { tomar(await api<Link>(ruta, { method: "PUT", body: JSON.stringify({ activo: f.get("activo") === "on", vence: f.get("vence"), ponderar: f.get("ponderar") === "on", preguntas }) })); setExito("Link guardado."); } catch (x) { setError(mensaje(x)); }
  }
  async function regenerar() { if (!confirm("El link y el QR anteriores van a dejar de servir. ¿Seguir?")) return; try { tomar(await api<Link>(`${ruta}/regenerar`, { method: "POST" })); setExito("Link nuevo generado."); } catch (x) { setError(mensaje(x)); } }
  const cambiar = (i: number, p: Partial<Pregunta>) => setPreguntas(l => l.map((x, j) => j === i ? { ...x, ...p } : x));
  if (!link) return error ? <ErrorVisible mensaje={error} /> : <Vacio>Cargando…</Vacio>;
  return <section className="tarjeta">
    {error && <ErrorVisible mensaje={error} />}{exito && <div className="aviso-exito" role="status">{exito}</div>}
    <p className="ayuda">Compartí el link o imprimí el QR: cualquiera puede postularse desde el celular sin usuario, subir su CV y contestar las preguntas. Entra a la etapa «Nuevo» y, si el aviso está prendido, recibe un WhatsApp de confirmación.</p>
    {link.url && <div className="ficha-doble"><div><p><strong>{link.vigente ? "Recibe postulaciones" : "No recibe postulaciones (apagado o vencido)"}</strong></p><p className="ayuda" style={{ wordBreak: "break-all" }}>{link.url}</p><div className="acciones"><button onClick={() => { void navigator.clipboard?.writeText(link.url ?? ""); setExito("Link copiado."); }}>Copiar link</button>{link.qr_svg && <button onClick={() => { const url = URL.createObjectURL(new Blob([link.qr_svg ?? ""], { type: "image/svg+xml" })); const enlace = document.createElement("a"); enlace.href = url; enlace.download = "qr-postulacion.svg"; enlace.click(); window.setTimeout(() => URL.revokeObjectURL(url), 60_000); }}>Descargar QR para imprimir</button>}<button className="peligro" onClick={regenerar}>Generar link nuevo</button></div></div>{link.qr_svg && <img className="qr-postulacion" style={{ width: 220, height: 220 }} alt="QR de la postulación" src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(link.qr_svg)}`} />}</div>}
    <form className="form-grid" onSubmit={guardar}>
      <label className="casilla"><input type="checkbox" name="activo" defaultChecked={link.configurado ? link.activo : true} /> Recibe postulaciones</label>
      <label>Vence el<input name="vence" type="date" required min={hoyLocal()} defaultValue={link.vence} /></label>
      <label className="casilla campo-ancho"><input type="checkbox" name="ponderar" defaultChecked={link.ponderar} /> Sumar las respuestas al ranking (con la razón de cada punto)</label>
      <div className="campo-ancho"><h4>Preguntas filtro</h4>
        {preguntas.map((p, i) => <fieldset key={i} className="tarjeta form-grid"><legend>Pregunta {i + 1}</legend>
          <label className="campo-ancho">Pregunta<input value={p.texto} required minLength={3} maxLength={200} onChange={e => cambiar(i, { texto: e.target.value })} /></label>
          <label>Tipo<select value={p.tipo} onChange={e => cambiar(i, { tipo: e.target.value as Pregunta["tipo"], esperadas: [], opciones: e.target.value === "OPCION" ? ["", ""] : [] })}><option value="SI_NO">Sí / No</option><option value="OPCION">Opciones</option><option value="TEXTO">Texto corto</option></select></label>
          {p.tipo === "OPCION" && <label className="campo-ancho">Opciones (una por renglón)<textarea rows={3} value={p.opciones.join("\n")} onChange={e => cambiar(i, { opciones: e.target.value.split("\n"), esperadas: [] })} /></label>}
          {p.tipo !== "TEXTO" && <label>Respuesta que suma<select value={p.esperadas[0] ?? ""} onChange={e => cambiar(i, { esperadas: e.target.value ? [e.target.value] : [] })}><option value="">Ninguna (no pondera)</option>{(p.tipo === "SI_NO" ? ["SI", "NO"] : p.opciones.filter(o => o.trim())).map(o => <option key={o} value={o}>{o === "SI" ? "Sí" : o === "NO" ? "No" : o}</option>)}</select></label>}
          {p.tipo !== "TEXTO" && <label>Puntos<input type="number" min={1} max={5} value={p.peso} onChange={e => cambiar(i, { peso: Number(e.target.value) })} /></label>}
          {p.tipo !== "TEXTO" && <label className="casilla"><input type="checkbox" checked={p.excluyente} onChange={e => cambiar(i, { excluyente: e.target.checked })} /> Excluyente (si contesta otra cosa, «No encaja»)</label>}
          <label className="casilla"><input type="checkbox" checked={p.obligatoria} onChange={e => cambiar(i, { obligatoria: e.target.checked })} /> Obligatoria</label>
          <button type="button" className="peligro" onClick={() => setPreguntas(l => l.filter((_, j) => j !== i))}>Quitar</button>
        </fieldset>)}
        {preguntas.length < 10 && <button type="button" onClick={() => setPreguntas(l => [...l, { id: "", texto: "", tipo: "SI_NO", opciones: [], obligatoria: true, esperadas: [], peso: 1, excluyente: false }])}>Agregar pregunta</button>}
      </div>
      <div className="acciones campo-ancho"><button className="primario">Guardar link y preguntas</button></div>
    </form>
    {link.actualizado_en && <p className="ayuda">Modificado por {link.actualizado_por} el {fechaHora(link.actualizado_en)}</p>}
  </section>;
}

function Evaluaciones({ busquedaId }: { busquedaId: string }) {
  const [filas, setFilas] = useState<Array<Record<string, unknown> & Evaluacion & { nombre: string; fecha: string; entrevistador: string }> | null>(null); const [error, setError] = useState("");
  useEffect(() => { api<typeof filas>(`seleccion/busquedas/${busquedaId}/evaluaciones`).then(setFilas).catch(x => setError(mensaje(x))); }, [busquedaId]);
  if (error) return <ErrorVisible mensaje={error} />;
  if (!filas) return <Vacio>Cargando…</Vacio>;
  return <section className="tarjeta"><p className="ayuda">Todas las evaluaciones de quienes entrevistaron, juntas para comparar.</p>
    {filas.length ? <Tabla etiqueta="Evaluaciones" filas={filas} columnas={[{ clave: "nombre", titulo: "Postulante" }, { clave: "fecha", titulo: "Entrevista", valor: f => f.fecha ? cuandoEntrevista(f.fecha, "").replace(/ · $/, "") : "—" }, { clave: "entrevistador", titulo: "Evaluó" }, { clave: "promedio", titulo: "Promedio", valor: f => `${f.promedio} de 5` }, { clave: "puntajes", titulo: "Detalle", valor: f => Object.entries(f.puntajes).map(([k, v]) => `${k}: ${v}`).join(" · ") }, { clave: "recomienda", titulo: "Recomienda", valor: f => f.recomienda ? "Sí" : "No" }, { clave: "comentario", titulo: "Comentario" }]} /> : <Vacio>Todavía no hay evaluaciones.</Vacio>}
  </section>;
}

function Ingresos({ busquedaId }: { busquedaId: string }) {
  const [ingresos, setIngresos] = useState<Ingreso[] | null>(null); const [error, setError] = useState(""); const [elegido, setElegido] = useState("");
  async function cargar() { try { setIngresos(await api<Ingreso[]>(`seleccion/busquedas/${busquedaId}/ingresos`)); } catch (x) { setError(mensaje(x)); } }
  useEffect(() => { void cargar(); }, [busquedaId]);
  async function marcar(cv: string, item: Item, hecho: boolean, dni = "") { setError(""); try { await api(`seleccion/busquedas/${busquedaId}/ingresos/${cv}/${item.clave}`, { method: "PUT", body: JSON.stringify({ hecho, dni, nota: item.nota }) }); await cargar(); } catch (x) { setError(mensaje(x)); } }
  if (!ingresos) return error ? <ErrorVisible mensaje={error} /> : <Vacio>Cargando…</Vacio>;
  if (!ingresos.length) return <Vacio>Cuando pases a alguien a «Contratado» se arma acá su lista de ingreso.</Vacio>;
  const activo = ingresos.find(i => i.cv_id === elegido) ?? ingresos[0];
  return <section className="tarjeta">{error && <ErrorVisible mensaje={error} />}
    {ingresos.length > 1 && <Pestanas chica opciones={ingresos.map(i => [i.cv_id, `${i.nombre} (${i.items.filter(x => x.hecho).length}/${i.items.length})`] as const)} activa={activo.cv_id} cambiar={setElegido} />}
    <h3>Ingreso de {activo.nombre}</h3>
    <ul className="lista-ingreso">{activo.items.map(item => <li key={item.clave} className="titulo-fila">
      <label className="casilla"><input type="checkbox" checked={item.hecho} onChange={e => void marcar(activo.cv_id, item, e.target.checked)} /> <span><strong>{item.texto}</strong>{item.hecho && <small> · {item.nota ? `${item.nota} · ` : ""}{item.por} el {fecha(item.en)}</small>}</span></label>
      <span className="acciones-inlinea">{item.clave.includes("nexus") && !item.hecho && <form onSubmit={e => { e.preventDefault(); void marcar(activo.cv_id, item, true, String(new FormData(e.currentTarget).get("dni") || "")); }}><input name="dni" inputMode="numeric" placeholder="DNI para buscar en Nexus" maxLength={12} /> <button>Verificar</button></form>}{item.enlace && <a className="enlace" href={item.enlace}>Ir a la pantalla</a>}</span>
    </li>)}</ul>
    <p className="ayuda">Cada paso se hace en su pantalla de siempre; acá queda quién lo marcó y cuándo. «Alta en Nexus» se puede verificar con el DNI contra el último Excel de Nexus cargado.</p>
  </section>;
}

function MetricasBusqueda({ busquedaId }: { busquedaId: string }) {
  const [m, setM] = useState<Metricas | null>(null); const [error, setError] = useState("");
  useEffect(() => { api<Metricas>(`seleccion/busquedas/${busquedaId}/metricas`).then(setM).catch(x => setError(mensaje(x))); }, [busquedaId]);
  if (error) return <ErrorVisible mensaje={error} />;
  if (!m) return <Vacio>Cargando…</Vacio>;
  const dias = (v: number | null) => v == null ? "—" : `${v} días`;
  return <section className="tarjeta">
    <div className="titulo-fila"><h3>{m.postulantes} postulantes · {m.contratados} contratados</h3><button onClick={() => void descargarArchivo(`seleccion/busquedas/${busquedaId}/metricas/excel`, "metricas-busqueda.xlsx").catch(x => setError(mensaje(x)))}>Descargar Excel</button></div>
    <div className="ficha-doble">
      <Tabla etiqueta="Por origen" filas={m.por_origen as unknown as Array<Record<string, unknown> & { nombre: string; cantidad: number }>} columnas={[{ clave: "nombre", titulo: "Llegó por" }, { clave: "cantidad", titulo: "Postulantes" }]} />
      <Tabla etiqueta="Por etapa" filas={m.por_etapa as unknown as Array<Record<string, unknown> & { nombre: string; cantidad: number }>} columnas={[{ clave: "nombre", titulo: "Etapa" }, { clave: "cantidad", titulo: "Postulantes" }]} />
    </div>
    <dl className="ficha"><div><dt>Días hasta contratar (desde que entró al proceso)</dt><dd>{dias(m.dias_hasta_contratar.promedio)} en promedio · mín. {dias(m.dias_hasta_contratar.minimo)} · máx. {dias(m.dias_hasta_contratar.maximo)}</dd></div><div><dt>Días desde que se abrió la búsqueda</dt><dd>{dias(m.dias_desde_apertura.promedio)}</dd></div><div><dt>Entrevistas y evaluaciones</dt><dd>{m.entrevistas} entrevistas · {m.evaluaciones} evaluaciones</dd></div></dl>
  </section>;
}

/** Agenda de entrevistas de todas las búsquedas: hoy, próximas y anteriores. */
export function AgendaEntrevistas() {
  const [pestana, setPestana] = useState<"hoy" | "proximas" | "anteriores">("hoy");
  const [filas, setFilas] = useState<Entrevista[]>([]); const [error, setError] = useState("");
  const [desde, setDesde] = useState(() => rangoMesActual().desde); const [hasta, setHasta] = useState(() => rangoMesActual().hasta);
  useEffect(() => {
    const hoy = hoyLocal();
    const [d, h] = pestana === "hoy" ? [hoy, hoy] : pestana === "proximas" ? [sumarDias(hoy, 1), sumarDias(hoy, 60)] : [desde, hasta];
    if (!d || !h || d > h) return;
    api<Entrevista[]>(`seleccion/entrevistas?desde=${d}&hasta=${h}`).then(setFilas).catch(x => setError(mensaje(x)));
  }, [pestana, desde, hasta]);
  return <section className="tarjeta"><h2>Agenda de entrevistas</h2>
    <Pestanas chica opciones={[["hoy", "Hoy"], ["proximas", "Próximas"], ["anteriores", "Por fechas"]] as const} activa={pestana} cambiar={setPestana} />
    {pestana === "anteriores" && <div className="form-linea"><label>Desde<input type="date" value={desde} max={hasta} onChange={e => setDesde(e.target.value || rangoMesActual().desde)} /></label><label>Hasta<input type="date" value={hasta} min={desde} onChange={e => setHasta(e.target.value || rangoMesActual().hasta)} /></label></div>}
    {error && <ErrorVisible mensaje={error} />}
    {filas.length ? <Tabla etiqueta="Entrevistas" filas={filas} columnas={[{ clave: "fecha", titulo: "Cuándo", valor: e => cuandoEntrevista(e.fecha, e.hora) }, { clave: "nombre", titulo: "Postulante" }, { clave: "busqueda", titulo: "Búsqueda" }, { clave: "lugar", titulo: "Lugar" }, { clave: "entrevistador", titulo: "Entrevista", valor: e => e.entrevistador.nombre }, { clave: "estado", titulo: "Estado", valor: e => <span className={`estado${e.estado === "PIDE_OTRO_HORARIO" ? " estado-revisar" : ""}`}>{ESTADO_ENTREVISTA[e.estado] ?? e.estado}</span> }, { clave: "evaluacion", titulo: "Evaluación", valor: e => e.evaluacion ? `${e.evaluacion.promedio} de 5` : "—" }]} /> : <Vacio>No hay entrevistas {pestana === "hoy" ? "hoy" : pestana === "proximas" ? "en los próximos 60 días" : "en esas fechas"}.</Vacio>}
    <p className="ayuda">Para citar o reprogramar, abrí la búsqueda y el postulante. Los que piden otro horario aparecen marcados.</p>
  </section>;
}

type ParametrosProceso = { avisos: Record<string, { activo: boolean; texto: string }>; hora_recordatorio: number; criterios_evaluacion: string[]; dias_enlace_evaluacion: number; items_ingreso: string[]; consentimiento: string; retencion_activa: boolean; retencion_meses: number; dias_vigencia_link: number; max_mb_postulacion: number; actualizado_por: string | null; actualizado_en: string | null };
type Retencion = { activa: boolean; meses: number; candidatos: number; corte: string; borrados_total: number; ejecuciones: Array<{ en: string; por: string; automatica: boolean; borrados: number; meses: number }> };
const NOMBRE_AVISO: Record<string, string> = { recibido: "Postulación recibida", entrevista: "Citación a entrevista", recordatorio: "Recordatorio el día anterior", no_seleccionado: "No seleccionado" };
const CAMPOS_PARAMETROS = ["avisos", "hora_recordatorio", "criterios_evaluacion", "dias_enlace_evaluacion", "items_ingreso", "consentimiento", "retencion_activa", "retencion_meses", "dias_vigencia_link", "max_mb_postulacion"] as const;
const lineas = (texto: FormDataEntryValue | null) => String(texto ?? "").split("\n").map(l => l.trim()).filter(Boolean);
const diaCorto = (iso: string) => { const [a, m, d] = iso.split("-"); return `${d}/${m}/${a}`; };

/** Parámetros → Selección: avisos por WhatsApp, entrevistas y evaluación, ingreso, postulación y retención de CV. */
export function ParametrosSeleccion() {
  const [p, setP] = useState<ParametrosProceso | null>(null); const [r, setR] = useState<Retencion | null>(null);
  const [pestana, setPestana] = useState<"avisos" | "entrevistas" | "ingreso" | "privacidad">("avisos");
  const [error, setError] = useState(""); const [exito, setExito] = useState(""); const [ocupado, setOcupado] = useState(false);
  async function cargar() { try { const [a, b] = await Promise.all([api<ParametrosProceso>("seleccion/proceso/parametros"), api<Retencion>("seleccion/proceso/retencion")]); setP(a); setR(b); } catch (x) { setError(mensaje(x)); } }
  useEffect(() => { void cargar(); }, []);
  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!p) return; const f = new FormData(e.currentTarget); setError(""); setExito(""); setOcupado(true);
    const cuerpo = Object.fromEntries(CAMPOS_PARAMETROS.map(k => [k, p[k]])) as Pick<ParametrosProceso, (typeof CAMPOS_PARAMETROS)[number]>;
    cuerpo.avisos = { ...p.avisos };
    if (pestana === "avisos") { for (const t of Object.keys(NOMBRE_AVISO)) cuerpo.avisos[t] = { activo: f.get(`activo-${t}`) === "on", texto: String(f.get(`texto-${t}`) ?? "") }; cuerpo.hora_recordatorio = Number(f.get("hora")); }
    if (pestana === "entrevistas") { cuerpo.criterios_evaluacion = lineas(f.get("criterios")); cuerpo.dias_enlace_evaluacion = Number(f.get("dias_enlace")); }
    if (pestana === "ingreso") cuerpo.items_ingreso = lineas(f.get("items"));
    if (pestana === "privacidad") { cuerpo.consentimiento = String(f.get("consentimiento") ?? ""); cuerpo.retencion_activa = f.get("retencion_activa") === "on"; cuerpo.retencion_meses = Number(f.get("meses")); cuerpo.dias_vigencia_link = Number(f.get("dias_link")); cuerpo.max_mb_postulacion = Number(f.get("max_mb")); }
    try { await api("seleccion/proceso/parametros", { method: "PUT", body: JSON.stringify(cuerpo) }); setExito("Parámetros guardados."); await cargar(); } catch (x) { setError(mensaje(x)); }
    setOcupado(false);
  }
  async function ejecutar() { if (!r || !confirm(`Se van a borrar ${r.candidatos} currículums y sus datos personales. No se puede deshacer. ¿Seguir?`)) return; setError(""); setExito(""); try { const x = await api<{ borrados: number }>("seleccion/proceso/retencion/ejecutar", { method: "POST" }); setExito(`Se borraron ${x.borrados} currículums.`); await cargar(); } catch (x) { setError(mensaje(x)); } }
  if (!p || !r) return error ? <ErrorVisible mensaje={error} /> : <p className="ayuda">Cargando…</p>;
  return <section className="tarjeta"><h2>Selección de personal</h2>
    {error && <ErrorVisible mensaje={error} />}{exito && <p className="aviso-exito">{exito}</p>}
    <Pestanas chica opciones={[["avisos", "Avisos por WhatsApp"], ["entrevistas", "Entrevistas y evaluación"], ["ingreso", "Ingreso"], ["privacidad", "Postulación y privacidad"]] as const} activa={pestana} cambiar={setPestana} />
    <form key={pestana} className="form-grid" onSubmit={guardar}>
      {pestana === "avisos" && <>
        <p className="ayuda campo-ancho">Cada aviso se puede apagar. Mientras Meta no apruebe las plantillas, sale este texto (sólo llega si la persona escribió en las últimas 24 horas). Podés usar {"{nombre}"}, {"{busqueda}"}, {"{fecha}"}, {"{hora}"} y {"{lugar}"}. Nunca se le escribe a quien respondió BAJA.</p>
        {Object.entries(NOMBRE_AVISO).map(([t, nombre]) => <fieldset key={t} className="campo-ancho"><legend>{nombre}</legend><label className="casilla"><input type="checkbox" name={`activo-${t}`} defaultChecked={p.avisos[t]?.activo} /> Prendido</label><label>Texto<textarea name={`texto-${t}`} rows={3} required minLength={10} maxLength={1000} defaultValue={p.avisos[t]?.texto} /></label></fieldset>)}
        <label>Hora del recordatorio (el día anterior)<input name="hora" type="number" min={0} max={23} required defaultValue={p.hora_recordatorio} /></label>
      </>}
      {pestana === "entrevistas" && <>
        <label className="campo-ancho">Puntos que evalúa quien entrevista (uno por renglón, de 1 a 5 cada uno)<textarea name="criterios" rows={6} required defaultValue={p.criterios_evaluacion.join("\n")} /></label>
        <label>Días que dura el enlace de evaluación<input name="dias_enlace" type="number" min={1} max={60} required defaultValue={p.dias_enlace_evaluacion} /></label>
      </>}
      {pestana === "ingreso" && <label className="campo-ancho">Pasos del ingreso al contratar (uno por renglón)<textarea name="items" rows={6} required defaultValue={p.items_ingreso.join("\n")} /></label>}
      {pestana === "privacidad" && <>
        <label className="campo-ancho">Texto del consentimiento (lo acepta quien se postula)<textarea name="consentimiento" rows={4} required minLength={30} maxLength={2000} defaultValue={p.consentimiento} /></label>
        <label>Días que dura un link nuevo<input name="dias_link" type="number" min={1} max={365} required defaultValue={p.dias_vigencia_link} /></label>
        <label>Tamaño máximo del CV (MB)<input name="max_mb" type="number" min={1} max={10} required defaultValue={p.max_mb_postulacion} /></label>
        <label className="casilla"><input type="checkbox" name="retencion_activa" defaultChecked={p.retencion_activa} /> Borrar solos los CV viejos (todas las noches)</label>
        <label>Meses que se guarda el CV de quien no fue contratado<input name="meses" type="number" min={1} max={120} required defaultValue={p.retencion_meses} /></label>
      </>}
      <div className="acciones campo-ancho"><button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button></div>
    </form>
    {pestana === "privacidad" && <div className="tarjeta"><h3>Retención de CV</h3>
      <p className="ayuda">Hoy se borrarían <strong>{r.candidatos}</strong> currículums: los de quienes no fueron contratados y no tuvieron movimiento desde el {diaCorto(r.corte)}. Se borran el archivo, lo leído y los datos de contacto; quedan sólo las etapas sin datos personales, para las métricas. {r.activa ? "Se hace solo todas las noches." : "El borrado automático está apagado."} Total borrado hasta hoy: {r.borrados_total}.</p>
      <button className="peligro" disabled={!r.candidatos} onClick={ejecutar}>Borrar ahora</button>
      {r.ejecuciones.length > 0 && <ul className="razones">{r.ejecuciones.map((x, i) => <li key={i}>{fechaHora(x.en)} · {x.borrados} borrados · {x.automatica ? "automático" : x.por} · {x.meses} meses</li>)}</ul>}
    </div>}
    {p.actualizado_en && <p className="ayuda">Modificado por {p.actualizado_por} el {fechaHora(p.actualizado_en)}</p>}
  </section>;
}
