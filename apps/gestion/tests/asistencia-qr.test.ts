import assert from "node:assert/strict";
import { test } from "node:test";
import { codigoDeLaDireccion, dniSuficiente, fechaCorta, horaLocalIso, medidasAchicadas, soloNumeros } from "../src/lib/asistencia-qr.ts";

const CODIGO = "Ab3_-9xYz0123456789qwe";

test("el QR trae el código del dictado y la clave del minuto; se descarta lo que no tiene su forma", () => {
  assert.deepEqual(codigoDeLaDireccion(`?c=${CODIGO}&t=AbC-123_xyz=`), { codigo: CODIGO, clave: "AbC-123_xyz=" });
  for (const malo of ["", "?c=", "?c=corto", `?c=${CODIGO}<script>`, `?c=${"x".repeat(65)}`, `?t=${CODIGO}`]) {
    assert.equal(codigoDeLaDireccion(malo).codigo, "", malo);
  }
  assert.equal(codigoDeLaDireccion(`?c=${CODIGO}&t=<x>`).clave, "");
});

test("la hora del celular va con su huso horario", () => {
  const hora = horaLocalIso(new Date(2026, 11, 10, 8, 29, 50));
  assert.match(hora, /^2026-12-10T08:29:50[+-]\d{2}:\d{2}$/);
});

test("hace falta el DNI completo", () => {
  assert.equal(soloNumeros("30.111.222"), "30111222");
  assert.ok(dniSuficiente("30.111.222"));
  assert.ok(dniSuficiente("7111222"));
  assert.ok(!dniSuficiente("1222"));
  assert.ok(!dniSuficiente("0001222"));
});

test("fechas cortas y fotos achicadas", () => {
  assert.equal(fechaCorta("2026-11-20"), "20/11/2026");
  assert.equal(fechaCorta(null), "");
  assert.deepEqual(medidasAchicadas(4000, 3000, 800), { ancho: 800, alto: 600 });
  assert.deepEqual(medidasAchicadas(300, 400, 800), { ancho: 300, alto: 400 });
});
