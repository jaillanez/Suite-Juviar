// Lo que la cola de «trabajar sin señal» necesita del navegador: IndexedDB para guardar lo cargado
// (con sus fotos) y lo último leído del servidor, el envío por HTTP y el service worker.

import { api, baseApi, cabecerasSesion, ErrorApi } from "./api";
import {
  clasificarRespuesta, nuevoEnvio, sincronizar, type AlmacenCola, type EnvioCampo, type ResultadoEnvio, type ResultadoSincronizar,
} from "./cola-campo";

const BASE = "suite-campo";
const ENVIOS = "envios";
const DATOS = "datos";
export const EVENTO_COLA = "campo-cola";

export type ParametrosCampo = { dias_pendientes: number; kb_maximo_foto: number };
// Si nunca se pudieron leer de Parámetros (primera vez y sin señal): los mismos que trae el servidor.
export const PARAMETROS_POR_DEFECTO: ParametrosCampo = { dias_pendientes: 7, kb_maximo_foto: 450 };

let base: Promise<IDBDatabase> | null = null;

function abrir(): Promise<IDBDatabase> {
  if (typeof indexedDB === "undefined") return Promise.reject(new Error("Este navegador no deja guardar datos."));
  base ??= new Promise((ok, mal) => {
    const pedido = indexedDB.open(BASE, 1);
    pedido.onupgradeneeded = () => {
      const db = pedido.result;
      if (!db.objectStoreNames.contains(ENVIOS)) db.createObjectStore(ENVIOS, { keyPath: "id" });
      if (!db.objectStoreNames.contains(DATOS)) db.createObjectStore(DATOS, { keyPath: "ruta" });
    };
    pedido.onsuccess = () => ok(pedido.result);
    pedido.onerror = () => { base = null; mal(pedido.error ?? new Error("No se pudo abrir el guardado del celular.")); };
  });
  return base;
}

function operar<T>(almacen: string, modo: IDBTransactionMode, hacer: (s: IDBObjectStore) => IDBRequest<T> | void): Promise<T | undefined> {
  return abrir().then(db => new Promise((ok, mal) => {
    const tx = db.transaction(almacen, modo);
    const pedido = hacer(tx.objectStore(almacen));
    tx.oncomplete = () => ok(pedido ? pedido.result : undefined);
    tx.onerror = () => mal(tx.error ?? new Error("No se pudo guardar en el celular."));
    tx.onabort = () => mal(tx.error ?? new Error("No hay lugar en el celular para guardarlo."));
  }));
}

export const almacenCelular: AlmacenCola = {
  async todos() { return (await operar<EnvioCampo[]>(ENVIOS, "readonly", s => s.getAll())) ?? []; },
  async poner(envio) { await operar(ENVIOS, "readwrite", s => { s.put(envio); }); avisarCambio(); },
  async quitar(id) { await operar(ENVIOS, "readwrite", s => { s.delete(id); }); avisarCambio(); },
};

export function avisarCambio(): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(EVENTO_COLA));
}

/* ---------- Lo último que se leyó del servidor ---------- */

export async function guardarDato(ruta: string, valor: unknown): Promise<void> {
  await operar(DATOS, "readwrite", s => { s.put({ ruta, valor, guardado_en: new Date().toISOString() }); }).catch(() => undefined);
}

export async function leerDato<T>(ruta: string): Promise<T | undefined> {
  const fila = await operar<{ valor: T } | undefined>(DATOS, "readonly", s => s.get(ruta)).catch(() => undefined);
  return fila?.valor;
}

/** Al salir se borra lo leído (tiene nombres de personas); lo cargado sin enviar se queda. */
export async function borrarDatos(): Promise<void> {
  await operar(DATOS, "readwrite", s => { s.clear(); }).catch(() => undefined);
}

export const sinConexion = (x: unknown) => x instanceof ErrorApi && x.estado === 0;

/** Lee del servidor y se guarda una copia; sin señal, devuelve la última copia (si hay). */
export async function leerConRespaldo<T>(ruta: string): Promise<{ valor: T; guardado: boolean }> {
  try {
    const valor = await api<T>(ruta);
    void guardarDato(ruta, valor);
    return { valor, guardado: false };
  } catch (x) {
    if (!sinConexion(x)) throw x;
    const guardado = await leerDato<T>(ruta);
    if (guardado === undefined) throw x;
    return { valor: guardado, guardado: true };
  }
}

export async function parametrosCampo(): Promise<ParametrosCampo> {
  try { return (await leerConRespaldo<ParametrosCampo>("sin-senal/parametros")).valor; }
  catch { return PARAMETROS_POR_DEFECTO; }
}

/* ---------- Envío ---------- */

export async function enviarHttp(envio: EnvioCampo): Promise<ResultadoEnvio> {
  let respuesta: Response;
  try {
    respuesta = await fetch(`${baseApi()}/${envio.ruta}`, {
      method: "POST", cache: "no-store", credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...cabecerasSesion(), "X-Envio-Id": envio.id, "X-Envio-Momento": envio.momento },
      body: JSON.stringify(envio.cuerpo),
    });
  } catch { return { tipo: "red" }; }
  const cuerpo = await respuesta.json().catch(() => null);
  return clasificarRespuesta(respuesta.status, cuerpo);
}

let sincronizando: Promise<ResultadoSincronizar> | null = null;

/** Manda lo pendiente de esta persona, una sola vez a la vez (también entre pestañas). */
export function sincronizarAhora(usuario: string, dias: number): Promise<ResultadoSincronizar> {
  if (sincronizando) return sincronizando;
  const hacer = () => sincronizar(almacenCelular, enviarHttp, { usuario, dias });
  const bloqueos = typeof navigator !== "undefined" ? (navigator as Navigator & { locks?: LockManager }).locks : undefined;
  const promesa: Promise<ResultadoSincronizar> = (bloqueos ? bloqueos.request(BASE, () => hacer()) as unknown as Promise<ResultadoSincronizar> : hacer())
    .catch(() => ({ enviados: 0, aRevisar: 0, sinSenal: true, sesionVencida: false }))
    .finally(() => { sincronizando = null; avisarCambio(); });
  sincronizando = promesa;
  return promesa;
}

export type ResultadoCarga<T> = { guardado: false; respuesta: T } | { guardado: true };

/** Manda ya si hay señal. Sin señal o si se corta, lo guarda en el celular con sus fotos y
 * devuelve `guardado`. Si el servidor rechaza el dato con la persona delante, tira el error
 * para que lo corrija en el formulario. */
export async function enviarOGuardar<T>(datos: { ruta: string; cuerpo: unknown | ((id: string, momento: string) => unknown); descripcion: string; usuario: string }): Promise<ResultadoCarga<T>> {
  const id = crypto.randomUUID();
  const momento = new Date();
  const cuerpo = typeof datos.cuerpo === "function" ? (datos.cuerpo as (id: string, momento: string) => unknown)(id, momento.toISOString()) : datos.cuerpo;
  const envio = nuevoEnvio({ id, ruta: datos.ruta, cuerpo, descripcion: datos.descripcion, usuario: datos.usuario, momento });
  const r: ResultadoEnvio = typeof navigator !== "undefined" && navigator.onLine === false ? { tipo: "red" } : await enviarHttp(envio);
  if (r.tipo === "ok") return { guardado: false, respuesta: r.respuesta as T };
  if (r.tipo === "rechazado") throw new ErrorApi(r.mensaje, 400);
  // Sin señal o con la sesión vencida: queda en el celular y se manda después (con otra sesión si hace falta).
  try { await almacenCelular.poner(envio); }
  catch { throw new ErrorApi("No hay señal y el celular no dejó guardarlo (puede estar lleno). Probá de nuevo cuando haya señal.", 0); }
  return { guardado: true };
}

/* ---------- Service worker: las pantallas de campo abren sin señal ---------- */

/** Sólo en el servidor (no con `next dev`) y sólo para las pantallas de celular de campo:
 * el service worker controla `/celular/` o `/asistencia/` y nada más de Gestión. */
export function registrarPantallaSinSenal(alcance: "/celular/" | "/asistencia/"): void {
  if (process.env.NODE_ENV !== "production" || typeof navigator === "undefined" || !("serviceWorker" in navigator)) return;
  navigator.serviceWorker.register("/sw-campo.js", { scope: alcance }).then(async () => {
    const listo = await navigator.serviceWorker.ready;
    // Lo que esta pantalla ya cargó (pedazos de la app, imágenes) se guarda para abrir sin señal.
    const propios = performance.getEntriesByType("resource").map(r => r.name)
      .filter(u => u.startsWith(location.origin) && !u.includes("/api/") && !u.includes("/backend/"));
    listo.active?.postMessage({ tipo: "guardar", urls: [location.pathname, ...propios] });
  }).catch(() => undefined);
}
