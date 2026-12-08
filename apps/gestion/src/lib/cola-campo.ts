// Cola de lo cargado en el celular sin señal (finca, planta). La misma idea que la tablet de la
// guardia (apps/fila): si no hay conexión, lo cargado queda en el celular y se manda en orden
// cuando vuelve la señal. Funciones puras, sin navegador, para poder probarlas.
//
// Cada envío lleva un identificador único (cabecera X-Envio-Id) y la hora real en que se cargó
// (X-Envio-Momento): el servidor no lo registra dos veces si llega repetido y guarda las dos horas.

export type EstadoEnvio = "pendiente" | "revisar";

export type EnvioCampo = {
  id: string;
  /** Ruta de la API, sin la base (`activos/ordenes-trabajo`). */
  ruta: string;
  cuerpo: unknown;
  /** Hora real en que se cargó en el celular (ISO). */
  momento: string;
  /** Qué es, en palabras simples: «Pedido de OT · BOM-0001». */
  descripcion: string;
  /** De quién es: sólo se manda con la sesión de esa persona. */
  usuario: string;
  estado: EstadoEnvio;
  /** Por qué no se pudo enviar (sólo cuando hay que revisarlo). */
  error: string;
  intentos: number;
};

/** Dónde se guarda la cola (IndexedDB en el celular, memoria en las pruebas). */
export interface AlmacenCola {
  todos(): Promise<EnvioCampo[]>;
  poner(envio: EnvioCampo): Promise<void>;
  quitar(id: string): Promise<void>;
}

export type ResultadoEnvio =
  | { tipo: "ok"; respuesta: unknown }
  | { tipo: "red" } // sin señal o el servidor no contestó: se reintenta más tarde
  | { tipo: "sesion" } // la sesión venció: se pide entrar de nuevo, sin perder nada
  | { tipo: "rechazado"; mensaje: string }; // el dato no se acepta: queda para revisar

export type EnviarUno = (envio: EnvioCampo) => Promise<ResultadoEnvio>;

/** Un error 500 repetido no se reintenta para siempre: después de estas veces queda para revisar. */
export const INTENTOS_ERROR_SERVIDOR = 3;

const DIA_MS = 24 * 60 * 60 * 1000;

/** Texto del error que devolvió la API (FastAPI: `detail` texto o lista de campos). */
export function mensajeDeError(cuerpo: unknown): string {
  const detalle = (cuerpo as { detail?: unknown } | null)?.detail ?? (cuerpo as { error?: unknown } | null)?.error;
  if (typeof detalle === "string" && detalle.trim()) return detalle;
  if (Array.isArray(detalle)) return "Hay datos que no están bien. Cargalo de nuevo.";
  return "El servidor no lo aceptó.";
}

/** Qué hacer según la respuesta del servidor. `estado` 0 = no hubo respuesta (sin señal). */
export function clasificar(estado: number, cuerpo: unknown): ResultadoEnvio {
  if (estado >= 200 && estado < 300) return { tipo: "ok", respuesta: cuerpo };
  if (estado === 0 || estado === 408 || estado === 425 || estado === 429 || estado >= 501) return { tipo: "red" };
  if (estado === 401) return { tipo: "sesion" };
  return { tipo: "rechazado", mensaje: mensajeDeError(cuerpo) };
}

/** ¿Pasaron más días que los de Parámetros desde que se cargó? */
export function vencido(envio: Pick<EnvioCampo, "momento">, dias: number, ahora: Date = new Date()): boolean {
  const cargado = Date.parse(envio.momento);
  return Number.isFinite(cargado) && ahora.getTime() - cargado > dias * DIA_MS;
}

export function textoVencido(dias: number): string {
  return `Pasaron más de ${dias} días sin señal y ya no se manda solo. Cargalo de nuevo o avisale a tu jefe.`;
}

export function nuevoEnvio(datos: { id: string; ruta: string; cuerpo: unknown; descripcion: string; usuario: string; momento?: Date }): EnvioCampo {
  return {
    id: datos.id, ruta: datos.ruta.replace(/^\//, ""), cuerpo: datos.cuerpo, descripcion: datos.descripcion,
    usuario: datos.usuario, momento: (datos.momento ?? new Date()).toISOString(), estado: "pendiente", error: "", intentos: 0,
  };
}

/** En el orden en que se cargaron. */
export function enOrden(envios: EnvioCampo[]): EnvioCampo[] {
  return [...envios].sort((a, b) => a.momento.localeCompare(b.momento) || a.id.localeCompare(b.id));
}

export type Resumen = { pendientes: number; revisar: number; otros: number };

export function resumir(envios: EnvioCampo[], usuario: string): Resumen {
  const propios = envios.filter(e => e.usuario === usuario);
  return {
    pendientes: propios.filter(e => e.estado === "pendiente").length,
    revisar: propios.filter(e => e.estado === "revisar").length,
    otros: envios.length - propios.length,
  };
}

export type ResultadoSincronizar = { enviados: number; aRevisar: number; sinSenal: boolean; sesionVencida: boolean };

/** Manda en orden lo pendiente de `usuario`. Se corta con el primer «sin señal» o «sesión
 * vencida» (lo que sigue espera, para no desordenar); lo rechazado queda para revisar y sigue. */
export async function sincronizar(almacen: AlmacenCola, enviar: EnviarUno, opciones: { usuario: string; dias: number; ahora?: Date }): Promise<ResultadoSincronizar> {
  const resultado: ResultadoSincronizar = { enviados: 0, aRevisar: 0, sinSenal: false, sesionVencida: false };
  const pendientes = enOrden(await almacen.todos()).filter(e => e.usuario === opciones.usuario && e.estado === "pendiente");
  for (const envio of pendientes) {
    if (vencido(envio, opciones.dias, opciones.ahora)) {
      await almacen.poner({ ...envio, estado: "revisar", error: textoVencido(opciones.dias) });
      resultado.aRevisar += 1;
      continue;
    }
    let r: ResultadoEnvio;
    try { r = await enviar(envio); } catch { r = { tipo: "red" }; }
    if (r.tipo === "ok") { await almacen.quitar(envio.id); resultado.enviados += 1; continue; }
    if (r.tipo === "sesion") { resultado.sesionVencida = true; break; }
    if (r.tipo === "red") { resultado.sinSenal = true; break; }
    const intentos = envio.intentos + 1;
    // Un 500 puede ser pasajero: se reintenta unas veces antes de dejarlo para revisar.
    if (r.mensaje === ERROR_SERVIDOR && intentos < INTENTOS_ERROR_SERVIDOR) {
      await almacen.poner({ ...envio, intentos });
      resultado.sinSenal = true;
      break;
    }
    await almacen.poner({ ...envio, intentos, estado: "revisar", error: r.mensaje });
    resultado.aRevisar += 1;
  }
  return resultado;
}

/** Mensaje con que se marca un error 500 (ver `clasificarRespuesta`). */
export const ERROR_SERVIDOR = "El servidor tuvo un problema al guardarlo. Probá de nuevo más tarde.";

/** Como `clasificar`, pero un 500 se distingue de un rechazo por datos. */
export function clasificarRespuesta(estado: number, cuerpo: unknown): ResultadoEnvio {
  if (estado === 500) return { tipo: "rechazado", mensaje: ERROR_SERVIDOR };
  return clasificar(estado, cuerpo);
}

/** Vuelve a la cola algo que estaba para revisar (por ejemplo, después de corregir la sesión). */
export async function reintentar(almacen: AlmacenCola, id: string): Promise<void> {
  const envio = (await almacen.todos()).find(e => e.id === id);
  if (envio) await almacen.poner({ ...envio, estado: "pendiente", error: "", intentos: 0, momento: envio.momento });
}

/** Cola en memoria (pruebas, o navegador sin IndexedDB). */
export function almacenEnMemoria(inicial: EnvioCampo[] = []): AlmacenCola & { datos: Map<string, EnvioCampo> } {
  const datos = new Map(inicial.map(e => [e.id, e]));
  return {
    datos,
    async todos() { return [...datos.values()]; },
    async poner(envio) { datos.set(envio.id, envio); },
    async quitar(id) { datos.delete(id); },
  };
}
