"use client";

import { FormEvent, useState } from "react";
import { api } from "@/lib/api";
import { ErrorVisible, Tabla, Vacio, Ventana, urlDeArchivo } from "./compartidos";

type Persona = Record<string, unknown> & { legajo: string; nombre_completo: string; empresa: string; sector: string; puesto: string; dni?: string };
type Ficha = Persona & { formato: string; origen: string; solo_lectura: boolean; marca?: string; correo?: string | null };
type Adjunto = Record<string, unknown> & { id: string; nombre: string; activo: boolean; motivo_baja?: string; dado_baja_por?: string };

async function base64(archivo: File) {
  return new Promise<string>((ok, mal) => { const lector = new FileReader(); lector.onerror = mal; lector.onload = () => ok(String(lector.result).split(",")[1]); lector.readAsDataURL(archivo); });
}

export function LegajoGestion() {
  const [personas, setPersonas] = useState<Persona[]>([]); const [ficha, setFicha] = useState<Ficha | null>(null);
  const [adjuntos, setAdjuntos] = useState<Adjunto[]>([]); const [error, setError] = useState("");
  const [visor, setVisor] = useState<{ nombre: string; url: string } | null>(null);
  const [dandoBaja, setDandoBaja] = useState<Adjunto | null>(null); const [errorVentana, setErrorVentana] = useState("");
  const [buscado, setBuscado] = useState(false); const [avisoCorreo, setAvisoCorreo] = useState("");
  const informar = (x: unknown) => setError(x instanceof Error ? x.message : "No se pudo completar la operación.");
  const informarVentana = (x: unknown) => setErrorVentana(x instanceof Error ? x.message : "No se pudo completar la operación.");
  async function buscar(e: FormEvent<HTMLFormElement>) { e.preventDefault(); setError(""); const f = new FormData(e.currentTarget); const q = new URLSearchParams(); for (const clave of ["texto", "sector", "empresa"]) { const valor = String(f.get(clave) || "").trim(); if (valor) q.set(clave, valor); } try { setPersonas(await api(`legajo/personas?${q}`)); setBuscado(true); } catch (x) { informar(x); } }
  async function guardarCorreo(e: FormEvent<HTMLFormElement>) { e.preventDefault(); if (!ficha) return; setErrorVentana(""); setAvisoCorreo(""); const correo = String(new FormData(e.currentTarget).get("correo") || "").trim(); try { const r = await api<{ correo: string | null }>(`legajo/personas/${ficha.legajo}/correo`, { method: "PUT", body: JSON.stringify({ correo }) }); setFicha({ ...ficha, correo: r.correo }); setAvisoCorreo(r.correo ? "Correo guardado. Le van a llegar las invitaciones a capacitaciones." : "Correo borrado."); } catch (x) { informarVentana(x); } }
  async function abrir(legajo: string) { setError(""); setErrorVentana(""); setAvisoCorreo(""); try { setFicha(await api(`legajo/personas/${legajo}`)); setAdjuntos(await api(`legajo/personas/${legajo}/adjuntos`)); setVisor(null); } catch (x) { informar(x); } }
  async function adjuntar(e: FormEvent<HTMLFormElement>) { e.preventDefault(); if (!ficha) return; setErrorVentana(""); const form = e.currentTarget; const archivo = (new FormData(form).get("archivo") as File); if (!archivo?.size) return; try { await api("legajo/adjuntos", { method: "POST", body: JSON.stringify({ legajo: ficha.legajo, nombre: archivo.name, contenido_base64: await base64(archivo) }) }); form.reset(); setAdjuntos(await api(`legajo/personas/${ficha.legajo}/adjuntos`)); } catch (x) { informarVentana(x); } }
  async function ver(adjunto: Adjunto) { try { const dato = await api<{ nombre: string; contenido_base64: string }>(`legajo/adjuntos/${adjunto.id}`); setVisor({ nombre: dato.nombre, url: urlDeArchivo(dato.contenido_base64, "application/pdf") }); } catch (x) { informarVentana(x); } }
  async function baja(e: FormEvent<HTMLFormElement>) { e.preventDefault(); const motivo = String(new FormData(e.currentTarget).get("motivo") || ""); if (!motivo.trim() || !ficha || !dandoBaja) return; try { await api(`legajo/adjuntos/${dandoBaja.id}/baja`, { method: "POST", body: JSON.stringify({ motivo }) }); setDandoBaja(null); setAdjuntos(await api(`legajo/personas/${ficha.legajo}/adjuntos`)); } catch (x) { informarVentana(x); } }
  function cerrarFicha() { setFicha(null); setAdjuntos([]); setVisor(null); setDandoBaja(null); setErrorVentana(""); }
  return <>{error && <ErrorVisible mensaje={error} />}<div className="rejilla">
    <section className="tarjeta"><div className="titulo-fila"><h2>Buscar persona</h2></div><form className="form-grid" onSubmit={buscar}><label>Persona<input name="texto" placeholder="DNI, CUIL, apellido o legajo" /></label><label>Sector<input name="sector" /></label><label>Empresa<select name="empresa"><option value="">Todas</option><option>ENAV</option><option>JUVIAR</option></select></label><button className="primario">Buscar</button></form></section>
    <section className="tarjeta"><h2>Resultados</h2>{personas.length ? <Tabla etiqueta="Personas" filas={personas} alElegir={p => abrir(p.legajo)} columnas={[{ clave: "legajo", titulo: "Legajo" }, { clave: "nombre_completo", titulo: "Persona" }, { clave: "dni", titulo: "DNI", valor: p => p.dni || "—" }, { clave: "empresa", titulo: "Empresa" }, { clave: "sector", titulo: "Sector" }, { clave: "puesto", titulo: "Puesto" }, { clave: "accion", titulo: "Ficha", valor: p => <button onClick={(e) => { e.stopPropagation(); abrir(p.legajo); }}>Abrir</button> }]} /> : <Vacio>{buscado ? "No se encontró a nadie con esos datos." : "Usá uno o más filtros para buscar."}</Vacio>}</section>
  </div>
    {ficha && <Ventana tamano="amplia" titulo={ficha.nombre_completo} cerrar={cerrarFicha}>
      <div className="titulo-fila"><p className="ayuda">Legajo {ficha.legajo}{ficha.dni ? ` · DNI ${ficha.dni}` : ""} · {ficha.empresa} · {ficha.sector} · {ficha.puesto}</p><span className="estado">{ficha.origen} · sólo lectura</span></div>
      {errorVentana && <ErrorVisible mensaje={errorVentana} />}
      <p>Formato determinado por la empresa del legajo: <strong>{ficha.formato}</strong>. <a className="boton" target="_blank" href={`${process.env.NEXT_PUBLIC_API_URL ?? "/backend"}/legajo/personas/${ficha.legajo}/formato`}>Abrir formato imprimible</a></p>
      <h3>Correo de contacto</h3><p className="ayuda">No viene de Nexus: lo carga RRHH. Se usa para mandar las invitaciones a capacitaciones.</p>{avisoCorreo && <div className="aviso-exito" role="status">{avisoCorreo}</div>}<form className="form-linea" onSubmit={guardarCorreo} key={`correo-${ficha.legajo}-${ficha.correo ?? ""}`}><label>Correo<input name="correo" type="email" defaultValue={ficha.correo ?? ""} placeholder="nombre@dominio.com" /></label><button className="primario">Guardar correo</button></form>
      <h3>Documentación adjunta</h3><p className="ayuda">El original se conserva cifrado. La baja es lógica y exige un motivo.</p><form className="form-linea" onSubmit={adjuntar}><label>Archivo original<input name="archivo" type="file" required /></label><button className="primario">Adjuntar</button></form>{adjuntos.length ? <Tabla etiqueta="Adjuntos del legajo" filas={adjuntos} columnas={[{ clave: "nombre", titulo: "Archivo" }, { clave: "activo", titulo: "Estado", valor: a => a.activo ? "Activo" : `Baja: ${a.motivo_baja}` }, { clave: "dado_baja_por", titulo: "Auditado por" }, { clave: "accion", titulo: "Acciones", valor: a => <span className="acciones-inlinea"><button onClick={() => ver(a)}>Ver original</button>{a.activo && <button onClick={() => { setErrorVentana(""); setDandoBaja(a); }}>Dar de baja</button>}</span> }]} /> : <Vacio>Sin documentación adjunta.</Vacio>}
    </Ventana>}
    {visor && <Ventana tamano="amplia" titulo={visor.nombre} cerrar={() => setVisor(null)}><iframe className="visor" title={`Original ${visor.nombre}`} src={visor.url} /></Ventana>}
    {dandoBaja && <Ventana tamano="chica" titulo="Dar de baja el adjunto" cerrar={() => setDandoBaja(null)}><form className="formulario-ventana" onSubmit={baja}><p>La baja de <strong>{dandoBaja.nombre}</strong> es lógica: el original se conserva y queda auditado.</p>{errorVentana && <ErrorVisible mensaje={errorVentana} />}<label>Motivo obligatorio<input name="motivo" required minLength={3} autoFocus /></label><div className="acciones"><button type="button" onClick={() => setDandoBaja(null)}>Cancelar</button><button className="peligro">Dar de baja</button></div></form></Ventana>}
  </>;
}
