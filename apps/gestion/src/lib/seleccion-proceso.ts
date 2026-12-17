// Proceso de selección después del CV: etapas, link público, entrevistas y evaluación.
// Funciones puras para poder probarlas sin navegador.

export const ETAPAS = ["NUEVO", "PRESELECCIONADO", "ENTREVISTA", "OFERTA", "CONTRATADO", "DESCARTADO"] as const;
export type Etapa = (typeof ETAPAS)[number];
export const NOMBRE_ETAPA: Record<Etapa, string> = { NUEVO: "Nuevo", PRESELECCIONADO: "Preseleccionado", ENTREVISTA: "Entrevista", OFERTA: "Oferta", CONTRATADO: "Contratado", DESCARTADO: "Descartado" };

export const ESTADO_ENTREVISTA: Record<string, string> = { CITADA: "Citado", CONFIRMADA: "Confirmó", PIDE_OTRO_HORARIO: "Pide otro horario", REALIZADA: "Realizada", NO_ASISTIO: "No vino", CANCELADA: "Cancelada" };

/** Cuántos postulantes hay en cada etapa (todas las etapas aparecen, aunque tengan cero). */
export function contarPorEtapa(filas: Array<{ etapa: string }>): Record<Etapa, number> {
  const cuenta = Object.fromEntries(ETAPAS.map(e => [e, 0])) as Record<Etapa, number>;
  for (const f of filas) if ((ETAPAS as readonly string[]).includes(f.etapa)) cuenta[f.etapa as Etapa] += 1;
  return cuenta;
}

/** Las etapas a las que se puede pasar desde una (todas menos la actual). */
export function etapasDestino(actual: string): Etapa[] {
  return ETAPAS.filter(e => e !== actual);
}

/** Código del link público (`t`): `/postular/?t=<código>` o `/evaluacion/?t=<código>`. Vacío si no tiene la forma esperada. */
export function tokenDeLaDireccion(busqueda: string): string {
  let params: URLSearchParams;
  try { params = new URLSearchParams(busqueda); } catch { return ""; }
  const token = params.get("t") ?? "";
  return /^[A-Za-z0-9_-]{40,100}$/.test(token) ? token : "";
}

/** ¿El archivo sirve para postularse? PDF o foto, hasta `maximoMb`. Devuelve el error o "". */
export function errorArchivo(archivo: { name: string; size: number; type: string } | null, maximoMb: number): string {
  if (!archivo) return "Elegí tu currículum (PDF o foto).";
  if (archivo.size > maximoMb * 1024 * 1024) return `El archivo pesa más de ${maximoMb} MB. Probá con un PDF más liviano o una foto.`;
  const tipo = archivo.type || "";
  if (!/^(application\/pdf|image\/(jpeg|png|webp))$/.test(tipo) && !/\.(pdf|jpe?g|png|webp)$/i.test(archivo.name)) return "El currículum tiene que ser un PDF o una foto (JPG, PNG o WEBP).";
  return "";
}

/** Celular con característica y sin el 15 («0264 555-1234», «+54 9 264 555 1234»): 10 números. Igual que el servidor. */
export function celularValido(texto: string): boolean {
  let d = texto.replace(/\D/g, "");
  if (d.startsWith("00")) d = d.slice(2);
  if (d.startsWith("54")) d = d.slice(2);
  if (d.startsWith("9") && d.length === 11) d = d.slice(1);
  if (d.startsWith("0")) d = d.slice(1);
  return /^[1-9]\d{9}$/.test(d);
}

/** Fecha y hora de una entrevista para mostrar: «lunes 02/03 · 09:30». */
export function cuandoEntrevista(fecha: string, hora: string): string {
  const [a, m, d] = fecha.split("-").map(Number);
  if (!a || !m || !d) return `${fecha} · ${hora}`;
  const dias = ["domingo", "lunes", "martes", "miércoles", "jueves", "viernes", "sábado"];
  return `${dias[new Date(a, m - 1, d).getDay()]} ${String(d).padStart(2, "0")}/${String(m).padStart(2, "0")} · ${hora}`;
}

/** Fecha local AAAA-MM-DD sumando días (para «próximas» entrevistas). */
export function sumarDias(fecha: string, dias: number): string {
  const [a, m, d] = fecha.split("-").map(Number);
  const r = new Date(a, m - 1, d + dias);
  return `${r.getFullYear()}-${String(r.getMonth() + 1).padStart(2, "0")}-${String(r.getDate()).padStart(2, "0")}`;
}
