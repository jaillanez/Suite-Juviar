"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { fechaCorta, medidasAchicadas } from "@/lib/asistencia-qr";
import { hoyLocal } from "@/lib/fechas";
import { ErrorVisible, Pestanas, Tabla, Vacio, Ventana, urlDeArchivo } from "./compartidos";
import { ExamenesDeLegajo, ExamenesPeriodicos } from "./examenes-gestion";
import { SubirExcelNexus } from "./padron-gestion";

type Persona = Record<string, unknown> & { legajo: string; nombre_completo: string; empresa: string; sector: string; puesto: string; dni?: string };
type Domicilio = { id: string; calle: string; numero: string; piso_depto: string; barrio: string; localidad: string; departamento: string; provincia: string; codigo_postal: string; referencia: string; fecha_declaracion: string; adjunto_id: string; cargada_por: string; cargada_en: string };
type EstadoDomicilio = { meses_vigencia: number; vigente_id: string | null; vence_el: string | null; vencida: boolean; falta: boolean; historial: Domicilio[] };
type Ficha = Persona & { formato: string; origen: string; solo_lectura: boolean; marca?: string; correo?: string | null; correo_nexus?: string | null; tiene_foto: boolean; ddjj_domicilio: EstadoDomicilio; cuil?: string; convenio?: string; categoria?: string; centro_costos?: string; fecha_ingreso?: string; condicion?: string };
type Adjunto = Record<string, unknown> & { id: string; nombre: string; activo: boolean; motivo_baja?: string; dado_baja_por?: string; tipo_texto?: string };
type Vista = "datos" | "foto" | "domicilio" | "documentos" | "examenes";
type Parte = "buscar" | "nexus" | "examenes";

async function base64(archivo: Blob) {
  return new Promise<string>((ok, mal) => { const lector = new FileReader(); lector.onerror = mal; lector.onload = () => ok(String(lector.result).split(",")[1]); lector.readAsDataURL(archivo); });
}

/** La foto se achica (lado mayor 800 px) y se manda como JPEG: alcanza para la ficha y pesa poco. */
async function fotoAchicada(fuente: CanvasImageSource, ancho: number, alto: number): Promise<string> {
  const medidas = medidasAchicadas(ancho, alto, 800);
  const lienzo = document.createElement("canvas"); lienzo.width = medidas.ancho; lienzo.height = medidas.alto;
  const ctx = lienzo.getContext("2d"); if (!ctx) throw new Error("Este equipo no deja procesar la foto.");
  ctx.drawImage(fuente, 0, 0, medidas.ancho, medidas.alto);
  const blob = await new Promise<Blob | null>((ok) => lienzo.toBlob(ok, "image/jpeg", 0.85));
  if (!blob) throw new Error("No se pudo preparar la foto.");
  return base64(blob);
}

async function fotoDeArchivo(archivo: File): Promise<string> {
  if (!/^image\/(jpeg|png|webp)$/.test(archivo.type)) throw new Error("La foto tiene que ser JPG, PNG o WEBP.");
  const url = URL.createObjectURL(archivo);
  try { const img = new Image(); img.src = url; await img.decode(); return await fotoAchicada(img, img.naturalWidth, img.naturalHeight); }
  catch { return base64(archivo); }
  finally { URL.revokeObjectURL(url); }
}

const enLinea = (d: Domicilio) => [`${d.calle} ${d.numero}`, d.piso_depto, d.barrio && `B° ${d.barrio}`, d.localidad, `${d.departamento}, ${d.provincia}`, d.codigo_postal && `CP ${d.codigo_postal}`].filter(Boolean).join(" · ");

/** Legajos: buscar personas, subir el Excel de Nexus de cada empresa y ver los exámenes periódicos. */
export function LegajoGestion() {
  const [parte, setParte] = useState<Parte>("buscar");
  return <>
    <Pestanas activa={parte} cambiar={setParte} opciones={[["buscar", "Buscar persona"], ["nexus", "Subir Excel de Nexus"], ["examenes", "Exámenes periódicos"]] as const} />
    {parte === "buscar" && <BuscarLegajo />}
    {parte === "nexus" && <SubirExcelNexus />}
    {parte === "examenes" && <ExamenesPeriodicos />}
  </>;
}

function BuscarLegajo() {
  const [personas, setPersonas] = useState<Persona[]>([]); const [ficha, setFicha] = useState<Ficha | null>(null);
  const [adjuntos, setAdjuntos] = useState<Adjunto[]>([]); const [error, setError] = useState("");
  const [visor, setVisor] = useState<{ nombre: string; url: string } | null>(null);
  const [dandoBaja, setDandoBaja] = useState<Adjunto | null>(null); const [errorVentana, setErrorVentana] = useState("");
  const [buscado, setBuscado] = useState(false); const [aviso, setAviso] = useState("");
  const [vista, setVista] = useState<Vista>("datos"); const [foto, setFoto] = useState("");
  const [camara, setCamara] = useState(false); const [declarando, setDeclarando] = useState(false);
  const informar = (x: unknown) => setError(x instanceof Error ? x.message : "No se pudo completar la operación.");
  const informarVentana = (x: unknown) => setErrorVentana(x instanceof Error ? x.message : "No se pudo completar la operación.");
  async function buscar(e: FormEvent<HTMLFormElement>) { e.preventDefault(); setError(""); const f = new FormData(e.currentTarget); const q = new URLSearchParams(); for (const clave of ["texto", "sector", "empresa"]) { const valor = String(f.get(clave) || "").trim(); if (valor) q.set(clave, valor); } try { setPersonas(await api(`legajo/personas?${q}`)); setBuscado(true); } catch (x) { informar(x); } }
  async function guardarCorreo(e: FormEvent<HTMLFormElement>) { e.preventDefault(); if (!ficha) return; setErrorVentana(""); setAviso(""); const correo = String(new FormData(e.currentTarget).get("correo") || "").trim(); try { const r = await api<{ correo: string | null }>(`legajo/personas/${ficha.legajo}/correo`, { method: "PUT", body: JSON.stringify({ correo }) }); setFicha({ ...ficha, correo: r.correo }); setAviso(r.correo ? "Correo guardado. Le van a llegar las invitaciones a capacitaciones." : "Correo borrado."); } catch (x) { informarVentana(x); } }
  async function cargarFoto(legajo: string, tiene: boolean) { setFoto(""); if (!tiene) return; try { const r = await api<{ tipo_mime: string; contenido_base64: string }>(`legajo/personas/${legajo}/foto`); setFoto(`data:${r.tipo_mime};base64,${r.contenido_base64}`); } catch { setFoto(""); } }
  async function abrir(legajo: string) { setError(""); setErrorVentana(""); setAviso(""); setVista("datos"); try { const datos = await api<Ficha>(`legajo/personas/${legajo}`); setFicha(datos); setAdjuntos(await api(`legajo/personas/${legajo}/adjuntos`)); setVisor(null); await cargarFoto(legajo, datos.tiene_foto); } catch (x) { informar(x); } }
  async function refrescar() { if (!ficha) return; const datos = await api<Ficha>(`legajo/personas/${ficha.legajo}`); setFicha(datos); setAdjuntos(await api(`legajo/personas/${ficha.legajo}/adjuntos`)); return datos; }
  async function adjuntar(e: FormEvent<HTMLFormElement>) { e.preventDefault(); if (!ficha) return; setErrorVentana(""); const form = e.currentTarget; const archivo = (new FormData(form).get("archivo") as File); if (!archivo?.size) return; try { await api("legajo/adjuntos", { method: "POST", body: JSON.stringify({ legajo: ficha.legajo, nombre: archivo.name, contenido_base64: await base64(archivo) }) }); form.reset(); setAdjuntos(await api(`legajo/personas/${ficha.legajo}/adjuntos`)); } catch (x) { informarVentana(x); } }
  async function ver(id: string) { try { const dato = await api<{ nombre: string; contenido_base64: string; tipo_mime?: string }>(`legajo/adjuntos/${id}`); setVisor({ nombre: dato.nombre, url: urlDeArchivo(dato.contenido_base64, dato.tipo_mime || "application/pdf") }); } catch (x) { informarVentana(x); } }
  async function baja(e: FormEvent<HTMLFormElement>) { e.preventDefault(); const motivo = String(new FormData(e.currentTarget).get("motivo") || ""); if (!motivo.trim() || !ficha || !dandoBaja) return; try { await api(`legajo/adjuntos/${dandoBaja.id}/baja`, { method: "POST", body: JSON.stringify({ motivo }) }); setDandoBaja(null); setAdjuntos(await api(`legajo/personas/${ficha.legajo}/adjuntos`)); } catch (x) { informarVentana(x); } }
  async function guardarFoto(contenido: string, nombre: string) { if (!ficha) return; setErrorVentana(""); setAviso(""); try { await api(`legajo/personas/${ficha.legajo}/foto`, { method: "PUT", body: JSON.stringify({ nombre, contenido_base64: contenido }) }); const datos = await refrescar(); if (datos) await cargarFoto(datos.legajo, datos.tiene_foto); setAviso("Foto guardada."); } catch (x) { informarVentana(x); } }
  async function subirFoto(input: HTMLInputElement) { const archivo = input.files?.[0]; input.value = ""; if (!archivo) return; try { await guardarFoto(await fotoDeArchivo(archivo), archivo.name); } catch (x) { informarVentana(x); } }
  async function quitarFoto() { if (!ficha || !window.confirm("¿Quitar la foto de la ficha? Queda guardada en el historial.")) return; setErrorVentana(""); try { await api(`legajo/personas/${ficha.legajo}/foto`, { method: "DELETE" }); await refrescar(); setFoto(""); setAviso("Foto quitada."); } catch (x) { informarVentana(x); } }
  function cerrarFicha() { setFicha(null); setAdjuntos([]); setVisor(null); setDandoBaja(null); setErrorVentana(""); setFoto(""); setCamara(false); setDeclarando(false); }
  const ddjj = ficha?.ddjj_domicilio; const vigente = ddjj?.historial.find(d => d.id === ddjj.vigente_id);
  return <>{error && <ErrorVisible mensaje={error} />}<div className="rejilla">
    <section className="tarjeta"><div className="titulo-fila"><h2>Buscar persona</h2></div><form className="form-grid" onSubmit={buscar}><label>Persona<input name="texto" placeholder="DNI, CUIL, apellido o legajo" /></label><label>Sector<input name="sector" /></label><label>Empresa<select name="empresa"><option value="">Todas</option><option>ENAV</option><option>JUVIAR</option></select></label><button className="primario">Buscar</button></form></section>
    <section className="tarjeta"><h2>Resultados</h2>{personas.length ? <Tabla etiqueta="Personas" filas={personas} alElegir={p => abrir(p.legajo)} columnas={[{ clave: "legajo", titulo: "Legajo" }, { clave: "nombre_completo", titulo: "Persona" }, { clave: "dni", titulo: "DNI", valor: p => p.dni || "—" }, { clave: "empresa", titulo: "Empresa" }, { clave: "sector", titulo: "Sector" }, { clave: "puesto", titulo: "Puesto" }, { clave: "accion", titulo: "Ficha", valor: p => <button onClick={(e) => { e.stopPropagation(); abrir(p.legajo); }}>Abrir</button> }]} /> : <Vacio>{buscado ? "No se encontró a nadie con esos datos." : "Usá uno o más filtros para buscar."}</Vacio>}</section>
  </div>
    {ficha && ddjj && <Ventana tamano="amplia" titulo={ficha.nombre_completo} cerrar={cerrarFicha}>
      <div className="ficha-cabecera">
        {foto ? <img className="foto-legajo" src={foto} alt={`Foto de ${ficha.nombre_completo}`} /> : <div className="foto-legajo foto-vacia">Sin foto</div>}
        <div><p className="ayuda">Legajo {ficha.legajo}{ficha.dni ? ` · DNI ${ficha.dni}` : ""} · {ficha.empresa} · {ficha.sector} · {ficha.puesto}</p>
          <p><span className="estado">{ficha.origen} · sólo lectura</span>{" "}
            {ddjj.falta ? <span className="estado estado-alerta">Sin DDJJ de domicilio</span> : ddjj.vencida ? <span className="estado estado-vencida">DDJJ de domicilio vencida</span> : <span className="estado">DDJJ de domicilio al día</span>}</p></div>
      </div>
      {errorVentana && <ErrorVisible mensaje={errorVentana} />}
      {aviso && <div className="aviso-exito" role="status">{aviso}</div>}
      <Pestanas chica activa={vista} cambiar={v => { setVista(v); setAviso(""); setErrorVentana(""); }} opciones={[["datos", "Datos"], ["foto", "Foto"], ["domicilio", "Domicilio (DDJJ)"], ["documentos", "Documentación"], ["examenes", "Exámenes periódicos"]] as const} />
      {vista === "datos" && <>
        <p>Formato determinado por la empresa del legajo: <strong>{ficha.formato}</strong>. <a className="boton" target="_blank" href={`${process.env.NEXT_PUBLIC_API_URL ?? "/backend"}/legajo/personas/${ficha.legajo}/formato`}>Abrir ficha imprimible</a></p>
        <dl className="datos-laborales">
          {([["CUIL", ficha.cuil], ["Convenio", ficha.convenio], ["Categoría", ficha.categoria], ["Centro de costos", ficha.centro_costos], ["Fecha de ingreso", fechaCorta(ficha.fecha_ingreso)], ["Condición", ficha.condicion === "TEMPORARIO" ? "Temporario" : ficha.condicion ? "Permanente" : ""], ["Mail en Nexus", ficha.correo_nexus]] as const).map(([titulo, valor]) => <div key={titulo}><dt>{titulo}</dt><dd>{valor || "—"}</dd></div>)}
        </dl>
        <h3>Correo de contacto</h3><p className="ayuda">Lo carga RRHH y se usa para mandar las invitaciones a capacitaciones. Si queda vacío, se usa el mail del Excel de Nexus.</p><form className="form-linea" onSubmit={guardarCorreo} key={`correo-${ficha.legajo}-${ficha.correo ?? ""}`}><label>Correo<input name="correo" type="email" defaultValue={ficha.correo ?? ""} placeholder="nombre@dominio.com" /></label><button className="primario">Guardar correo</button></form>
      </>}
      {vista === "foto" && <>
        <p className="ayuda">La foto se ve en la ficha y en la ficha imprimible. Se guarda cifrada; si la cambiás, la anterior queda en el historial.</p>
        {foto ? <img className="foto-legajo foto-legajo-grande" src={foto} alt={`Foto de ${ficha.nombre_completo}`} /> : <div className="foto-legajo foto-legajo-grande foto-vacia">Todavía no tiene foto</div>}
        <div className="acciones-inlinea">
          <label className="boton">Subir foto (JPG, PNG o WEBP)<input hidden type="file" accept="image/jpeg,image/png,image/webp" onChange={e => subirFoto(e.currentTarget)} /></label>
          <button type="button" className="primario" onClick={() => { setErrorVentana(""); setCamara(true); }}>Sacar foto con la cámara</button>
          {ficha.tiene_foto && <button type="button" onClick={quitarFoto}>Quitar foto</button>}
        </div>
      </>}
      {vista === "domicilio" && <>
        <p className="ayuda">Declaración jurada de domicilio firmada por el trabajador. La última cargada es la vigente; vence a los {ddjj.meses_vigencia} meses (se cambia en Parámetros).</p>
        {vigente ? <div className={ddjj.vencida ? "aviso-faltantes" : "aviso-exito"} role="status"><strong>{ddjj.vencida ? "DDJJ de domicilio vencida" : "Domicilio declarado"}:</strong> {enLinea(vigente)}{vigente.referencia ? ` · Entre calles: ${vigente.referencia}` : ""}. Declarada el {fechaCorta(vigente.fecha_declaracion)}, {ddjj.vencida ? "venció" : "vence"} el {fechaCorta(ddjj.vence_el)}.</div>
          : <p className="aviso-faltantes" role="note">Todavía no hay declaración jurada de domicilio.</p>}
        <div className="acciones"><button className="primario" onClick={() => { setErrorVentana(""); setDeclarando(true); }}>Cargar nueva declaración</button></div>
        {ddjj.historial.length > 0 && <Tabla etiqueta="Historial de declaraciones de domicilio" filas={ddjj.historial as Array<Domicilio & Record<string, unknown>>} columnas={[{ clave: "fecha_declaracion", titulo: "Declarada", valor: d => fechaCorta(d.fecha_declaracion) }, { clave: "calle", titulo: "Domicilio", valor: d => enLinea(d) }, { clave: "id", titulo: "Estado", valor: d => d.id === ddjj.vigente_id ? (ddjj.vencida ? "Vigente, vencida" : "Vigente") : "Anterior" }, { clave: "cargada_por", titulo: "Cargó" }, { clave: "adjunto_id", titulo: "Papel firmado", valor: d => <button onClick={() => ver(d.adjunto_id)}>Ver papel</button> }]} />}
      </>}
      {vista === "examenes" && <ExamenesDeLegajo legajo={ficha.legajo} />}
      {vista === "documentos" && <>
        <p className="ayuda">El original se conserva cifrado. La baja es lógica y exige un motivo.</p><form className="form-linea" onSubmit={adjuntar}><label>Archivo original<input name="archivo" type="file" required /></label><button className="primario">Adjuntar</button></form>{adjuntos.length ? <Tabla etiqueta="Adjuntos del legajo" filas={adjuntos} columnas={[{ clave: "nombre", titulo: "Archivo" }, { clave: "tipo_texto", titulo: "Tipo", valor: a => a.tipo_texto || "Documento" }, { clave: "activo", titulo: "Estado", valor: a => a.activo ? "Activo" : `Baja: ${a.motivo_baja}` }, { clave: "dado_baja_por", titulo: "Auditado por" }, { clave: "accion", titulo: "Acciones", valor: a => <span className="acciones-inlinea"><button onClick={() => ver(a.id)}>Ver original</button>{a.activo && <button onClick={() => { setErrorVentana(""); setDandoBaja(a); }}>Dar de baja</button>}</span> }]} /> : <Vacio>Sin documentación adjunta.</Vacio>}
      </>}
    </Ventana>}
    {camara && ficha && <CamaraFoto cerrar={() => setCamara(false)} tomada={async contenido => { setCamara(false); await guardarFoto(contenido, "camara.jpg"); }} />}
    {declarando && ficha && <NuevaDeclaracion legajo={ficha.legajo} anterior={vigente} cerrar={() => setDeclarando(false)} guardada={async () => { setDeclarando(false); await refrescar(); setAviso("Declaración de domicilio guardada. Es la vigente."); }} />}
    {visor && <Ventana tamano="amplia" titulo={visor.nombre} cerrar={() => setVisor(null)}><iframe className="visor" title={`Original ${visor.nombre}`} src={visor.url} /></Ventana>}
    {dandoBaja && <Ventana tamano="chica" titulo="Dar de baja el adjunto" cerrar={() => setDandoBaja(null)}><form className="formulario-ventana" onSubmit={baja}><p>La baja de <strong>{dandoBaja.nombre}</strong> es lógica: el original se conserva y queda auditado.</p>{errorVentana && <ErrorVisible mensaje={errorVentana} />}<label>Motivo obligatorio<input name="motivo" required minLength={3} autoFocus /></label><div className="acciones"><button type="button" onClick={() => setDandoBaja(null)}>Cancelar</button><button className="peligro">Dar de baja</button></div></form></Ventana>}
  </>;
}

/** Foto con la cámara de la computadora, la tablet o el celular. */
function CamaraFoto({ cerrar, tomada }: { cerrar: () => void; tomada: (contenidoBase64: string) => Promise<void> }) {
  const video = useRef<HTMLVideoElement>(null); const [error, setError] = useState(""); const [lista, setLista] = useState(false);
  useEffect(() => {
    let flujo: MediaStream | undefined; let vigente = true;
    if (!navigator.mediaDevices?.getUserMedia) { setError("La cámara sólo funciona entrando por la dirección segura (https). Usá «Subir foto»."); return; }
    navigator.mediaDevices.getUserMedia({ video: { facingMode: "user", width: { ideal: 1280 } }, audio: false }).then(async f => {
      flujo = f; if (!vigente || !video.current) { f.getTracks().forEach(t => t.stop()); return; }
      video.current.srcObject = f; await video.current.play(); setLista(true);
    }).catch(x => { if (vigente) setError(x instanceof Error && x.name === "NotAllowedError" ? "El equipo no dio permiso para usar la cámara. Habilitalo y probá de nuevo." : "No se pudo abrir la cámara. Usá «Subir foto»."); });
    return () => { vigente = false; flujo?.getTracks().forEach(t => t.stop()); };
  }, []);
  async function sacar() { const v = video.current; if (!v?.videoWidth) return; try { await tomada(await fotoAchicada(v, v.videoWidth, v.videoHeight)); } catch (x) { setError(x instanceof Error ? x.message : "No se pudo sacar la foto."); } }
  return <Ventana titulo="Sacar foto" tamano="chica" cerrar={cerrar}>
    {error ? <ErrorVisible mensaje={error} /> : <div className="camara-foto"><video ref={video} muted playsInline /></div>}
    <p className="ayuda">Que la cara se vea de frente y con buena luz.</p>
    <div className="acciones"><button type="button" onClick={cerrar}>Cancelar</button><button className="primario" disabled={!lista || Boolean(error)} onClick={sacar}>Sacar foto</button></div>
  </Ventana>;
}

/** Nueva declaración jurada de domicilio: los datos y la foto o el PDF del papel firmado. */
function NuevaDeclaracion({ legajo, anterior, cerrar, guardada }: { legajo: string; anterior?: Domicilio; cerrar: () => void; guardada: () => Promise<void> }) {
  const [error, setError] = useState(""); const [ocupado, setOcupado] = useState(false);
  async function enviar(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError("");
    const f = new FormData(e.currentTarget); const archivo = f.get("papel") as File | null;
    if (!archivo?.size) { setError("Falta la foto o el PDF del papel firmado."); return; }
    if (archivo.size > 10 * 1024 * 1024) { setError("El papel firmado pesa más de 10 MB. Sacale una foto más liviana."); return; }
    const texto = (k: string) => String(f.get(k) ?? "").trim();
    setOcupado(true);
    try {
      await api(`legajo/personas/${legajo}/ddjj-domicilio`, { method: "POST", body: JSON.stringify({
        calle: texto("calle"), numero: texto("numero"), piso_depto: texto("piso_depto"), barrio: texto("barrio"),
        localidad: texto("localidad"), departamento: texto("departamento"), provincia: texto("provincia"),
        codigo_postal: texto("codigo_postal"), referencia: texto("referencia"), fecha_declaracion: texto("fecha"),
        nombre_archivo: archivo.name, contenido_base64: await base64(archivo),
      }) });
      await guardada();
    } catch (x) { setError(x instanceof Error ? x.message : "No se pudo guardar."); }
    setOcupado(false);
  }
  // Se precarga con el domicilio anterior: lo común es que cambie un solo dato o que se renueve igual.
  return <Ventana titulo="Declaración jurada de domicilio" tamano="amplia" cerrar={cerrar}><form className="formulario-ventana" onSubmit={enviar}>
    {error && <ErrorVisible mensaje={error} />}
    <div className="form-grid">
      <label>Calle<input name="calle" required maxLength={200} defaultValue={anterior?.calle} autoFocus /></label>
      <label>Número<input name="numero" required maxLength={20} defaultValue={anterior?.numero} placeholder="Si no tiene, «S/N»" /></label>
      <label>Piso / depto.<input name="piso_depto" maxLength={40} defaultValue={anterior?.piso_depto} /></label>
      <label>Barrio<input name="barrio" maxLength={200} defaultValue={anterior?.barrio} /></label>
      <label>Localidad<input name="localidad" required maxLength={200} defaultValue={anterior?.localidad} /></label>
      <label>Departamento<input name="departamento" required maxLength={200} defaultValue={anterior?.departamento} /></label>
      <label>Provincia<input name="provincia" required maxLength={200} defaultValue={anterior?.provincia ?? "San Juan"} /></label>
      <label>Código postal<input name="codigo_postal" maxLength={20} defaultValue={anterior?.codigo_postal} /></label>
      <label>Entre calles / referencia<input name="referencia" maxLength={200} defaultValue={anterior?.referencia} /></label>
      <label>Fecha de la declaración<input name="fecha" type="date" required max={hoyLocal()} defaultValue={hoyLocal()} /></label>
      <label>Papel firmado (foto o PDF)<input name="papel" type="file" required accept="application/pdf,image/jpeg,image/png,image/webp" /></label>
    </div>
    <p className="ayuda">Queda como la declaración vigente. Las anteriores no se borran: siguen en el historial.</p>
    <div className="acciones"><button type="button" onClick={cerrar}>Cancelar</button><button className="primario" disabled={ocupado}>{ocupado ? "Guardando…" : "Guardar declaración"}</button></div>
  </form></Ventana>;
}
