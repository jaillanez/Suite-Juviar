"use client";

import { FormEvent, useEffect, useState } from "react";
import { api, ErrorApi } from "@/lib/api";
import { fechaCorta } from "@/lib/asistencia-qr";
import { celularValido, errorArchivo, tokenDeLaDireccion } from "@/lib/seleccion-proceso";
import { FormularioEvaluacion } from "./seleccion-proceso";

// Páginas públicas de Selección (sin ingreso). El código del link viaja en el cuerpo del pedido,
// nunca en la dirección de la API, y se saca de la barra de direcciones apenas se lee.

type Pregunta = { id: string; texto: string; tipo: "SI_NO" | "OPCION" | "TEXTO"; opciones: string[]; obligatoria: boolean };
type Postulacion = { busqueda: string; preguntas: Pregunta[]; consentimiento: string; max_mb: number; formulario: string };

function leerBase64(archivo: File) { return new Promise<string>((ok, mal) => { const l = new FileReader(); l.onerror = mal; l.onload = () => ok(String(l.result).split(",")[1]); l.readAsDataURL(archivo); }); }

function useToken(): string | null {
  const [token, setToken] = useState<string | null>(null);
  useEffect(() => { setToken(tokenDeLaDireccion(window.location.search)); window.history.replaceState(null, "", window.location.pathname); }, []);
  return token;
}

const mensajePublico = (x: unknown, otro: string) => x instanceof ErrorApi && [400, 404, 410, 429].includes(x.estado) ? x.message : otro;

export function PostularPublico() {
  const token = useToken();
  const [datos, setDatos] = useState<Postulacion | null>(null); const [error, setError] = useState(""); const [enviando, setEnviando] = useState(false); const [listo, setListo] = useState("");
  useEffect(() => {
    if (!token) return;
    api<Postulacion>("seleccion-publica/postulacion/abrir", { method: "POST", body: JSON.stringify({ token }) }).then(setDatos)
      .catch(x => setError(mensajePublico(x, "No pudimos abrir la búsqueda. Revisá la conexión y probá de nuevo.")));
  }, [token]);
  async function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!datos || !token) return; setError("");
    const f = new FormData(e.currentTarget); const archivo = f.get("cv") as File | null;
    const problema = errorArchivo(archivo && archivo.size ? archivo : null, datos.max_mb);
    if (problema) { setError(problema); return; }
    if (!celularValido(String(f.get("telefono") ?? ""))) { setError("Escribí tu celular con código de área, sin el 0 ni el 15 (por ejemplo 2645551234)."); return; }
    if (f.get("consentimiento") !== "on") { setError("Para postularte tenés que aceptar el uso de tus datos."); return; }
    setEnviando(true);
    try {
      const respuestas = Object.fromEntries(datos.preguntas.map(p => [p.id, String(f.get(`p-${p.id}`) ?? "")]));
      const r = await api<{ mensaje: string }>("seleccion-publica/postulacion/enviar", { method: "POST", body: JSON.stringify({
        token, formulario: datos.formulario, nombre: f.get("nombre"), telefono: f.get("telefono"), correo: f.get("correo") || "",
        respuestas, consentimiento: true, sitio_web: f.get("sitio_web") || "",
        archivo: { nombre: archivo!.name, contenido_base64: await leerBase64(archivo!) },
      }) });
      setListo(r.mensaje);
    } catch (x) { setError(mensajePublico(x, "No pudimos enviar tu postulación. Probá de nuevo en un rato.")); }
    finally { setEnviando(false); }
  }
  return <main className="cel cel-ingreso">
    <img className="cel-logo" src="/isotipo-enav-juviar.png" alt="Enav Juviar" />
    <h1 className="cel-titulo">Postulate</h1>
    {token === null ? <p className="cel-cargando">Cargando…</p>
      : !token ? <p className="cel-error" role="alert">El link no se leyó bien. Abrilo de nuevo o escaneá otra vez el QR.</p>
      : listo ? <p className="cel-exito cel-registrado" role="status">{listo}</p>
      : !datos ? (error ? <p className="cel-error" role="alert">{error}</p> : <p className="cel-cargando">Cargando…</p>)
      : <>
        <p className="cel-subtitulo">{datos.busqueda}</p>
        {error && <p className="cel-error" role="alert">{error}</p>}
        <form className="cel-form" onSubmit={enviar}>
          <label>Nombre y apellido<input name="nombre" autoComplete="name" required minLength={3} maxLength={120} /></label>
          <label>Celular (WhatsApp)<input name="telefono" inputMode="tel" autoComplete="tel" required maxLength={30} placeholder="Ej.: 2645551234" /></label>
          <label>Correo (opcional)<input name="correo" type="email" autoComplete="email" maxLength={160} /></label>
          <label>Tu currículum (PDF o foto, hasta {datos.max_mb} MB)<input name="cv" type="file" required accept="application/pdf,image/jpeg,image/png,image/webp" /></label>
          {datos.preguntas.map(p => p.tipo === "TEXTO"
            ? <label key={p.id}>{p.texto}{!p.obligatoria && " (opcional)"}<input name={`p-${p.id}`} required={p.obligatoria} maxLength={300} /></label>
            : <fieldset key={p.id} className="cel-opciones"><legend>{p.texto}</legend>{(p.tipo === "SI_NO" ? ["SI", "NO"] : p.opciones).map(o => <label key={o} className="casilla"><input type="radio" name={`p-${p.id}`} value={o} required={p.obligatoria} /> {o === "SI" ? "Sí" : o === "NO" ? "No" : o}</label>)}</fieldset>)}
          <label className="cel-trampa" aria-hidden="true" style={{ position: "absolute", left: "-10000px" }}>No completar<input name="sitio_web" tabIndex={-1} autoComplete="off" /></label>
          <label className="casilla"><input type="checkbox" name="consentimiento" required /> <span>{datos.consentimiento}</span></label>
          <button className="cel-boton" disabled={enviando}>{enviando ? "Enviando…" : "Enviar postulación"}</button>
        </form>
      </>}
    <p className="cel-pie">Te vamos a escribir por WhatsApp. Si no querés recibir más mensajes, respondé BAJA.</p>
  </main>;
}

type Evaluacion = { busqueda: string; postulante: string; fecha: string; hora: string; entrevistador: string; criterios: string[]; cargada: boolean };

export function EvaluacionPublica() {
  const token = useToken();
  const [datos, setDatos] = useState<Evaluacion | null>(null); const [error, setError] = useState(""); const [listo, setListo] = useState("");
  useEffect(() => {
    if (!token) return;
    api<Evaluacion>("seleccion-publica/evaluacion/abrir", { method: "POST", body: JSON.stringify({ token }) }).then(setDatos)
      .catch(x => setError(mensajePublico(x, "No pudimos abrir la evaluación. Revisá la conexión y probá de nuevo.")));
  }, [token]);
  return <main className="cel cel-ingreso">
    <img className="cel-logo" src="/isotipo-enav-juviar.png" alt="Enav Juviar" />
    <h1 className="cel-titulo">Evaluación de la entrevista</h1>
    {token === null ? <p className="cel-cargando">Cargando…</p>
      : !token ? <p className="cel-error" role="alert">El enlace no se leyó bien. Pedile uno nuevo a Recursos Humanos.</p>
      : listo ? <p className="cel-exito cel-registrado" role="status">{listo}</p>
      : !datos ? (error ? <p className="cel-error" role="alert">{error}</p> : <p className="cel-cargando">Cargando…</p>)
      : datos.cargada ? <p className="cel-aviso">Esta evaluación ya está cargada. ¡Gracias!</p>
      : <>
        <p className="cel-subtitulo">{datos.postulante}<br /><span className="cel-texto">{datos.busqueda} · {fechaCorta(datos.fecha)} {datos.hora}</span></p>
        <FormularioEvaluacion criterios={datos.criterios} boton="Enviar evaluación" enviar={async c => {
          try { const r = await api<{ mensaje: string }>("seleccion-publica/evaluacion/enviar", { method: "POST", body: JSON.stringify({ token, ...c }) }); setListo(r.mensaje); }
          catch (x) { throw new Error(mensajePublico(x, "No pudimos guardar la evaluación. Probá de nuevo.")); }
        }} />
      </>}
    <p className="cel-pie">El enlace es personal y vence. Sólo evaluá lo laboral.</p>
  </main>;
}
