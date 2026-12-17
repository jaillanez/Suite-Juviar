"use client";

import { FormEvent, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { ErrorVisible, Pestanas } from "./compartidos";
import { ParametrosMosto } from "./mosto-gestion";
import { ParametrosRemitos } from "./remitos-gestion";
import { ParametrosCostos } from "./activos-gestion";
import { ParametrosPreventivo } from "./preventivo-gestion";
import { ParametrosCentros, ParametrosOrdenes } from "./ordenes-gestion";
import { ParametrosPanol } from "./panol-gestion";
import { ParametrosControlesArca } from "./controles-arca-gestion";
import { ParametrosTurnos } from "./turnos-novedades";
import { ParametrosFilaUva } from "./fila-uva";
import { ParametrosPadron } from "./padron-gestion";
import { ParametrosFichadas } from "./fichadas-reloj";
import { ParametrosCreditosCapacitacion } from "./banco-propuestas";
import { ParametrosExamenes } from "./examenes-gestion";
import { ParametrosPreciosEpp } from "./precios-epp";
import { ParametrosCartelera } from "./cartelera-gestion";
import { ParametrosSeleccion } from "./seleccion-proceso";

type Resultado = { leida_en: string; adjuntos: number; incorporados: number; repetidos: number; error: string | null; incompleta?: boolean };
type Correo = { empresa: string; casilla: string; clave_cargada: boolean; actualizado_por: string | null; actualizado_en: string | null; ultima_lectura: string | null; ultimo_resultado: Resultado | null };

function fecha(valor: string) {
  return new Date(valor).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" });
}

function resumen(r: Resultado) {
  if (r.error) return `${fecha(r.leida_en)} · No se pudo leer: ${r.error}`;
  return `${fecha(r.leida_en)} · ${r.incorporados} CV nuevo(s) de ${r.adjuntos} adjunto(s); ${r.repetidos} ya estaban cargados.${r.incompleta ? " Quedaron correos: se traen en la próxima lectura." : ""}`;
}

function CasillaEmpresa({ inicial }: { inicial: Correo }) {
  const [correo, setCorreo] = useState(inicial);
  const [error, setError] = useState("");
  const [exito, setExito] = useState("");
  const [ocupado, setOcupado] = useState("");
  const ruta = `parametros/correo-rrhh/${correo.empresa}`;

  async function accion(nombre: string, hacer: () => Promise<string>) {
    setError(""); setExito(""); setOcupado(nombre);
    try { setExito(await hacer()); } catch (x) { setError(x instanceof Error ? x.message : String(x)); }
    setOcupado("");
    const actualizado = (await api<Correo[]>("parametros/correo-rrhh").catch(() => [])).find(c => c.empresa === correo.empresa);
    if (actualizado) setCorreo(actualizado);
  }

  function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const f = new FormData(form);
    accion("guardar", async () => {
      await api(ruta, { method: "PUT", body: JSON.stringify({ casilla: f.get("casilla"), clave_aplicacion: f.get("clave") || null }) });
      form.querySelector<HTMLInputElement>("input[name=clave]")!.value = "";
      return "Datos guardados.";
    });
  }

  return <section className="tarjeta">
    <h2>Correo de RRHH · {correo.empresa}</h2>
    {error && <ErrorVisible mensaje={error} />}
    {exito && <p className="aviso-exito">{exito}</p>}
    <form className="form-grid" onSubmit={guardar}>
      <label>Casilla de Gmail<input name="casilla" type="email" required defaultValue={correo.casilla} placeholder="rrhh@gmail.com" /></label>
      <label>Contraseña de aplicación<input name="clave" type="password" autoComplete="new-password" required={!correo.clave_cargada} placeholder={correo.clave_cargada ? "Cargada · dejá vacío para mantenerla" : "16 letras que da Google"} /></label>
      <button className="primario" disabled={Boolean(ocupado)}>{ocupado === "guardar" ? "Guardando…" : "Guardar"}</button>
      <button type="button" disabled={Boolean(ocupado) || !correo.clave_cargada} onClick={() => accion("probar", async () => { await api(`${ruta}/probar`, { method: "POST" }); return "Gmail aceptó la casilla y la contraseña."; })}>{ocupado === "probar" ? "Probando…" : "Probar conexión"}</button>
      <button type="button" disabled={Boolean(ocupado) || !correo.clave_cargada} onClick={() => accion("leer", async () => { const r = await api<Resultado>(`${ruta}/leer`, { method: "POST" }); return resumen(r); })}>{ocupado === "leer" ? "Leyendo…" : "Leer ahora"}</button>
    </form>
    <p className="ayuda">{correo.ultimo_resultado ? `Última lectura: ${resumen(correo.ultimo_resultado)}` : "Todavía no se leyó esta casilla."}</p>
    {correo.actualizado_en && <p className="ayuda">Modificado por {correo.actualizado_por} el {fecha(correo.actualizado_en)}</p>}
  </section>;
}

type Impresora = { direccion: string; puerto: number; dpi: number; ancho_mm: number; alto_mm: number };

function ImpresoraEtiquetas() {
  const [impresora, setImpresora] = useState<Impresora | null | undefined>(undefined);
  const [error, setError] = useState(""); const [exito, setExito] = useState(""); const [ocupado, setOcupado] = useState(false);
  useEffect(() => { api<Impresora | null>("activos/impresora").then(setImpresora).catch(x => { setImpresora(null); setError(x instanceof Error ? x.message : String(x)); }); }, []);

  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const f = new FormData(e.currentTarget); setError(""); setExito(""); setOcupado(true);
    try {
      setImpresora(await api<Impresora>("activos/impresora", { method: "PUT", body: JSON.stringify({
        direccion: f.get("direccion"), puerto: Number(f.get("puerto")), dpi: Number(f.get("dpi")),
        ancho_mm: Number(f.get("ancho_mm")), alto_mm: Number(f.get("alto_mm")),
      }) }));
      setExito("Impresora guardada.");
    } catch (x) { setError(x instanceof Error ? x.message : String(x)); }
    setOcupado(false);
  }

  if (impresora === undefined) return null;
  return <section className="tarjeta">
    <h2>Impresora de etiquetas · Zebra</h2>
    <p className="ayuda">La usa «Equipos y activos» para imprimir el código de barras de cada equipo. Tiene que estar en la red de la planta.</p>
    {error && <ErrorVisible mensaje={error} />}
    {exito && <p className="aviso-exito">{exito}</p>}
    <form className="form-grid" onSubmit={guardar}>
      <label>Dirección IP<input name="direccion" required defaultValue={impresora?.direccion} placeholder="192.168.1.50" /></label>
      <label>Puerto<input name="puerto" type="number" min={9100} max={9110} required defaultValue={impresora?.puerto ?? 9100} /></label>
      <label>Resolución<select name="dpi" defaultValue={impresora?.dpi ?? 203}><option value={203}>203 dpi</option><option value={300}>300 dpi</option><option value={600}>600 dpi</option></select></label>
      <label>Ancho de etiqueta (mm)<input name="ancho_mm" type="number" min={20} max={220} step="0.1" required defaultValue={impresora?.ancho_mm ?? 100} /></label>
      <label>Alto de etiqueta (mm)<input name="alto_mm" type="number" min={10} max={300} step="0.1" required defaultValue={impresora?.alto_mm ?? 50} /></label>
      <button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button>
    </form>
  </section>;
}

// Una casilla por empresa, cada una en su sub-pestaña. Se lee al entrar a la pestaña para no mostrar datos viejos.
function CorreosRrhh() {
  const [correos, setCorreos] = useState<Correo[] | null>(null);
  const [error, setError] = useState("");
  const [empresa, setEmpresa] = useState("");
  useEffect(() => { api<Correo[]>("parametros/correo-rrhh").then(setCorreos).catch(x => setError(x instanceof Error ? x.message : String(x))); }, []);
  if (error) return <ErrorVisible mensaje={error} />;
  if (!correos) return <p className="ayuda">Cargando…</p>;
  if (!correos.length) return <p className="ayuda">No hay casillas configuradas.</p>;
  const activa = correos.some(c => c.empresa === empresa) ? empresa : correos[0].empresa;
  return <>
    {correos.length > 1 && <Pestanas chica opciones={correos.map(c => [c.empresa, c.empresa] as const)} activa={activa} cambiar={setEmpresa} />}
    {correos.map(c => <div key={c.empresa} hidden={c.empresa !== activa}><CasillaEmpresa inicial={c} /></div>)}
  </>;
}

type MicroBodega = { sede: string; nombre: string; activo: boolean; actualizado_por: string | null; actualizado_en: string | null };

/** El aviso «Llegó el micro» se prende por bodega. Apagado, la tablet de la guardia no muestra el botón. */
function MicroPersonal() {
  const [bodegas, setBodegas] = useState<MicroBodega[] | null>(null);
  const [error, setError] = useState(""); const [ocupado, setOcupado] = useState("");
  useEffect(() => { api<MicroBodega[]>("rrhh-whatsapp/micro/bodegas").then(setBodegas).catch(x => setError(x instanceof Error ? x.message : String(x))); }, []);
  async function cambiar(b: MicroBodega, activo: boolean) {
    setError(""); setOcupado(b.sede);
    try {
      const nuevo = await api<MicroBodega>(`rrhh-whatsapp/micro/bodegas/${b.sede}`, { method: "PUT", body: JSON.stringify({ activo }) });
      setBodegas(lista => (lista ?? []).map(x => x.sede === b.sede ? nuevo : x));
    } catch (x) { setError(x instanceof Error ? x.message : "No se pudo guardar."); }
    setOcupado("");
  }
  return <section className="tarjeta">
    <h2>Aviso del micro de personal</h2>
    <p className="ayuda">Prendelo sólo en las bodegas que trasladan personal en micro. Prendido, la tablet de la guardia muestra «Llegó el micro» y el personal de ese recorrido recibe el aviso por WhatsApp. Apagado, el botón no aparece. Los recorridos se cargan en RRHH → WhatsApp del personal.</p>
    {error && <ErrorVisible mensaje={error} />}
    {!bodegas ? !error && <p className="ayuda">Cargando…</p> : <div className="contactos-lista">{bodegas.map(b => <label key={b.sede} className="casilla">
      <input type="checkbox" checked={b.activo} disabled={ocupado === b.sede} onChange={e => void cambiar(b, e.target.checked)} />
      <span><strong>{b.nombre}</strong> · {b.activo ? "Aviso prendido" : "Aviso apagado"}{b.actualizado_por && b.actualizado_en ? ` · cambiado por ${b.actualizado_por} el ${fecha(b.actualizado_en)}` : ""}</span>
    </label>)}</div>}
  </section>;
}

type ParametrosLegajo = { meses_vigencia_ddjj_domicilio: number; por_defecto: number; actualizado_por: string | null; actualizado_en: string | null };
type ParametrosQr = { minutos_antes: number; minutos_despues: number; actualizado_por: string | null; actualizado_en: string | null };

/** Vencimiento de la DDJJ de domicilio (Legajo) y ventana del QR de asistencia (Capacitaciones). */
function ParametrosRrhh() {
  const [legajo, setLegajo] = useState<ParametrosLegajo | null>(null); const [qr, setQr] = useState<ParametrosQr | null>(null);
  const [error, setError] = useState(""); const [exito, setExito] = useState(""); const [ocupado, setOcupado] = useState(false);
  useEffect(() => {
    Promise.all([api<ParametrosLegajo>("legajo/parametros"), api<ParametrosQr>("capacitaciones/parametros-qr")])
      .then(([l, q]) => { setLegajo(l); setQr(q); }).catch(x => setError(x instanceof Error ? x.message : String(x)));
  }, []);
  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const f = new FormData(e.currentTarget); setError(""); setExito(""); setOcupado(true);
    try {
      setLegajo(await api<ParametrosLegajo>("legajo/parametros", { method: "PUT", body: JSON.stringify({ meses_vigencia_ddjj_domicilio: Number(f.get("meses")) }) }));
      setQr(await api<ParametrosQr>("capacitaciones/parametros-qr", { method: "PUT", body: JSON.stringify({ minutos_antes: Number(f.get("antes")), minutos_despues: Number(f.get("despues")) }) }));
      setExito("Parámetros guardados.");
    } catch (x) { setError(x instanceof Error ? x.message : String(x)); }
    setOcupado(false);
  }
  if (error && (!legajo || !qr)) return <ErrorVisible mensaje={error} />;
  if (!legajo || !qr) return <p className="ayuda">Cargando…</p>;
  const ultimo = [legajo, qr].filter(p => p.actualizado_en).sort((a, b) => String(b.actualizado_en).localeCompare(String(a.actualizado_en)))[0];
  return <section className="tarjeta">
    <h2>Legajo y capacitaciones</h2>
    {error && <ErrorVisible mensaje={error} />}
    {exito && <p className="aviso-exito">{exito}</p>}
    <form className="form-grid" onSubmit={guardar}>
      <label>Vencimiento de la DDJJ de domicilio (meses)<input name="meses" type="number" min={1} max={120} required defaultValue={legajo.meses_vigencia_ddjj_domicilio} /></label>
      <label>QR de asistencia: abre minutos antes del inicio<input name="antes" type="number" min={0} max={1440} required defaultValue={qr.minutos_antes} /></label>
      <label>QR de asistencia: cierra minutos después del final<input name="despues" type="number" min={0} max={1440} required defaultValue={qr.minutos_despues} /></label>
      <button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button>
    </form>
    <p className="ayuda">Pasado ese plazo, la ficha del legajo muestra «DDJJ de domicilio vencida». El QR de cada dictado sólo registra asistencia entre esos minutos antes del inicio y después del final del turno.</p>
    {ultimo && <p className="ayuda">Modificado por {ultimo.actualizado_por} el {fecha(String(ultimo.actualizado_en))}</p>}
  </section>;
}

type ParametrosSinSenal = { dias_pendientes: number; kb_maximo_foto: number; por_defecto: { dias_pendientes: number; kb_maximo_foto: number }; actualizado_por: string | null; actualizado_en: string | null };

/** Formularios del celular en finca y planta: cuánto se guarda lo cargado sin señal y el tope de cada foto. */
function CelularSinSenal() {
  const [datos, setDatos] = useState<ParametrosSinSenal | null>(null);
  const [error, setError] = useState(""); const [exito, setExito] = useState(""); const [ocupado, setOcupado] = useState(false);
  useEffect(() => { api<ParametrosSinSenal>("sin-senal/parametros/detalle").then(setDatos).catch(x => setError(x instanceof Error ? x.message : String(x))); }, []);
  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const f = new FormData(e.currentTarget); setError(""); setExito(""); setOcupado(true);
    try {
      setDatos(await api<ParametrosSinSenal>("sin-senal/parametros", { method: "PUT", body: JSON.stringify({ dias_pendientes: Number(f.get("dias")), kb_maximo_foto: Number(f.get("kb")) }) }));
      setExito("Parámetros guardados.");
    } catch (x) { setError(x instanceof Error ? x.message : String(x)); }
    setOcupado(false);
  }
  if (error && !datos) return <ErrorVisible mensaje={error} />;
  if (!datos) return <p className="ayuda">Cargando…</p>;
  return <section className="tarjeta">
    <h2>Celular sin señal</h2>
    <p className="ayuda">El checklist de mantenimiento, la lectura del contador, el pedido de orden de trabajo, la entrega de EPP y la asistencia a capacitación (firma y QR) se pueden cargar sin señal: quedan guardados en el celular y se envían solos cuando vuelve. La factura por celular no, porque necesita ARCA en línea.</p>
    {error && <ErrorVisible mensaje={error} />}
    {exito && <p className="aviso-exito">{exito}</p>}
    <form className="form-grid" onSubmit={guardar}>
      <label>Días que se guarda lo pendiente<input name="dias" type="number" min={1} max={60} required defaultValue={datos.dias_pendientes} /></label>
      <label>Tamaño máximo de cada foto (KB)<input name="kb" type="number" min={100} max={3000} step={50} required defaultValue={datos.kb_maximo_foto} /></label>
      <button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar"}</button>
    </form>
    <p className="ayuda">Pasados esos días, lo que no se pudo enviar deja de mandarse solo y queda en el celular para revisar (el servidor tampoco lo acepta). Por defecto: {datos.por_defecto.dias_pendientes} días y {datos.por_defecto.kb_maximo_foto} KB por foto; las fotos se achican en el celular antes de guardarlas.</p>
    {datos.actualizado_en && <p className="ayuda">Modificado por {datos.actualizado_por} el {fecha(datos.actualizado_en)}</p>}
  </section>;
}

const PESTANAS = [["correo", "Correo de RRHH"], ["seleccion", "Selección"], ["rrhh", "Legajo y capacitaciones"], ["nexus", "Excel de Nexus"], ["reloj", "Reloj y fichadas"], ["examenes", "Exámenes periódicos"], ["precios-epp", "Precios de EPP"], ["remitos", "Remitos"], ["preventivo", "Mantenimiento preventivo"], ["costos", "Costos de equipos"], ["centros", "Centros de costos"], ["ordenes", "Órdenes de trabajo"], ["panol", "Pañol"], ["mosto", "Mosto"], ["arca", "Controles ARCA"], ["micro", "Micro del personal"], ["cartelera", "Cartelera"], ["turnos", "Turnos y permisos"], ["creditos", "Horas por capacitación"], ["fila", "Fila de uva"], ["celular", "Celular sin señal"], ["impresora", "Impresora de etiquetas"]] as const;
type Pestana = (typeof PESTANAS)[number][0];

export function ParametrosGestion() {
  const [pestana, setPestana] = useState<Pestana>("correo");
  return <>
    <Pestanas opciones={PESTANAS} activa={pestana} cambiar={setPestana} />
    {pestana === "correo" && <CorreosRrhh />}
    {pestana === "seleccion" && <ParametrosSeleccion />}
    {pestana === "rrhh" && <ParametrosRrhh />}
    {pestana === "nexus" && <ParametrosPadron />}
    {pestana === "reloj" && <ParametrosFichadas />}
    {pestana === "examenes" && <ParametrosExamenes />}
    {pestana === "precios-epp" && <ParametrosPreciosEpp />}
    {pestana === "remitos" && <ParametrosRemitos />}
    {pestana === "preventivo" && <ParametrosPreventivo />}
    {pestana === "costos" && <ParametrosCostos />}
    {pestana === "centros" && <ParametrosCentros />}
    {pestana === "ordenes" && <ParametrosOrdenes />}
    {pestana === "panol" && <ParametrosPanol />}
    {pestana === "mosto" && <ParametrosMosto />}
    {pestana === "arca" && <ParametrosControlesArca />}
    {pestana === "micro" && <MicroPersonal />}
    {pestana === "cartelera" && <ParametrosCartelera />}
    {pestana === "turnos" && <ParametrosTurnos />}
    {pestana === "creditos" && <ParametrosCreditosCapacitacion />}
    {pestana === "fila" && <ParametrosFilaUva />}
    {pestana === "celular" && <CelularSinSenal />}
    {pestana === "impresora" && <ImpresoraEtiquetas />}
  </>;
}
