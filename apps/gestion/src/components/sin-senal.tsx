"use client";

import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import {
  almacenCelular, enviarOGuardar, EVENTO_COLA, PARAMETROS_POR_DEFECTO, sincronizarAhora,
  type ParametrosCampo, type ResultadoCarga,
} from "@/lib/campo-navegador";
import { reintentar, resumir, type EnvioCampo } from "@/lib/cola-campo";

// Lo cargado sin señal en el celular: el aviso con cuántas cargas esperan, «Enviar ahora» y lo que
// el servidor no aceptó (para revisar, nunca se borra solo).

export const GUARDADO_EN_CELULAR = "Guardado en el celular, se envía cuando haya señal";

type Cola = {
  usuario: string;
  parametros: ParametrosCampo;
  envios: EnvioCampo[];
  conSenal: boolean;
  sesionVencida: boolean;
  ultimo: string;
  /** Lleva a la pantalla de ingreso (sesión vencida), sin perder lo guardado. */
  entrar?: () => void;
  enviarAhora: () => Promise<void>;
  cargar: <T>(ruta: string, cuerpo: unknown | ((id: string, momento: string) => unknown), descripcion: string) => Promise<ResultadoCarga<T>>;
};

const Contexto = createContext<Cola | null>(null);

export function useCola(): Cola | null { return useContext(Contexto); }

const fechaHora = (iso: string) => new Date(iso).toLocaleString("es-AR", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

/** Envuelve las pantallas de celular de una persona: manda lo pendiente cuando vuelve la señal,
 * al volver a la pantalla, cada minuto mientras quede algo y con «Enviar ahora». */
export function ColaCampo({ usuario, parametros, children, entrar }: { usuario: string; parametros: ParametrosCampo | null; children: ReactNode; entrar?: () => void }) {
  const [envios, setEnvios] = useState<EnvioCampo[]>([]);
  const [conSenal, setConSenal] = useState(true);
  const [sesionVencida, setSesionVencida] = useState(false);
  const [ultimo, setUltimo] = useState("");
  const params = parametros ?? PARAMETROS_POR_DEFECTO;
  useEffect(() => { if (!ultimo) return; const t = window.setTimeout(() => setUltimo(""), 20_000); return () => window.clearTimeout(t); }, [ultimo]);

  const leer = useCallback(async () => { setEnvios(await almacenCelular.todos().catch(() => [])); }, []);
  const enviarAhora = useCallback(async () => {
    setConSenal(navigator.onLine);
    const r = await sincronizarAhora(usuario, params.dias_pendientes);
    setSesionVencida(r.sesionVencida);
    setConSenal(!r.sinSenal && navigator.onLine);
    if (r.enviados) setUltimo(`Se ${r.enviados === 1 ? "envió 1 carga guardada" : `enviaron ${r.enviados} cargas guardadas`} (${fechaHora(new Date().toISOString())}).`);
    await leer();
  }, [usuario, params.dias_pendientes, leer]);

  useEffect(() => {
    void leer();
    const alCambiar = () => { void leer(); };
    const alVolver = () => { setConSenal(true); void enviarAhora(); };
    const sinRed = () => setConSenal(false);
    const visible = () => { if (document.visibilityState === "visible") void enviarAhora(); };
    window.addEventListener(EVENTO_COLA, alCambiar);
    window.addEventListener("online", alVolver);
    window.addEventListener("offline", sinRed);
    document.addEventListener("visibilitychange", visible);
    setConSenal(navigator.onLine);
    void enviarAhora();
    return () => {
      window.removeEventListener(EVENTO_COLA, alCambiar); window.removeEventListener("online", alVolver);
      window.removeEventListener("offline", sinRed); document.removeEventListener("visibilitychange", visible);
    };
  }, [leer, enviarAhora]);

  const pendientes = envios.some(e => e.usuario === usuario && e.estado === "pendiente");
  useEffect(() => {
    // Mientras quede algo, se vuelve a probar cada minuto (la señal en la finca va y viene).
    if (!pendientes) return;
    const t = window.setInterval(() => { if (navigator.onLine) void enviarAhora(); }, 60_000);
    return () => window.clearInterval(t);
  }, [pendientes, enviarAhora]);

  const valor = useMemo<Cola>(() => ({
    usuario, parametros: params, envios, conSenal, sesionVencida, ultimo, entrar, enviarAhora,
    cargar: async (ruta, cuerpo, descripcion) => {
      const r = await enviarOGuardar<never>({ ruta, cuerpo, descripcion, usuario });
      if (r.guardado) { setConSenal(false); await leer(); }
      return r;
    },
  }), [usuario, params, envios, conSenal, sesionVencida, ultimo, entrar, enviarAhora, leer]);
  return <Contexto.Provider value={valor}>{children}</Contexto.Provider>;
}

/** Aviso arriba de cada pantalla: sin señal, cuántas cargas esperan, lo que hay que revisar. */
export function AvisoCola() {
  const cola = useCola();
  const entrar = cola?.entrar;
  const [ver, setVer] = useState(false); const [enviando, setEnviando] = useState(false);
  if (!cola) return null;
  const { pendientes, revisar, otros } = resumir(cola.envios, cola.usuario);
  const paraRevisar = cola.envios.filter(e => e.usuario === cola.usuario && e.estado === "revisar");
  if (cola.conSenal && !pendientes && !revisar && !cola.ultimo) return null;
  async function enviar() { setEnviando(true); try { await cola!.enviarAhora(); } finally { setEnviando(false); } }
  return <div className="cel-cola" role="status">
    {!cola.conSenal && <p className="cel-sin-senal"><span aria-hidden="true">●</span> Sin señal. Lo que cargues se guarda en el celular.</p>}
    {pendientes > 0 && <p><strong>{pendientes} {pendientes === 1 ? "carga guardada" : "cargas guardadas"} en el celular.</strong> Se {pendientes === 1 ? "envía" : "envían"} cuando haya señal.</p>}
    {cola.sesionVencida && pendientes > 0 && <p className="cel-cola-alerta">Tu sesión venció. Entrá de nuevo para enviar lo guardado: no se pierde nada.</p>}
    {cola.sesionVencida && pendientes > 0 && entrar && <button className="cel-boton" onClick={entrar}>Entrar de nuevo</button>}
    {pendientes > 0 && !cola.sesionVencida && <button className="cel-boton cel-secundario" disabled={enviando} onClick={() => void enviar()}>{enviando ? "Enviando…" : "Enviar ahora"}</button>}
    {cola.ultimo && !pendientes && <p className="cel-cola-ok">✓ {cola.ultimo}</p>}
    {revisar > 0 && <>
      <p className="cel-cola-alerta">{revisar === 1 ? "Hay 1 carga que no se pudo enviar." : `Hay ${revisar} cargas que no se pudieron enviar.`}</p>
      <button className="cel-boton cel-secundario" onClick={() => setVer(v => !v)}>{ver ? "Ocultar" : "Ver qué pasó"}</button>
      {ver && <ul className="cel-cola-lista">{paraRevisar.map(e => <li key={e.id}>
        <strong>{e.descripcion}</strong>
        <span>Cargado el {fechaHora(e.momento)}</span>
        <span className="cel-cola-motivo">{e.error}</span>
        <div className="cel-cola-acciones">
          <button className="cel-boton cel-secundario" onClick={() => void reintentar(almacenCelular, e.id).then(() => cola.enviarAhora())}>Probar de nuevo</button>
          <button className="cel-boton cel-secundario" onClick={() => { if (window.confirm(`¿Descartar «${e.descripcion}»? No se va a enviar.`)) void almacenCelular.quitar(e.id); }}>Descartar</button>
        </div>
      </li>)}</ul>}
    </>}
    {otros > 0 && <p className="cel-cola-nota">Hay {otros} {otros === 1 ? "carga" : "cargas"} de otra persona en este celular: se {otros === 1 ? "envía" : "envían"} cuando esa persona entre.</p>}
  </div>;
}
