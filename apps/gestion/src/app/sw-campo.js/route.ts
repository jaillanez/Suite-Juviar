import { codigoServiceWorker } from "@/lib/sw-campo";

// Se genera al compilar (exportación estática) como /sw-campo.js, con la versión del despliegue.
export const dynamic = "force-static";

export function GET() {
  return new Response(codigoServiceWorker(process.env.NEXT_PUBLIC_GIT_COMMIT ?? "local"), {
    headers: { "Content-Type": "application/javascript; charset=utf-8", "Cache-Control": "no-cache" },
  });
}
