"use client";

import { FormEvent, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { ErrorVisible, Pestanas, Tabla, Vacio } from "./compartidos";

type Carga = { id: string; empresa: string; archivo: string; subido_por: string; subido_en: string; personas: number; cantidad_altas: number; cantidad_cambios: number; cantidad_bajas: number } & Record<string, unknown>;
type EstadoEmpresa = { empresa: string; cargado: boolean; activos: number; bajas: number; ultima_carga: Carga | null };
type Alta = { legajo: string; nombre: string; reingreso: string } & Record<string, unknown>;
type Diferencia = { campo: string; titulo: string; antes: string; despues: string };
type Cambio = { legajo: string; nombre: string; diferencias: Diferencia[] } & Record<string, unknown>;
type Baja = { legajo: string; nombre: string } & Record<string, unknown>;
type VistaPrevia = {
  codigo: string; empresa: string; archivo: string; total: number; altas: Alta[]; cambios: Cambio[]; bajas: Baja[];
  sin_cambios: number; errores: string[]; avisos: string[]; columnas: { campo: string; titulo: string; encabezado: string }[];
  columnas_faltantes: string[]; fila_titulos: number; primera_carga: boolean;
};
type Mapeo = { columnas: Record<string, string[]>; palabras_temporario: string[]; campos: { campo: string; titulo: string }[]; actualizado_por: string | null; actualizado_en: string | null };

const EMPRESAS = ["JUVIAR", "ENAV"] as const;
const texto = (x: unknown) => x instanceof Error ? x.message : "No se pudo completar la operación.";
const momento = (iso: string) => new Date(iso).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" });

async function base64(archivo: Blob) {
  return new Promise<string>((ok, mal) => { const lector = new FileReader(); lector.onerror = mal; lector.onload = () => ok(String(lector.result).split(",")[1]); lector.readAsDataURL(archivo); });
}

/** Legajos → «Subir Excel de Nexus»: el Excel de cada empresa reemplaza al personal simulado en toda la suite. */
export function SubirExcelNexus() {
  const [estado, setEstado] = useState<EstadoEmpresa[]>([]); const [cargas, setCargas] = useState<Carga[]>([]);
  const [vista, setVista] = useState<VistaPrevia | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState("");
  const [ocupado, setOcupado] = useState(false); const [parte, setParte] = useState<"subir" | "historial">("subir");
  const [detalle, setDetalle] = useState<"altas" | "cambios" | "bajas" | "avisos">("altas");
  async function refrescar() { const [e, c] = await Promise.all([api<EstadoEmpresa[]>("padron/estado"), api<Carga[]>("padron/cargas")]); setEstado(e); setCargas(c); }
  useEffect(() => { refrescar().catch(x => setError(texto(x))); }, []);

  async function previsualizar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setAviso(""); setVista(null);
    const f = new FormData(e.currentTarget); const archivo = f.get("archivo") as File | null;
    if (!archivo?.size) { setError("Elegí el Excel de Nexus."); return; }
    if (archivo.size > 10 * 1024 * 1024) { setError("El archivo pesa más de 10 MB. Revisá que sea el Excel de personal."); return; }
    setOcupado(true);
    try {
      const v = await api<VistaPrevia>("padron/vista-previa", { method: "POST", body: JSON.stringify({ empresa: f.get("empresa"), nombre_archivo: archivo.name, contenido_base64: await base64(archivo) }) });
      setVista(v); setDetalle(v.altas.length ? "altas" : v.cambios.length ? "cambios" : v.bajas.length ? "bajas" : "avisos");
    } catch (x) { setError(texto(x)); }
    setOcupado(false);
  }

  async function confirmar() {
    if (!vista) return; setError(""); setOcupado(true);
    try {
      const r = await api<Carga>("padron/confirmar", { method: "POST", body: JSON.stringify({ codigo: vista.codigo }) });
      setVista(null); setAviso(`Listo: ${r.empresa} quedó con el Excel «${r.archivo}». ${r.cantidad_altas} alta(s), ${r.cantidad_cambios} cambio(s) y ${r.cantidad_bajas} baja(s).`);
      await refrescar();
    } catch (x) { setError(texto(x)); }
    setOcupado(false);
  }

  return <>
    {error && <ErrorVisible mensaje={error} />}
    {aviso && <div className="aviso-exito" role="status">{aviso}</div>}
    <div className="metricas">{estado.map(e => <article key={e.empresa}><span>{e.empresa}</span><strong>{e.cargado ? `${e.activos} activos` : "Sin Excel"}</strong><small>{e.ultima_carga ? `Última carga: ${momento(e.ultima_carga.subido_en)} · ${e.ultima_carga.subido_por}` : "Usa el personal simulado de Nexus"}</small></article>)}</div>
    <Pestanas chica activa={parte} cambiar={setParte} opciones={[["subir", "Subir Excel"], ["historial", "Quién subió qué"]] as const} />
    {parte === "subir" && <section className="tarjeta">
      <h2>Subir Excel de Nexus</h2>
      <p className="ayuda">Bajá de Nexus el Excel de personal de una empresa y subilo acá. Antes de guardar vas a ver quién entra, qué cambia y quién sale. Las bajas no se borran: quedan marcadas. Los nombres de las columnas se ajustan en Parámetros → Excel de Nexus.</p>
      <form className="form-grid" onSubmit={previsualizar}>
        <label>Empresa<select name="empresa" defaultValue="JUVIAR">{EMPRESAS.map(e => <option key={e}>{e}</option>)}</select></label>
        <label>Excel de Nexus (.xlsx, .xls o .csv)<input name="archivo" type="file" required accept=".xlsx,.xls,.csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel,text/csv" /></label>
        <button className="primario" disabled={ocupado}>{ocupado && !vista ? "Leyendo…" : "Ver vista previa"}</button>
      </form>
    </section>}
    {parte === "subir" && vista && <section className="tarjeta">
      <div className="titulo-fila"><h2>Vista previa · {vista.empresa}</h2><span className="acciones-inlinea"><button onClick={() => setVista(null)} disabled={ocupado}>Descartar</button><button className="primario" onClick={confirmar} disabled={ocupado}>{ocupado ? "Guardando…" : "Confirmar carga"}</button></span></div>
      <p className="ayuda">«{vista.archivo}»: {vista.total} persona(s), títulos en la fila {vista.fila_titulos}. {vista.altas.length} alta(s), {vista.cambios.length} cambio(s), {vista.bajas.length} baja(s) y {vista.sin_cambios} sin cambios.{vista.primera_carga ? " Es la primera carga de esta empresa: desde ahora deja de usarse el personal simulado." : ""}</p>
      {vista.columnas_faltantes.length > 0 && <p className="aviso-faltantes" role="note">El Excel no trae: {vista.columnas_faltantes.join(", ")}. Esos datos quedan como estaban.</p>}
      <Pestanas chica activa={detalle} cambiar={setDetalle} opciones={[["altas", `Altas (${vista.altas.length})`], ["cambios", `Cambios (${vista.cambios.length})`], ["bajas", `Bajas (${vista.bajas.length})`], ["avisos", `Avisos (${vista.avisos.length + vista.errores.length})`]] as const} />
      {detalle === "altas" && (vista.altas.length ? <Tabla etiqueta="Altas" filas={vista.altas} columnas={[{ clave: "legajo", titulo: "Legajo" }, { clave: "nombre", titulo: "Persona" }, { clave: "reingreso", titulo: "Tipo", valor: a => a.reingreso ? "Vuelve (tenía baja)" : "Nueva" }]} /> : <Vacio>No hay altas.</Vacio>)}
      {detalle === "cambios" && (vista.cambios.length ? <Tabla etiqueta="Cambios" filas={vista.cambios} columnas={[{ clave: "legajo", titulo: "Legajo" }, { clave: "nombre", titulo: "Persona" }, { clave: "diferencias", titulo: "Qué cambia", valor: c => c.diferencias.map(d => `${d.titulo}: «${d.antes || "vacío"}» → «${d.despues || "vacío"}»`).join(" · ") }]} /> : <Vacio>No hay cambios de datos.</Vacio>)}
      {detalle === "bajas" && (vista.bajas.length ? <Tabla etiqueta="Bajas" filas={vista.bajas} columnas={[{ clave: "legajo", titulo: "Legajo" }, { clave: "nombre", titulo: "Persona" }]} /> : <Vacio>No hay bajas.</Vacio>)}
      {detalle === "avisos" && (vista.avisos.length + vista.errores.length ? <ul>{[...vista.avisos, ...vista.errores].map((a, i) => <li key={i}>{a}</li>)}</ul> : <Vacio>Sin avisos: el Excel se leyó completo.</Vacio>)}
      <p className="ayuda">Columnas reconocidas: {vista.columnas.map(c => `${c.titulo} ← «${c.encabezado}»`).join(" · ")}</p>
    </section>}
    {parte === "historial" && <section className="tarjeta">
      <h2>Cargas del Excel de Nexus</h2>
      {cargas.length ? <Tabla etiqueta="Cargas" filas={cargas} columnas={[{ clave: "subido_en", titulo: "Cuándo", valor: c => momento(c.subido_en) }, { clave: "empresa", titulo: "Empresa" }, { clave: "subido_por", titulo: "Quién" }, { clave: "archivo", titulo: "Archivo" }, { clave: "personas", titulo: "Personas" }, { clave: "cantidad_altas", titulo: "Altas" }, { clave: "cantidad_cambios", titulo: "Cambios" }, { clave: "cantidad_bajas", titulo: "Bajas" }]} /> : <Vacio>Todavía no se subió ningún Excel.</Vacio>}
    </section>}
  </>;
}

/** Parámetros → «Excel de Nexus»: qué título de columna corresponde a cada dato. */
export function ParametrosPadron() {
  const [mapeo, setMapeo] = useState<Mapeo | null>(null); const [error, setError] = useState(""); const [aviso, setAviso] = useState(""); const [ocupado, setOcupado] = useState(false);
  useEffect(() => { api<Mapeo>("padron/mapeo").then(setMapeo).catch(x => setError(texto(x))); }, []);
  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!mapeo) return; const f = new FormData(e.currentTarget); setError(""); setAviso(""); setOcupado(true);
    const lista = (k: string) => String(f.get(k) || "").split("\n").map(x => x.trim()).filter(Boolean);
    try {
      setMapeo(await api<Mapeo>("padron/mapeo", { method: "PUT", body: JSON.stringify({ columnas: Object.fromEntries(mapeo.campos.map(c => [c.campo, lista(`col-${c.campo}`)])), palabras_temporario: lista("temporario") }) }));
      setAviso("Guardado. Se usa desde el próximo Excel que se suba.");
    } catch (x) { setError(texto(x)); }
    setOcupado(false);
  }
  if (!mapeo) return error ? <ErrorVisible mensaje={error} /> : <p className="ayuda">Cargando…</p>;
  return <section className="tarjeta">
    <h2>Columnas del Excel de Nexus</h2>
    <p className="ayuda">Para cada dato, los títulos de columna que puede traer el Excel (uno por renglón). No importan las mayúsculas, las tildes ni el orden de las columnas. Si un dato no está en el Excel, queda como estaba.</p>
    {error && <ErrorVisible mensaje={error} />}
    <form key={mapeo.actualizado_en ?? "inicial"} onSubmit={guardar}>
      <div className="form-grid">
        {mapeo.campos.map(c => <label key={c.campo}>{c.titulo}<textarea name={`col-${c.campo}`} rows={3} defaultValue={(mapeo.columnas[c.campo] ?? []).join("\n")} /></label>)}
        <label>Palabras que indican temporario (una por renglón)<textarea name="temporario" rows={4} defaultValue={mapeo.palabras_temporario.join("\n")} /><small>Si la condición no dice ninguna, la persona es permanente.</small></label>
      </div>
      <div className="acciones"><button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button>{aviso && <span className="ayuda">{aviso}</span>}</div>
      {mapeo.actualizado_por && mapeo.actualizado_en && <p className="ayuda">Último cambio: {mapeo.actualizado_por}, {momento(mapeo.actualizado_en)}.</p>}
    </form>
  </section>;
}
