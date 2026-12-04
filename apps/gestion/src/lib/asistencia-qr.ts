// Asistencia a capacitación por QR (pantalla pública /asistencia) y foto del legajo.
// Funciones puras para poder probarlas sin navegador.

/** Código del dictado (`c`) y clave del minuto (`t`) que trae el QR: `/asistencia/?c=<código>&t=<clave>`.
 * Vacíos si no tienen la forma esperada. */
export function codigoDeLaDireccion(busqueda: string): { codigo: string; clave: string } {
  let params: URLSearchParams;
  try { params = new URLSearchParams(busqueda); } catch { return { codigo: "", clave: "" }; }
  const codigo = params.get("c") ?? ""; const clave = params.get("t") ?? "";
  return { codigo: /^[A-Za-z0-9_-]{16,64}$/.test(codigo) ? codigo : "", clave: /^[A-Za-z0-9_=-]{8,40}$/.test(clave) ? clave : "" };
}

/** Hora del celular con su huso horario («2026-12-10T08:29:50-03:00»): queda junto a la asistencia. */
export function horaLocalIso(d: Date = new Date()): string {
  const dos = (n: number) => String(Math.abs(n)).padStart(2, "0");
  const desfase = -d.getTimezoneOffset();
  const signo = desfase >= 0 ? "+" : "-";
  return `${d.getFullYear()}-${dos(d.getMonth() + 1)}-${dos(d.getDate())}T${dos(d.getHours())}:${dos(d.getMinutes())}:${dos(d.getSeconds())}`
    + `${signo}${dos(Math.trunc(desfase / 60))}:${dos(desfase % 60)}`;
}

/** Sólo números: el DNI con puntos o el legajo con espacios se mandan limpios. */
export function soloNumeros(texto: string): string {
  return texto.replace(/\D/g, "");
}

/** ¿Es un DNI completo? 7 u 8 números (con puntos o sin ellos). */
export function dniSuficiente(texto: string): boolean {
  const n = soloNumeros(texto).replace(/^0+/, "").length;
  return n >= 7 && n <= 8;
}

/** Fecha AAAA-MM-DD como «20/11/2026». */
export function fechaCorta(iso: string | null | undefined): string {
  if (!iso) return "";
  const [a, m, d] = iso.slice(0, 10).split("-");
  return a && m && d ? `${d}/${m}/${a}` : iso;
}

/** Medidas para achicar una foto: el lado más largo queda en `lado` como mucho. */
export function medidasAchicadas(ancho: number, alto: number, lado: number): { ancho: number; alto: number } {
  const escala = Math.min(1, lado / Math.max(ancho, alto, 1));
  return { ancho: Math.max(1, Math.round(ancho * escala)), alto: Math.max(1, Math.round(alto * escala)) };
}
