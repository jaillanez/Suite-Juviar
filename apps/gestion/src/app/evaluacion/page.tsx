import type { Metadata, Viewport } from "next";
import { EvaluacionPublica } from "@/components/seleccion-publica";

// Pública, sin ingreso: el enlace personal (vence) para que quien entrevistó evalúe la entrevista.
export const metadata: Metadata = { title: "Suite Juviar · Evaluación de entrevista", referrer: "no-referrer", robots: { index: false, follow: false } };
export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover", themeColor: "#174f3b" };

export default function Pagina() { return <EvaluacionPublica />; }
