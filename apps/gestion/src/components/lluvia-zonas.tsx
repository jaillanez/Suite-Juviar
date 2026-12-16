"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Confirmacion, ErrorVisible, Pestanas, Vacio, Ventana } from "./compartidos";

// Lluvia por zona y pedidos de los productores por el bot (infra/059).

type General = { zonas: string[]; pedido_habilitado: boolean; dias_busqueda: number; permite_hoy: boolean; hora_limite_hoy: number; pedidos_por_temporada: number; actualizado_por: string | null; actualizado_en: string | null };
type ProductorZona = { cuit: string; productor: string; zona: string | null; actualizado_por: string | null; actualizado_en: string | null; proximo_turno: string | null };
type Zonas = { productores: ProductorZona[]; resumen: { sin_zona: number; total: number } };
type TurnoPedido = { turno_id: number; fecha_original: string; fecha_nueva: string | null; fecha_actual: string; estado: string; camiones: number; camiones_usados: number; kg: number; cambiada_por: string | null; confirmacion: string | null };
type Pedido = { id: number; fecha: string; dia: string; clientecuit: string; productor: string; zona: string | null; creada_por: string; creada_en: string; revisada_por: string | null; revisada_en: string | null; deshecha_por: string | null; deshecha_en: string | null; turnos: TurnoPedido[]; se_puede_deshacer: boolean; por_que_no: string | null };
type Pedidos = { pedidos: Pedido[]; sin_revisar: number };
type DiaLibre = { fecha: string; dia: string; libre_kg: number };

const mensaje = (x: unknown) => x instanceof Error ? x.message : "No se pudo completar.";
const local = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const hoy = () => local(new Date());
const primeroDelMes = () => { const d = new Date(); return local(new Date(d.getFullYear(), d.getMonth(), 1)); };
const fechaCorta = (f: string) => new Date(`${f.slice(0, 10)}T12:00:00`).toLocaleDateString("es-AR", { weekday: "short", day: "2-digit", month: "2-digit" });
const fechaHora = (v: string | null) => v ? new Date(v).toLocaleString("es-AR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }) : "";
const celular = (actor: string | null) => actor?.startsWith("whatsapp:") ? `+${actor.slice(9)}` : actor ?? "";
const toneladas = (n: number) => `${(n / 1000).toLocaleString("es-AR", { maximumFractionDigits: 1 })} t`;
const SIN_ZONA = "__sin_zona__";

/** La lista de zonas de Parámetros (con los departamentos de siempre mientras carga). */
export function useZonas(): string[] {
  const [zonas, setZonas] = useState<string[]>([]);
  useEffect(() => { api<General>("turnos-bodega/lluvia/general").then((g) => setZonas(g.zonas)).catch(() => setZonas([])); }, []);
  return zonas;
}

/** Turnos que el productor corrió por lluvia desde el bot: la bodega los ve, los vuelve a su día o los pasa a otro. */
export function PedidosProductores({ sede, alCambiar }: { sede: string; alCambiar: (n: number) => void }) {
  const [vista, setVista] = useState<"sin_revisar" | "todos">("sin_revisar"); const [desde, setDesde] = useState(primeroDelMes());
  const [datos, setDatos] = useState<Pedidos | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [deshaciendo, setDeshaciendo] = useState<Pedido | null>(null); const [moviendo, setMoviendo] = useState<{ pedido: Pedido; turno: TurnoPedido } | null>(null);

  const leer = useCallback(() => api<Pedidos>(`turnos-bodega/lluvia/pedidos?sede=${sede}&vista=${vista}&desde=${desde || primeroDelMes()}`)
    .then((d) => { setDatos(d); setError(""); alCambiar(d.sin_revisar); }).catch((x) => setError(mensaje(x))), [sede, vista, desde, alCambiar]);
  useEffect(() => { leer(); }, [leer]);

  async function visto(p: Pedido) {
    setError(""); setAviso("");
    try { await api(`turnos-bodega/lluvia/pedidos/${p.id}/visto?sede=${sede}`, { method: "POST" }); await leer(); }
    catch (x) { setError(mensaje(x)); }
  }
  async function deshacer() {
    const p = deshaciendo; setDeshaciendo(null); if (!p) return; setError(""); setAviso("");
    try { await api(`turnos-bodega/lluvia/pedidos/${p.id}/deshacer?sede=${sede}`, { method: "POST" }); setAviso(`Los turnos de ${p.productor} volvieron al ${p.dia}. Se le avisa por WhatsApp.`); await leer(); }
    catch (x) { setError(mensaje(x)); }
  }

  return <>
    {error && <ErrorVisible mensaje={error} />}
    {aviso && <div className="aviso-exito" role="status">{aviso}</div>}
    <section className="tarjeta">
      <div className="titulo-fila">
        <Pestanas chica activa={vista} cambiar={setVista} opciones={[["sin_revisar", `Sin revisar (${datos?.sin_revisar ?? 0})`], ["todos", "Todos"]] as const} />
        {vista === "todos" && <label>Desde<input type="date" value={desde} max={hoy()} required onChange={(e) => setDesde(e.target.value || primeroDelMes())} /></label>}
      </div>
      <p className="ayuda">El productor pidió por WhatsApp correr su turno por lluvia y la suite lo pasó al próximo día con lugar en esta planta. Si no había lugar, el turno quedó suspendido en «Respuestas de productores» para reasignar.</p>
      {!datos ? <p className="ayuda">Leyendo…</p> : datos.pedidos.length === 0 ? <Vacio>{vista === "sin_revisar" ? "No hay pedidos nuevos de productores." : "No hay pedidos en esas fechas."}</Vacio> :
        <div className="tabla-scroll"><table><thead><tr><th>Productor</th><th>Pidió</th><th>Turnos</th><th></th></tr></thead><tbody>
          {datos.pedidos.map((p) => <tr key={p.id}>
            <td><strong>{p.productor}</strong><br /><small>CUIT {p.clientecuit} · {p.zona ?? "Sin zona"}</small></td>
            <td><small>{celular(p.creada_por)}<br />{fechaHora(p.creada_en)}</small></td>
            <td>{p.turnos.map((t) => <div key={t.turno_id}>
              {fechaCorta(t.fecha_original)} → {t.fecha_nueva ? <strong>{fechaCorta(t.fecha_nueva)}</strong> : <span className="estado estado-alerta">Sin lugar</span>}
              {" "}· {t.camiones} {t.camiones === 1 ? "camión" : "camiones"} ({toneladas(t.kg)}){t.cambiada_por ? <small> · lo cambió {t.cambiada_por}</small> : null}
              {!p.deshecha_en && t.fecha_nueva && t.estado === "activo" && t.camiones_usados === 0 && t.fecha_actual === t.fecha_nueva &&
                <> <button onClick={() => setMoviendo({ pedido: p, turno: t })}>Pasar a otro día</button></>}
            </div>)}</td>
            <td>
              {p.deshecha_en ? <small>Vuelto a su día por {p.deshecha_por}, {fechaHora(p.deshecha_en)}</small> : <div className="acciones">
                {!p.revisada_en ? <button className="primario" onClick={() => visto(p)}>Visto</button> : <small>Visto por {p.revisada_por}</small>}
                {p.se_puede_deshacer ? <button onClick={() => setDeshaciendo(p)}>Volver a su día</button> : <small>{p.por_que_no}</small>}
              </div>}
            </td>
          </tr>)}
        </tbody></table></div>}
    </section>
    <Confirmacion abierto={!!deshaciendo} cancelar={() => setDeshaciendo(null)} confirmar={deshacer}
      titulo="¿Volver los turnos a su día?" detalle={deshaciendo ? `Los turnos de ${deshaciendo.productor} vuelven al ${deshaciendo.dia}, como estaban. Le llega un WhatsApp avisándole.` : ""} />
    {moviendo && <MoverTurno sede={sede} pedido={moviendo.pedido} turno={moviendo.turno} cerrar={() => setMoviendo(null)}
      listo={async (dia) => { setMoviendo(null); setAviso(`El turno pasó al ${dia}. Al productor le llega un WhatsApp para que confirme.`); await leer(); }} />}
  </>;
}

function MoverTurno({ sede, pedido, turno, cerrar, listo }: { sede: string; pedido: Pedido; turno: TurnoPedido; cerrar: () => void; listo: (dia: string) => Promise<void> }) {
  const [dias, setDias] = useState<DiaLibre[] | null>(null); const [fecha, setFecha] = useState(""); const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false);
  useEffect(() => {
    api<DiaLibre[]>(`turnos-bodega/lluvia/pedidos/${pedido.id}/dias?sede=${sede}&turno_id=${turno.turno_id}`)
      .then((d) => { setDias(d); setFecha(d.find((x) => x.fecha !== turno.fecha_actual)?.fecha ?? ""); }).catch((x) => setError(mensaje(x)));
  }, [sede, pedido.id, turno.turno_id, turno.fecha_actual]);
  const opciones = (dias ?? []).filter((d) => d.fecha !== turno.fecha_actual);
  async function guardar() {
    if (!fecha) return; setOcupado(true); setError("");
    try { await api(`turnos-bodega/lluvia/pedidos/${pedido.id}/mover?sede=${sede}`, { method: "POST", body: JSON.stringify({ turno_id: turno.turno_id, fecha }) }); await listo(opciones.find((d) => d.fecha === fecha)?.dia ?? fecha); }
    catch (x) { setError(mensaje(x)); }
    setOcupado(false);
  }
  return <Ventana titulo={`Pasar a otro día · ${pedido.productor}`} tamano="chica" cerrar={cerrar}>
    {error && <ErrorVisible mensaje={error} />}
    <p className="ayuda">Hoy está el {fechaCorta(turno.fecha_actual)} ({turno.camiones} {turno.camiones === 1 ? "camión" : "camiones"}, {toneladas(turno.kg)}). Sólo se muestran los días con lugar.</p>
    {!dias ? <p className="ayuda">Buscando días con lugar…</p> : opciones.length === 0 ? <Vacio>No hay días con lugar en las próximas semanas.</Vacio> :
      <label>Día nuevo<select value={fecha} onChange={(e) => setFecha(e.target.value)}>{opciones.map((d) => <option key={d.fecha} value={d.fecha}>{d.dia} · quedan {toneladas(d.libre_kg)}</option>)}</select></label>}
    <div className="acciones"><button onClick={cerrar}>Cancelar</button><button className="primario" disabled={ocupado || !fecha} onClick={guardar}>Pasar a ese día</button></div>
  </Ventana>;
}

/** La zona de cada productor, puesta a mano. «Sin zona» primero; se pueden elegir varios y ponerles la misma. */
export function ZonasProductores() {
  const zonas = useZonas();
  const [filtro, setFiltro] = useState<"sin_zona" | "con_zona" | "todos">("sin_zona"); const [q, setQ] = useState(""); const [zona, setZona] = useState("");
  const [datos, setDatos] = useState<Zonas | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [elegidos, setElegidos] = useState<string[]>([]); const [destino, setDestino] = useState("");

  const leer = useCallback(() => {
    const params = new URLSearchParams({ filtro, q: q.trim() });
    if (filtro === "con_zona" && zona) params.set("zona", zona);
    return api<Zonas>(`turnos-bodega/lluvia/zonas/productores?${params}`).then((d) => { setDatos(d); setError(""); setElegidos([]); }).catch((x) => setError(mensaje(x)));
  }, [filtro, q, zona]);
  useEffect(() => { const t = setTimeout(leer, 250); return () => clearTimeout(t); }, [leer]);

  async function poner(cuits: string[], valor: string) {
    if (!cuits.length || !valor) return; setError(""); setAviso("");
    const nueva = valor === SIN_ZONA ? null : valor;
    try {
      const r = await api<{ cambiados: number }>("turnos-bodega/lluvia/zonas/productores", { method: "PUT", body: JSON.stringify({ cuits, zona: nueva }) });
      setAviso(`Listo: ${r.cambiados} ${r.cambiados === 1 ? "productor quedó" : "productores quedaron"} ${nueva ? `en ${nueva}` : "sin zona"}.`); await leer();
    } catch (x) { setError(mensaje(x)); }
  }
  const lista = datos?.productores ?? [];
  const todos = lista.length > 0 && elegidos.length === lista.length;
  return <>
    {error && <ErrorVisible mensaje={error} />}
    {aviso && <div className="aviso-exito" role="status">{aviso}</div>}
    <section className="tarjeta">
      <div className="titulo-fila">
        <Pestanas chica activa={filtro} cambiar={setFiltro} opciones={[["sin_zona", `Sin zona (${datos?.resumen.sin_zona ?? 0})`], ["con_zona", "Con zona"], ["todos", "Todos"]] as const} />
        {filtro === "con_zona" && <label>Zona<select value={zona} onChange={(e) => setZona(e.target.value)}><option value="">Todas</option>{zonas.map((z) => <option key={z}>{z}</option>)}</select></label>}
        <label>Buscar<input value={q} placeholder="Nombre o CUIT" onChange={(e) => setQ(e.target.value)} /></label>
      </div>
      <p className="ayuda">La zona sirve para el día de lluvia por zona: sólo se corren los turnos de los productores de las zonas donde llueve. Aparecen los productores con turnos de hoy en adelante, con oferta de esta temporada o que ya tienen zona.</p>
      {elegidos.length > 0 && <div className="form-linea">
        <span>{elegidos.length} {elegidos.length === 1 ? "elegido" : "elegidos"}</span>
        <label>Ponerles la zona<select value={destino} onChange={(e) => setDestino(e.target.value)}><option value="">Elegí…</option>{zonas.map((z) => <option key={z}>{z}</option>)}<option value={SIN_ZONA}>Sin zona</option></select></label>
        <button className="primario" disabled={!destino} onClick={() => poner(elegidos, destino)}>Aplicar</button>
      </div>}
      {!datos ? <p className="ayuda">Leyendo…</p> : lista.length === 0 ? <Vacio>{filtro === "sin_zona" ? "Todos los productores tienen zona." : "No hay productores con ese filtro."}</Vacio> :
        <div className="tabla-scroll"><table><thead><tr>
          <th><input type="checkbox" aria-label="Elegir todos" checked={todos} onChange={(e) => setElegidos(e.target.checked ? lista.map((p) => p.cuit) : [])} /></th>
          <th>Productor</th><th>Próximo turno</th><th>Zona</th></tr></thead><tbody>
          {lista.map((p) => <tr key={p.cuit}>
            <td><input type="checkbox" aria-label={`Elegir ${p.productor}`} checked={elegidos.includes(p.cuit)} onChange={(e) => setElegidos(e.target.checked ? [...elegidos, p.cuit] : elegidos.filter((c) => c !== p.cuit))} /></td>
            <td><strong>{p.productor}</strong><br /><small>CUIT {p.cuit}</small></td>
            <td>{p.proximo_turno ? fechaCorta(p.proximo_turno) : "—"}</td>
            <td><select aria-label={`Zona de ${p.productor}`} value={p.zona ?? SIN_ZONA} onChange={(e) => poner([p.cuit], e.target.value)}>
              <option value={SIN_ZONA}>Sin zona</option>{zonas.map((z) => <option key={z}>{z}</option>)}
              {p.zona && !zonas.includes(p.zona) && <option value={p.zona}>{p.zona} (ya no está en la lista)</option>}
            </select></td>
          </tr>)}
        </tbody></table></div>}
    </section>
  </>;
}

/** Parámetros de toda la suite: la lista de zonas y los límites del pedido por el bot. */
export function ParametrosZonasYPedidos() {
  const [datos, setDatos] = useState<General | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [zonasTexto, setZonasTexto] = useState(""); const [habilitado, setHabilitado] = useState(true); const [dias, setDias] = useState("6");
  const [permiteHoy, setPermiteHoy] = useState(true); const [hora, setHora] = useState("10"); const [pedidos, setPedidos] = useState("3");
  useEffect(() => {
    api<General>("turnos-bodega/lluvia/general").then((g) => {
      setDatos(g); setZonasTexto(g.zonas.join("\n")); setHabilitado(g.pedido_habilitado); setDias(String(g.dias_busqueda));
      setPermiteHoy(g.permite_hoy); setHora(String(g.hora_limite_hoy)); setPedidos(String(g.pedidos_por_temporada));
    }).catch((x) => setError(mensaje(x)));
  }, []);
  async function guardar() {
    setError(""); setAviso("");
    const zonas = zonasTexto.split("\n").map((z) => z.trim()).filter(Boolean);
    try {
      const g = await api<General>("turnos-bodega/lluvia/general", { method: "PUT", body: JSON.stringify({ zonas, pedido_habilitado: habilitado, dias_busqueda: Number(dias), permite_hoy: permiteHoy, hora_limite_hoy: Number(hora), pedidos_por_temporada: Number(pedidos) }) });
      setDatos(g); setZonasTexto(g.zonas.join("\n")); setAviso("Guardado.");
    } catch (x) { setError(mensaje(x)); }
  }
  return <section className="tarjeta">
    {error && <ErrorVisible mensaje={error} />}
    <div className="form-grid">
      <label>Zonas (una por renglón)<textarea rows={8} value={zonasTexto} onChange={(e) => setZonasTexto(e.target.value)} /></label>
      <div className="form-grid">
        <label className="casilla"><input type="checkbox" checked={habilitado} onChange={(e) => setHabilitado(e.target.checked)} />El productor puede pedir por WhatsApp que le corran el turno por lluvia</label>
        <label>Buscar lugar en los próximos (días hábiles)<input type="number" min="1" max="30" value={dias} onChange={(e) => setDias(e.target.value)} /></label>
        <label className="casilla"><input type="checkbox" checked={permiteHoy} onChange={(e) => setPermiteHoy(e.target.checked)} />También el turno de hoy</label>
        <label>El de hoy, hasta las (hora)<input type="number" min="1" max="24" value={hora} disabled={!permiteHoy} onChange={(e) => setHora(e.target.value)} /></label>
        <label>Pedidos por productor en la temporada<input type="number" min="0" max="50" value={pedidos} onChange={(e) => setPedidos(e.target.value)} /></label>
      </div>
    </div>
    <p className="ayuda">Cuando el productor lo pide, cada turno que todavía no entró pasa al primer día con lugar en la misma planta, sin domingos. Si no hay lugar en esos días, el turno se suspende y queda para reasignar. La bodega lo ve en «Pedidos de productores».</p>
    <div className="acciones"><button className="primario" onClick={guardar}>Guardar</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
    {datos?.actualizado_por && <p className="ayuda">Último cambio: {datos.actualizado_por}, {fechaHora(datos.actualizado_en)}.</p>}
  </section>;
}
