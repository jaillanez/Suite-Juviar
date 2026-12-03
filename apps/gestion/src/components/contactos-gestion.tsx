"use client";

import { FormEvent, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { celularLegible, estadoEnvio, pareceCelular } from "@/lib/celular";
import { Confirmacion, ErrorVisible, Pestanas, Tabla, Vacio, Ventana } from "./compartidos";

type Contacto = { telefono: string; tareas: string[]; activo: boolean; origen: string; alta_por: string; alta_en: string };
type Evento = { telefono: string; tipo: string; actor: string; momento: string; detalle?: { motivo?: string } };
type Resultado = { contactos: Contacto[]; eventos: Evento[]; tareas_disponibles: string[] };
type Candidato = { clientecuit: string; razonsocial: string; codigos: string[]; entregas: number; ultima_entrega: string | null };
type Caso = "listo" | "elegir" | "sin_entregas" | "sin_numero";
type Pendiente = Record<string, unknown> & { id: number; telefono_crudo: string; telefono: string | null; nombre_excel: string; sucursal?: string; caso: Caso; candidatos: Candidato[]; entregas: number };
type Productor = Record<string, unknown> & { clientecuit: string; razonsocial: string; codigos: string[]; ultima_entrega: string | null; contactos?: number; celulares?: string[] };
type ResultadoVincular = { vinculados: number; ya_estaban: number; no_vinculados: { nombre: string; motivo: string }[] };
type Guardia = Record<string, unknown> & { usuario: string; nombre: string; sede: string; activo: boolean; debe_cambiar_clave: boolean; creado_por: string; creado_en: string; ultimo_ingreso: string | null;
  celular: string | null; envio_estado: "enviado" | "fallo" | "pendiente" | null; envio_momento: string | null; envio_detalle: string | null; enlace_usado_en: string | null };
type EventoGuardia = { tipo: string; actor: string; momento: string; detalle: { antes?: { nombre: string; sede: string }; despues?: { nombre: string; sede: string }; celular?: string; celular_antes?: string | null; celular_despues?: string | null } | null };
// Clave provisoria (se muestra una vez) o enlace por WhatsApp (no hay clave a la vista).
type Clave = { usuario: string; clave_temporal?: string; whatsapp?: { ok: boolean; destino?: string; mensaje?: string } };

const etiquetas: Record<string, string> = {
  ver_informes: "Ver informes",
  pedir_turnos: "Pedir turnos",
  administrar_contactos: "Administrar contactos",
};
const ORIGENES: Record<string, string> = { importacion_bodega: "Cargado desde la planilla de contactos de la bodega", alta_manual: "Cargado a mano", invitacion: "Lo sumó el productor por WhatsApp", prueba: "Prueba" };
const TIPOS_EVENTO: Record<string, string> = { importacion_bodega: "Cargado desde la planilla", alta: "Celular agregado", alta_reactivada: "Celular habilitado de nuevo",
  invitado: "Invitado por WhatsApp", validado: "Aceptó la invitación", invitacion_anulada: "Invitación sin aceptar",
  baja: "Celular dado de baja", tareas: "Cambio de permisos", reemplazo: "Celular reemplazado", reemplazo_alta: "Celular nuevo (reemplazo)", reemplazo_baja: "Celular reemplazado" };
const SUCURSALES: Record<string, string> = { CH: "Chimbas", "M.A": "Media Agua", MA: "Media Agua", LV: "Lavalle", L: "Lavalle" };
const quien = (actor: string) => actor.startsWith("cruce exacto") || actor === "importacion bodega" ? "la planilla de la bodega"
  : actor.startsWith("whatsapp:") ? `el celular ${celularLegible(actor.slice(9))} por WhatsApp` : actor.replace(" (por Claude)", "");
const CASOS = [["listo", "Listos para vincular"], ["elegir", "Elegir productor"], ["sin_entregas", "Sin entregas todavía"], ["sin_numero", "Sin número"]] as const;
const AYUDA_CASO: Record<Caso, string> = {
  listo: "El nombre de la planilla coincide con un solo productor. Revisá y vinculalos todos juntos, o de a uno.",
  elegir: "Hay más de un productor con ese nombre: elegí el correcto.",
  sin_entregas: "Ningún productor con ese nombre tiene entregas en el sistema. Cuando entregue, el celular aparece en «Listos para vincular». Si es otro nombre, tocá «Elegir» y buscalo.",
  sin_numero: "La planilla tiene un nombre de persona donde iba el celular. No hay número para vincular.",
};
const VACIO_CASO: Record<Caso, string> = { listo: "No hay celulares listos para vincular.", elegir: "No hay celulares con productores repetidos.", sin_entregas: "No hay celulares esperando entregas.", sin_numero: "No hay filas sin número." };
const soloFecha = (v: string | null) => v ? new Date(v).toLocaleDateString("es-AR") : "";
const SEDES: Record<string, string> = { chimbas: "Chimbas", lavalle: "Lavalle", "media-agua": "Media Agua" };
const EVENTOS_GUARDIA: Record<string, string> = { alta: "Alta", cambio: "Cambio de datos", nueva_clave: "Clave nueva", baja: "Deshabilitada", reactivada: "Reactivada",
  celular: "Cambio de celular", enlace_clave: "Enlace de clave enviado por WhatsApp", clave_por_enlace: "Eligió la clave con el enlace" };

function detalleEvento(e: EventoGuardia) {
  const d = e.detalle;
  if (!d) return "";
  if (d.antes && d.despues) return ` · ${d.antes.nombre} (${SEDES[d.antes.sede] ?? d.antes.sede}) → ${d.despues.nombre} (${SEDES[d.despues.sede] ?? d.despues.sede})`;
  if (e.tipo === "enlace_clave" && d.celular) return ` · a ${d.celular}`;
  if (e.tipo === "celular") return ` · ${d.celular_antes ?? "sin celular"} → ${d.celular_despues ?? "sin celular"}`;
  return "";
}

function envioDe(g: Guardia) {
  return g.envio_estado && g.envio_momento ? { estado: g.envio_estado, momento: g.envio_momento, detalle: g.envio_detalle } : null;
}
const cuitLegible = (c: string) => c.length === 11 ? `${c.slice(0, 2)}-${c.slice(2, 10)}-${c.slice(10)}` : c;
const fecha = (v: string | null) => v ? new Date(v).toLocaleString("es-AR", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "Nunca";
const mensaje = (x: unknown, defecto: string) => x instanceof Error ? x.message : defecto;

function ClaveTemporal({ clave }: { clave: Clave }) {
  if (clave.whatsapp?.ok) return <div className="aviso-exito" role="status">Le mandamos por WhatsApp ({clave.whatsapp.destino}) un enlace para elegir la clave de {clave.usuario}. Vence en 24 horas y sirve una sola vez. No hay clave provisoria.</div>;
  if (clave.whatsapp) return <ErrorVisible mensaje={clave.whatsapp.mensaje ?? "No se pudo mandar el WhatsApp."} />;
  return <div className="tarjeta clave-temporal"><strong>Clave temporal de {clave.usuario}</strong><code>{clave.clave_temporal}</code><p className="ayuda">Copiala ahora: no vuelve a mostrarse. Al ingresar en la tablet se pide cambiarla.</p></div>;
}

/** Casilla para mandar el enlace por WhatsApp: viene tildada; la bodega decide cada vez. */
function CasillaWhatsApp({ celular, valor, cambiar }: { celular: string; valor: boolean; cambiar: (v: boolean) => void }) {
  return <label className="casilla"><input type="checkbox" checked={valor} onChange={(e) => cambiar(e.target.checked)} /> Enviar por WhatsApp a {celular} un enlace para elegir la clave</label>;
}

/** Ventana de un productor: sus celulares, qué puede hacer cada uno, altas, bajas e historial. */
function VentanaProductor({ productor, cerrar, cambio }: { productor: Productor; cerrar: () => void; cambio: () => void }) {
  const cuit = productor.clientecuit;
  const [datos, setDatos] = useState<Resultado | null>(null); const [error, setError] = useState("");
  const [agregando, setAgregando] = useState(false); const [reemplazo, setReemplazo] = useState<string | null>(null);
  const [baja, setBaja] = useState<string | null>(null); const [errorVentana, setErrorVentana] = useState("");
  const [seccion, setSeccion] = useState<"celulares" | "historial">("celulares");

  async function cargar() {
    try { setDatos(await api<Resultado>(`contactos/${encodeURIComponent(cuit)}`)); }
    catch (x) { setError(mensaje(x, "No se pudieron leer los contactos.")); }
  }
  useEffect(() => { void cargar(); }, [cuit]);

  async function hecho() { await cargar(); cambio(); }

  async function cambiarTarea(contacto: Contacto, tarea: string, activa: boolean) {
    setError("");
    const tareas = activa ? [...new Set([...contacto.tareas, tarea])] : contacto.tareas.filter(t => t !== tarea);
    try { await api(`contactos/${cuit}/${contacto.telefono}/tareas`, { method: "PUT", body: JSON.stringify({ tareas }) }); await hecho(); }
    catch (x) { setError(mensaje(x, "No se pudo cambiar el permiso.")); }
  }

  async function alta(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const f = new FormData(e.currentTarget); setErrorVentana("");
    try {
      await api(`contactos/${encodeURIComponent(cuit)}`, { method: "POST", body: JSON.stringify({ telefono: f.get("telefono"), tareas: f.getAll("tareas"), motivo: f.get("motivo") }) });
      setAgregando(false); await hecho();
    } catch (x) { setErrorVentana(mensaje(x, "No se pudo dar de alta.")); }
  }

  async function reemplazar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const f = new FormData(e.currentTarget); setErrorVentana("");
    try {
      await api(`contactos/${cuit}/reemplazar`, { method: "POST", body: JSON.stringify({ anterior: reemplazo, nuevo: f.get("nuevo"), motivo: f.get("motivo") }) });
      setReemplazo(null); await hecho();
    } catch (x) { setErrorVentana(mensaje(x, "No se pudo reemplazar.")); }
  }

  async function darDeBaja(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const f = new FormData(e.currentTarget); setErrorVentana("");
    try {
      await api(`contactos/${cuit}/${baja}/baja`, { method: "POST", body: JSON.stringify({ motivo: f.get("motivo") }) });
      setBaja(null); await hecho();
    } catch (x) { setErrorVentana(mensaje(x, "No se pudo dar de baja.")); }
  }

  const abrir = (accion: () => void) => { setErrorVentana(""); accion(); };
  const activos = datos?.contactos.filter(c => c.activo).length ?? 0;

  return <Ventana titulo={productor.razonsocial} tamano="amplia" cerrar={cerrar}>
    <dl className="datos-ficha"><div><dt>CUIT</dt><dd>{cuitLegible(cuit)}</dd></div><div><dt>Código</dt><dd>{productor.codigos.join(", ")}</dd></div>
      <div><dt>Celulares que usan el bot</dt><dd>{activos || "Ninguno"}</dd></div></dl>
    <Pestanas chica opciones={[["celulares", "Celulares"], ["historial", "Historial"]] as const} activa={seccion} cambiar={setSeccion} />
    {seccion === "celulares" && <div className="titulo-fila"><div><p className="ayuda">Desde estos celulares se puede usar el bot de WhatsApp por este productor. Los cambios llegan al bot en unos minutos.</p></div>
      <button className="primario" onClick={() => abrir(() => setAgregando(true))}>Agregar celular</button></div>}
    {error && <ErrorVisible mensaje={error} />}
    {!datos ? <p className="ayuda">Cargando…</p> : <>
      {seccion === "celulares" && <div className="contactos-lista">{datos.contactos.length ? datos.contactos.map(c => <article className={`contacto-fila ${c.activo ? "" : "contacto-inactivo"}`} key={c.telefono}>
        <div><small>Celular</small><strong className="numero-celular">{celularLegible(c.telefono)}</strong><small>{c.activo ? `${ORIGENES[c.origen] ?? "Cargado"}${c.alta_en ? ` el ${soloFecha(c.alta_en)}` : ""}` : "Dado de baja"}</small></div>
        <fieldset disabled={!c.activo}><legend>Qué puede hacer por WhatsApp</legend>{datos.tareas_disponibles.map(t => <label key={t}><input type="checkbox" checked={c.tareas.includes(t)} onChange={e => void cambiarTarea(c, t, e.target.checked)} />{etiquetas[t]}</label>)}</fieldset>
        {c.activo && <div className="acciones">{c.tareas.includes("administrar_contactos") && <button onClick={() => abrir(() => setReemplazo(c.telefono))}>Reemplazar</button>}<button className="peligro" onClick={() => abrir(() => setBaja(c.telefono))}>Dar de baja</button></div>}
      </article>) : <Vacio>Este productor todavía no tiene celulares cargados.</Vacio>}</div>}
      {seccion === "historial" && (datos.eventos.length ? <ol className="historial-contactos">{datos.eventos.map((e, i) => <li key={`${e.momento}-${i}`}><strong>{TIPOS_EVENTO[e.tipo] ?? e.tipo.replaceAll("_", " ")}</strong><span>{celularLegible(e.telefono)} · por {quien(e.actor)}{e.detalle?.motivo && !e.detalle.motivo.startsWith("cruce exacto") ? ` · ${e.detalle.motivo}` : ""}</span><time>{fecha(e.momento)}</time></li>)}</ol> : <Vacio>Sin movimientos.</Vacio>)}
    </>}
    {agregando && datos && <Ventana titulo="Agregar celular" tamano="chica" cerrar={() => setAgregando(false)}><form className="formulario-ventana" onSubmit={alta}>
      {errorVentana && <ErrorVisible mensaje={errorVentana} />}
      <label>Celular<input name="telefono" inputMode="tel" placeholder="264 15 456-7890" required autoFocus /></label>
      <fieldset className="opciones-tipo"><legend>Puede</legend>{datos.tareas_disponibles.map(t => <label key={t}><input name="tareas" type="checkbox" value={t} defaultChecked />{etiquetas[t]}</label>)}</fieldset>
      <label>Motivo<input name="motivo" required minLength={3} placeholder="Pedido por el productor" /></label>
      <div className="acciones"><button type="button" onClick={() => setAgregando(false)}>Cancelar</button><button className="primario">Agregar</button></div>
    </form></Ventana>}
    {reemplazo && <Ventana titulo="Reemplazar administrador" tamano="chica" cerrar={() => setReemplazo(null)}><form className="formulario-ventana" onSubmit={reemplazar}>
      <p className="ayuda">El celular {celularLegible(reemplazo)} pierde el acceso en la misma operación.</p>
      {errorVentana && <ErrorVisible mensaje={errorVentana} />}
      <label>Celular nuevo<input name="nuevo" inputMode="tel" required pattern="[0-9]{8,20}" placeholder="5492644567890" title="Con 549 adelante, sin espacios: 5492644567890" autoFocus /></label>
      <label>Motivo<input name="motivo" required minLength={3} /></label>
      <div className="acciones"><button type="button" onClick={() => setReemplazo(null)}>Cancelar</button><button className="primario">Reemplazar</button></div>
    </form></Ventana>}
    {baja && <Ventana titulo="Dar de baja un celular" tamano="chica" cerrar={() => setBaja(null)}><form className="formulario-ventana" onSubmit={darDeBaja}>
      <p className="ayuda">El celular {celularLegible(baja)} deja de poder usar el bot para este productor.</p>
      {errorVentana && <ErrorVisible mensaje={errorVentana} />}
      <label>Motivo<input name="motivo" required minLength={3} autoFocus /></label>
      <div className="acciones"><button type="button" onClick={() => setBaja(null)}>Cancelar</button><button className="peligro">Dar de baja</button></div>
    </form></Ventana>}
  </Ventana>;
}

function VentanaNuevaTablet({ cerrar, creada }: { cerrar: () => void; creada: () => void }) {
  const [error, setError] = useState(""); const [clave, setClave] = useState<Clave | null>(null);
  const [celular, setCelular] = useState(""); const [porWhatsApp, setPorWhatsApp] = useState(true);
  async function crear(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const f = new FormData(e.currentTarget); setError("");
    try {
      setClave(await api<Clave>("guardias", { method: "POST", body: JSON.stringify({ usuario: f.get("usuario"), nombre: f.get("nombre"), sede: f.get("sede"),
        celular: celular.trim() || null, enviar_whatsapp: pareceCelular(celular) && porWhatsApp }) }));
      creada();
    } catch (x) { setError(mensaje(x, "No se pudo crear la tablet.")); }
  }
  return <Ventana titulo="Nueva tablet de guardia" tamano="chica" cerrar={cerrar}>
    {clave ? <><ClaveTemporal clave={clave} /><div className="acciones"><button className="primario" onClick={cerrar}>Listo</button></div></>
      : <form className="formulario-ventana" onSubmit={crear}>
        {error && <ErrorVisible mensaje={error} />}
        <label>Usuario<input name="usuario" pattern="[a-z0-9._-]{3,30}" title="Minúsculas, números, punto o guion" required autoFocus /></label>
        <label>Nombre<input name="nombre" minLength={3} required placeholder="Tablet portón Chimbas" /></label>
        <label>Bodega<select name="sede">{Object.entries(SEDES).map(([s, n]) => <option key={s} value={s}>{n}</option>)}</select></label>
        <label>Celular de quien la usa (opcional)<input value={celular} onChange={(e) => setCelular(e.target.value)} inputMode="tel" placeholder="264 15 456-7890" /></label>
        {pareceCelular(celular) && <CasillaWhatsApp celular={celular.trim()} valor={porWhatsApp} cambiar={setPorWhatsApp} />}
        {!(pareceCelular(celular) && porWhatsApp) && <p className="ayuda">Al crearla se muestra una clave provisoria, una sola vez.</p>}
        <div className="acciones"><button type="button" onClick={cerrar}>Cancelar</button><button className="primario">Crear</button></div>
      </form>}
  </Ventana>;
}

function VentanaTablet({ guardia, cerrar, cambio }: { guardia: Guardia; cerrar: () => void; cambio: () => void }) {
  const [nombre, setNombre] = useState(guardia.nombre); const [sede, setSede] = useState(guardia.sede);
  const [celular, setCelular] = useState(celularLegible(guardia.celular)); const [porWhatsApp, setPorWhatsApp] = useState(true);
  const celularCambio = celular.replace(/\D/g, "") !== celularLegible(guardia.celular).replace(/\D/g, "");
  const [error, setError] = useState(""); const [clave, setClave] = useState<Clave | null>(null);
  const [eventos, setEventos] = useState<EventoGuardia[]>([]); const [confirmar, setConfirmar] = useState<"baja" | "clave" | null>(null);
  const cargarHistorial = () => api<EventoGuardia[]>(`guardias/${guardia.usuario}/historial`).then(setEventos).catch(() => setEventos([]));
  useEffect(() => { void cargarHistorial(); }, [guardia.usuario]);

  async function accion(hacer: () => Promise<unknown>, defecto: string) {
    setError("");
    try { await hacer(); cambio(); void cargarHistorial(); } catch (x) { setError(mensaje(x, defecto)); }
  }
  const guardar = () => accion(() => api(`guardias/${guardia.usuario}`, { method: "PUT", body: JSON.stringify({ nombre, sede, ...(celularCambio ? { celular: celular.trim() || null } : {}) }) }), "No se pudo guardar.");
  const enlace = Boolean(guardia.celular) && porWhatsApp;
  const nuevaClave = () => accion(async () => setClave(await api<Clave>(`guardias/${guardia.usuario}/clave`, { method: "POST", body: JSON.stringify({ enviar_whatsapp: enlace }) })), enlace ? "No se pudo mandar el enlace." : "No se pudo generar la clave.");
  const deshabilitar = () => accion(() => api(`guardias/${guardia.usuario}/baja`, { method: "POST" }), "No se pudo deshabilitar.");

  return <Ventana titulo={guardia.nombre} cerrar={cerrar}>
    {error && <ErrorVisible mensaje={error} />}
    {clave && <ClaveTemporal clave={clave} />}
    <dl className="ficha">
      <div><dt>Usuario</dt><dd>{guardia.usuario}</dd></div>
      <div><dt>Estado</dt><dd>{guardia.activo ? (guardia.debe_cambiar_clave ? "Activa · falta cambiar la clave" : "Activa") : "Deshabilitada"}</dd></div>
      <div><dt>Último ingreso</dt><dd>{fecha(guardia.ultimo_ingreso)}</dd></div>
      <div><dt>Creada por</dt><dd>{guardia.creado_por} · {fecha(guardia.creado_en)}</dd></div>
      {envioDe(guardia) && <div><dt>Último enlace de clave</dt><dd>{guardia.enlace_usado_en ? `Usado el ${fecha(guardia.enlace_usado_en)}` : estadoEnvio(envioDe(guardia))}</dd></div>}
    </dl>
    <div className="form-linea">
      <label>Nombre<input value={nombre} onChange={(e) => setNombre(e.target.value)} minLength={3} /></label>
      <label>Bodega<select value={sede} onChange={(e) => setSede(e.target.value)}>{Object.entries(SEDES).map(([s, n]) => <option key={s} value={s}>{n}</option>)}</select></label>
      <label>Celular (opcional)<input value={celular} onChange={(e) => setCelular(e.target.value)} inputMode="tel" placeholder="264 15 456-7890" /></label>
    </div>
    {sede !== guardia.sede && <p className="ayuda">Al cambiar de bodega se cierra la sesión abierta en la tablet.</p>}
    <div className="acciones">
      {guardia.activo && <button className="peligro" onClick={() => setConfirmar("baja")}>Deshabilitar</button>}
      <button onClick={() => setConfirmar("clave")}>{guardia.activo ? "Clave nueva" : "Reactivar con clave nueva"}</button>
      <button className="primario" disabled={nombre.trim() === guardia.nombre && sede === guardia.sede && !celularCambio} onClick={() => void guardar()}>Guardar cambios</button>
    </div>
    <h3>Historial</h3>
    {eventos.length ? <ul className="historial">{eventos.map((e, i) => <li key={i}><strong>{EVENTOS_GUARDIA[e.tipo] ?? e.tipo}</strong> · {e.actor} · {fecha(e.momento)}{detalleEvento(e)}</li>)}</ul> : <Vacio>Sin movimientos registrados.</Vacio>}
    <Confirmacion abierto={confirmar === "baja"} titulo="Deshabilitar tablet" detalle={`${guardia.nombre} deja de poder ingresar y se cierra su sesión.`} cancelar={() => setConfirmar(null)} confirmar={() => { setConfirmar(null); void deshabilitar(); }} />
    {confirmar === "clave" && <Ventana tamano="chica" titulo="Clave nueva" cerrar={() => setConfirmar(null)}>
      <p className="ayuda">La clave actual deja de servir y se cierra la sesión abierta en la tablet.</p>
      {guardia.celular
        ? <CasillaWhatsApp celular={celularLegible(guardia.celular)} valor={porWhatsApp} cambiar={setPorWhatsApp} />
        : <p className="ayuda">Si le cargás un celular (y guardás), le podés mandar por WhatsApp un enlace para que elija la clave.</p>}
      <p className="ayuda">{enlace ? "No se muestra ninguna clave: la persona elige la suya con el enlace (vence en 24 horas y sirve una sola vez)." : "Se muestra una clave provisoria, una sola vez."}</p>
      <div className="acciones"><button onClick={() => setConfirmar(null)}>Cancelar</button><button className="primario" onClick={() => { setConfirmar(null); void nuevaClave(); }}>{enlace ? "Mandar enlace" : "Generar clave"}</button></div>
    </Ventana>}
  </Ventana>;
}

export function ContactosGestion() {
  const [productores, setProductores] = useState<Productor[] | null>(null); const [errorProductores, setErrorProductores] = useState("");
  const [productor, setProductor] = useState<Productor | null>(null);
  const [pendientes, setPendientes] = useState<Pendiente[]>([]);
  const [caso, setCaso] = useState<Caso>("listo"); const [masivo, setMasivo] = useState<"vincular" | "descartar" | null>(null);
  const [aviso, setAviso] = useState(""); const [errorPendientes, setErrorPendientes] = useState("");
  const [resolviendo, setResolviendo] = useState<Pendiente | null>(null); const [descartando, setDescartando] = useState<Pendiente | null>(null);
  const [consulta, setConsulta] = useState(""); const [resultados, setResultados] = useState<Productor[]>([]);
  const [guardias, setGuardias] = useState<Guardia[] | null>(null); const [errorGuardias, setErrorGuardias] = useState("");
  const [nuevaTablet, setNuevaTablet] = useState(false); const [guardia, setGuardia] = useState<Guardia | null>(null);
  const [errorVentana, setErrorVentana] = useState("");

  async function cargarProductores() {
    try { setProductores(await api<Productor[]>("contactos/productores/lista")); setErrorProductores(""); }
    catch (x) { setProductores([]); setErrorProductores(mensaje(x, "No se pudieron leer los productores.")); }
  }
  async function cargarPendientes() {
    try { setPendientes(await api<Pendiente[]>("contactos/pendientes/lista")); setErrorPendientes(""); }
    catch (x) { setPendientes([]); setErrorPendientes(mensaje(x, "No se pudieron leer los teléfonos por vincular.")); }
  }
  async function cargarGuardias() {
    try {
      const lista = await api<Guardia[]>("guardias"); setGuardias(lista); setErrorGuardias("");
      // La ventana abierta sigue mostrando la tablet con sus datos nuevos.
      setGuardia((abierta) => abierta && (lista.find((g) => g.usuario === abierta.usuario) ?? null));
    } catch (x) { setGuardias([]); setErrorGuardias(mensaje(x, "No se pudieron leer las tablets.")); }
  }
  const [vista, setVista] = useState<"productores" | "pendientes" | "guardias">("productores");
  useEffect(() => { void cargarProductores(); void cargarPendientes(); void cargarGuardias(); }, []);

  async function buscarProductores(valor: string) {
    setConsulta(valor);
    if (valor.trim().length < 2) { setResultados([]); return; }
    try { setResultados(await api<Productor[]>(`contactos/productores/buscar?q=${encodeURIComponent(valor)}`)); }
    catch (x) { setErrorVentana(mensaje(x, "No se pudo buscar productores.")); }
  }

  async function resolver(elegido: Productor) {
    if (!resolviendo) return; setErrorVentana("");
    try {
      await api(`contactos/pendientes/${resolviendo.id}/resolver?clientecuit=${encodeURIComponent(elegido.clientecuit)}`, { method: "POST", body: JSON.stringify({ telefono: resolviendo.telefono ?? resolviendo.telefono_crudo, tareas: ["ver_informes", "pedir_turnos", "administrar_contactos"], motivo: "vinculado por la bodega" }) });
      cerrarResolver(); await cargarPendientes(); await cargarProductores();
    } catch (x) { setErrorVentana(mensaje(x, "No se pudo vincular el teléfono.")); }
  }

  async function descartar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!descartando) return; setErrorVentana("");
    const nota = String(new FormData(e.currentTarget).get("nota") || "");
    try { await api(`contactos/pendientes/${descartando.id}/descartar`, { method: "POST", body: JSON.stringify({ nota }) }); setDescartando(null); await cargarPendientes(); }
    catch (x) { setErrorVentana(mensaje(x, "No se pudo descartar.")); }
  }

  async function vincularTodos() {
    setErrorPendientes(""); setAviso("");
    try {
      const r = await api<ResultadoVincular>("contactos/pendientes/vincular-coincidencias", { method: "POST" });
      const partes = [`Vinculados: ${r.vinculados}.`];
      if (r.ya_estaban) partes.push(`${r.ya_estaban} ya estaban vinculados (filas repetidas en la planilla).`);
      if (r.no_vinculados.length) partes.push(`No se vincularon ${r.no_vinculados.length}: ${r.no_vinculados.map(n => `${n.nombre} (${n.motivo})`).join("; ")}.`);
      setAviso(partes.join(" "));
      await cargarPendientes(); await cargarProductores();
    } catch (x) { setErrorPendientes(mensaje(x, "No se pudieron vincular.")); }
    setMasivo(null);
  }

  async function descartarSinNumero() {
    setErrorPendientes(""); setAviso("");
    try {
      const r = await api<{ descartados: number }>("contactos/pendientes/descartar-sin-numero", { method: "POST" });
      setAviso(`Descartadas ${r.descartados} filas sin número.`); await cargarPendientes();
    } catch (x) { setErrorPendientes(mensaje(x, "No se pudieron descartar.")); }
    setMasivo(null);
  }

  function cerrarResolver() { setResolviendo(null); setConsulta(""); setResultados([]); setErrorVentana(""); }

  const porCaso: Record<Caso, Pendiente[]> = { listo: [], elegir: [], sin_entregas: [], sin_numero: [] };
  for (const p of pendientes) porCaso[p.caso]?.push(p);
  const pestanas = [["productores", "Productores"], ["pendientes", `Teléfonos por vincular${porCaso.listo.length + porCaso.elegir.length ? ` (${porCaso.listo.length + porCaso.elegir.length})` : ""}`], ["guardias", "Tablets de guardia"]] as const;
  return <>
    <Pestanas opciones={pestanas} activa={vista} cambiar={setVista} />
    {vista === "productores" && <section className="tarjeta">
      <div className="titulo-fila"><div><h2>Productores</h2><p className="ayuda">Tocá un productor para ver sus celulares, cambiar qué puede hacer cada uno, agregar o dar de baja.</p></div></div>
      {errorProductores && <ErrorVisible mensaje={errorProductores} />}
      {productores === null ? <p className="ayuda">Cargando…</p> : productores.length ? <Tabla etiqueta="Productores" filas={productores} porPagina={15} alElegir={setProductor} columnas={[
        { clave: "razonsocial", titulo: "Productor" },
        { clave: "codigos", titulo: "Códigos", valor: (p) => p.codigos.join(", ") },
        { clave: "clientecuit", titulo: "CUIT", valor: (p) => cuitLegible(p.clientecuit) },
        { clave: "contactos", titulo: "Celular", valor: (p) => p.celulares?.length ? `${celularLegible(p.celulares[0])}${p.celulares.length > 1 ? ` y ${p.celulares.length - 1} más` : ""}` : "Sin celular" },
        { clave: "ultima_entrega", titulo: "Última entrega", valor: (p) => p.ultima_entrega ? new Date(`${p.ultima_entrega}T12:00:00`).toLocaleDateString("es-AR") : "—" },
      ]} /> : !errorProductores && <Vacio>Todavía no hay productores.</Vacio>}
    </section>}

    {vista === "pendientes" && <section className="tarjeta pendientes-contactos">
      <div className="titulo-fila"><div><h2>Teléfonos por vincular</h2><p className="ayuda">Celulares de la planilla de contactos de la bodega que no se pudieron asignar solos a un productor.</p></div></div>
      {errorPendientes && <ErrorVisible mensaje={errorPendientes} />}
      {aviso && <div className="aviso-exito" role="status">{aviso}</div>}
      <Pestanas chica opciones={CASOS.map(([id, nombre]) => [id, `${nombre} (${porCaso[id].length})`] as const)} activa={caso} cambiar={setCaso} />
      <p className="ayuda">{AYUDA_CASO[caso]}</p>
      {caso === "listo" && porCaso.listo.length > 0 && <div className="acciones"><button className="primario" onClick={() => setMasivo("vincular")}>Vincular todos ({porCaso.listo.length})</button></div>}
      {caso === "sin_numero" && porCaso.sin_numero.length > 0 && <div className="acciones"><button className="peligro" onClick={() => setMasivo("descartar")}>Descartar todas ({porCaso.sin_numero.length})</button></div>}
      {porCaso[caso].length ? <Tabla etiqueta="Teléfonos por vincular" filas={porCaso[caso]} porPagina={10} columnas={[
        { clave: "nombre_excel", titulo: "Nombre en la planilla" },
        { clave: "telefono_crudo", titulo: caso === "sin_numero" ? "Lo que dice la planilla" : "Celular", valor: (p) => p.telefono ? celularLegible(p.telefono) : p.telefono_crudo },
        { clave: "sucursal", titulo: "Bodega", valor: (p) => SUCURSALES[(p.sucursal ?? "").trim()] ?? (p.sucursal || "—") },
        ...(caso === "listo" || caso === "elegir" ? [{ clave: "candidatos" as const, titulo: caso === "listo" ? "Productor" : "Productores con ese nombre", valor: (p: Pendiente) => p.candidatos.map(c => `${c.razonsocial} (${c.codigos.join(", ")})`).join(" · ") }] : []),
        { clave: "id", titulo: "", valor: (p) => <span className="acciones">
          {caso !== "sin_numero" && <button onClick={(e) => { e.stopPropagation(); setErrorVentana(""); setResolviendo(p); setResultados(p.candidatos.map(c => ({ ...c }))); setConsulta(""); }}>{caso === "listo" ? "Vincular" : "Elegir"}</button>}
          <button className="peligro" onClick={(e) => { e.stopPropagation(); setErrorVentana(""); setDescartando(p); }}>Descartar</button></span> },
      ]} /> : <Vacio>{VACIO_CASO[caso]}</Vacio>}
    </section>}

    {vista === "guardias" && <section className="tarjeta">
      <div className="titulo-fila"><div><h2>Tablets de guardia</h2><p className="ayuda">Usuarios de la consola del portón. Cada tablet opera una sola bodega. Tocá una para cambiar sus datos, darle una clave nueva o deshabilitarla.</p></div>
        <button className="primario" onClick={() => setNuevaTablet(true)}>Nueva tablet</button></div>
      {errorGuardias && <ErrorVisible mensaje={errorGuardias} />}
      {guardias === null ? <p className="ayuda">Cargando…</p> : guardias.length ? <Tabla etiqueta="Tablets de guardia" filas={guardias} alElegir={setGuardia} columnas={[
        { clave: "nombre", titulo: "Nombre" },
        { clave: "usuario", titulo: "Usuario" },
        { clave: "sede", titulo: "Bodega", valor: (g) => SEDES[g.sede] ?? g.sede },
        { clave: "activo", titulo: "Estado", valor: (g) => !g.activo ? "Deshabilitada" : !g.debe_cambiar_clave ? "Activa" : g.envio_estado === "enviado" ? "Enlace enviado por WhatsApp" : g.envio_estado === "fallo" ? "No salió el WhatsApp" : g.envio_estado === "pendiente" ? "Mandando WhatsApp…" : "Falta elegir la clave" },
        { clave: "ultimo_ingreso", titulo: "Último ingreso", valor: (g) => fecha(g.ultimo_ingreso) },
      ]} /> : !errorGuardias && <Vacio>Todavía no hay tablets.</Vacio>}
    </section>}

    {productor && <VentanaProductor productor={productor} cerrar={() => setProductor(null)} cambio={() => void cargarProductores()} />}
    {nuevaTablet && <VentanaNuevaTablet cerrar={() => setNuevaTablet(false)} creada={() => void cargarGuardias()} />}
    {guardia && <VentanaTablet key={guardia.usuario} guardia={guardia} cerrar={() => setGuardia(null)} cambio={() => void cargarGuardias()} />}
    {resolviendo && <Ventana titulo={`Vincular el celular ${resolviendo.telefono ? celularLegible(resolviendo.telefono) : resolviendo.telefono_crudo}`} cerrar={cerrarResolver}><p className="ayuda">En la planilla figura como <strong>{resolviendo.nombre_excel}</strong>. Tocá el productor correcto; si no está, buscalo por nombre o código.</p>{errorVentana && <ErrorVisible mensaje={errorVentana} />}<label>Buscar otro productor<input value={consulta} onChange={e => void buscarProductores(e.target.value)} placeholder="Nombre o código" /></label><div className="contactos-lista">{resultados.length ? resultados.map(p => <button className="resultado-productor" key={p.clientecuit} onClick={() => void resolver(p)}><strong>{p.razonsocial}</strong><small>{p.codigos.join(", ")} · CUIT {cuitLegible(p.clientecuit)}{p.ultima_entrega ? ` · última entrega ${new Date(`${p.ultima_entrega}T12:00:00`).toLocaleDateString("es-AR")}` : ""}</small></button>) : <Vacio>{consulta.trim().length < 2 ? "Escribí al menos dos letras para buscar." : "No hay productores que coincidan."}</Vacio>}</div><div className="acciones"><button onClick={cerrarResolver}>Cancelar</button></div></Ventana>}
    {masivo === "vincular" && <Confirmacion abierto titulo={`¿Vincular ${porCaso.listo.length} celulares?`} detalle="Cada celular queda vinculado al productor que tiene el mismo nombre, con todos los permisos (ver informes, pedir turnos y administrar contactos), como al vincular uno a mano." confirmar={() => void vincularTodos()} cancelar={() => setMasivo(null)} />}
    {masivo === "descartar" && <Confirmacion abierto titulo={`¿Descartar ${porCaso.sin_numero.length} filas?`} detalle="Estas filas de la planilla no tienen un número de celular (tienen un nombre de persona). Se descartan; el celular del productor se puede cargar después." confirmar={() => void descartarSinNumero()} cancelar={() => setMasivo(null)} />}
    {descartando && <Ventana tamano="chica" titulo="Descartar teléfono" cerrar={() => setDescartando(null)}><form className="formulario-ventana" onSubmit={descartar}><p><strong>{descartando.nombre_excel}</strong> · {descartando.telefono ? celularLegible(descartando.telefono) : descartando.telefono_crudo}</p>{errorVentana && <ErrorVisible mensaje={errorVentana} />}<label>Motivo para descartarlo<input name="nota" required minLength={3} autoFocus /></label><div className="acciones"><button type="button" onClick={() => setDescartando(null)}>Cancelar</button><button className="peligro">Descartar</button></div></form></Ventana>}
  </>;
}
