// «Agregar a la pantalla de inicio» para las pantallas de celular: abre directo en /celular/.
export const dynamic = "force-static";

export function GET() {
  return Response.json({
    name: "Suite Juviar · Celular", short_name: "Suite Juviar", lang: "es-AR",
    start_url: "/celular/", scope: "/celular/", display: "standalone",
    background_color: "#f4f6f5", theme_color: "#174f3b",
    icons: [{ src: "/isotipo-enav-juviar.png", sizes: "any", type: "image/png" }],
  }, { headers: { "Content-Type": "application/manifest+json" } });
}
