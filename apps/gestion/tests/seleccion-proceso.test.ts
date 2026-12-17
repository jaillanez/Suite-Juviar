import assert from "node:assert/strict";
import { test } from "node:test";
import { celularValido, contarPorEtapa, cuandoEntrevista, errorArchivo, etapasDestino, sumarDias, tokenDeLaDireccion } from "../src/lib/seleccion-proceso.ts";

test("cuenta todas las etapas, aunque estén vacías", () => {
  const c = contarPorEtapa([{ etapa: "NUEVO" }, { etapa: "NUEVO" }, { etapa: "OFERTA" }, { etapa: "RARA" }]);
  assert.deepEqual(c, { NUEVO: 2, PRESELECCIONADO: 0, ENTREVISTA: 0, OFERTA: 1, CONTRATADO: 0, DESCARTADO: 0 });
  assert.ok(!etapasDestino("OFERTA").includes("OFERTA"));
  assert.equal(etapasDestino("OFERTA").length, 5);
});

test("sólo acepta códigos con la forma esperada", () => {
  const codigo = "a".repeat(43);
  assert.equal(tokenDeLaDireccion(`?t=${codigo}`), codigo);
  assert.equal(tokenDeLaDireccion("?t=corto"), "");
  assert.equal(tokenDeLaDireccion(`?t=${"a".repeat(42)}<script>`), "");
  assert.equal(tokenDeLaDireccion(""), "");
});

test("controla tipo y tamaño del currículum antes de mandarlo", () => {
  assert.match(errorArchivo(null, 5), /Elegí/);
  assert.match(errorArchivo({ name: "cv.pdf", size: 6 * 1024 * 1024, type: "application/pdf" }, 5), /más de 5 MB/);
  assert.match(errorArchivo({ name: "cv.exe", size: 100, type: "application/octet-stream" }, 5), /PDF o una foto/);
  assert.equal(errorArchivo({ name: "cv.jpg", size: 100, type: "image/jpeg" }, 5), "");
});

test("celular con característica y sin el 15, igual que el servidor", () => {
  assert.ok(celularValido("0264 000-0001"));
  assert.ok(celularValido("+54 9 264 000 0001"));
  assert.ok(celularValido("2640000001"));
  assert.ok(!celularValido("0264 15 000-0001"));
  assert.ok(!celularValido("000-0001"));
});

test("fechas de entrevistas", () => {
  assert.equal(cuandoEntrevista("2026-03-02", "09:30"), "lunes 02/03 · 09:30");
  assert.equal(sumarDias("2026-01-31", 1), "2026-02-01");
  assert.equal(sumarDias("2026-12-31", 60), "2027-03-01");
});
