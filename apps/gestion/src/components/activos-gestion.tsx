"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { normalizarCodigo } from "@/lib/codigos";
import { abrirArchivo, api } from "@/lib/api";
import { hoyLocal } from "@/lib/fechas";
import { Confirmacion, ErrorVisible, FormularioVentana as Formulario, Pestanas, Tabla, Vacio, Ventana } from "./compartidos";
import { LectorCamara } from "./lector-camara";
import { archivoParaEnviar, CamposArchivo, RemitosGestion } from "./remitos-gestion";
import { dia, EditorRepuestos, MEDIDORES, PlanDelEquipo, PreventivoGestion, repuestosParaEnviar, type Medidor, type Repuesto, type RepuestoEditable } from "./preventivo-gestion";
import { PanolGestion, PedirVale, puedePedirPanol } from "./panol-gestion";
import { FiltroCentro, FormularioOC, GastosPorCentro, leerCentros, OrdenesTaller, OrdenesTrabajo, PedirOrden, puedeCargarOC, SelectorCentro, TextoOC, type CentroCosto, type DatosOC } from "./ordenes-gestion";

type Tipo = { id: string; nombre: string; prefijo: string };
type Sector = { id: string; nombre: string; bodega: string; bodega_nombre: string };
type Equipo = Record<string, unknown> & {
  codigo: string; tipo_id: string; tipo: string; descripcion: string; sector_id: string; sector: string;
  bodega: string; bodega_nombre: string;
  marca: string; modelo: string; numero_serie: string; estado: "EN_PLANTA" | "EN_TALLER" | "DE_BAJA";
  reparaciones: number; costo_reparaciones: number; costo_por_empresa: Record<string, number>; alta_en: string; alta_por: string;
  baja_motivo: string; baja_en: string | null; baja_por: string;
  fecha_instalacion: string | null; proveedor: string; garantia_hasta: string | null; valor: number | null;
  datos_tecnicos: string; importancia: "" | "alta" | "media" | "baja"; usa_horometro: boolean; horas_actuales: number | null;
  medidor?: Medidor; centro_costo_id?: string; centro_costo?: string; centro_costo_activo?: boolean;
};
type Lectura = { horas: number; fecha: string; actor: string; origen: string; medidor?: Medidor };
const ORIGEN_LECTURA: Record<string, string> = { mantenimiento: "Un mantenimiento", ficha: "La ficha", celular: "El celular", whatsapp: "WhatsApp" };
type Movimiento = { tipo: string; fecha: string; actor: string; desde_sector: string; hacia_sector: string; detalle: string };
type Adjunto = { id: string; clase: "presupuesto" | "factura"; tipo: string; nombre: string; monto: number | null; numero: string; origen: string; cargado_por: string; cargado_en: string };
type Reparacion = DatosOC & { id: string; ott: string; taller: string; motivo: string; salida_en: string; regreso_en: string | null; costo: number | null; trabajo_realizado: string; empresa: string | null; repuestos: Repuesto[]; adjuntos: Adjunto[] };
type LineaGasto = { fecha: string; origen: "taller" | "mantenimiento" | "panol"; ott: string; que: string; detalle: string; minutos: number | null; taller: number | null; repuestos: number; mano_de_obra: number | null; total: number; en_taller: boolean };
type Gastos = {
  codigo: string; descripcion: string; valor: number | null; taller: number; reparaciones: number; repuestos_taller: number; repuestos_propios: number;
  repuestos_panol?: number; vales_panol?: number;
  mantenimientos: number; minutos: number; sin_tiempo: number; costo_hora: number | null; mano_de_obra: number | null; total: number;
  porcentaje: number | null; evaluar_reemplazo: boolean; aviso_activo: boolean; porcentaje_aviso: number;
  movimientos?: LineaGasto[]; por_anio?: Array<{ anio: number; total: number; minutos: number }>;
};
type ParaReemplazo = { aviso_activo: boolean; porcentaje_aviso: number; costo_hora: number | null; equipos: Gastos[]; sin_valor: Gastos[] };
type ParametrosCostosDatos = { costo_hora: number | null; aviso_reemplazo: boolean; porcentaje_reemplazo: number; porcentaje_diferencia_oc?: number; actualizado_por: string; actualizado_en: string | null };
type Ficha = Equipo & { historial: Movimiento[]; detalle_reparaciones: Reparacion[]; lecturas_horometro: Lectura[] };

const ESTADOS = { EN_PLANTA: "En planta", EN_TALLER: "En taller externo", DE_BAJA: "De baja" };
const MOVIMIENTOS: Record<string, string> = { ALTA: "Alta", TRASLADO: "Traslado", SALIDA_TALLER: "Salida a taller", REGRESO_TALLER: "Regreso de taller", BAJA: "Baja" };
const BODEGAS: Record<string, string> = { chimbas: "Chimbas", "media-agua": "Media Agua", lavalle: "Lavalle" };
const EMPRESAS: Record<string, string> = { ENAV: "ENAV", JUVIAR: "Juviar" };
const ubicacion = (e: Equipo) => e.estado === "EN_TALLER" ? "En taller externo" : `${e.sector} · ${e.bodega_nombre}`;
const fecha = (v: string | null) => v ? new Date(v).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" }) : "—";
const pesos = (v: number) => v.toLocaleString("es-AR", { style: "currency", currency: "ARS" });
const mensaje = (x: unknown, defecto: string) => x instanceof Error ? x.message : defecto;
const IMPORTANCIAS: Record<string, string> = { alta: "Alta: si se para, se para la planta", media: "Media", baja: "Baja" };
const numeroHoras = (v: number) => v.toLocaleString("es-AR", { maximumFractionDigits: 1 });
const duracion = (minutos: number) => { const h = Math.floor(minutos / 60), m = minutos % 60; return !minutos ? "Sin tiempo anotado" : [h && `${h} h`, m && `${m} min`].filter(Boolean).join(" "); };
const CLASES_ADJUNTO: Record<Adjunto["clase"], string> = { presupuesto: "Presupuesto", factura: "Factura" };
const textoAdjunto = (a: Adjunto) => `${CLASES_ADJUNTO[a.clase]}${a.numero ? ` ${a.numero}` : ""}${a.monto != null ? ` · ${pesos(a.monto)}` : ""}${a.tipo === "application/pdf" ? " (PDF)" : ""}`;

/** Aviso de «¿reparar o comprar?» arriba de la ficha, en cualquier pestaña. */
function AvisoReemplazo({ gastos, cargarValor }: { gastos: Gastos; cargarValor?: () => void }) {
  if (gastos.evaluar_reemplazo && gastos.valor != null) return <div className="aviso-faltantes" role="alert">
    <strong>¿Conviene repararlo o comprar uno nuevo?</strong> Lo gastado en este equipo ({pesos(gastos.total)}) ya es el {gastos.porcentaje} % de su valor ({pesos(gastos.valor)}). El aviso sale desde el {gastos.porcentaje_aviso} %, como se eligió en Parámetros. Antes de la próxima reparación, evaluá si sigue valiendo la pena.
  </div>;
  if (gastos.aviso_activo && gastos.valor == null && gastos.total > 0) return <p className="ayuda">Cargá el valor del equipo para comparar lo gastado ({pesos(gastos.total)}) con lo que vale.{cargarValor && <> <button className="boton-chico" onClick={cargarValor}>Cargar el valor</button></>}</p>;
  return null;
}

/** Lo invertido en el equipo: talleres, repuestos y tiempo propio, con cada gasto y el total por año. */
function GastosDelEquipo({ gastos }: { gastos: Gastos }) {
  const tiempo = `${duracion(gastos.minutos)}${gastos.sin_tiempo ? ` (${gastos.sin_tiempo === 1 ? "un mantenimiento" : `${gastos.sin_tiempo} mantenimientos`} sin tiempo anotado)` : ""}`;
  return <>
    <dl className="ficha">
      <div><dt>Talleres externos</dt><dd>{pesos(gastos.taller)} · {gastos.reparaciones === 1 ? "1 reparación" : `${gastos.reparaciones} reparaciones`}</dd></div>
      <div><dt>Repuestos que cambió el taller</dt><dd>{pesos(gastos.repuestos_taller)} <small className="ayuda">(aparte de su factura)</small></dd></div>
      <div><dt>Repuestos de mantenimientos en planta</dt><dd>{pesos(gastos.repuestos_propios)} · {gastos.mantenimientos === 1 ? "1 mantenimiento" : `${gastos.mantenimientos} mantenimientos`}</dd></div>
      <div><dt>Repuestos del pañol</dt><dd>{pesos(gastos.repuestos_panol ?? 0)} · {gastos.vales_panol === 1 ? "1 vale" : `${gastos.vales_panol ?? 0} vales`} <small className="ayuda">(al último precio de ingreso, menos lo devuelto)</small></dd></div>
      <div><dt>Tiempo de trabajo propio</dt><dd>{tiempo}{gastos.mano_de_obra != null ? ` · ${pesos(gastos.mano_de_obra)} (a ${pesos(gastos.costo_hora ?? 0)} la hora)` : gastos.minutos ? " · sin costo: el valor de la hora se carga en Parámetros" : ""}</dd></div>
      <div><dt>Total invertido</dt><dd><strong>{pesos(gastos.total)}</strong></dd></div>
      <div><dt>Valor del equipo</dt><dd>{gastos.valor != null ? pesos(gastos.valor) : "Sin cargar: cargá el valor del equipo para comparar"}</dd></div>
      <div><dt>Lo invertido sobre el valor</dt><dd>{gastos.porcentaje != null ? `${gastos.porcentaje.toLocaleString("es-AR")} %${gastos.aviso_activo ? ` (el aviso sale desde el ${gastos.porcentaje_aviso} %)` : ""}` : "—"}</dd></div>
      {!!gastos.por_anio?.length && <div><dt>Por año</dt><dd>{gastos.por_anio.map(a => `${a.anio}: ${pesos(a.total)}`).join(" · ")}</dd></div>}
    </dl>
    {gastos.movimientos?.length ? <Tabla etiqueta="Gastos del equipo" filas={gastos.movimientos as Array<LineaGasto & Record<string, unknown>>} columnas={[
      { clave: "fecha", titulo: "Fecha", valor: x => dia(x.fecha) },
      { clave: "que", titulo: "Qué", valor: x => <>{x.que}{x.ott && <><br /><small>{x.ott}</small></>}</> },
      { clave: "detalle", titulo: "Detalle", valor: x => x.detalle || "—" },
      { clave: "taller", titulo: "Taller", valor: x => x.origen !== "taller" ? "—" : x.taller == null ? "Todavía en el taller" : pesos(x.taller) },
      { clave: "repuestos", titulo: "Repuestos", valor: x => x.repuestos ? pesos(x.repuestos) : "—" },
      { clave: "minutos", titulo: "Tiempo", valor: x => x.minutos ? duracion(x.minutos) : "—" },
      { clave: "mano_de_obra", titulo: "Mano de obra", valor: x => x.mano_de_obra != null ? pesos(x.mano_de_obra) : "—" },
      { clave: "total", titulo: "Total", valor: x => pesos(x.total) },
    ]} /> : <Vacio>Todavía no hay gastos anotados para este equipo.</Vacio>}
  </>;
}

/** Datos de la ficha ampliada que salen de un formulario (todos opcionales). */
function datosFicha(f: FormData) {
  const texto = (n: string) => String(f.get(n) ?? "").trim();
  const usa = f.get("usa_horometro") === "on"; const horas = texto("horas_actuales"); const valor = texto("valor"); const medidor = texto("medidor");
  return {
    fecha_instalacion: texto("fecha_instalacion") || null, garantia_hasta: texto("garantia_hasta") || null, proveedor: texto("proveedor"),
    valor: valor ? Number(valor) : null, datos_tecnicos: texto("datos_tecnicos"), importancia: texto("importancia"), usa_horometro: usa,
    ...(usa && medidor ? { medidor } : {}),
    ...(usa && horas ? { horas_actuales: Number(horas) } : {}),
    ...(f.has("centro_costo_id") ? { centro_costo_id: texto("centro_costo_id") } : {}),
  };
}

function CamposFicha({ equipo, fechaPorDefecto }: { equipo?: Equipo; fechaPorDefecto?: string }) {
  const [usa, setUsa] = useState(equipo?.usa_horometro ?? false);
  const [medidor, setMedidor] = useState<Medidor>(equipo?.medidor ?? "horas");
  const mismo = medidor === (equipo?.medidor ?? "horas");
  return <>
    <div className="campos-en-linea">
      <label>Fecha de compra o instalación<input name="fecha_instalacion" type="date" max={hoyLocal()} defaultValue={equipo?.fecha_instalacion ?? fechaPorDefecto ?? ""} /></label>
      <label>Garantía hasta<input name="garantia_hasta" type="date" defaultValue={equipo?.garantia_hasta ?? ""} /></label>
    </div>
    <div className="campos-en-linea">
      <label>Proveedor<input name="proveedor" maxLength={120} defaultValue={equipo?.proveedor} /></label>
      <label>Valor ($)<input name="valor" type="number" min={0} step="0.01" defaultValue={equipo?.valor ?? ""} /></label>
    </div>
    <label>Importancia<select name="importancia" defaultValue={equipo?.importancia ?? ""}><option value="">Sin cargar</option>{Object.entries(IMPORTANCIAS).map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
    <label className="tilde"><input type="checkbox" name="usa_horometro" checked={usa} onChange={e => setUsa(e.target.checked)} /> Tiene contador de uso (horómetro, contador de ciclos o cuentakilómetros)</label>
    {usa && <div className="campos-en-linea">
      <label>Qué cuenta<select name="medidor" value={medidor} onChange={e => setMedidor(e.target.value as Medidor)}>
        <option value="horas">Horas de uso (horómetro)</option><option value="ciclos">Ciclos (contador de ciclos)</option><option value="km">Kilómetros (cuentakilómetros)</option>
      </select></label>
      <label>Lo que marca ahora ({MEDIDORES[medidor].unidad}){mismo && equipo?.horas_actuales != null ? ` (última: ${numeroHoras(equipo.horas_actuales)})` : ""}<input key={medidor} name="horas_actuales" type="number" min={0} step="any" defaultValue={mismo ? equipo?.horas_actuales ?? "" : ""} /></label>
    </div>}
    {usa && equipo?.usa_horometro && !mismo && <p className="ayuda">Al cambiar lo que cuenta, la lectura anterior deja de usarse para calcular los vencimientos.</p>}
    <label>Datos técnicos<textarea name="datos_tecnicos" maxLength={2000} rows={3} defaultValue={equipo?.datos_tecnicos} placeholder="Potencia, caudal, tensión, medidas de sellos y rodamientos…" /></label>
  </>;
}

function lugar(m: Movimiento) {
  if (m.tipo === "TRASLADO") return `${m.desde_sector} → ${m.hacia_sector}`;
  if (m.tipo === "SALIDA_TALLER") return `Sale de ${m.desde_sector}`;
  if (m.tipo === "BAJA") return `Estaba en ${m.desde_sector}`;
  return `A ${m.hacia_sector}`;
}

function SelectorSector({ sectores, nombre = "sector_id", excluir, etiqueta = "Sector" }: { sectores: Sector[]; nombre?: string; excluir?: string; etiqueta?: string }) {
  return <label>{etiqueta}<select name={nombre} required defaultValue="">
    <option value="" disabled>Elegí un sector</option>
    {Object.entries(BODEGAS).map(([id, bodega]) => {
      const propios = sectores.filter(s => s.bodega === id && s.id !== excluir);
      return propios.length ? <optgroup key={id} label={bodega}>{propios.map(s => <option key={s.id} value={s.id}>{s.nombre}</option>)}</optgroup> : null;
    })}
  </select></label>;
}

function VentanaEquipo({ codigo, sectores, centros, perfil, cerrar, cambio, vistaInicial = "datos" }: { codigo: string; sectores: Sector[]; centros: CentroCosto[]; perfil: string; cerrar: () => void; cambio: () => void; vistaInicial?: "datos" | "gastos" | "reparaciones" }) {
  const [ficha, setFicha] = useState<Ficha | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [accion, setAccion] = useState<"traslado" | "taller" | "regreso" | "editar" | "etiqueta" | "baja" | "horas" | "ot" | "vale" | null>(null);
  const [ocDe, setOcDe] = useState<Reparacion | null>(null);
  const [vista, setVista] = useState<"datos" | "gastos" | "preventivo" | "reparaciones" | "historial">(vistaInicial);
  const [gastos, setGastos] = useState<Gastos | null>(null); const [adjuntando, setAdjuntando] = useState<Reparacion | null>(null);
  const [repuestos, setRepuestos] = useState<RepuestoEditable[]>([]);
  const ruta = `activos/equipos/${encodeURIComponent(codigo)}`;

  async function cargar() {
    try { setFicha(await api<Ficha>(ruta)); setError(""); } catch (x) { setError(mensaje(x, "No se pudo leer el equipo.")); }
    api<Gastos>(`${ruta}/gastos`).then(setGastos).catch(() => setGastos(null));
  }
  useEffect(() => { void cargar(); }, [codigo]);

  async function hecho(texto: string) { setAccion(null); setAviso(texto); await cargar(); cambio(); }
  const enviar = (sufijo: string, cuerpo: unknown, metodo = "POST") => api(`${ruta}${sufijo}`, { method: metodo, body: JSON.stringify(cuerpo) });
  const medidorFicha = MEDIDORES[ficha?.medidor ?? "horas"];

  return <Ventana titulo={ficha ? `${ficha.codigo} · ${ficha.descripcion}` : codigo} tamano="amplia" cerrar={cerrar}>
    {error && <ErrorVisible mensaje={error} />}
    {aviso && <p className="aviso-exito">{aviso}</p>}
    {!ficha ? !error && <p className="ayuda">Cargando…</p> : <>
      <div className="cabecera-ficha">
        <span className={`estado estado-equipo-${ficha.estado.toLowerCase()}`}>{ESTADOS[ficha.estado]}</span>
        <span className="ayuda">{ficha.tipo} · {ubicacion(ficha)}</span>
      </div>
      {gastos && ficha.estado !== "DE_BAJA" && <AvisoReemplazo gastos={gastos} cargarValor={() => { setAviso(""); setAccion("editar"); }} />}
      <div className="acciones acciones-ficha">
        {ficha.estado !== "DE_BAJA" && <>
          <button onClick={() => { setAviso(""); setAccion("etiqueta"); }}>Imprimir etiqueta</button>
          <button onClick={() => { setAviso(""); setAccion("editar"); }}>Editar datos</button>
          <button onClick={() => { setAviso(""); setAccion("ot"); }}>Pedir orden de trabajo</button>
          {puedePedirPanol(perfil) && <button onClick={() => { setAviso(""); setAccion("vale"); }}>Pedir al pañol</button>}
        </>}
        {ficha.estado === "EN_PLANTA" && <>
          <button className="peligro" onClick={() => { setAviso(""); setAccion("baja"); }}>Dar de baja</button>
          <button onClick={() => { setAviso(""); setAccion("taller"); }}>Enviar a taller</button>
          <button className="primario" onClick={() => { setAviso(""); setAccion("traslado"); }}>Trasladar</button>
        </>}
        {ficha.estado === "EN_TALLER" && <button className="primario" onClick={() => { setAviso(""); setRepuestos([]); setAccion("regreso"); }}>Registrar regreso</button>}
      </div>
      <div className="pestanas pestanas-chicas">
        {(["datos", "gastos", "preventivo", "reparaciones", "historial"] as const).map(v => <button key={v} className={vista === v ? "activo" : ""} onClick={() => setVista(v)}>
          {v === "datos" ? "Datos" : v === "gastos" ? "Gastos" : v === "preventivo" ? "Preventivo" : v === "reparaciones" ? `Reparaciones (${ficha.detalle_reparaciones.length})` : `Historial (${ficha.historial.length})`}</button>)}
      </div>
      {vista === "datos" && <dl className="ficha">
        <div><dt>Tipo</dt><dd>{ficha.tipo}</dd></div>
        <div><dt>Ubicación</dt><dd>{ubicacion(ficha)}</dd></div>
        <div><dt>Centro de costos</dt><dd>{ficha.centro_costo ? `${ficha.centro_costo}${ficha.centro_costo_activo === false ? " (de baja)" : ""}` : "Sin cargar"}</dd></div>
        <div><dt>Marca y modelo</dt><dd>{[ficha.marca, ficha.modelo].filter(Boolean).join(" ") || "—"}</dd></div>
        <div><dt>Número de serie</dt><dd>{ficha.numero_serie || "—"}</dd></div>
        <div><dt>Reparaciones externas</dt><dd>{ficha.reparaciones} · {pesos(ficha.costo_reparaciones)}</dd></div>
        <div><dt>Gasto imputado</dt><dd>{Object.entries(EMPRESAS).map(([id, n]) => `${n} ${pesos(ficha.costo_por_empresa[id] ?? 0)}`).join(" · ")}</dd></div>
        <div><dt>Alta</dt><dd>{ficha.alta_por} · {fecha(ficha.alta_en)}</dd></div>
        <div><dt>Compra o instalación</dt><dd>{dia(ficha.fecha_instalacion)}</dd></div>
        <div><dt>Proveedor</dt><dd>{ficha.proveedor || "—"}</dd></div>
        <div><dt>Garantía</dt><dd>{ficha.garantia_hasta ? `${ficha.garantia_hasta < hoyLocal() ? "Venció el" : "Hasta el"} ${dia(ficha.garantia_hasta)}` : "—"}</dd></div>
        <div><dt>Valor</dt><dd>{ficha.valor != null ? pesos(ficha.valor) : "—"}</dd></div>
        <div><dt>Importancia</dt><dd>{ficha.importancia ? IMPORTANCIAS[ficha.importancia] : "—"}</dd></div>
        <div><dt>Contador de uso</dt><dd>{ficha.usa_horometro ? <>{medidorFicha.nombre}: {ficha.horas_actuales != null ? `${numeroHoras(ficha.horas_actuales)} ${medidorFicha.unidad}` : "sin lectura cargada"}{ficha.estado !== "DE_BAJA" && <> · <button className="boton-chico" onClick={() => { setAviso(""); setAccion("horas"); }}>Cargar lectura</button></>}</> : "No tiene"}</dd></div>
        {ficha.estado === "DE_BAJA" && <div><dt>Baja</dt><dd>{ficha.baja_motivo} · {ficha.baja_por} · {fecha(ficha.baja_en)}</dd></div>}
        {ficha.datos_tecnicos && <div className="ficha-ancha"><dt>Datos técnicos</dt><dd className="texto-libre">{ficha.datos_tecnicos}</dd></div>}
      </dl>}
      {vista === "datos" && ficha.usa_horometro && ficha.lecturas_horometro.length > 0 && <><h3>Lecturas del contador</h3><Tabla etiqueta="Lecturas del contador" filas={ficha.lecturas_horometro.map(l => ({ ...l }))} columnas={[
        { clave: "fecha", titulo: "Fecha", valor: l => fecha(l.fecha) },
        { clave: "horas", titulo: "Marcaba", valor: l => `${numeroHoras(l.horas)} ${MEDIDORES[l.medidor ?? "horas"].unidad}` },
        { clave: "origen", titulo: "Cargada en", valor: l => ORIGEN_LECTURA[l.origen] ?? l.origen },
        { clave: "actor", titulo: "Usuario" },
      ]} /></>}
      {vista === "gastos" && (gastos ? <GastosDelEquipo gastos={gastos} /> : <p className="ayuda">Cargando…</p>)}
      {vista === "preventivo" && <PlanDelEquipo codigo={ficha.codigo} perfil={perfil} cambio={() => { void cargar(); cambio(); }} />}
      {vista === "reparaciones" && (ficha.detalle_reparaciones.length ? <Tabla etiqueta="Reparaciones externas" filas={ficha.detalle_reparaciones as Array<Reparacion & Record<string, unknown>>} columnas={[
        { clave: "ott", titulo: "Orden de taller", valor: r => r.ott || "—" },
        { clave: "taller", titulo: "Taller" },
        { clave: "motivo", titulo: "Motivo" },
        { clave: "salida_en", titulo: "Salió", valor: r => fecha(r.salida_en) },
        { clave: "regreso_en", titulo: "Volvió", valor: r => r.regreso_en ? fecha(r.regreso_en) : "En el taller" },
        { clave: "costo", titulo: "Costo", valor: r => r.costo === null ? "—" : pesos(r.costo) },
        { clave: "empresa", titulo: "Factura a", valor: r => r.empresa ? EMPRESAS[r.empresa] ?? r.empresa : "—" },
        { clave: "oc_numero", titulo: "Orden de compra", valor: r => <span className="acciones"><TextoOC r={r} />{puedeCargarOC(perfil) && <button className="boton-chico" onClick={() => { setAviso(""); setOcDe(r); }}>{r.oc_numero ? "Corregir OC" : "Cargar OC"}</button>}</span> },
        { clave: "trabajo_realizado", titulo: "Trabajo", valor: r => r.trabajo_realizado || "—" },
        { clave: "repuestos", titulo: "Repuestos", valor: r => r.repuestos?.length ? r.repuestos.map(x => `${x.cantidad} × ${x.descripcion}${x.costo != null ? ` (${pesos(x.costo)})` : ""}`).join(", ") : "—" },
        { clave: "adjuntos", titulo: "Presupuesto y factura", valor: r => <span className="acciones">
          {(r.adjuntos ?? []).map(a => <button key={a.id} className="boton-chico" title={`Cargado por ${a.cargado_por} · ${fecha(a.cargado_en)}${a.origen === "whatsapp" ? " · llegó por WhatsApp" : ""}`} onClick={() => void abrirArchivo(`activos/reparaciones/${r.id}/adjuntos/${a.id}`).catch(x => setError(mensaje(x, "No se pudo abrir.")))}>{textoAdjunto(a)}</button>)}
          {ficha.estado !== "DE_BAJA" && (r.adjuntos ?? []).length < 10 && <button className="boton-chico" onClick={() => { setAviso(""); setAdjuntando(r); }}>Adjuntar</button>}
        </span> },
      ]} /> : <Vacio>Nunca salió a un taller externo.</Vacio>)}
      {vista === "historial" && <Tabla etiqueta="Historial de movimientos" filas={ficha.historial as Array<Movimiento & Record<string, unknown>>} columnas={[
        { clave: "fecha", titulo: "Fecha", valor: m => fecha(m.fecha) },
        { clave: "tipo", titulo: "Movimiento", valor: m => MOVIMIENTOS[m.tipo] ?? m.tipo },
        { clave: "hacia_sector", titulo: "Lugar", valor: lugar },
        { clave: "detalle", titulo: "Nota", valor: m => m.detalle || "—" },
        { clave: "actor", titulo: "Usuario" },
      ]} />}

      {accion === "traslado" && <Formulario titulo="Trasladar equipo" boton="Trasladar" cerrar={() => setAccion(null)} enviar={async f => { await enviar("/traslado", { sector_id: f.get("sector_id"), detalle: f.get("detalle") }); await hecho("Traslado registrado."); }}>
        <p className="ayuda">Está en {ubicacion(ficha)}.</p>
        <SelectorSector sectores={sectores} excluir={ficha.sector_id} etiqueta="Nuevo sector" />
        <label>Nota (opcional)<input name="detalle" maxLength={200} /></label>
      </Formulario>}
      {accion === "taller" && <Formulario titulo="Enviar a taller externo" boton="Registrar salida" cerrar={() => setAccion(null)} enviar={async f => { await enviar("/taller", { taller: f.get("taller"), motivo: f.get("motivo") }); await hecho("Salida a taller registrada."); }}>
        <label>Taller<input name="taller" required maxLength={120} autoFocus /></label>
        <label>Motivo<input name="motivo" required maxLength={300} /></label>
      </Formulario>}
      {accion === "regreso" && <Formulario titulo={`Regreso del taller${ficha.detalle_reparaciones.find(r => !r.regreso_en)?.ott ? ` · ${ficha.detalle_reparaciones.find(r => !r.regreso_en)?.ott}` : ""}`} boton="Registrar regreso" cerrar={() => setAccion(null)} enviar={async f => { await enviar("/regreso", { costo: Number(f.get("costo")), empresa: f.get("empresa"), trabajo_realizado: f.get("trabajo"), sector_id: f.get("sector_id"), repuestos: repuestosParaEnviar(repuestos), factura: await archivoParaEnviar(f) }); await hecho("Regreso registrado."); }} tamano="ancha">
        <label>Costo de la reparación ($)<input name="costo" type="number" min={0} step="0.01" required autoFocus /></label>
        <label>Empresa a la que va la factura<select name="empresa" required defaultValue=""><option value="" disabled>Elegí la empresa</option>{Object.entries(EMPRESAS).map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
        <label>Trabajo realizado<input name="trabajo" maxLength={500} /></label>
        <SelectorSector sectores={sectores} etiqueta="Vuelve al sector" />
        <EditorRepuestos repuestos={repuestos} cambiar={setRepuestos} ayuda="Lo que cambió el taller, para tenerlo anotado. Si el repuesto ya está en la factura del taller, dejá el costo vacío para no contarlo dos veces." />
        <CamposArchivo leyenda="Factura o remito valorizado del taller (opcional)" ayuda="Sacale una foto con la cámara o elegí el PDF que mandó el taller. Queda guardado con la reparación." />
      </Formulario>}
      {adjuntando && <Formulario titulo={`Adjuntar a ${adjuntando.ott || "la reparación"}`} boton="Adjuntar" tamano="ancha" cerrar={() => setAdjuntando(null)} enviar={async f => {
        const archivo = await archivoParaEnviar(f);
        if (!archivo) throw new Error("Elegí la foto o el PDF.");
        await api(`activos/reparaciones/${adjuntando.id}/adjuntos`, { method: "POST", body: JSON.stringify({ clase: f.get("clase"), ...archivo }) });
        setAdjuntando(null); await hecho("Papel adjuntado a la reparación.");
      }}>
        <p className="ayuda">{adjuntando.taller} · {adjuntando.motivo}</p>
        <label>Qué es<select name="clase" required defaultValue={adjuntando.regreso_en ? "factura" : "presupuesto"}><option value="presupuesto">Presupuesto del proveedor</option><option value="factura">Factura o remito valorizado</option></select></label>
        <CamposArchivo leyenda="Archivo" requerido ayuda="Una foto (JPG, PNG o WEBP) o un PDF de hasta 10 MB." />
      </Formulario>}
      {accion === "horas" && <Formulario titulo={`Cargar lectura del ${medidorFicha.nombre}`} boton="Guardar" cerrar={() => setAccion(null)} enviar={async f => { await enviar("/horometro", { horas: Number(f.get("horas")) }); await hecho("Lectura cargada."); }}>
        <p className="ayuda">Queda anotado con la fecha y quién lo cargó.{ficha.horas_actuales != null ? ` La última lectura fue ${numeroHoras(ficha.horas_actuales)} ${medidorFicha.unidad}.` : ""}</p>
        <label>Lo que marca ahora ({medidorFicha.unidad})<input name="horas" type="number" min={0} step="any" required autoFocus /></label>
      </Formulario>}
      {accion === "editar" && <Formulario titulo="Editar datos" boton="Guardar" tamano="ancha" cerrar={() => setAccion(null)} enviar={async f => { await enviar("", { descripcion: f.get("descripcion"), marca: f.get("marca"), modelo: f.get("modelo"), numero_serie: f.get("numero_serie"), ...datosFicha(f) }, "PUT"); await hecho("Datos guardados."); }}>
        <label>Descripción<input name="descripcion" required maxLength={120} defaultValue={ficha.descripcion} /></label>
        <label>Marca<input name="marca" maxLength={60} defaultValue={ficha.marca} /></label>
        <label>Modelo<input name="modelo" maxLength={60} defaultValue={ficha.modelo} /></label>
        <label>Número de serie<input name="numero_serie" maxLength={60} defaultValue={ficha.numero_serie} /></label>
        <SelectorCentro centros={centros} actual={ficha.centro_costo_id ?? ""} />
        <CamposFicha equipo={ficha} />
      </Formulario>}
      {accion === "vale" && <PedirVale codigo={ficha.codigo} cerrar={() => setAccion(null)} guardado={v => { setAccion(null); setAviso(`Se pidió el ${v.vale} al pañol.${v.sin_stock ? " Ojo: no alcanza el stock de algún insumo." : ""}`); }} />}
      {accion === "ot" && <PedirOrden codigo={ficha.codigo} cerrar={() => setAccion(null)} guardado={ot => { setAccion(null); setAviso(`Se pidió la ${ot.ot}. ${ot.aviso}`); }} />}
      {ocDe && <FormularioOC reparacion={ocDe} cerrar={() => setOcDe(null)} guardado={() => { setOcDe(null); void hecho("Orden de compra guardada."); }} />}
      {accion === "baja" && <Formulario titulo="Dar de baja" boton="Dar de baja" cerrar={() => setAccion(null)} enviar={async f => { await enviar("/baja", { motivo: f.get("motivo") }); await hecho("Equipo dado de baja."); }}>
        <p className="ayuda">El equipo sigue en la lista marcado «De baja», con todo su historial. Ya no se puede trasladar ni mandar a taller.</p>
        <label>Motivo<input name="motivo" required maxLength={300} autoFocus placeholder="Se reemplazó por una nueva" /></label>
      </Formulario>}
      {accion === "etiqueta" && <Formulario titulo="Imprimir etiqueta" boton="Imprimir" cerrar={() => setAccion(null)} enviar={async f => { await enviar("/etiqueta", { copias: Number(f.get("copias")) }); await hecho("Etiqueta enviada a la impresora."); }}>
        <p className="ayuda">Código de barras {ficha.codigo}.</p>
        <label>Copias<input name="copias" type="number" min={1} max={50} defaultValue={1} required /></label>
      </Formulario>}
    </>}
  </Ventana>;
}

function Catalogo<T extends Record<string, unknown> & { id: string; nombre: string }>({ titulo, ayuda, nuevo, items, ruta, columnas, campos, cambio, filtro }: {
  titulo: string; ayuda: string; nuevo: string; items: T[]; ruta: string;
  columnas: Array<{ clave: keyof T; titulo: string; valor?: (fila: T) => React.ReactNode }>;
  campos: (item?: T) => React.ReactNode; cambio: () => void; filtro?: React.ReactNode;
}) {
  const [editando, setEditando] = useState<T | "nuevo" | null>(null); const [borrando, setBorrando] = useState<T | null>(null); const [error, setError] = useState("");
  async function borrar(item: T) {
    setError("");
    try { await api(`${ruta}/${item.id}`, { method: "DELETE" }); cambio(); } catch (x) { setError(mensaje(x, "No se pudo eliminar.")); }
  }
  return <section className="tarjeta">
    <div className="titulo-fila"><div><h2>{titulo}</h2><p className="ayuda">{ayuda}</p></div><button className="primario" onClick={() => setEditando("nuevo")}>{nuevo}</button></div>
    {error && <ErrorVisible mensaje={error} />}
    {filtro}
    {items.length ? <Tabla etiqueta={titulo} filas={items} porPagina={15} alElegir={setEditando} columnas={[...columnas, {
      clave: "id", titulo: "", valor: item => <div className="acciones-fila">
        <button onClick={e => { e.stopPropagation(); setEditando(item); }}>Editar</button>
        <button className="peligro" onClick={e => { e.stopPropagation(); setBorrando(item); }}>Eliminar</button>
      </div>,
    }]} /> : <Vacio>Todavía no hay ninguno cargado.</Vacio>}
    {editando && <Formulario titulo={editando === "nuevo" ? nuevo : `Editar ${editando.nombre}`} boton="Guardar" cerrar={() => setEditando(null)} enviar={async f => {
      const cuerpo = JSON.stringify(Object.fromEntries(f.entries()));
      await (editando === "nuevo" ? api(ruta, { method: "POST", body: cuerpo }) : api(`${ruta}/${editando.id}`, { method: "PUT", body: cuerpo }));
      setEditando(null); cambio();
    }}>{campos(editando === "nuevo" ? undefined : editando)}</Formulario>}
    <Confirmacion abierto={borrando !== null} titulo="Eliminar" detalle={`Se elimina «${borrando?.nombre}». Sólo se puede si no tiene equipos cargados.`} cancelar={() => setBorrando(null)} confirmar={() => { const item = borrando!; setBorrando(null); void borrar(item); }} />
  </section>;
}

export function ActivosGestion({ perfil }: { perfil: string }) {
  // Compras carga la orden de compra de las OTT y ve el stock del pañol: no entra al resto de Mantenimiento.
  if (perfil === "COMPRAS") return <ActivosCompras perfil={perfil} />;
  // El pañolero sólo trabaja en el pañol.
  if (perfil === "PANOL") return <PanolGestion perfil={perfil} />;
  return <ActivosMantenimiento perfil={perfil} />;
}

function ActivosCompras({ perfil }: { perfil: string }) {
  const [pestana, setPestana] = useState<"ott" | "panol">("ott");
  return <>
    <Pestanas opciones={[["ott", "Órdenes de taller"], ["panol", "Pañol"]] as const} activa={pestana} cambiar={setPestana} />
    {pestana === "ott" && <OrdenesTaller perfil={perfil} />}
    {pestana === "panol" && <PanolGestion perfil={perfil} />}
    {pestana === "panol" && <PanolGestion perfil={perfil} />}
  </>;
}

function ActivosMantenimiento({ perfil }: { perfil: string }) {
  const [pestana, setPestana] = useState<"equipos" | "ot" | "preventivo" | "panol" | "remitos" | "ott" | "gastos" | "tipos" | "sectores" | "reparados">("equipos");
  const [centros, setCentros] = useState<CentroCosto[]>([]); const [filtroCentro, setFiltroCentro] = useState(""); const [totalesCentro, setTotalesCentro] = useState(false);
  const [filtroBodegaSector, setFiltroBodegaSector] = useState("");
  const [tipos, setTipos] = useState<Tipo[]>([]); const [sectores, setSectores] = useState<Sector[]>([]);
  const [equipos, setEquipos] = useState<Equipo[] | null>(null); const [masReparados, setMasReparados] = useState<Equipo[]>([]);
  const [filtroTipo, setFiltroTipo] = useState(""); const [filtroSector, setFiltroSector] = useState(""); const [filtroBodega, setFiltroBodega] = useState("");
  const [error, setError] = useState(""); const [errorLectura, setErrorLectura] = useState("");
  const [abierto, setAbierto] = useState<string | null>(null); const [alta, setAlta] = useState(false);
  const [camara, setCamara] = useState(false); const [vistaAbierto, setVistaAbierto] = useState<"datos" | "gastos" | "reparaciones">("datos");
  const [reemplazo, setReemplazo] = useState<ParaReemplazo | null>(null); const [subReparados, setSubReparados] = useState<"evaluar" | "mas">("evaluar");
  const lector = useRef<HTMLInputElement>(null);

  async function cargarCatalogos() {
    try {
      const [t, s, c] = await Promise.all([api<Tipo[]>("activos/tipos"), api<Sector[]>("activos/sectores"), leerCentros().catch(() => [])]);
      setTipos(t); setSectores(s); setCentros(c);
    } catch (x) { setError(mensaje(x, "No se pudieron leer los tipos y sectores.")); }
  }
  async function cargarEquipos() {
    const filtros = new URLSearchParams();
    if (filtroTipo) filtros.set("tipo_id", filtroTipo);
    if (filtroSector) filtros.set("sector_id", filtroSector);
    if (filtroBodega) filtros.set("bodega", filtroBodega);
    if (filtroCentro) filtros.set("centro_costo", filtroCentro);
    try {
      const [lista, ranking] = await Promise.all([api<Equipo[]>(`activos/equipos?${filtros}`), api<Equipo[]>("activos/equipos?mas_reparados=true")]);
      setEquipos(lista); setMasReparados(ranking.filter(e => e.reparaciones > 0).slice(0, 10)); setError("");
    } catch (x) { setEquipos([]); setError(mensaje(x, "No se pudieron leer los equipos.")); }
  }
  useEffect(() => { void cargarCatalogos(); }, []);
  useEffect(() => { void cargarEquipos(); }, [filtroTipo, filtroSector, filtroBodega, filtroCentro]);
  useEffect(() => {
    if (pestana === "reparados") api<ParaReemplazo>("activos/costos/para-reemplazo").then(setReemplazo).catch(x => setError(mensaje(x, "No se pudieron leer los gastos de los equipos.")));
  }, [pestana]);
  const abrirEn = (codigo: string, vista: "datos" | "gastos" | "reparaciones") => { setVistaAbierto(vista); setAbierto(codigo); };

  // Los lectores USB y los colectores Zebra escriben el código y mandan Enter, como un teclado.
  async function leer(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setErrorLectura("");
    await abrir(String(new FormData(e.currentTarget).get("codigo") || ""));
    if (lector.current) lector.current.value = "";
  }
  async function abrir(leido: string) {
    // «OTT-0003» (o «ott 3») abre el equipo de esa orden de taller, en sus reparaciones.
    if (/^\s*ott/i.test(leido)) {
      try { const r = await api<{ codigo: string }>(`activos/reparaciones/ott/${encodeURIComponent(leido.trim())}`); setVistaAbierto("reparaciones"); setAbierto(r.codigo); }
      catch (x) { setErrorLectura(mensaje(x, "No se encontró esa orden de taller.")); }
      return;
    }
    const codigo = normalizarCodigo(leido);
    if (!codigo) return;
    try { await api(`activos/equipos/${encodeURIComponent(codigo)}`); setVistaAbierto("datos"); setAbierto(codigo); }
    catch (x) { setErrorLectura(mensaje(x, "No se encontró el equipo.")); }
  }

  const faltaCatalogo = !tipos.length || !sectores.length;
  const pestanas = [["equipos", "Equipos"], ["ot", "Órdenes de trabajo"], ["preventivo", "Preventivo"], ["panol", "Pañol"], ["remitos", "Remitos de salida"], ["ott", "Órdenes de taller"], ["gastos", "Gastos"], ["tipos", "Tipos"], ["sectores", "Sectores"], ["reparados", "Reparar o reemplazar"]] as const;
  // Totales del listado por centro de costos (con los filtros elegidos).
  const totales = Object.values((equipos ?? []).reduce<Record<string, { id: string; centro: string; equipos: number; valor: number; reparaciones: number; costo: number }>>((acc, e) => {
    const id = e.centro_costo_id || "";
    const t = acc[id] ??= { id, centro: e.centro_costo || "Sin centro de costos", equipos: 0, valor: 0, reparaciones: 0, costo: 0 };
    t.equipos += 1; t.valor += e.valor ?? 0; t.reparaciones += e.reparaciones; t.costo += e.costo_reparaciones;
    return acc;
  }, {})).sort((a, b) => (a.id ? 0 : 1) - (b.id ? 0 : 1) || a.centro.localeCompare(b.centro));

  return <>
    <div className="pestanas">
      {pestanas.map(([id, nombre]) => <button key={id} className={pestana === id ? "activo" : ""} onClick={() => setPestana(id)}>{nombre}</button>)}
    </div>
    {error && <ErrorVisible mensaje={error} />}

    {pestana === "equipos" && <section className="tarjeta">
      <div className="titulo-fila"><div><h2>Equipos</h2><p className="ayuda">Tocá un equipo para ver su ficha, trasladarlo, mandarlo a taller o imprimir la etiqueta.</p></div>
        <button className="primario" disabled={faltaCatalogo} onClick={() => setAlta(true)}>Nuevo equipo</button></div>
      <div className="barra-filtros">
        <form className="lector-codigo" onSubmit={leer}><label>Leer código<input ref={lector} name="codigo" autoFocus autoComplete="off" placeholder="Escaneá o escribí, ej. BOM-0001 u OTT-0001" /></label><button>Abrir</button><button type="button" onClick={() => { setErrorLectura(""); setCamara(true); }}>Leer con la cámara</button></form>
        <label>Tipo<select value={filtroTipo} onChange={e => setFiltroTipo(e.target.value)}><option value="">Todos</option>{tipos.map(t => <option key={t.id} value={t.id}>{t.nombre}</option>)}</select></label>
        <label>Bodega<select value={filtroBodega} onChange={e => { setFiltroBodega(e.target.value); setFiltroSector(""); }}><option value="">Todas</option>{Object.entries(BODEGAS).map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
        <label>Sector<select value={filtroSector} onChange={e => setFiltroSector(e.target.value)}><option value="">Todos</option>{sectores.filter(s => !filtroBodega || s.bodega === filtroBodega).map(s => <option key={s.id} value={s.id}>{filtroBodega ? s.nombre : `${s.nombre} · ${s.bodega_nombre}`}</option>)}</select></label>
        <FiltroCentro centros={centros} valor={filtroCentro} cambiar={setFiltroCentro} />
        <label className="tilde"><input type="checkbox" checked={totalesCentro} onChange={e => setTotalesCentro(e.target.checked)} /> Ver totales por centro de costos</label>
      </div>
      {errorLectura && <ErrorVisible mensaje={errorLectura} />}
      {faltaCatalogo ? <div className="vacio-accion"><p>Para dar de alta equipos primero cargá al menos un tipo y un sector.</p>
        <div className="acciones">{!tipos.length && <button onClick={() => setPestana("tipos")}>Cargar tipos</button>}{!sectores.length && <button onClick={() => setPestana("sectores")}>Cargar sectores</button>}</div></div>
        : equipos === null ? <p className="ayuda">Cargando…</p> : equipos.length && totalesCentro ? <Tabla etiqueta="Totales por centro de costos" filas={totales} porPagina={15} alElegir={t => { setFiltroCentro(t.id || "sin"); setTotalesCentro(false); }} columnas={[
          { clave: "centro", titulo: "Centro de costos" },
          { clave: "equipos", titulo: "Equipos", valor: t => String(t.equipos) },
          { clave: "valor", titulo: "Valor de los equipos", valor: t => pesos(t.valor) },
          { clave: "reparaciones", titulo: "Reparaciones externas", valor: t => String(t.reparaciones) },
          { clave: "costo", titulo: "Gastado en talleres", valor: t => pesos(t.costo) },
        ]} /> : equipos.length ? <Tabla etiqueta="Equipos" filas={equipos} porPagina={15} alElegir={e => setAbierto(e.codigo)} columnas={[
          { clave: "codigo", titulo: "Código" },
          { clave: "descripcion", titulo: "Descripción" },
          { clave: "tipo", titulo: "Tipo" },
          { clave: "centro_costo", titulo: "Centro de costos", valor: e => e.centro_costo || "—" },
          { clave: "bodega_nombre", titulo: "Bodega" },
          { clave: "sector", titulo: "Sector", valor: e => e.estado === "EN_TALLER" ? "En taller" : e.sector },
          { clave: "estado", titulo: "Estado", valor: e => <span className={`estado estado-equipo-${e.estado.toLowerCase()}`}>{ESTADOS[e.estado]}</span> },
          { clave: "reparaciones", titulo: "Reparaciones", valor: e => String(e.reparaciones) },
        ]} /> : <Vacio>No hay equipos cargados con estos filtros.</Vacio>}
    </section>}

    {pestana === "ot" && <OrdenesTrabajo perfil={perfil} />}
    {pestana === "ott" && <OrdenesTaller perfil={perfil} />}
    {pestana === "panol" && <PanolGestion perfil={perfil} />}
    {pestana === "gastos" && <GastosPorCentro abrirEquipo={c => abrirEn(c, "gastos")} />}
    {pestana === "preventivo" && <PreventivoGestion perfil={perfil} tipos={tipos} sectores={sectores} abrirEquipo={setAbierto} />}
    {pestana === "remitos" && <RemitosGestion perfil={perfil} sectores={sectores} />}
    {pestana === "tipos" && <Catalogo titulo="Tipos de activo" nuevo="Nuevo tipo" ayuda="Bombas, maquinarias, muebles… El prefijo es el comienzo del código de barras: por ejemplo BOM da BOM-0001." items={tipos} ruta="activos/tipos" cambio={() => void cargarCatalogos()}
      columnas={[{ clave: "nombre", titulo: "Nombre" }, { clave: "prefijo", titulo: "Prefijo del código" }]} campos={t => <>
        <label>Nombre<input name="nombre" required maxLength={60} defaultValue={t?.nombre} autoFocus /></label>
        <label>Prefijo del código (2 a 5 letras)<input name="prefijo" required pattern="[A-Za-z]{2,5}" maxLength={5} defaultValue={t?.prefijo} style={{ textTransform: "uppercase" }} /></label>
      </>} />}

    {pestana === "sectores" && <Catalogo titulo="Sectores" nuevo="Nuevo sector" ayuda="Lugares de cada bodega donde se ubican los equipos." items={sectores.filter(s => !filtroBodegaSector || s.bodega === filtroBodegaSector)} ruta="activos/sectores" cambio={() => void cargarCatalogos()}
      filtro={<div className="barra-filtros"><label>Bodega<select value={filtroBodegaSector} onChange={e => setFiltroBodegaSector(e.target.value)}><option value="">Todas</option>{Object.entries(BODEGAS).map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label></div>}
      columnas={[{ clave: "nombre", titulo: "Nombre" }, { clave: "bodega_nombre", titulo: "Bodega" }]} campos={s => <>
        <label>Nombre<input name="nombre" required maxLength={80} defaultValue={s?.nombre} autoFocus /></label>
        <label>Bodega<select name="bodega" required defaultValue={s?.bodega ?? filtroBodegaSector}><option value="" disabled>Elegí la bodega</option>{Object.entries(BODEGAS).map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select></label>
      </>} />}

    {pestana === "reparados" && <Pestanas chica opciones={[["evaluar", "Equipos para evaluar reemplazo"], ["mas", "Más reparados"]] as const} activa={subReparados} cambiar={setSubReparados} />}
    {pestana === "reparados" && subReparados === "evaluar" && <section className="tarjeta">
      <h2>Equipos para evaluar reemplazo</h2>
      <p className="ayuda">{reemplazo && !reemplazo.aviso_activo ? "El aviso está apagado en Parámetros." : `Los equipos en uso en los que ya se gastó${reemplazo ? ` el ${reemplazo.porcentaje_aviso} %` : ""} o más de lo que valen: talleres, repuestos${reemplazo?.costo_hora ? " y horas de trabajo propio" : ""}. El porcentaje y el costo de la hora se eligen en Parámetros.`}</p>
      {!reemplazo ? <p className="ayuda">Cargando…</p> : reemplazo.equipos.length ? <Tabla etiqueta="Equipos para evaluar reemplazo" filas={reemplazo.equipos as Array<Gastos & Record<string, unknown>>} alElegir={e => abrirEn(e.codigo, "gastos")} columnas={[
        { clave: "codigo", titulo: "Código" },
        { clave: "descripcion", titulo: "Descripción" },
        { clave: "valor", titulo: "Valor", valor: e => e.valor != null ? pesos(e.valor) : "—" },
        { clave: "total", titulo: "Gastado", valor: e => pesos(e.total) },
        { clave: "porcentaje", titulo: "Sobre el valor", valor: e => `${e.porcentaje?.toLocaleString("es-AR")} %` },
      ]} /> : <Vacio>Ningún equipo pasó el límite.</Vacio>}
      {reemplazo && reemplazo.sin_valor.length > 0 && <details className="mas-datos"><summary>{reemplazo.sin_valor.length === 1 ? "1 equipo con gastos no tiene" : `${reemplazo.sin_valor.length} equipos con gastos no tienen`} el valor cargado</summary>
        <p className="ayuda">Cargá el valor del equipo para comparar lo gastado con lo que vale (en su ficha, «Editar datos»).</p>
        <ul className="pasos-lista">{reemplazo.sin_valor.map(e => <li key={e.codigo}><button className="boton-chico" onClick={() => abrirEn(e.codigo, "gastos")}>{e.codigo}</button> {e.descripcion} · gastado {pesos(e.total)}</li>)}</ul>
      </details>}
    </section>}
    {pestana === "reparados" && subReparados === "mas" && <section className="tarjeta">
      <h2>Equipos con más reparaciones</h2>
      <p className="ayuda">Los que más veces fueron a un taller externo y cuánto se gastó en total. Sirve para decidir si conviene reparar o comprar uno nuevo.</p>
      {masReparados.length ? <Tabla etiqueta="Equipos con más reparaciones" filas={masReparados} alElegir={e => abrirEn(e.codigo, "reparaciones")} columnas={[
        { clave: "codigo", titulo: "Código" },
        { clave: "descripcion", titulo: "Descripción" },
        { clave: "reparaciones", titulo: "Reparaciones", valor: e => String(e.reparaciones) },
        { clave: "costo_reparaciones", titulo: "Costo total", valor: e => pesos(e.costo_reparaciones) },
      ]} /> : <Vacio>Todavía ningún equipo pasó por un taller externo.</Vacio>}
    </section>}

    {alta && <Formulario titulo="Nuevo equipo" boton="Dar de alta" tamano="ancha" cerrar={() => setAlta(false)} enviar={async f => {
      const equipo = await api<Equipo>("activos/equipos", { method: "POST", body: JSON.stringify({
        tipo_id: f.get("tipo_id"), descripcion: f.get("descripcion"), marca: f.get("marca"), modelo: f.get("modelo"),
        numero_serie: f.get("numero_serie"), sector_id: f.get("sector_id"), ...datosFicha(f) }) });
      setAlta(false); await cargarEquipos(); setAbierto(equipo.codigo);
    }}>
      <label>Tipo<select name="tipo_id" required defaultValue=""><option value="" disabled>Elegí un tipo</option>{tipos.map(t => <option key={t.id} value={t.id}>{t.nombre}</option>)}</select></label>
      <label>Descripción<input name="descripcion" required maxLength={120} placeholder="Bomba centrífuga de trasiego" /></label>
      <label>Marca<input name="marca" maxLength={60} /></label>
      <label>Modelo<input name="modelo" maxLength={60} /></label>
      <label>Número de serie<input name="numero_serie" maxLength={60} /></label>
      <SelectorSector sectores={sectores} />
      <SelectorCentro centros={centros} />
      <details className="mas-datos"><summary>Más datos (opcional): compra, garantía, horómetro…</summary><CamposFicha fechaPorDefecto={hoyLocal()} /></details>
      <p className="ayuda">El código se genera solo y no se repite.</p>
    </Formulario>}
    {camara && <LectorCamara cerrar={() => setCamara(false)} leido={c => { setCamara(false); void abrir(c); }} />}
    {abierto && <VentanaEquipo key={abierto} codigo={abierto} sectores={sectores} centros={centros} perfil={perfil} vistaInicial={vistaAbierto} cerrar={() => { setAbierto(null); setVistaAbierto("datos"); lector.current?.focus(); }} cambio={() => void cargarEquipos()} />}
  </>;
}

/** Tarjeta de Parámetros: costo de la hora de mantenimiento y aviso de «¿reparar o comprar?». */
export function ParametrosCostos() {
  const [datos, setDatos] = useState<ParametrosCostosDatos | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState(""); const [ocupado, setOcupado] = useState(false);
  const [activo, setActivo] = useState(true);
  useEffect(() => { api<ParametrosCostosDatos>("activos/parametros-costos").then(d => { setDatos(d); setActivo(d.aviso_reemplazo); }).catch(x => setError(mensaje(x, "No se pudieron leer los parámetros de costos."))); }, []);
  async function guardar(f: FormData) {
    setOcupado(true); setError(""); setAviso("");
    try {
      const hora = String(f.get("costo_hora") || "").trim();
      setDatos(await api<ParametrosCostosDatos>("activos/parametros-costos", { method: "PUT", body: JSON.stringify({ costo_hora: hora ? Number(hora) : null, aviso_reemplazo: activo, porcentaje_reemplazo: Number(f.get("porcentaje_reemplazo") || datos?.porcentaje_reemplazo || 60), porcentaje_diferencia_oc: Number(f.get("porcentaje_diferencia_oc") ?? datos?.porcentaje_diferencia_oc ?? 10) }) }));
      setAviso("Guardado.");
    } catch (x) { setError(mensaje(x, "No se pudo guardar.")); }
    setOcupado(false);
  }
  return <section className="tarjeta">
    <h2>Costos de los equipos</h2>
    {error && <ErrorVisible mensaje={error} />}
    {datos && <form className="formulario-ventana" onSubmit={e => { e.preventDefault(); void guardar(new FormData(e.currentTarget)); }}>
      <label>Costo de la hora de mantenimiento ($, opcional)<input name="costo_hora" type="number" min={0} step="0.01" defaultValue={datos.costo_hora ?? ""} placeholder="Sin cargar: sólo se muestra el tiempo" /></label>
      <p className="ayuda">Con este valor, el tiempo que anota el personal en cada mantenimiento se suma a lo invertido en el equipo. Sin cargar, se muestran las horas y minutos, sin importe.</p>
      <label className="tilde"><input type="checkbox" checked={activo} onChange={e => setActivo(e.target.checked)} /> Avisar cuando lo gastado en un equipo se acerque a lo que vale</label>
      <label>Avisar cuando lo gastado pase este porcentaje del valor del equipo (%)<input name="porcentaje_reemplazo" type="number" min={1} max={1000} required disabled={!activo} defaultValue={datos.porcentaje_reemplazo} /></label>
      <p className="ayuda">El aviso sale en la ficha del equipo y en «Equipos y activos → Reparar o reemplazar». Cuenta talleres externos, repuestos y, si está cargado, el costo de la hora. Un equipo sin valor cargado no se puede comparar.</p>
      <label>Avisar cuando lo que cobró el taller se aleje de la orden de compra más de este porcentaje (%)<input name="porcentaje_diferencia_oc" type="number" min={0} max={100} required defaultValue={datos.porcentaje_diferencia_oc ?? 10} /></label>
      <p className="ayuda">Se compara la OC de cada orden de taller (OTT) con el costo cargado al volver del taller y con el importe de la factura. Si se aleja más, la OTT lo marca.</p>
      <div className="acciones"><button className="primario" disabled={ocupado}>Guardar</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
      {datos.actualizado_por && <p className="ayuda">Último cambio: {datos.actualizado_por}, {fecha(datos.actualizado_en)}.</p>}
    </form>}
  </section>;
}
