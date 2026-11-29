import assert from "node:assert/strict";
import { test } from "node:test";

import { cifrasMcp, comandoClaudeCode, interpretarEstadoMcp, urlMcp } from "./mcp.ts";
import type { EstadoMcp } from "./mcp.ts";

const ESTADO: EstadoMcp = {
  activo: true,
  versiones: ["2025-11-25", "2025-06-18"],
  sesiones: { soporte: 2, lector: 1 },
  llamadas: { ok: 5, pendiente: 2, error: 1 },
  origenes: 0,
};

test("urlMcp usa el origen del dashboard, con o sin barra final", () => {
  assert.equal(urlMcp("http://localhost:8000"), "http://localhost:8000/api/v1/mcp");
  assert.equal(urlMcp("https://agentguard.ejemplo/"), "https://agentguard.ejemplo/api/v1/mcp");
});

test("comandoClaudeCode deja el token como marcador", () => {
  const comando = comandoClaudeCode("http://localhost:8000");
  assert.match(comando, /^claude mcp add --transport http agentguard http:\/\/localhost:8000\/api\/v1\/mcp /);
  assert.match(comando, /<token del agente>/);
});

test("interpretarEstadoMcp: ok, 401, sin respuesta y forma inesperada", () => {
  assert.deepEqual(interpretarEstadoMcp({ tipo: "ok", status: 200, cuerpo: ESTADO }), { ok: true, estado: ESTADO });
  const sinToken = interpretarEstadoMcp({ tipo: "ok", status: 401, cuerpo: {} });
  assert.equal(sinToken.ok, false);
  assert.equal(interpretarEstadoMcp({ tipo: "sin_respuesta" }).ok, false);
  assert.equal(interpretarEstadoMcp({ tipo: "ok", status: 200, cuerpo: { activo: true } }).ok, false);
});

test("cifrasMcp suma sesiones y llamadas por resultado", () => {
  const cifras = cifrasMcp(ESTADO);
  const valor = (id: string) => cifras.find((cifra) => cifra.id === id);
  assert.equal(valor("mcp-sesiones")?.valor, 3);
  assert.equal(valor("mcp-sesiones")?.detalle, "2 agentes conectados");
  assert.equal(valor("mcp-llamadas")?.valor, 8);
  assert.equal(valor("mcp-pendientes")?.tono, "alerta");
  assert.equal(valor("mcp-errores")?.tono, "bloquear");
});

test("cifrasMcp sin actividad queda en neutro", () => {
  const cifras = cifrasMcp({ ...ESTADO, sesiones: {}, llamadas: {} });
  assert.ok(cifras.every((cifra) => cifra.tono === "neutro"));
  assert.equal(cifras[0]?.detalle, "ningún cliente conectado");
});
