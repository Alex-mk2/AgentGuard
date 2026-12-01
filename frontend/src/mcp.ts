// Lógica pura del servidor MCP (SPEC-0007 E18), sin JSX ni DOM.

import type { Respuesta } from "./api/cliente.ts";
import type { Cifra } from "./diseno.ts";
import { plural } from "./diseno.ts";
import { mensajeAcceso } from "./identidad.ts";

export const RUTA_MCP = "/api/v1/mcp";

export interface EstadoMcp {
  activo: boolean;
  versiones: string[];
  sesiones: Record<string, number>; // por agente; nunca ids de sesión
  llamadas: Record<string, number>; // ok, error, pendiente
  origenes: number;
}

export type ResultadoMcp = { ok: true; estado: EstadoMcp } | { ok: false; error: string };

/** La URL que se le da al cliente MCP: el mismo origen que sirve el dashboard. */
export function urlMcp(origen: string): string {
  return `${origen.replace(/\/+$/, "")}${RUTA_MCP}`;
}

/** El comando para conectar Claude Code. El token queda como marcador: nunca se escribe aquí. */
export function comandoClaudeCode(origen: string): string {
  return `claude mcp add --transport http agentguard ${urlMcp(origen)} --header "Authorization: Bearer <token del agente>"`;
}

export function interpretarEstadoMcp(respuesta: Respuesta): ResultadoMcp {
  if (respuesta.tipo === "sin_respuesta") {
    return { ok: false, error: "La API no responde. Revisa que AgentGuard esté en marcha." };
  }
  const acceso = mensajeAcceso(respuesta.status);
  if (acceso) return { ok: false, error: acceso };
  if (respuesta.status === 200 && esEstado(respuesta.cuerpo)) return { ok: true, estado: respuesta.cuerpo };
  return { ok: false, error: `Respuesta inesperada de la API (${respuesta.status}).` };
}

function esEstado(cuerpo: unknown): cuerpo is EstadoMcp {
  return (
    typeof cuerpo === "object" &&
    cuerpo !== null &&
    "activo" in cuerpo &&
    typeof cuerpo.activo === "boolean" &&
    "versiones" in cuerpo &&
    Array.isArray(cuerpo.versiones) &&
    "sesiones" in cuerpo &&
    typeof cuerpo.sesiones === "object" &&
    cuerpo.sesiones !== null &&
    "llamadas" in cuerpo &&
    typeof cuerpo.llamadas === "object" &&
    cuerpo.llamadas !== null
  );
}

function total(conteo: Record<string, number>): number {
  return Object.values(conteo).reduce((suma, n) => suma + n, 0);
}

/** Las cifras del servidor MCP desde el arranque. */
export function cifrasMcp(estado: EstadoMcp): Cifra[] {
  const sesiones = total(estado.sesiones);
  const agentes = Object.keys(estado.sesiones).length;
  const pendientes = estado.llamadas.pendiente ?? 0;
  const errores = estado.llamadas.error ?? 0;
  return [
    {
      id: "mcp-sesiones",
      titulo: "Sesiones MCP",
      valor: sesiones,
      detalle: agentes ? plural(agentes, "agente conectado", "agentes conectados") : "ningún cliente conectado",
      tono: sesiones ? "marca" : "neutro",
    },
    {
      id: "mcp-llamadas",
      titulo: "Llamadas",
      valor: total(estado.llamadas),
      detalle: `${estado.llamadas.ok ?? 0} ejecutadas`,
      tono: "neutro",
    },
    {
      id: "mcp-pendientes",
      titulo: "Pendientes",
      valor: pendientes,
      detalle: "esperaron aprobación humana",
      tono: pendientes ? "alerta" : "neutro",
    },
    {
      id: "mcp-errores",
      titulo: "Rechazadas",
      valor: errores,
      detalle: "bloqueadas o con error",
      tono: errores ? "bloquear" : "neutro",
    },
  ];
}
