// Servidor de demostración: sin avisos de «datos de prueba» en pantalla.
export const ocultarMarcasPrueba = process.env.NEXT_PUBLIC_OCULTAR_MARCAS_PRUEBA === "1";

export class ErrorApi extends Error {
  constructor(message: string, public estado: number) { super(message); }
}

// Con ingreso real la sesión viaja en una cookie que el navegador no deja leer.
export function ingresoReal(): boolean {
  return typeof window !== "undefined" && sessionStorage.getItem("gestion-modo") === "real";
}

// Pantalla /subir (link personal + PIN): la sesión es otra cookie, HttpOnly, que el servidor
// sólo mira cuando llega esta cabecera. No se mandan las cabeceras de prueba de Gestión.
let ingresoSubida = false;
export function usarIngresoSubida(): void { ingresoSubida = true; }

/** Cabeceras de la sesión (las de prueba, o la de /subir); con ingreso real va la cookie sola. */
export function cabecerasSesion(): Record<string, string> {
  if (ingresoSubida) return { "X-Ingreso-Subida": "1" };
  if (ingresoReal()) return {};
  const guardada = typeof window === "undefined" ? null : sessionStorage.getItem("gestion-sesion");
  const sesion = guardada ? JSON.parse(guardada) as { perfil: string; empresa: string } : null;
  return sesion ? {
    "X-Perfil-Simulado": sesion.perfil,
    "X-Empresa-Simulada": sesion.empresa,
    "X-Actor-Simulado": `${sesion.perfil.toLowerCase()}-prueba`,
  } : {};
}

export const SIN_CONEXION = "No hubo conexión con el servidor (se cortó internet o la página quedó abierta mucho tiempo). No se guardó nada: probá de nuevo.";

/** El pedido no llegó o se cortó la respuesta. Lo que se puede repetir sin riesgo (leer, guardar
 * los mismos datos, borrar) se reintenta una vez; un alta o un envío no, para no hacerlo dos veces. */
async function pedir(url: string, init: RequestInit): Promise<Response> {
  const metodo = (init.method ?? "GET").toUpperCase();
  try { return await fetch(url, init); }
  catch {
    if (!["GET", "HEAD", "PUT", "DELETE"].includes(metodo)) throw new ErrorApi(SIN_CONEXION, 0);
    await new Promise((r) => setTimeout(r, 800));
    try { return await fetch(url, init); } catch { throw new ErrorApi(SIN_CONEXION, 0); }
  }
}

/** Base de la API: «/api/v1» en el servidor, «/backend» con `next dev`. */
export const baseApi = () => process.env.NEXT_PUBLIC_API_URL ?? "/backend";

export async function api<T>(ruta: string, opciones?: RequestInit): Promise<T> {
  const base = baseApi();
  const respuesta = await pedir(`${base}/${ruta.replace(/^\//, "")}`, {
    cache: "no-store",
    ...opciones,
    headers: {
      "Content-Type": "application/json",
      ...cabecerasSesion(),
      ...opciones?.headers,
    },
  });
  const cuerpo = await respuesta.json().catch(() => null);
  if (respuesta.status === 401 && !ingresoSubida && ingresoReal() && !ruta.replace(/^\//, "").startsWith("ingreso")) {
    sessionStorage.removeItem("gestion-sesion");
    window.location.assign("/");
  }
  if (!respuesta.ok) {
    const mensaje = cuerpo?.detail ?? cuerpo?.error ?? "No pudimos completar la operación.";
    throw new ErrorApi(typeof mensaje === "string" ? mensaje : "Revisá los datos e intentá nuevamente.", respuesta.status);
  }
  return cuerpo as T;
}

export async function abrirArchivo(ruta: string): Promise<void> {
  const base = process.env.NEXT_PUBLIC_API_URL ?? "/backend";
  const pestaña = window.open("about:blank", "_blank");
  try {
    const respuesta = await pedir(`${base}/${ruta.replace(/^\//, "")}`, {
      cache: "no-store",
      headers: cabecerasSesion(),
    });
    if (!respuesta.ok) {
      const cuerpo = await respuesta.json().catch(() => null);
      throw new ErrorApi(cuerpo?.detail ?? cuerpo?.error ?? "No pudimos abrir el archivo.", respuesta.status);
    }
    const url = URL.createObjectURL(await respuesta.blob());
    if (pestaña) pestaña.location.href = url;
    else window.location.href = url;
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (error) {
    pestaña?.close();
    throw error;
  }
}

export async function descargarArchivo(ruta: string, nombre: string): Promise<void> {
  const base = process.env.NEXT_PUBLIC_API_URL ?? "/backend";
  const respuesta = await pedir(`${base}/${ruta.replace(/^\//, "")}`, { cache: "no-store", headers: cabecerasSesion() });
  if (!respuesta.ok) {
    const cuerpo = await respuesta.json().catch(() => null);
    throw new ErrorApi(cuerpo?.detail ?? cuerpo?.error ?? "No pudimos descargar el archivo.", respuesta.status);
  }
  const url = URL.createObjectURL(await respuesta.blob());
  const enlace = document.createElement("a");
  enlace.href = url;
  enlace.download = nombre;
  enlace.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
