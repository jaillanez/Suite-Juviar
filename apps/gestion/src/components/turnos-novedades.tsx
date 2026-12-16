"use client";

// Cambios de turno, banco de horas y permisos excepcionales (pestañas de Turnos) y sus parámetros.
import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, descargarArchivo } from "@/lib/api";
import { hoyLocal, rangoMesActual } from "@/lib/fechas";
import { ErrorVisible, FormularioVentana, Pestanas, Tabla, Vacio } from "./compartidos";
import { PropuestasCapacitacion } from "./banco-propuestas";

type Parametros = { tope_cambios_mes: number; vencimiento_horas_dias: number | null; motivos_permiso: string[]; origenes_credito: string[]; permiso_con_goce_por_defecto: boolean; actualizado_por: string | null; actualizado_en: string | null };
type Persona = { legajo: string; nombre: string; sector: string; empresa: string; turno_desde: string | null; turno_hasta: string | null; cambios_del_mes: number; tope_cambios_mes: number };
type Cambio = Record<string, unknown> & { id: string; legajo: string; nombre: string; sector: string; empresa: string; fecha: string; desde_original: string; hasta_original: string; desde_nuevo: string; hasta_nuevo: string; companero_legajo: string | null; companero_nombre: string | null; motivo: string; pedido_por: string; estado: string; excepcion_motivo: string | null; resuelto_por: string | null; motivo_resolucion: string | null; reflejo: string | null };
type Saldo = Record<string, unknown> & { legajo: string; nombre: string; sector: string; empresa: string; acreditadas: number; devueltas: number; vencidas: number; saldo: number; proximo_vencimiento: string | null };
type Movimiento = Record<string, unknown> & { id: string; tipo: "CREDITO" | "DEBITO"; fecha: string; horas: number; origen: string | null; forma: string | null; detalle: string; autorizado_por: string; registrado_por: string; vence_el: string | null; anulado: boolean; motivo_anulacion: string | null };
type Permiso = Record<string, unknown> & { id: string; legajo: string; nombre: string; sector: string; empresa: string; fecha: string; desde: string; hasta: string; horas: number; motivo: string; detalle: string; autorizado_por: string; con_goce: boolean; anulado: boolean; motivo_anulacion: string | null };

const ESTADOS: Record<string, string> = { PEDIDO: "Pedido", APROBADO: "Aprobado", RECHAZADO: "Rechazado", ANULADO: "Anulado" };
const FORMAS: Record<string, string> = { DIA_FRANCO: "Día de franco compensatorio", HORAS: "Horas" };
const hora = (valor: string | null | undefined) => (valor ?? "").slice(0, 5);
const horas = (valor: number) => `${String(valor).replace(".", ",")} h`;
const dia = (valor: string | null | undefined) => valor ? valor.slice(0, 10).split("-").reverse().join("/") : "—";
const texto = (x: unknown) => x instanceof Error ? x.message : "No se pudo completar la operación.";
const consulta = (datos: Record<string, string | null | undefined>) => new URLSearchParams(Object.entries(datos).filter((p): p is [string, string] => Boolean(p[1]))).toString();

function useParametros() {
  const [parametros, setParametros] = useState<Parametros | null>(null);
  useEffect(() => { api<Parametros>("turnos/parametros-novedades").then(setParametros).catch(() => setParametros(null)); }, []);
  return parametros;
}

/** Legajo con búsqueda al salir del campo: muestra nombre, sector y empresa del legajo. */
function CampoLegajo({ etiqueta = "Legajo", nombre = "legajo", fecha, requerido = true, alEncontrar }: { etiqueta?: string; nombre?: string; fecha?: string; requerido?: boolean; alEncontrar?: (p: Persona | null) => void }) {
  const [persona, setPersona] = useState<Persona | null>(null); const [aviso, setAviso] = useState("");
  const [valor, setValor] = useState("");
  const buscar = useCallback(async (legajo: string) => {
    setAviso(""); if (!legajo.trim()) { setPersona(null); alEncontrar?.(null); return; }
    try { const p = await api<Persona>(`turnos/personas/${encodeURIComponent(legajo.trim())}${fecha ? `?fecha=${fecha}` : ""}`); setPersona(p); alEncontrar?.(p); }
    catch (x) { setPersona(null); alEncontrar?.(null); setAviso(texto(x)); }
  }, [fecha, alEncontrar]);
  // Si cambia el día, se vuelve a traer el turno de ese día.
  useEffect(() => { if (valor) void buscar(valor); }, [fecha]);
  return <label>{etiqueta}<input name={nombre} required={requerido} value={valor} onChange={e => setValor(e.target.value)} onBlur={() => void buscar(valor)} inputMode="numeric" />
    {persona && <small className="ayuda">{persona.nombre} · {persona.sector} · {persona.empresa}</small>}
    {aviso && <small className="ayuda" role="alert">{aviso}</small>}</label>;
}

// --- Cambios de turno -----------------------------------------------------------------

export function CambiosDeTurno({ puedePedir, puedeAprobar, puedeExceptuar }: { puedePedir: boolean; puedeAprobar: boolean; puedeExceptuar: boolean }) {
  const [vista, setVista] = useState<"pendientes" | "todos">("pendientes");
  const [pendientes, setPendientes] = useState<Cambio[]>([]); const [todos, setTodos] = useState<Cambio[]>([]);
  const [filtro, setFiltro] = useState({ ...rangoMesActual(), estado: "" });
  const [error, setError] = useState(""); const [mensaje, setMensaje] = useState("");
  const [nuevo, setNuevo] = useState(false); const [accion, setAccion] = useState<{ cambio: Cambio; tipo: "aprobar" | "rechazar" | "anular" } | null>(null);
  const [fecha, setFecha] = useState(hoyLocal()); const [persona, setPersona] = useState<Persona | null>(null);
  const recargar = useCallback(async () => {
    try { setPendientes(await api("turnos/cambios-turno?estado=PEDIDO")); setTodos(await api(`turnos/cambios-turno?${consulta(filtro)}`)); setError(""); } catch (x) { setError(texto(x)); }
  }, [filtro]);
  useEffect(() => { void recargar(); }, [recargar]);
  const tope = persona ? persona.cambios_del_mes >= persona.tope_cambios_mes : false;
  async function pedir(f: FormData) {
    const valor = (k: string) => String(f.get(k) || "").trim() || null;
    await api("turnos/cambios-turno", { method: "POST", body: JSON.stringify({ legajo: valor("legajo"), fecha: valor("fecha"), desde_original: valor("desde_original"), hasta_original: valor("hasta_original"), desde_nuevo: valor("desde_nuevo"), hasta_nuevo: valor("hasta_nuevo"), companero: valor("companero"), motivo: valor("motivo"), excepcion_motivo: valor("excepcion_motivo") }) });
    setNuevo(false); setPersona(null); setMensaje("Cambio de turno pedido. Queda pendiente de aprobación."); await recargar();
  }
  async function resolver(f: FormData) {
    if (!accion) return;
    const motivo = String(f.get("motivo") || "").trim() || null; const excepcion = String(f.get("excepcion_motivo") || "").trim() || null;
    const { cambio, tipo } = accion;
    const ruta = tipo === "anular" ? `turnos/cambios-turno/${cambio.id}/anular` : `turnos/cambios-turno/${cambio.id}/resolver`;
    const cuerpo = tipo === "anular" ? { motivo } : { aprobar: tipo === "aprobar", motivo, excepcion_motivo: excepcion };
    const resultado = await api<Cambio>(ruta, { method: "POST", body: JSON.stringify(cuerpo) });
    setAccion(null); setMensaje(tipo === "rechazar" ? "Cambio rechazado." : `Cambio ${tipo === "aprobar" ? "aprobado" : "anulado"}. ${resultado.reflejo ?? ""}`); await recargar();
  }
  function filtrar(e: FormEvent<HTMLFormElement>) { e.preventDefault(); const f = new FormData(e.currentTarget); setFiltro({ desde: String(f.get("desde")), hasta: String(f.get("hasta")), estado: String(f.get("estado") || "") }); }
  const acciones = (c: Cambio) => <div className="acciones-inlinea">
    {c.estado === "PEDIDO" && puedeAprobar && <><button onClick={() => setAccion({ cambio: c, tipo: "aprobar" })}>Aprobar</button><button onClick={() => setAccion({ cambio: c, tipo: "rechazar" })}>Rechazar</button></>}
    {(c.estado === "PEDIDO" || c.estado === "APROBADO") && (puedePedir || puedeAprobar) && <button onClick={() => setAccion({ cambio: c, tipo: "anular" })}>Anular</button>}
  </div>;
  const columnas = [
    { clave: "fecha" as const, titulo: "Día", valor: (c: Cambio) => dia(c.fecha) },
    { clave: "nombre" as const, titulo: "Persona", valor: (c: Cambio) => `${c.legajo} · ${c.nombre}` },
    { clave: "sector" as const, titulo: "Sector" },
    { clave: "desde_original" as const, titulo: "Turno original → nuevo", valor: (c: Cambio) => `${hora(c.desde_original)}–${hora(c.hasta_original)} → ${hora(c.desde_nuevo)}–${hora(c.hasta_nuevo)}` },
    { clave: "companero_nombre" as const, titulo: "Intercambia con", valor: (c: Cambio) => c.companero_legajo ? `${c.companero_legajo} · ${c.companero_nombre}` : "—" },
    { clave: "motivo" as const, titulo: "Motivo", valor: (c: Cambio) => c.excepcion_motivo ? `${c.motivo} (excepción: ${c.excepcion_motivo})` : c.motivo },
    { clave: "estado" as const, titulo: "Estado", valor: (c: Cambio) => <span title={[c.resuelto_por, c.motivo_resolucion, c.reflejo].filter(Boolean).join(" · ")}>{ESTADOS[c.estado] ?? c.estado}</span> },
    { clave: "id" as const, titulo: "Acciones", valor: acciones },
  ];
  return <>
    {error && <ErrorVisible mensaje={error} />}{mensaje && <div className="aviso-exito" role="status">{mensaje}</div>}
    <section className="tarjeta">
      <div className="titulo-fila"><div><h2>Cambios de turno</h2><p className="ayuda">Al aprobarse, el turno nuevo pasa al cronograma semanal como una versión nueva; si el día ya pasó, queda como cambio tardío.</p></div>{puedePedir && <button className="primario" onClick={() => { setPersona(null); setFecha(hoyLocal()); setNuevo(true); }}>Pedir cambio de turno</button>}</div>
      <Pestanas chica activa={vista} cambiar={setVista} opciones={[["pendientes", `Pendientes de aprobar (${pendientes.length})`], ["todos", "Todos los cambios"]] as const} />
      {vista === "pendientes" && (pendientes.length ? <Tabla etiqueta="Cambios pendientes" filas={pendientes} columnas={columnas} /> : <Vacio>No hay cambios esperando aprobación.</Vacio>)}
      {vista === "todos" && <>
        <form className="form-grid" onSubmit={filtrar}><label>Desde<input name="desde" type="date" defaultValue={filtro.desde} required /></label><label>Hasta<input name="hasta" type="date" defaultValue={filtro.hasta} required /></label><label>Estado<select name="estado" defaultValue={filtro.estado}><option value="">Todos</option>{Object.entries(ESTADOS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label><button className="primario">Buscar</button></form>
        {todos.length ? <Tabla etiqueta="Cambios de turno" filas={todos} columnas={columnas} /> : <Vacio>No hay cambios de turno en el período.</Vacio>}
      </>}
    </section>
    {nuevo && <FormularioVentana titulo="Pedir cambio de turno" boton="Pedir cambio" tamano="ancha" cerrar={() => setNuevo(false)} enviar={pedir}>
      <div className="form-grid">
        <CampoLegajo fecha={fecha} alEncontrar={setPersona} />
        <label>Día<input name="fecha" type="date" value={fecha} onChange={e => setFecha(e.target.value || hoyLocal())} required /></label>
        <label>Turno original desde<input key={`od-${persona?.turno_desde}`} name="desde_original" type="time" defaultValue={hora(persona?.turno_desde)} required /></label>
        <label>Turno original hasta<input key={`oh-${persona?.turno_hasta}`} name="hasta_original" type="time" defaultValue={hora(persona?.turno_hasta)} required /></label>
        <label>Turno nuevo desde<input name="desde_nuevo" type="time" required /></label>
        <label>Turno nuevo hasta<input name="hasta_nuevo" type="time" required /></label>
        <CampoLegajo etiqueta="Intercambia con (legajo, opcional)" nombre="companero" requerido={false} />
        <label>Motivo<input name="motivo" required /></label>
      </div>
      {persona && <p className="ayuda">{persona.turno_desde ? "El turno original sale del cronograma de ese día." : "Ese día no tiene turno cargado: indicá el original."} Cambios de turno de {persona.nombre} en el mes: {persona.cambios_del_mes} de {persona.tope_cambios_mes} permitidos.</p>}
      {tope && (puedeExceptuar
        ? <label>Ya llegó al tope del mes. Motivo de la excepción<input name="excepcion_motivo" required /></label>
        : <ErrorVisible mensaje="Ya llegó al tope de cambios del mes. Sólo RRHH puede cargarlo como excepción." />)}
    </FormularioVentana>}
    {accion && <FormularioVentana titulo={accion.tipo === "aprobar" ? "Aprobar cambio de turno" : accion.tipo === "rechazar" ? "Rechazar cambio de turno" : "Anular cambio de turno"} boton={accion.tipo === "aprobar" ? "Aprobar" : accion.tipo === "rechazar" ? "Rechazar" : "Anular"} cerrar={() => setAccion(null)} enviar={resolver}>
      <p>{accion.cambio.legajo} · {accion.cambio.nombre} · {dia(accion.cambio.fecha)}: {hora(accion.cambio.desde_original)}–{hora(accion.cambio.hasta_original)} → {hora(accion.cambio.desde_nuevo)}–{hora(accion.cambio.hasta_nuevo)}</p>
      {accion.tipo === "anular" && accion.cambio.estado === "APROBADO" && <p className="ayuda">El cronograma vuelve al turno original con una versión nueva.</p>}
      <label>{accion.tipo === "aprobar" ? "Comentario (opcional)" : "Motivo"}<input name="motivo" required={accion.tipo !== "aprobar"} autoFocus /></label>
      {accion.tipo === "aprobar" && puedeExceptuar && !accion.cambio.excepcion_motivo && <label>Si ya pasó el tope del mes, motivo de la excepción<input name="excepcion_motivo" /></label>}
    </FormularioVentana>}
  </>;
}

// --- Banco de horas -------------------------------------------------------------------

export function BancoDeHoras() {
  const parametros = useParametros();
  const [vista, setVista] = useState<"saldos" | "persona" | "propuestas">("saldos");
  const [filtro, setFiltro] = useState({ sector: "", empresa: "" }); const [saldos, setSaldos] = useState<Saldo[]>([]);
  const [legajo, setLegajo] = useState(""); const [detalle, setDetalle] = useState<{ saldo: Saldo; movimientos: Movimiento[] } | null>(null);
  const [error, setError] = useState(""); const [mensaje, setMensaje] = useState("");
  const [ventana, setVentana] = useState<"credito" | "debito" | null>(null); const [anulando, setAnulando] = useState<Movimiento | null>(null);
  const [origen, setOrigen] = useState("");
  const cargarSaldos = useCallback(async () => { try { setSaldos(await api(`turnos/banco-horas/saldos?${consulta(filtro)}`)); setError(""); } catch (x) { setError(texto(x)); } }, [filtro]);
  useEffect(() => { void cargarSaldos(); }, [cargarSaldos]);
  async function verPersona(numero: string) {
    setLegajo(numero); setVista("persona");
    if (!numero.trim()) { setDetalle(null); return; }
    try { setDetalle(await api(`turnos/banco-horas/${encodeURIComponent(numero.trim())}`)); setError(""); } catch (x) { setDetalle(null); setError(texto(x)); }
  }
  async function cargar(f: FormData, tipo: "credito" | "debito") {
    const valor = (k: string) => String(f.get(k) || "").trim();
    const cuerpo = { legajo: valor("legajo"), fecha: valor("fecha"), horas: Number(valor("horas").replace(",", ".")), detalle: valor("detalle"), autorizado_por: valor("autorizado_por"), ...(tipo === "credito" ? { origen: valor("origen") } : { forma: valor("forma") }) };
    await api(`turnos/banco-horas/${tipo === "credito" ? "creditos" : "devoluciones"}`, { method: "POST", body: JSON.stringify(cuerpo) });
    setVentana(null); setMensaje(tipo === "credito" ? "Horas acreditadas." : "Devolución registrada."); await cargarSaldos(); await verPersona(cuerpo.legajo);
  }
  async function anular(f: FormData) {
    if (!anulando) return;
    await api(`turnos/banco-horas/movimientos/${anulando.id}/anular`, { method: "POST", body: JSON.stringify({ motivo: String(f.get("motivo") || "") }) });
    setAnulando(null); setMensaje("Movimiento anulado. Queda en el historial."); await cargarSaldos(); await verPersona(legajo);
  }
  const columnasSaldo = [
    { clave: "legajo" as const, titulo: "Legajo" }, { clave: "nombre" as const, titulo: "Apellido y nombre" }, { clave: "empresa" as const, titulo: "Empresa" }, { clave: "sector" as const, titulo: "Sector" },
    { clave: "acreditadas" as const, titulo: "Acreditadas", valor: (s: Saldo) => horas(s.acreditadas) }, { clave: "devueltas" as const, titulo: "Devueltas", valor: (s: Saldo) => horas(s.devueltas) },
    { clave: "vencidas" as const, titulo: "Vencidas", valor: (s: Saldo) => horas(s.vencidas) }, { clave: "saldo" as const, titulo: "Saldo", valor: (s: Saldo) => <strong>{horas(s.saldo)}</strong> },
    { clave: "proximo_vencimiento" as const, titulo: "Próximo vencimiento", valor: (s: Saldo) => dia(s.proximo_vencimiento) },
  ];
  return <>
    {error && <ErrorVisible mensaje={error} />}{mensaje && <div className="aviso-exito" role="status">{mensaje}</div>}
    <section className="tarjeta">
      <div className="titulo-fila"><div><h2>Banco de horas</h2><p className="ayuda">Horas a favor por capacitación fuera de horario, feriados trabajados u otros motivos, y su devolución en francos. {parametros?.vencimiento_horas_dias ? `Las horas vencen a los ${parametros.vencimiento_horas_dias} días.` : "Las horas no vencen."} Nada se acredita solo: las horas que propone el reloj se aprueban en «Propuestas de capacitación».</p></div>
        <div className="acciones-inlinea"><button className="primario" onClick={() => { setOrigen(""); setVentana("credito"); }}>Acreditar horas</button><button onClick={() => setVentana("debito")}>Registrar devolución</button></div></div>
      <Pestanas chica activa={vista} cambiar={v => v === "persona" ? void verPersona(legajo) : setVista(v)} opciones={[["saldos", "Saldos"], ["persona", "Historial por persona"], ["propuestas", "Propuestas de capacitación"]] as const} />
      {vista === "propuestas" && <PropuestasCapacitacion />}
      {vista === "saldos" && <>
        <form className="form-grid" onSubmit={e => { e.preventDefault(); const f = new FormData(e.currentTarget); setFiltro({ sector: String(f.get("sector") || ""), empresa: String(f.get("empresa") || "") }); }}>
          <label>Sector<input name="sector" defaultValue={filtro.sector} /></label><label>Empresa<select name="empresa" defaultValue={filtro.empresa}><option value="">Todas</option><option>ENAV</option><option>JUVIAR</option></select></label>
          <button className="primario">Buscar</button><button type="button" onClick={() => descargarArchivo(`turnos/banco-horas/saldos/excel?${consulta(filtro)}`, `banco-de-horas-${hoyLocal()}.xlsx`).catch(x => setError(texto(x)))}>Exportar a Excel</button>
        </form>
        {saldos.length ? <Tabla etiqueta="Saldos del banco de horas" filas={saldos} columnas={columnasSaldo} alElegir={s => void verPersona(s.legajo)} /> : <Vacio>Todavía no hay horas cargadas.</Vacio>}
      </>}
      {vista === "persona" && <>
        <form className="form-grid" onSubmit={e => { e.preventDefault(); void verPersona(String(new FormData(e.currentTarget).get("legajo") || "")); }}><label>Legajo<input name="legajo" defaultValue={legajo} key={legajo} required inputMode="numeric" /></label><button className="primario">Ver historial</button></form>
        {detalle ? <>
          <div className="metricas"><article><span>{detalle.saldo.nombre}</span><strong>{horas(detalle.saldo.saldo)}</strong><small>Saldo disponible · {detalle.saldo.sector} · {detalle.saldo.empresa}</small></article><article><span>Acreditadas</span><strong>{horas(detalle.saldo.acreditadas)}</strong></article><article><span>Devueltas</span><strong>{horas(detalle.saldo.devueltas)}</strong></article>{detalle.saldo.vencidas > 0 && <article><span>Vencidas sin usar</span><strong>{horas(detalle.saldo.vencidas)}</strong></article>}</div>
          {detalle.movimientos.length ? <Tabla etiqueta="Movimientos del banco de horas" filas={detalle.movimientos} claseFila={m => m.anulado ? "contacto-inactivo" : ""} columnas={[
            { clave: "fecha", titulo: "Fecha", valor: m => dia(m.fecha) },
            { clave: "tipo", titulo: "Movimiento", valor: m => m.tipo === "CREDITO" ? `+ ${horas(m.horas)}` : `− ${horas(m.horas)}` },
            { clave: "origen", titulo: "Origen o forma", valor: m => [m.tipo === "CREDITO" ? m.origen : FORMAS[m.forma ?? ""], m.detalle].filter(Boolean).join(": ") },
            { clave: "autorizado_por", titulo: "Autorizó" }, { clave: "registrado_por", titulo: "Cargó" },
            { clave: "vence_el", titulo: "Vence", valor: m => m.tipo === "CREDITO" ? (m.vence_el ? dia(m.vence_el) : "No vence") : "—" },
            { clave: "id", titulo: "Estado", valor: m => m.anulado ? `Anulado: ${m.motivo_anulacion}` : <button onClick={() => setAnulando(m)}>Anular</button> },
          ]} /> : <Vacio>Sin movimientos.</Vacio>}
        </> : <Vacio>Elegí una persona de la lista de saldos o escribí su legajo.</Vacio>}
      </>}
    </section>
    {ventana && <FormularioVentana titulo={ventana === "credito" ? "Acreditar horas" : "Registrar devolución de horas"} boton={ventana === "credito" ? "Acreditar" : "Registrar devolución"} cerrar={() => setVentana(null)} enviar={f => cargar(f, ventana)}>
      <CampoLegajo />
      <label>Fecha<input name="fecha" type="date" defaultValue={hoyLocal()} required /></label>
      <label>Cantidad de horas<input name="horas" type="number" min="0.25" max="240" step="0.25" required /></label>
      {ventana === "credito"
        ? <label>Origen<select name="origen" required value={origen} onChange={e => setOrigen(e.target.value)}><option value="">Elegí…</option>{(parametros?.origenes_credito ?? []).map(o => <option key={o}>{o}</option>)}</select></label>
        : <label>Cómo se devuelven<select name="forma" defaultValue="DIA_FRANCO">{Object.entries(FORMAS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>}
      <label>Detalle{ventana === "credito" && origen.toLowerCase() === "otro" ? " (obligatorio con «Otro»)" : " (opcional)"}<input name="detalle" required={ventana === "credito" && origen.toLowerCase() === "otro"} /></label>
      <label>Quién autorizó<input name="autorizado_por" required /></label>
    </FormularioVentana>}
    {anulando && <FormularioVentana titulo="Anular movimiento" boton="Anular" cerrar={() => setAnulando(null)} enviar={anular}>
      <p>{anulando.tipo === "CREDITO" ? "Crédito" : "Devolución"} de {horas(anulando.horas)} del {dia(anulando.fecha)}. Queda en el historial como anulado.</p>
      <label>Motivo<input name="motivo" required autoFocus /></label>
    </FormularioVentana>}
  </>;
}

// --- Permisos excepcionales -----------------------------------------------------------

function horasEntre(desde: string, hasta: string): string {
  if (!desde || !hasta) return "";
  const [h1, m1] = desde.split(":").map(Number); const [h2, m2] = hasta.split(":").map(Number);
  const minutos = h2 * 60 + m2 - (h1 * 60 + m1);
  return minutos > 0 ? String(Math.round(minutos / 60 * 100) / 100) : "";
}

export function PermisosExcepcionales() {
  const parametros = useParametros();
  const [filtro, setFiltro] = useState({ ...rangoMesActual(), sector: "", empresa: "", motivo: "" });
  const [permisos, setPermisos] = useState<Permiso[]>([]); const [error, setError] = useState(""); const [mensaje, setMensaje] = useState("");
  const [nuevo, setNuevo] = useState(false); const [anulando, setAnulando] = useState<Permiso | null>(null);
  const [rango, setRango] = useState({ desde: "08:00", hasta: "10:00" }); const [cantidad, setCantidad] = useState("2"); const [motivo, setMotivo] = useState("");
  const recargar = useCallback(async () => { try { setPermisos(await api(`turnos/permisos?${consulta(filtro)}`)); setError(""); } catch (x) { setError(texto(x)); } }, [filtro]);
  useEffect(() => { void recargar(); }, [recargar]);
  function cambiarRango(campo: "desde" | "hasta", valor: string) { const nuevoRango = { ...rango, [campo]: valor }; setRango(nuevoRango); setCantidad(horasEntre(nuevoRango.desde, nuevoRango.hasta)); }
  async function registrar(f: FormData) {
    const valor = (k: string) => String(f.get(k) || "").trim();
    await api("turnos/permisos", { method: "POST", body: JSON.stringify({ legajo: valor("legajo"), fecha: valor("fecha"), desde: rango.desde, hasta: rango.hasta, horas: cantidad ? Number(cantidad.replace(",", ".")) : null, motivo: valor("motivo"), detalle: valor("detalle"), autorizado_por: valor("autorizado_por"), con_goce: valor("goce") === "con" }) });
    setNuevo(false); setMensaje("Permiso registrado."); await recargar();
  }
  async function anular(f: FormData) {
    if (!anulando) return;
    await api(`turnos/permisos/${anulando.id}/anular`, { method: "POST", body: JSON.stringify({ motivo: String(f.get("motivo") || "") }) });
    setAnulando(null); setMensaje("Permiso anulado. Queda en el listado como anulado."); await recargar();
  }
  function filtrar(e: FormEvent<HTMLFormElement>) { e.preventDefault(); const f = new FormData(e.currentTarget); const v = (k: string) => String(f.get(k) || ""); setFiltro({ desde: v("desde") || rangoMesActual().desde, hasta: v("hasta") || hoyLocal(), sector: v("sector"), empresa: v("empresa"), motivo: v("motivo") }); }
  const total = permisos.filter(p => !p.anulado).reduce((suma, p) => suma + p.horas, 0);
  return <>
    {error && <ErrorVisible mensaje={error} />}{mensaje && <div className="aviso-exito" role="status">{mensaje}</div>}
    <section className="tarjeta">
      <div className="titulo-fila"><div><h2>Permisos excepcionales</h2><p className="ayuda">Salidas autorizadas por un supervisor dentro del horario: trámites, médico, familia, estudio u otros.</p></div><button className="primario" onClick={() => { setRango({ desde: "08:00", hasta: "10:00" }); setCantidad("2"); setMotivo(""); setNuevo(true); }}>Registrar permiso</button></div>
      <form className="form-grid" onSubmit={filtrar}>
        <label>Desde<input name="desde" type="date" defaultValue={filtro.desde} required /></label><label>Hasta<input name="hasta" type="date" defaultValue={filtro.hasta} required /></label>
        <label>Sector<input name="sector" defaultValue={filtro.sector} /></label>
        <label>Empresa<select name="empresa" defaultValue={filtro.empresa}><option value="">Todas</option><option>ENAV</option><option>JUVIAR</option></select></label>
        <label>Motivo<select name="motivo" defaultValue={filtro.motivo}><option value="">Todos</option>{(parametros?.motivos_permiso ?? []).map(m => <option key={m}>{m}</option>)}</select></label>
        <button className="primario">Buscar</button>
        <button type="button" onClick={() => descargarArchivo(`turnos/permisos/excel?${consulta(filtro)}`, `permisos-${filtro.desde}-${filtro.hasta}.xlsx`).catch(x => setError(texto(x)))}>Exportar a Excel</button>
      </form>
      <p className="ayuda">{permisos.length} permisos en el período · {horas(Math.round(total * 100) / 100)} en total (sin contar anulados).</p>
      {permisos.length ? <Tabla etiqueta="Permisos excepcionales" filas={permisos} claseFila={p => p.anulado ? "contacto-inactivo" : ""} columnas={[
        { clave: "fecha", titulo: "Fecha", valor: p => dia(p.fecha) },
        { clave: "nombre", titulo: "Persona", valor: p => `${p.legajo} · ${p.nombre}` },
        { clave: "sector", titulo: "Sector" }, { clave: "empresa", titulo: "Empresa" },
        { clave: "desde", titulo: "Horario", valor: p => `${hora(p.desde)}–${hora(p.hasta)}` },
        { clave: "horas", titulo: "Horas", valor: p => horas(p.horas) },
        { clave: "motivo", titulo: "Motivo", valor: p => p.detalle ? `${p.motivo}: ${p.detalle}` : p.motivo },
        { clave: "autorizado_por", titulo: "Autorizó" },
        { clave: "con_goce", titulo: "Goce", valor: p => p.con_goce ? "Con goce" : "Sin goce" },
        { clave: "id", titulo: "Estado", valor: p => p.anulado ? `Anulado: ${p.motivo_anulacion}` : <button onClick={() => setAnulando(p)}>Anular</button> },
      ]} /> : <Vacio>No hay permisos en el período.</Vacio>}
    </section>
    {nuevo && <FormularioVentana titulo="Registrar permiso excepcional" boton="Registrar permiso" tamano="ancha" cerrar={() => setNuevo(false)} enviar={registrar}>
      <div className="form-grid">
        <CampoLegajo />
        <label>Fecha<input name="fecha" type="date" defaultValue={hoyLocal()} required /></label>
        <label>Desde<input type="time" value={rango.desde} onChange={e => cambiarRango("desde", e.target.value)} required /></label>
        <label>Hasta<input type="time" value={rango.hasta} onChange={e => cambiarRango("hasta", e.target.value)} required /></label>
        <label>Cantidad de horas<input type="number" min="0.25" max="24" step="0.25" value={cantidad} onChange={e => setCantidad(e.target.value)} required /></label>
        <label>Motivo<select name="motivo" required value={motivo} onChange={e => setMotivo(e.target.value)}><option value="">Elegí…</option>{(parametros?.motivos_permiso ?? []).map(m => <option key={m}>{m}</option>)}</select></label>
        <label>Detalle{motivo.toLowerCase() === "otro" ? " (obligatorio con «Otro»)" : " (opcional)"}<input name="detalle" required={motivo.toLowerCase() === "otro"} /></label>
        <label>Supervisor que autorizó<input name="autorizado_por" required /></label>
      </div>
      <fieldset className="franjas"><legend>Goce de haberes</legend>
        <label><input type="radio" name="goce" value="con" defaultChecked={parametros?.permiso_con_goce_por_defecto ?? true} /> Con goce</label>
        <label><input type="radio" name="goce" value="sin" defaultChecked={parametros ? !parametros.permiso_con_goce_por_defecto : false} /> Sin goce</label>
      </fieldset>
      <p className="ayuda">Las horas se calculan solas con el horario; las podés corregir.</p>
    </FormularioVentana>}
    {anulando && <FormularioVentana titulo="Anular permiso" boton="Anular" cerrar={() => setAnulando(null)} enviar={anular}>
      <p>{anulando.legajo} · {anulando.nombre} · {dia(anulando.fecha)} {hora(anulando.desde)}–{hora(anulando.hasta)}</p>
      <label>Motivo<input name="motivo" required autoFocus /></label>
    </FormularioVentana>}
  </>;
}

// --- Parámetros -----------------------------------------------------------------------

export function ParametrosTurnos() {
  const [datos, setDatos] = useState<Parametros | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState(""); const [ocupado, setOcupado] = useState(false);
  useEffect(() => { api<Parametros>("turnos/parametros-novedades").then(setDatos).catch(x => setError(texto(x))); }, []);
  async function guardar(f: FormData) {
    setOcupado(true); setError(""); setAviso("");
    const lista = (k: string) => String(f.get(k) || "").split("\n").map(x => x.trim()).filter(Boolean);
    const vencimiento = String(f.get("vencimiento") || "").trim();
    try {
      setDatos(await api<Parametros>("turnos/parametros-novedades", { method: "PUT", body: JSON.stringify({ tope_cambios_mes: Number(f.get("tope")), vencimiento_horas_dias: vencimiento ? Number(vencimiento) : null, motivos_permiso: lista("motivos"), origenes_credito: lista("origenes"), permiso_con_goce_por_defecto: f.get("goce") === "con" }) }));
      setAviso("Guardado.");
    } catch (x) { setError(texto(x)); }
    setOcupado(false);
  }
  return <section className="tarjeta">
    <h2>Cambios de turno, banco de horas y permisos</h2>
    {error && <ErrorVisible mensaje={error} />}
    {datos && <form key={datos.actualizado_en ?? "inicial"} onSubmit={e => { e.preventDefault(); void guardar(new FormData(e.currentTarget)); }}>
      <div className="form-grid">
        <label>Cambios de turno permitidos por persona en el mes<input name="tope" type="number" min={0} max={31} defaultValue={datos.tope_cambios_mes} required /></label>
        <label>Días hasta que vencen las horas del banco<input name="vencimiento" type="number" min={1} max={3650} defaultValue={datos.vencimiento_horas_dias ?? ""} placeholder="Vacío: no vencen" /></label>
        <label>Motivos de permiso (uno por renglón)<textarea name="motivos" rows={6} defaultValue={datos.motivos_permiso.join("\n")} /></label>
        <label>Orígenes de horas a favor (uno por renglón)<textarea name="origenes" rows={6} defaultValue={datos.origenes_credito.join("\n")} /></label>
      </div>
      <fieldset className="franjas"><legend>Al registrar un permiso, por defecto</legend>
        <label><input type="radio" name="goce" value="con" defaultChecked={datos.permiso_con_goce_por_defecto} /> Con goce de haberes</label>
        <label><input type="radio" name="goce" value="sin" defaultChecked={!datos.permiso_con_goce_por_defecto} /> Sin goce de haberes</label>
      </fieldset>
      <p className="ayuda">Pasar el tope de cambios del mes sólo lo puede marcar RRHH, como excepción y con motivo. «Otro» siempre queda en las listas y pide detalle.</p>
      <div className="acciones"><button className="primario" disabled={ocupado}>Guardar</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
      {datos.actualizado_por && <p className="ayuda">Último cambio: {datos.actualizado_por}, {dia(datos.actualizado_en)}.</p>}
    </form>}
  </section>;
}
