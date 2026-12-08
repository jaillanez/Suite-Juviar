"use client";

import { FormEvent, useEffect, useState } from "react";
import { api, ErrorApi } from "@/lib/api";
import { codigoDeLaDireccion, dniSuficiente, fechaCorta, horaLocalIso, soloNumeros } from "@/lib/asistencia-qr";
import { parametrosCampo, registrarPantallaSinSenal, sinConexion, type ParametrosCampo } from "@/lib/campo-navegador";
import { AvisoCola, ColaCampo, GUARDADO_EN_CELULAR, useCola } from "./sin-senal";

// Pantalla pública que abre el QR de un dictado: la persona escribe su legajo y su DNI completo y
// queda registrada. No muestra datos de nadie: sólo el tema del dictado y «Registrado ✓».
// El QR de la sala cambia cada minuto; al abrirlo el servidor da un pase de 5 minutos para el formulario.
// Sin señal (sala o finca sin cobertura): se guarda en el celular con la clave del minuto del QR y la
// hora, y se manda solo cuando vuelve la señal; el servidor controla el horario con ese minuto.

type Dictado = { tema: string; fecha: string; horario: string | null; estado: "abierta" | "todavia_no" | "cerrada"; abre: string; cierra: string; solo_convocados: boolean; pase: string };

export function AsistenciaQr() {
  const [parametros, setParametros] = useState<ParametrosCampo | null>(null);
  useEffect(() => { registrarPantallaSinSenal("/asistencia/"); void parametrosCampo().then(setParametros); }, []);
  return <ColaCampo usuario="publico" parametros={parametros}><Formulario /></ColaCampo>;
}

function Formulario() {
  const [codigo, setCodigo] = useState<string | null>(null); const [claveQr, setClaveQr] = useState("");
  const [dictado, setDictado] = useState<Dictado | null>(null); const [sinSenal, setSinSenal] = useState(false);
  const [error, setError] = useState(""); const [enviando, setEnviando] = useState(false);
  const [listo, setListo] = useState<"" | "registrado" | "guardado">("");
  const cola = useCola();

  useEffect(() => {
    const { codigo: c, clave } = codigoDeLaDireccion(window.location.search);
    setCodigo(c); setClaveQr(clave);
    if (!c) return;
    // La clave del minuto ya no sirve para nada más: se saca de la barra de direcciones.
    window.history.replaceState(null, "", window.location.pathname);
    api<Dictado>(`asistencia-qr/${c}?t=${encodeURIComponent(clave)}`).then(setDictado).catch((x) => {
      if (sinConexion(x) && clave) { setSinSenal(true); return; }
      setError(x instanceof ErrorApi && [404, 410, 429].includes(x.estado) ? x.message : "No pudimos abrir la capacitación. Revisá la conexión y escaneá de nuevo.");
    });
  }, []);

  // Lo guardado sin señal ya se mandó: queda registrado.
  const quedan = (cola?.envios ?? []).filter(e => e.usuario === "publico");
  useEffect(() => { if (listo === "guardado" && !quedan.length) setListo("registrado"); }, [listo, quedan.length]);

  async function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError("");
    const f = new FormData(e.currentTarget);
    const legajo = String(f.get("legajo") ?? "").trim(); const dni = soloNumeros(String(f.get("dni") ?? ""));
    if (!dniSuficiente(dni)) { setError("Escribí tu DNI completo, sin puntos (7 u 8 números)."); return; }
    setEnviando(true);
    const cuerpo = { pase: dictado?.pase ?? "", clave: claveQr, legajo, dni, hora_dispositivo: horaLocalIso() };
    try {
      if (!cola) { await api(`asistencia-qr/${codigo}`, { method: "POST", body: JSON.stringify(cuerpo) }); setListo("registrado"); }
      else setListo((await cola.cargar(`asistencia-qr/${codigo}`, cuerpo, `Asistencia a ${dictado?.tema || "la capacitación"} · legajo ${legajo}`)).guardado ? "guardado" : "registrado");
    }
    catch (x) { setError(x instanceof Error ? x.message : "No pudimos registrar tu asistencia."); }
    finally { setEnviando(false); }
  }

  return <main className="cel cel-ingreso">
    <img className="cel-logo" src="/isotipo-enav-juviar.png" alt="Enav Juviar" />
    <h1 className="cel-titulo">Asistencia a la capacitación</h1>
    {codigo === null ? <p className="cel-cargando">Cargando…</p>
      : !codigo ? <p className="cel-error" role="alert">El código no se leyó bien. Escaneá de nuevo el QR que muestra el instructor.</p>
      : listo === "registrado" ? <p className="cel-exito cel-registrado" role="status">Registrado ✓</p>
      : listo === "guardado" ? <><p className="cel-aviso cel-registrado" role="status">{GUARDADO_EN_CELULAR}.</p>
        <p className="cel-texto">Dejá esta página abierta o volvé a abrirla cuando tengas señal: se manda sola.</p><AvisoCola /></>
      : <>
        <AvisoCola />
        {sinSenal && <p className="cel-aviso">No hay señal. Completá tus datos igual: se guardan en el celular y se envían solos cuando vuelva la señal.</p>}
        {dictado && <p className="cel-subtitulo">{dictado.tema}<br /><span className="cel-texto">{fechaCorta(dictado.fecha)}{dictado.horario ? ` · ${dictado.horario}` : ""}</span></p>}
        {dictado?.estado === "todavia_no" && <p className="cel-aviso">Todavía no empezó: te podés registrar desde las {dictado.abre}.</p>}
        {dictado?.estado === "cerrada" && <p className="cel-aviso">La toma de asistencia ya cerró. Avisale al instructor.</p>}
        {dictado?.solo_convocados && <p className="cel-texto">Sólo se pueden registrar las personas invitadas a este dictado.</p>}
        {error && <p className="cel-error" role="alert">{error}</p>}
        {(dictado ? dictado.estado !== "cerrada" : sinSenal) && <form className="cel-form" onSubmit={enviar}>
          <label>Tu número de legajo<input name="legajo" inputMode="numeric" autoComplete="off" required maxLength={20} autoFocus /></label>
          <label>Tu DNI completo<input name="dni" inputMode="numeric" autoComplete="off" required maxLength={12} /></label>
          <button className="cel-boton" disabled={enviando}>{enviando ? "Registrando…" : "Registrar mi asistencia"}</button>
        </form>}
      </>}
    <p className="cel-pie">Si no podés registrarte, firmá la planilla en papel.</p>
  </main>;
}
