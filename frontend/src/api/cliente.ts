// Único cliente REST del frontend (context.md §3). Todas las llamadas a la API pasan por aquí.
//
// SPEC-0009: la sesión de la persona viaja en una cookie HttpOnly que el navegador manda solo
// (`credentials: "same-origin"`); el frontend nunca la ve. Toda escritura lleva la cabecera CSRF.
// Un 401 de cualquier ruta avisa a la App, que vuelve a la pantalla de ingreso.

import { CABECERA_AUTOMATICA, CABECERA_CSRF, EVENTO_SIN_SESION, esRutaDeIngreso } from "../identidad.ts";

const PREFIJO = "/api/v1";
const TIMEOUT_MS = 5000;

export type Respuesta =
  | { tipo: "ok"; status: number; cuerpo: unknown }
  | { tipo: "sin_respuesta" };

/** GET con timeout. Nunca lanza: si la API no contesta devuelve `sin_respuesta` (SPEC-0001 E12). */
export function obtener(ruta: string, cabeceras?: Record<string, string>): Promise<Respuesta> {
  return pedir(ruta, { method: "GET", headers: cabeceras });
}

/** Un `obtener` que el dashboard hace solo, sin que nadie lo pida: no cuenta como uso de la
 * sesión, así una pestaña abierta también vence (SPEC-0025 E14). */
export function consultaAutomatica(ruta: string): Promise<Respuesta> {
  return obtener(ruta, { [CABECERA_AUTOMATICA]: "1" });
}

/** POST de JSON con el mismo contrato que `obtener`. `cuerpo` ya viene serializado. */
export function enviar(ruta: string, cuerpo: string, cabeceras?: Record<string, string>): Promise<Respuesta> {
  return pedir(ruta, {
    method: "POST",
    body: cuerpo,
    headers: { "Content-Type": "application/json", [CABECERA_CSRF]: "1", ...cabeceras },
  });
}

/** DELETE con el mismo contrato. */
export function borrar(ruta: string): Promise<Respuesta> {
  return pedir(ruta, { method: "DELETE", headers: { [CABECERA_CSRF]: "1" } });
}

async function pedir(ruta: string, opciones: RequestInit): Promise<Respuesta> {
  try {
    const respuesta = await fetch(`${PREFIJO}${ruta}`, {
      ...opciones,
      credentials: "same-origin",
      headers: { Accept: "application/json", ...opciones.headers },
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    const cuerpo: unknown = await respuesta.json().catch(() => null);
    if (respuesta.status === 401 && !esRutaDeIngreso(ruta)) {
      window.dispatchEvent(new Event(EVENTO_SIN_SESION));
    }
    return { tipo: "ok", status: respuesta.status, cuerpo };
  } catch {
    return { tipo: "sin_respuesta" };
  }
}
