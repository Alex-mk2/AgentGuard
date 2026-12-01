import assert from "node:assert/strict";
import { test } from "node:test";

import type { Respuesta } from "./api/cliente.ts";
import {
  cuerpoIngreso,
  esRutaDeIngreso,
  interpretarIngreso,
  interpretarYo,
  mensajeAcceso,
  pendientesDe,
  puedeDecidir,
} from "./identidad.ts";

const ok = (status: number, cuerpo: unknown = null): Respuesta => ({ tipo: "ok", status, cuerpo });
const ANA = { usuario: "ana", nombre: "Ana", rol: "aprobador" } as const;

test("spec0009_e5_yo_decide_la_pantalla", () => {
  assert.deepEqual(interpretarYo(ok(200, ANA)), { tipo: "persona", persona: ANA });
  assert.deepEqual(interpretarYo(ok(401, { detail: "Inicia sesión" })), { tipo: "sin_sesion" });
  assert.deepEqual(interpretarYo({ tipo: "sin_respuesta" }), { tipo: "sin_respuesta" });
  // Un cuerpo con otra forma no cuenta como sesión.
  assert.deepEqual(interpretarYo(ok(200, { ...ANA, rol: "dueño" })), { tipo: "sin_sesion" });
  assert.deepEqual(interpretarYo(ok(200, null)), { tipo: "sin_sesion" });
});

test("spec0009_e1_ingreso", () => {
  assert.equal(interpretarIngreso(ok(204)), null);
  assert.equal(interpretarIngreso(ok(401)), "Usuario o clave incorrectos.");
  assert.match(interpretarIngreso(ok(429)) ?? "", /Demasiados intentos/);
  assert.match(interpretarIngreso(ok(503)) ?? "", /base no responde/);
  assert.match(interpretarIngreso({ tipo: "sin_respuesta" }) ?? "", /no responde/);
});

test("spec0009_e1_cuerpo_de_ingreso", () => {
  assert.equal(cuerpoIngreso("  ana ", " clave con espacios "), '{"usuario":"ana","clave":" clave con espacios "}');
});

test("spec0009_e5_las_rutas_de_ingreso_no_avisan_sesion_vencida", () => {
  assert.ok(esRutaDeIngreso("/identidad/sesion"));
  assert.ok(esRutaDeIngreso("/identidad/yo"));
  assert.ok(!esRutaDeIngreso("/aprobacion/solicitudes"));
});

test("spec0009_e9_solo_el_aprobador_decide", () => {
  assert.ok(puedeDecidir(ANA));
  assert.ok(!puedeDecidir({ ...ANA, rol: "lector" }));
});

test("spec0009_e20_contador_de_pendientes", () => {
  assert.equal(pendientesDe(ok(200, { contadores: { pendiente: 3, aprobada: 1 } })), 3);
  assert.equal(pendientesDe(ok(200, { contadores: null })), null);
  assert.equal(pendientesDe(ok(200, { contadores: { pendiente: -1 } })), null);
  assert.equal(pendientesDe(ok(200, { contadores: { pendiente: "3" } })), null);
  assert.equal(pendientesDe(ok(401)), null);
  assert.equal(pendientesDe({ tipo: "sin_respuesta" }), null);
});

test("spec0009_e10_mensajes_de_acceso", () => {
  assert.match(mensajeAcceso(401) ?? "", /sesión venció/);
  assert.match(mensajeAcceso(403) ?? "", /rol no permite/);
  assert.equal(mensajeAcceso(200), null);
});
