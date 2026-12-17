import type { Metadata, Viewport } from "next";
import { PostularPublico } from "@/components/seleccion-publica";

// Pública, sin ingreso: la abre el link o el QR de una búsqueda de Selección.
export const metadata: Metadata = { title: "Suite Juviar · Postulación", referrer: "no-referrer", robots: { index: false, follow: false } };
export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover", themeColor: "#174f3b" };

export default function Pagina() { return <PostularPublico />; }
