import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

import { consultaAutomatica, obtener } from "./cliente.ts";

const original = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = original;
});

function espiar(): { url: string; cabeceras: Record<string, string>; metodo: string }[] {
  const pedidos: { url: string; cabeceras: Record<string, string>; metodo: string }[] = [];
  globalThis.fetch = (url, opciones) => {
    pedidos.push({
      url: String(url),
      cabeceras: opciones?.headers as Record<string, string>,
      metodo: opciones?.method ?? "GET",
    });
    return Promise.resolve(new Response("{}", { status: 200 }));
  };
  return pedidos;
}

test("spec0025_e14_la_consulta_automatica_va_marcada_y_solo_lee", async () => {
  const pedidos = espiar();
  await consultaAutomatica("/aprobacion/estado");
  assert.equal(pedidos[0]?.url, "/api/v1/aprobacion/estado");
  assert.equal(pedidos[0]?.metodo, "GET");
  assert.equal(pedidos[0]?.cabeceras["X-AgentGuard-Automatica"], "1");
});

test("spec0025_e15_una_consulta_normal_no_va_marcada", async () => {
  const pedidos = espiar();
  await obtener("/aprobacion/estado");
  assert.equal(pedidos[0]?.cabeceras["X-AgentGuard-Automatica"], undefined);
});
