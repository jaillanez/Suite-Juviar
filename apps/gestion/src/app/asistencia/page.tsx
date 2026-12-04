import type { Metadata, Viewport } from "next";
import { AsistenciaQr } from "@/components/asistencia-qr";

// Pública, sin ingreso: la abre el QR del dictado en el celular de quien asiste.
export const metadata: Metadata = { title: "Suite Juviar · Asistencia a capacitación", referrer: "no-referrer", robots: { index: false, follow: false } };
export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover", themeColor: "#174f3b" };

export default function Pagina() { return <AsistenciaQr />; }
