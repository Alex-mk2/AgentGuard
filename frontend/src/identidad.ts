// Sesión de la persona en el dashboard (SPEC-0009). Lógica sin JSX: se prueba con `node --test`.

import type { Respuesta } from "./api/cliente.ts";

export const CABECERA_CSRF = "X-AgentGuard-CSRF";
/** SPEC-0025 E14: marca lo que el dashboard consulta solo; no renueva la sesión. */
export const CABECERA_AUTOMATICA = "X-AgentGuard-Automatica";
/** SPEC-0025 E2: la bandeja le pasa al menú cuántas quedan pendientes. */
export const EVENTO_PENDIENTES = "agentguard:pendientes";
/** Lo emite el cliente ante un 401: la sesión venció o la cuenta se desactivó. */
export const EVENTO_SIN_SESION = "agentguard:sin-sesion";
/** E20: cada cuánto se actualiza el contador del menú. */
export const REFRESCO_CONTADOR_MS = 30_000;

export type Rol = "lector" | "aprobador";

export interface Persona {
  usuario: string;
  nombre: string;
  rol: Rol;
}

export type Sesion =
  | { tipo: "persona"; persona: Persona }
  | { tipo: "sin_sesion" }
  | { tipo: "sin_respuesta" };

/** Las rutas de ingreso responden 401 por credenciales: no significan que la sesión venció. */
export function esRutaDeIngreso(ruta: string): boolean {
  return ruta === "/identidad/sesion" || ruta === "/identidad/yo";
}

/** `GET /identidad/yo` → qué pantalla mostrar (E5). */
export function interpretarYo(respuesta: Respuesta): Sesion {
  if (respuesta.tipo === "sin_respuesta") return { tipo: "sin_respuesta" };
  if (respuesta.status === 200 && esPersona(respuesta.cuerpo)) {
    return { tipo: "persona", persona: respuesta.cuerpo };
  }
  return { tipo: "sin_sesion" };
}

function esPersona(cuerpo: unknown): cuerpo is Persona {
  return (
    typeof cuerpo === "object" &&
    cuerpo !== null &&
    "usuario" in cuerpo &&
    typeof cuerpo.usuario === "string" &&
    "nombre" in cuerpo &&
    typeof cuerpo.nombre === "string" &&
    "rol" in cuerpo &&
    (cuerpo.rol === "lector" || cuerpo.rol === "aprobador")
  );
}

/** El cuerpo de `POST /identidad/sesion`. El usuario se recorta; la clave va tal cual. */
export function cuerpoIngreso(usuario: string, clave: string): string {
  return JSON.stringify({ usuario: usuario.trim(), clave });
}

/** `null` si entró; si no, el mensaje para la persona (E1, E17). */
export function interpretarIngreso(respuesta: Respuesta): string | null {
  if (respuesta.tipo === "sin_respuesta") return "La API no responde. Revisa que AgentGuard esté en marcha.";
  switch (respuesta.status) {
    case 204:
      return null;
    case 401:
      return "Usuario o clave incorrectos.";
    case 422:
      return "Completa el usuario y la clave.";
    case 429:
      return "Demasiados intentos fallidos. Espera unos minutos antes de reintentar.";
    case 503:
      return "La base no responde: no se puede verificar la cuenta ahora.";
    default:
      return `Respuesta inesperada de la API (${respuesta.status}).`;
  }
}

/** E9: solo un `aprobador` decide y cierra sesiones. El backend igual responde 403. */
export function puedeDecidir(persona: Persona): boolean {
  return persona.rol === "aprobador";
}

export function nombreRol(rol: Rol): string {
  return rol === "aprobador" ? "Aprobador" : "Lector";
}

/** E20: el número de pendientes desde `/aprobacion/estado`, o `null` si no se pudo leer. */
export function pendientesDe(respuesta: Respuesta): number | null {
  if (respuesta.tipo !== "ok" || respuesta.status !== 200) return null;
  const cuerpo = respuesta.cuerpo;
  if (typeof cuerpo !== "object" || cuerpo === null || !("contadores" in cuerpo)) return null;
  const contadores = cuerpo.contadores;
  if (typeof contadores !== "object" || contadores === null || !("pendiente" in contadores)) return null;
  const pendiente = contadores.pendiente;
  return typeof pendiente === "number" && Number.isInteger(pendiente) && pendiente >= 0 ? pendiente : null;
}

/** El mensaje de una ruta del dashboard que respondió 401 o 403. */
export function mensajeAcceso(status: number): string | null {
  if (status === 401) return "La sesión venció: vuelve a entrar.";
  if (status === 403) return "Tu rol no permite esta acción.";
  return null;
}
