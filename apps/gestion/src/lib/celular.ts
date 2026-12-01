// Celulares como los guarda la suite: 549 + área + número (13 dígitos). Para mostrarlos se saca
// el 549, igual que en «Personal en el bot».

/** "5492644567890" → "264 4567890". Si no tiene esa forma, se muestra tal cual. */
export function celularLegible(celular: string | null | undefined): string {
  if (!celular) return "";
  const nacional = celular.startsWith("549") && celular.length === 13 ? celular.slice(3) : celular;
  return nacional.length === 10 ? `${nacional.slice(0, 3)} ${nacional.slice(3)}` : nacional;
}

/** ¿Lo escrito ya parece un celular completo (área + número)? Sólo para mostrar la casilla de
 * WhatsApp mientras se escribe; el servidor es el que valida. */
export function pareceCelular(texto: string): boolean {
  return texto.replace(/\D/g, "").length >= 10;
}

export type EnvioClave = { estado: "enviado" | "fallo" | "pendiente"; momento: string; detalle: string | null } | null | undefined;

/** Cómo salió el último WhatsApp con el enlace para elegir la clave, en palabras simples. */
export function estadoEnvio(envio: EnvioClave): string {
  if (!envio) return "";
  const cuando = new Date(envio.momento).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" });
  if (envio.estado === "enviado") return `Enlace enviado por WhatsApp el ${cuando}.`;
  if (envio.estado === "fallo") return `El WhatsApp con el enlace no salió (${cuando}). Probá mandarlo de nuevo.`;
  return "El WhatsApp con el enlace se está mandando…";
}
