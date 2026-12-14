import assert from "node:assert/strict";
import { test } from "node:test";

import {
  cuandoFue,
  detalleVisible,
  hayFiltros,
  horaExacta,
  interpretarEstadoHistorial,
  interpretarEventos,
  interpretarHoras,
  nombreParte,
  resumenHoras,
  rutaEventos,
  SIN_FILTROS,
  textoGuardado,
  tonoResultado,
} from "./historial.ts";
import { paginaDe } from "./rutas.ts";

const ok = (cuerpo: unknown) => ({ tipo: "ok" as const, status: 200, cuerpo });

test("spec0023_e6_filtros_a_consulta", () => {
  assert.equal(rutaEventos(SIN_FILTROS), "/auditoria/eventos");
  assert.equal(hayFiltros(SIN_FILTROS), false);
  const filtros = { ...SIN_FILTROS, agente: " demo ", resultado: "429", desde: "2026-12-14T15:00" };
  assert.equal(hayFiltros(filtros), true);
  const consulta = new URL(rutaEventos(filtros, 40), "http://x").searchParams;
  assert.equal(consulta.get("agente"), "demo");
  assert.equal(consulta.get("antes"), "40");
  assert.equal(consulta.get("desde"), new Date("2026-12-14T15:00").toISOString());
  assert.equal(consulta.has("hasta"), false);
  assert.equal(rutaEventos({ ...SIN_FILTROS, desde: "no es fecha" }), "/auditoria/eventos");
  // Un valor con `&` no agrega parámetros.
  const hostil = new URL(rutaEventos({ ...SIN_FILTROS, agente: "a&parte=cuentas" }), "http://x");
  assert.equal(hostil.searchParams.get("parte"), null);
});

test("spec0023_e5_textos_de_una_fila", () => {
  assert.equal(nombreParte("inyeccion"), "Inyección");
  assert.equal(nombreParte("toString"), "toString");
  assert.equal(tonoResultado("403-contencion"), "bloquear");
  assert.equal(tonoResultado("503-broker"), "alerta");
  assert.equal(tonoResultado("201"), "neutro");
  const suelta = { cuando: "2026-12-14T15:00:02+00:00", desde: null };
  assert.equal(cuandoFue(suelta).includes(" a "), false);
  assert.equal(cuandoFue({ ...suelta, desde: "2026-12-14T15:00:00+00:00" }).includes(" a "), true);
  assert.match(horaExacta("2026-12-14T15:00:02.045+00:00"), /^\d\d:\d\d:02\.045$/);
  assert.deepEqual(detalleVisible({ ms: 12, motivo: "siempre" }), [
    ["ms", "12"],
    ["motivo", "siempre"],
  ]);
});

test("spec0023_e6b_horas_guardadas", () => {
  assert.equal(resumenHoras({ horas: ["a", "b"], veces: 2 }), "2 horas");
  assert.match(resumenHoras({ horas: ["a"], veces: 9 }), /Se guardaron 1 de 9/);
});

test("spec0023_rf07_estado_del_guardado", () => {
  const base = { guardando: true, no_guardados: 0, retencion_dias: 90 };
  assert.equal(textoGuardado(base).tono, "permitir");
  assert.equal(textoGuardado({ ...base, no_guardados: 3 }).tono, "alerta");
  const caida = textoGuardado({ ...base, guardando: false, no_guardados: 3 });
  assert.equal(caida.tono, "bloquear");
  assert.match(caida.texto, /3 sin guardar/);
});

test("spec0023_respuestas_de_la_api", () => {
  const evento = { id: 1, cuando: "2026-12-14T15:00:00Z", detalle: {} };
  assert.equal(interpretarEventos(ok({ eventos: [evento], siguiente: null })).ok, true);
  assert.equal(interpretarEventos(ok({ eventos: [{ id: "1" }], siguiente: null })).ok, false);
  assert.equal(interpretarHoras(ok({ horas: [], veces: 1 })).ok, true);
  assert.equal(interpretarEstadoHistorial(ok({ guardando: true })).ok, false);
  const caida = interpretarEventos({ tipo: "ok", status: 503, cuerpo: null });
  assert.equal(!caida.ok && caida.error.includes("base"), true);
  assert.equal(interpretarEventos({ tipo: "sin_respuesta" }).ok, false);
});

test("spec0023_e5_la_ruta_de_la_pantalla", () => {
  assert.equal(paginaDe("/historial"), "historial");
});
