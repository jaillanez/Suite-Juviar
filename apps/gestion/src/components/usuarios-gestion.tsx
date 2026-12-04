"use client";

import { FormEvent, useEffect, useState } from "react";
import { Perfil, perfiles } from "@/lib/acceso";
import { api } from "@/lib/api";
import { celularLegible, EnvioClave, estadoEnvio, pareceCelular } from "@/lib/celular";
import { ErrorVisible, Pestanas, Tabla, Ventana } from "./compartidos";

type Usuario = { id: string; email: string; nombre: string; perfil: Perfil; empresas: string[]; activo: boolean; debe_cambiar_clave: boolean; creado_en: string; celular: string | null; sector: string | null; envio_clave?: EnvioClave };
type ResultadoWhatsApp = { ok: boolean; destino?: string; mensaje?: string };
type Acceso = { momento: string; actor: string; accion: string; detalle: string };

const acciones: Record<string, string> = {
  INGRESO: "Ingresó", SALIDA: "Salió", INGRESO_FALLIDO: "Intento fallido", INGRESO_BLOQUEADO: "Bloqueado por intentos",
  CAMBIO_CLAVE: "Cambió su contraseña", ALTA_USUARIO: "Dio de alta un usuario",
  MODIFICACION_USUARIO: "Modificó un usuario", RESTABLECIMIENTO_CLAVE: "Restableció una contraseña",
  ENLACE_CLAVE_WHATSAPP: "Mandó por WhatsApp el enlace para elegir la contraseña",
  ENLACE_CLAVE_ERROR: "No pudo mandar el enlace por WhatsApp",
  RECUPERACION_CLAVE_CAMBIADA: "Eligió su contraseña con un enlace",
};

/** Sector del personal que supervisa: la lista sale de los legajos (Turnos). Limita lo que ve en Turnos. */
function CampoSector({ valor, sectores }: { valor: string | null; sectores: string[] }) {
  return <label>Sector (para supervisores)<select name="sector" defaultValue={valor ?? ""}>
    <option value="">Sin sector</option>
    {valor && !sectores.includes(valor) && <option value={valor}>{valor}</option>}
    {sectores.map((s) => <option key={s} value={s}>{s}</option>)}
  </select></label>;
}

/** Casilla para mandar el enlace por WhatsApp: viene tildada; RRHH decide cada vez. */
function CasillaWhatsApp({ celular, valor, cambiar }: { celular: string; valor: boolean; cambiar: (v: boolean) => void }) {
  return <label className="casilla"><input type="checkbox" checked={valor} onChange={(e) => cambiar(e.target.checked)} /> Enviar por WhatsApp a {celular} un enlace para elegir la contraseña</label>;
}

function estadoCuenta(u: Usuario) {
  if (!u.activo) return "Sin acceso";
  if (!u.debe_cambiar_clave) return "Activo";
  if (u.envio_clave?.estado === "enviado") return "Enlace enviado por WhatsApp";
  if (u.envio_clave?.estado === "fallo") return "No salió el WhatsApp";
  if (u.envio_clave?.estado === "pendiente") return "Mandando WhatsApp…";
  return "Falta su primer ingreso";
}

function fecha(valor: string) {
  return new Date(valor).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" });
}

const EMPRESAS = ["ENAV", "JUVIAR"];

function SelectorEmpresas({ valor }: { valor: string[] }) {
  return <fieldset className="empresas-usuario"><legend>Empresas a las que tiene acceso</legend>{EMPRESAS.map(e => <label key={e}><input type="checkbox" name="empresas" value={e} defaultChecked={valor.includes(e)} /> {e}</label>)}</fieldset>;
}

function empresasElegidas(f: FormData) { return f.getAll("empresas").map(String); }

function SelectorPerfil({ valor, cambiar }: { valor: Perfil; cambiar: (p: Perfil) => void }) {
  return <select value={valor} onChange={(e) => cambiar(e.target.value as Perfil)}>{Object.entries(perfiles).map(([id, p]) => <option key={id} value={id}>{p.nombre}</option>)}</select>;
}

export function UsuariosGestion() {
  const [usuarios, setUsuarios] = useState<Usuario[]>([]);
  const [accesos, setAccesos] = useState<Acceso[]>([]);
  const [error, setError] = useState("");
  const [aviso, setAviso] = useState("");
  const [perfilNuevo, setPerfilNuevo] = useState<Perfil>("RRHH");
  const [editando, setEditando] = useState<Usuario | null>(null);
  const [creando, setCreando] = useState(false);
  const [errorVentana, setErrorVentana] = useState("");
  const [vista, setVista] = useState<"usuarios" | "accesos">("usuarios");
  const [celularNuevo, setCelularNuevo] = useState("");
  const [whatsappNuevo, setWhatsappNuevo] = useState(true);
  const [restableciendo, setRestableciendo] = useState(false);
  const [whatsappClave, setWhatsappClave] = useState(true);
  const [sectores, setSectores] = useState<string[]>([]);

  async function refrescar() {
    setUsuarios(await api<Usuario[]>("usuarios"));
    setAccesos(await api<Acceso[]>("usuarios/accesos"));
  }
  function informar(x: unknown) { setAviso(""); setError(x instanceof Error ? x.message : "No pudimos completar la operación."); }
  useEffect(() => { refrescar().catch(informar); api<string[]>("turnos/sectores").then(setSectores).catch(() => setSectores([])); }, []);

  async function crear(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setAviso(""); setErrorVentana("");
    const f = new FormData(e.currentTarget);
    if (!empresasElegidas(f).length) { setErrorVentana("Elegí al menos una empresa."); return; }
    const porWhatsApp = pareceCelular(celularNuevo) && whatsappNuevo;
    try {
      const creado = await api<Usuario & { whatsapp?: ResultadoWhatsApp }>("usuarios", { method: "POST", body: JSON.stringify({
        nombre: f.get("nombre"), email: f.get("email"), perfil: perfilNuevo, empresas: empresasElegidas(f),
        clave_inicial: porWhatsApp ? null : f.get("clave"), celular: celularNuevo.trim() || null, enviar_whatsapp: porWhatsApp,
        sector: String(f.get("sector") ?? "") || null,
      }) });
      setCreando(false); setPerfilNuevo("RRHH"); setCelularNuevo(""); setWhatsappNuevo(true);
      if (creado.whatsapp?.ok) setAviso(`Usuario creado. Le mandamos a ${creado.nombre} por WhatsApp (${creado.whatsapp.destino}) un enlace para elegir su contraseña. Vence en 24 horas y sirve una sola vez.`);
      else if (creado.whatsapp) setError(`El usuario quedó creado, pero no le llegó el enlace: ${creado.whatsapp.mensaje} Probá de nuevo desde Modificar → Restablecer contraseña.`);
      else setAviso(`Usuario creado. Pasale a ${creado.nombre} su correo y la contraseña inicial: la va a cambiar en su primer ingreso.`);
      await refrescar();
    } catch (x) { setErrorVentana(x instanceof Error ? x.message : "No pudimos crear el usuario."); }
  }

  async function guardar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!editando) return; setError(""); setAviso(""); setErrorVentana("");
    const f = new FormData(e.currentTarget);
    if (!empresasElegidas(f).length) { setErrorVentana("Elegí al menos una empresa."); return; }
    try {
      await api(`usuarios/${editando.id}`, { method: "PUT", body: JSON.stringify({
        nombre: f.get("nombre"), perfil: editando.perfil, empresas: empresasElegidas(f), activo: f.get("activo") === "si",
        celular: String(f.get("celular") ?? "").trim() || null, sector: String(f.get("sector") ?? "") || null,
      }) });
      setAviso("Cambios guardados.");
      setEditando(null); await refrescar();
    } catch (x) { setErrorVentana(x instanceof Error ? x.message : "No pudimos guardar los cambios."); }
  }

  // Restablecer: con celular cargado, por defecto se manda el enlace por WhatsApp y no hay
  // contraseña provisoria a la vista; si se destilda, se escribe una provisoria como antes.
  async function restablecer(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!editando) return; setErrorVentana("");
    const porWhatsApp = Boolean(editando.celular) && whatsappClave;
    const clave = String(new FormData(e.currentTarget).get("clave") || "");
    try {
      const r = await api<{ whatsapp?: ResultadoWhatsApp }>(`usuarios/${editando.id}/clave`, { method: "POST", body: JSON.stringify(porWhatsApp ? { enviar_whatsapp: true } : { clave_temporal: clave }) });
      setAviso(r.whatsapp?.ok ? `Le mandamos a ${editando.nombre} por WhatsApp (${r.whatsapp.destino}) un enlace para elegir su contraseña. La anterior ya no sirve. El enlace vence en 24 horas.` : "Contraseña restablecida. Pasale la provisoria: la va a cambiar al entrar.");
      setRestableciendo(false); setEditando(null); await refrescar();
    } catch (x) { setErrorVentana(x instanceof Error ? x.message : "No pudimos restablecer la contraseña."); }
  }

  return <>
    {error && <ErrorVisible mensaje={error} />}
    {aviso && <div className="aviso-exito" role="status">{aviso}</div>}
    {creando && <Ventana titulo="Nuevo usuario" cerrar={() => { setCreando(false); setErrorVentana(""); setCelularNuevo(""); setWhatsappNuevo(true); }}>
      <p className="ayuda">Cada persona entra con su correo y su contraseña. El perfil define qué secciones ve.</p>
      {errorVentana && <ErrorVisible mensaje={errorVentana} />}
      <form className="form-grid" onSubmit={crear}>
        <label>Nombre y apellido<input name="nombre" required maxLength={120} /></label>
        <label>Correo<input name="email" type="email" required autoComplete="off" /></label>
        <label>Perfil<SelectorPerfil valor={perfilNuevo} cambiar={setPerfilNuevo} /></label>
        <SelectorEmpresas valor={["ENAV"]} />
        <CampoSector valor={null} sectores={sectores} />
        <label>Celular (opcional)<input value={celularNuevo} onChange={(e) => setCelularNuevo(e.target.value)} inputMode="tel" autoComplete="off" placeholder="264 15 456-7890" /></label>
        {pareceCelular(celularNuevo) && <CasillaWhatsApp celular={celularNuevo.trim()} valor={whatsappNuevo} cambiar={setWhatsappNuevo} />}
        {pareceCelular(celularNuevo) && whatsappNuevo
          ? <p className="ayuda">No hace falta contraseña inicial: la persona elige la suya con el enlace (vence en 24 horas y sirve una sola vez).</p>
          : <label>Contraseña inicial<input name="clave" type="text" required minLength={10} autoComplete="off" placeholder="Al menos 10 caracteres" /></label>}
        <div className="acciones"><button type="button" onClick={() => setCreando(false)}>Cancelar</button><button className="primario">Crear usuario</button></div>
      </form>
    </Ventana>}

    {editando && <Ventana titulo={`Modificar a ${editando.nombre}`} cerrar={() => { setEditando(null); setErrorVentana(""); }}>
      <p className="ayuda">{editando.email}</p>
      {errorVentana && <ErrorVisible mensaje={errorVentana} />}
      <form className="form-grid" onSubmit={guardar} key={editando.id}>
        <label>Nombre y apellido<input name="nombre" defaultValue={editando.nombre} required maxLength={120} /></label>
        <label>Perfil<SelectorPerfil valor={editando.perfil} cambiar={(p) => setEditando({ ...editando, perfil: p })} /></label>
        <SelectorEmpresas valor={editando.empresas} />
        <CampoSector valor={editando.sector} sectores={sectores} />
        <label>Estado<select name="activo" defaultValue={editando.activo ? "si" : "no"}><option value="si">Activo</option><option value="no">Sin acceso</option></select></label>
        <label>Celular (opcional)<input name="celular" defaultValue={editando.celular ? celularLegible(editando.celular) : ""} inputMode="tel" autoComplete="off" placeholder="264 15 456-7890" /></label>
        {editando.envio_clave && <p className="ayuda">{estadoEnvio(editando.envio_clave)}</p>}
        <div className="acciones"><button type="button" onClick={() => { setWhatsappClave(true); setErrorVentana(""); setRestableciendo(true); }}>Restablecer contraseña</button><button type="button" onClick={() => setEditando(null)}>Cancelar</button><button className="primario">Guardar cambios</button></div>
      </form>
    </Ventana>}

    {editando && restableciendo && <Ventana tamano="chica" titulo="Restablecer contraseña" cerrar={() => setRestableciendo(false)}>
      <p className="ayuda">La contraseña actual de {editando.nombre} deja de servir y se cierran sus sesiones.</p>
      {errorVentana && <ErrorVisible mensaje={errorVentana} />}
      <form className="form-grid" onSubmit={restablecer}>
        {editando.celular
          ? <CasillaWhatsApp celular={celularLegible(editando.celular)} valor={whatsappClave} cambiar={setWhatsappClave} />
          : <p className="ayuda">Si le cargás el celular (y guardás), le podés mandar por WhatsApp un enlace para que elija la contraseña.</p>}
        {editando.celular && whatsappClave
          ? <p className="ayuda">No se muestra ninguna contraseña: la persona elige la suya con el enlace (vence en 24 horas y sirve una sola vez).</p>
          : <label>Contraseña provisoria<input name="clave" type="text" required minLength={10} autoComplete="off" placeholder="Al menos 10 caracteres" /></label>}
        <div className="acciones"><button type="button" onClick={() => setRestableciendo(false)}>Cancelar</button><button className="primario">{editando.celular && whatsappClave ? "Mandar enlace" : "Restablecer"}</button></div>
      </form>
    </Ventana>}

    <Pestanas opciones={[["usuarios", "Usuarios"], ["accesos", "Últimos accesos"]] as const} activa={vista} cambiar={setVista} />
    {vista === "usuarios" && <section className="tarjeta">
      <div className="titulo-fila"><h2>Usuarios</h2><button className="primario" onClick={() => { setCreando(true); setAviso(""); setError(""); setErrorVentana(""); }}>Nuevo usuario</button></div>
      <p className="ayuda">Tocá una persona para modificarla.</p>
      <Tabla etiqueta="Usuarios" filas={usuarios} alElegir={(u) => { setEditando(u); setAviso(""); setError(""); setErrorVentana(""); }} columnas={[
        { clave: "nombre", titulo: "Nombre" },
        { clave: "email", titulo: "Correo" },
        { clave: "perfil", titulo: "Perfil", valor: (u) => perfiles[u.perfil]?.nombre ?? u.perfil },
        { clave: "empresas", titulo: "Empresas", valor: (u) => u.empresas.join(" y ") },
        { clave: "sector", titulo: "Sector", valor: (u) => u.sector ?? "—" },
        { clave: "activo", titulo: "Estado", valor: estadoCuenta },
      ]} />
    </section>}

    {vista === "accesos" && <section className="tarjeta">
      <h2>Últimos accesos</h2>
      <Tabla etiqueta="Últimos accesos" porPagina={10} filas={accesos} columnas={[
        { clave: "momento", titulo: "Fecha", valor: (a) => fecha(a.momento) },
        { clave: "actor", titulo: "Quién" },
        { clave: "accion", titulo: "Qué hizo", valor: (a) => acciones[a.accion] ?? a.accion },
        { clave: "detalle", titulo: "Detalle" },
      ]} />
    </section>}
  </>;
}
