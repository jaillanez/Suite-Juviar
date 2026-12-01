// «¿Olvidaste tu contraseña?»: el correo trae `/restablecer/#<código>`. El código va después
// de «#» para que no viaje al servidor en la dirección ni quede en registros: la pantalla lo
// lee y lo manda sólo junto con la contraseña nueva.
// El enlace que llega por WhatsApp (alta o restablecer desde Usuarios) es igual por texto; con el
// botón de la plantilla de Meta llega como `/restablecer/?t=<código>` (Meta no deja «#» en la
// parte fija). La pantalla lo saca de la barra de direcciones apenas lo lee.

export const CLAVE_MINIMA = 10;

/** Código del enlace, o "" si la dirección no trae uno con la forma esperada. */
export function tokenDelEnlace(hash: string): string {
  let token = "";
  try { token = decodeURIComponent(hash.replace(/^#/, "").trim()); } catch { return ""; }
  return /^[A-Za-z0-9_-]{40,100}$/.test(token) ? token : "";
}

/** Código del enlace desde `#<código>` o, si no está, desde `?t=<código>`. */
export function tokenDeLaDireccion(hash: string, busqueda: string): string {
  const delHash = tokenDelEnlace(hash);
  if (delHash || hash.replace(/^#/, "")) return delHash;
  let t = "";
  try { t = new URLSearchParams(busqueda).get("t") ?? ""; } catch { return ""; }
  return tokenDelEnlace(t);
}

/** Mismas reglas que el servidor (validar_clave); "" si la contraseña sirve. */
export function problemaDeClave(clave: string): string {
  if (clave.length < CLAVE_MINIMA) return `La contraseña debe tener al menos ${CLAVE_MINIMA} caracteres.`;
  if (clave.trim() !== clave || !clave.trim()) return "La contraseña no puede empezar ni terminar con espacios.";
  return "";
}
