/** Código de equipo como lo guarda la suite: «bom-1», «BOM 1» o «BOM1» → «BOM-0001». */
export function normalizarCodigo(texto: string): string {
  const limpio = texto.trim().toUpperCase();
  const hallado = /^([A-Z]{2,5})[\s\-_.]*0*(\d{1,6})$/.exec(limpio);
  return hallado ? `${hallado[1]}-${hallado[2].padStart(4, "0")}` : limpio;
}
