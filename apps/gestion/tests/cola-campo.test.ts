import assert from "node:assert/strict";
import { test } from "node:test";
import {
  almacenEnMemoria, clasificar, clasificarRespuesta, ERROR_SERVIDOR, INTENTOS_ERROR_SERVIDOR, nuevoEnvio, reintentar, resumir,
  sincronizar, vencido, type EnvioCampo, type ResultadoEnvio,
} from "../src/lib/cola-campo.ts";
import { codigoServiceWorker, PAGINAS_CAMPO } from "../src/lib/sw-campo.ts";

const AHORA = new Date("2026-12-10T15:00:00-03:00");
const hace = (horas: number) => new Date(AHORA.getTime() - horas * 3600_000);

function envio(id: string, horas: number, usuario = "operario@prueba", ruta = "activos/ordenes-trabajo"): EnvioCampo {
  return nuevoEnvio({ id, ruta, cuerpo: { n: id }, descripcion: `Carga ${id}`, usuario, momento: hace(horas) });
}

/** Servidor de mentira: contesta lo que diga `respuestas` por identificador y anota el orden. */
function servidor(respuestas: Record<string, ResultadoEnvio> = {}) {
  const llamados: string[] = [];
  const enviar = async (e: EnvioCampo): Promise<ResultadoEnvio> => { llamados.push(e.id); return respuestas[e.id] ?? { tipo: "ok", respuesta: {} }; };
  return { llamados, enviar };
}

test("lo guardado se manda en el orden en que se cargó y se borra del celular", async () => {
  const almacen = almacenEnMemoria([envio("c", 1), envio("a", 3), envio("b", 2)]);
  const { llamados, enviar } = servidor();
  const r = await sincronizar(almacen, enviar, { usuario: "operario@prueba", dias: 7, ahora: AHORA });
  assert.deepEqual(llamados, ["a", "b", "c"]);
  assert.equal(r.enviados, 3);
  assert.equal(almacen.datos.size, 0);
});

test("sin señal se corta y lo que sigue espera, sin desordenarse", async () => {
  const almacen = almacenEnMemoria([envio("a", 3), envio("b", 2), envio("c", 1)]);
  const { llamados, enviar } = servidor({ b: { tipo: "red" } });
  const r = await sincronizar(almacen, enviar, { usuario: "operario@prueba", dias: 7, ahora: AHORA });
  assert.deepEqual(llamados, ["a", "b"]);
  assert.equal(r.sinSenal, true);
  assert.deepEqual([...almacen.datos.keys()].sort(), ["b", "c"]);
  assert.ok([...almacen.datos.values()].every(e => e.estado === "pendiente"));
});

test("si se cayó la red a mitad del envío (excepción), no se pierde", async () => {
  const almacen = almacenEnMemoria([envio("a", 1)]);
  const r = await sincronizar(almacen, async () => { throw new TypeError("Failed to fetch"); }, { usuario: "operario@prueba", dias: 7, ahora: AHORA });
  assert.equal(r.sinSenal, true);
  assert.equal(almacen.datos.get("a")?.estado, "pendiente");
});

test("con la sesión vencida no se pierde nada: se pide entrar de nuevo", async () => {
  const almacen = almacenEnMemoria([envio("a", 2), envio("b", 1)]);
  const { llamados, enviar } = servidor({ a: { tipo: "sesion" } });
  const r = await sincronizar(almacen, enviar, { usuario: "operario@prueba", dias: 7, ahora: AHORA });
  assert.equal(r.sesionVencida, true);
  assert.deepEqual(llamados, ["a"]);
  assert.equal(almacen.datos.size, 2);
});

test("lo que el servidor rechaza queda para revisar con el motivo y sigue con lo demás", async () => {
  const almacen = almacenEnMemoria([envio("a", 2), envio("b", 1)]);
  const { llamados, enviar } = servidor({ a: { tipo: "rechazado", mensaje: "El equipo está dado de baja." } });
  const r = await sincronizar(almacen, enviar, { usuario: "operario@prueba", dias: 7, ahora: AHORA });
  assert.deepEqual(llamados, ["a", "b"]);
  assert.equal(r.aRevisar, 1);
  assert.deepEqual(almacen.datos.get("a"), { ...almacen.datos.get("a"), estado: "revisar", error: "El equipo está dado de baja." });
  // Para revisar no se reintenta solo; «Probar de nuevo» lo vuelve a la cola.
  await sincronizar(almacen, enviar, { usuario: "operario@prueba", dias: 7, ahora: AHORA });
  assert.deepEqual(llamados, ["a", "b"]);
  await reintentar(almacen, "a");
  assert.equal(almacen.datos.get("a")?.estado, "pendiente");
});

test("un error 500 se reintenta unas veces antes de dejarlo para revisar", async () => {
  const almacen = almacenEnMemoria([envio("a", 1)]);
  const { enviar } = servidor({ a: clasificarRespuesta(500, null) });
  for (let i = 1; i < INTENTOS_ERROR_SERVIDOR; i++) {
    await sincronizar(almacen, enviar, { usuario: "operario@prueba", dias: 7, ahora: AHORA });
    assert.equal(almacen.datos.get("a")?.estado, "pendiente");
  }
  await sincronizar(almacen, enviar, { usuario: "operario@prueba", dias: 7, ahora: AHORA });
  assert.equal(almacen.datos.get("a")?.estado, "revisar");
  assert.equal(almacen.datos.get("a")?.error, ERROR_SERVIDOR);
});

test("pasados los días de Parámetros deja de mandarse solo y queda para revisar", async () => {
  const almacen = almacenEnMemoria([envio("viejo", 24 * 8), envio("nuevo", 1)]);
  const { llamados, enviar } = servidor();
  const r = await sincronizar(almacen, enviar, { usuario: "operario@prueba", dias: 7, ahora: AHORA });
  assert.deepEqual(llamados, ["nuevo"]);
  assert.equal(r.aRevisar, 1);
  assert.match(almacen.datos.get("viejo")?.error ?? "", /más de 7 días/);
  assert.equal(vencido(envio("x", 24 * 6), 7, AHORA), false);
  assert.equal(vencido(envio("x", 24 * 6), 5, AHORA), true);
});

test("sólo se manda lo de la persona que entró; lo de otra espera a que entre ella", async () => {
  const almacen = almacenEnMemoria([envio("mio", 2), envio("ajeno", 1, "otra@prueba")]);
  const { llamados, enviar } = servidor();
  await sincronizar(almacen, enviar, { usuario: "operario@prueba", dias: 7, ahora: AHORA });
  assert.deepEqual(llamados, ["mio"]);
  assert.deepEqual(resumir([...almacen.datos.values()], "operario@prueba"), { pendientes: 0, revisar: 0, otros: 1 });
});

test("cómo se toma cada respuesta del servidor", () => {
  assert.equal(clasificar(201, { ot: "OT-0001" }).tipo, "ok");
  for (const estado of [0, 408, 429, 502, 503, 504]) assert.equal(clasificar(estado, null).tipo, "red", String(estado));
  assert.equal(clasificar(401, null).tipo, "sesion");
  assert.deepEqual(clasificar(422, { detail: "Esto se cargó hace más de 7 días" }), { tipo: "rechazado", mensaje: "Esto se cargó hace más de 7 días" });
  assert.deepEqual(clasificar(422, { detail: [{ loc: ["body"], msg: "x" }] }), { tipo: "rechazado", mensaje: "Hay datos que no están bien. Cargalo de nuevo." });
  assert.equal(clasificar(409, null).tipo, "rechazado");
});

test("cada carga lleva su identificador y la hora real en que se cargó", () => {
  const e = nuevoEnvio({ id: "abc12345", ruta: "/activos/ordenes-trabajo", cuerpo: {}, descripcion: "OT", usuario: "u", momento: hace(5) });
  assert.equal(e.ruta, "activos/ordenes-trabajo");
  assert.equal(e.momento, hace(5).toISOString());
  assert.equal(e.estado, "pendiente");
});

test("el service worker es JavaScript válido, trae la versión y sólo atiende las pantallas de campo", () => {
  const codigo = codigoServiceWorker("abc123</script>");
  assert.doesNotThrow(() => new Function(codigo));
  assert.match(codigo, /var VERSION = "abc123script";/);
  assert.deepEqual([...PAGINAS_CAMPO], ["/celular/", "/asistencia/"]);
  assert.match(codigo, /esApi\(url\)\) return;/); // la API nunca sale de lo guardado
  assert.notEqual(codigoServiceWorker("v1"), codigoServiceWorker("v2")); // cada despliegue cambia el archivo
});
