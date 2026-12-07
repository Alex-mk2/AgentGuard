// Lógica pura de la pantalla del Secret Broker (SPEC-0003 E11, E13, E15; SPEC-0004 E3), sin JSX ni DOM.

import type { Respuesta } from "./api/cliente.ts";
import type { Cifra, Tono } from "./diseno.ts";
import { plural } from "./diseno.ts";
import { mensajeAcceso } from "./identidad.ts";
import { leerVerificacion } from "./webauthn.ts";
import type { EstadoVerificacion } from "./webauthn.ts";

export interface AccionEstado {
  id: string;
  descripcion: string;
  secreto: string | null; // null: herramienta sellada sin credencial (SPEC-0004 E9)
  host: string | null;
  bloqueada_por_egresos: boolean;
  disponible: boolean;
}

export interface AgenteEstado {
  id: string;
  acciones: string[];
  max_por_minuto: number;
  web: string[];
  token_cargado: boolean;
}

export interface SecretoEstado {
  nombre: string;
  cargado: boolean;
  compartido: boolean;
  acciones: string[];
}

/** SPEC-0010 E17: dónde viven los secretos. `broker` es `null` en modo integrado. */
export type Modo = "aparte" | "integrado";

export interface CanalBroker {
  alcanzable: boolean;
  error: string | null;
}

/** SPEC-0011 E11: de dónde saca el broker los secretos. Solo nombres: nunca rutas ni valores. */
export interface EstadoFuente {
  tipo: "entorno" | "vault";
  alcanzable: boolean | null;
  error: string | null;
  lecturas: Record<string, string>; // nombre → ISO 8601 UTC de la última lectura correcta
  no_leidos: string[];
  ignorados: string[];
}

export interface EstadoBroker {
  configurado: boolean;
  error: string | null;
  modo?: Modo; // ausente en una API anterior a SPEC-0010
  broker?: CanalBroker | null;
  fuente?: EstadoFuente | null; // ausente en una API anterior a SPEC-0011
  aprobacion?: unknown; // SPEC-0014 E12; se lee con `leerVerificacion`
  acciones: AccionEstado[];
  agentes: AgenteEstado[];
  secretos: SecretoEstado[];
  avisos: string[];
}

export type ResultadoEstado = { ok: true; estado: EstadoBroker } | { ok: false; error: string };

export function interpretarEstado(respuesta: Respuesta): ResultadoEstado {
  if (respuesta.tipo === "sin_respuesta") {
    return { ok: false, error: "La API no responde. Revisa que AgentGuard esté en marcha." };
  }
  const acceso = mensajeAcceso(respuesta.status);
  if (acceso) return { ok: false, error: acceso };
  if (respuesta.status === 200 && esEstado(respuesta.cuerpo)) return { ok: true, estado: respuesta.cuerpo };
  return { ok: false, error: `Respuesta inesperada de la API (${respuesta.status}).` };
}

function esEstado(cuerpo: unknown): cuerpo is EstadoBroker {
  return (
    typeof cuerpo === "object" &&
    cuerpo !== null &&
    "configurado" in cuerpo &&
    typeof cuerpo.configurado === "boolean" &&
    "acciones" in cuerpo &&
    Array.isArray(cuerpo.acciones) &&
    "agentes" in cuerpo &&
    Array.isArray(cuerpo.agentes) &&
    "secretos" in cuerpo &&
    Array.isArray(cuerpo.secretos) &&
    "avisos" in cuerpo &&
    Array.isArray(cuerpo.avisos)
  );
}

/** Resumen de una línea para la cabecera de la pantalla. */
export function resumen(estado: EstadoBroker): string {
  if (!estado.configurado) return "El Secret Broker no está configurado.";
  const disponibles = estado.acciones.filter((accion) => accion.disponible).length;
  return `${disponibles} de ${estado.acciones.length} acciones disponibles · ${estado.agentes.length} agentes`;
}

/** Estado de una acción para la tabla: el bloqueo de egresos manda sobre el secreto faltante. */
export function estadoAccion(accion: AccionEstado): string {
  if (accion.bloqueada_por_egresos) return "Bloqueada por egresos";
  return accion.disponible ? "Disponible" : "Sin secreto cargado";
}

export interface FichaModo {
  texto: string;
  tono: Tono;
  detalle: string;
}

/** SPEC-0010 E4, E17: el modo y si el broker aparte responde. `null` si la API no lo informa. */
export function fichaModo(estado: EstadoBroker): FichaModo | null {
  if (estado.modo === "integrado") {
    return {
      texto: "Modo integrado",
      tono: "alerta",
      detalle: "Las credenciales viven en el proceso principal. Usa el broker aparte (SPEC-0010).",
    };
  }
  if (estado.modo !== "aparte") return null;
  if (estado.broker?.alcanzable) {
    return {
      texto: "Broker aparte",
      tono: "permitir",
      detalle: "Las credenciales viven solo en el contenedor del broker.",
    };
  }
  return {
    texto: "Broker sin respuesta",
    tono: "bloquear",
    detalle: estado.broker?.error ?? "El broker aparte no responde: las acciones devuelven 503.",
  };
}

/** SPEC-0011 E11: la fuente de los secretos y si el gestor responde. `null` si no se informa. */
export function fichaFuente(estado: EstadoBroker): FichaModo | null {
  const fuente = estado.fuente;
  if (!fuente) return null;
  if (fuente.tipo === "entorno") {
    return {
      texto: "Secretos del entorno",
      tono: "neutro",
      detalle: "El broker los lee de sus variables al arrancar: rotarlos exige reiniciarlo.",
    };
  }
  if (fuente.error || fuente.alcanzable !== true) {
    return {
      texto: fuente.alcanzable === false ? "Gestor sin respuesta" : "Gestor sin acceso",
      tono: "bloquear",
      detalle: `${fuente.error ?? "El broker no llega al gestor"}. Al vencer la caché, las acciones con secreto responden 503.`,
    };
  }
  if (fuente.no_leidos.length) {
    return {
      texto: "Gestor de secretos",
      tono: "alerta",
      detalle: `No se pudieron leer: ${fuente.no_leidos.join(", ")}.`,
    };
  }
  return {
    texto: "Gestor de secretos",
    tono: "permitir",
    detalle: "El broker lee los secretos del gestor, con caché de vida corta y token que vence.",
  };
}

/** SPEC-0011 E11: «leído 14:03:22 UTC», o `null` si la fuente no es el gestor o nunca se leyó. */
export function lecturaSecreto(estado: EstadoBroker, nombre: string): string | null {
  const iso = estado.fuente?.tipo === "vault" ? estado.fuente.lecturas[nombre] : undefined;
  if (!iso || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}/.test(iso)) return null;
  return `leído ${iso.slice(11, 19)} UTC`;
}

/** SPEC-0014 E12: si el broker aparte exige la firma de quien aprueba. `null` en modo integrado
 * (no hay un proceso aparte que verifique, E11) o si el broker no responde. */
export function fichaAprobacion(estado: EstadoBroker): FichaModo | null {
  if (estado.modo !== "aparte" || !estado.broker?.alcanzable) return null;
  const verificacion = leerVerificacion(estado.aprobacion);
  if (verificacion?.error) {
    return {
      texto: "Aprobadores inválidos",
      tono: "bloquear",
      detalle: `${verificacion.error}. El broker niega toda acción que siempre pide aprobación.`,
    };
  }
  if (verificacion?.verificada) {
    const cubre = verificacion.acciones_siempre;
    return {
      texto: "Aprobación verificada por el broker",
      tono: "permitir",
      detalle:
        `${plural(verificacion.aprobadores, "aprobador", "aprobadores")} con passkey · ` +
        (cubre.length ? `exige su firma en ${cubre.join(", ")}` : "ninguna acción siempre pide aprobación"),
    };
  }
  return {
    texto: "Aprobación sin firma",
    tono: "neutro",
    detalle:
      "Sin APROBADORES_CONFIG el broker confía en el boleto del proceso principal. Con ella, exige la passkey de quien aprueba (SPEC-0014).",
  };
}

/** SPEC-0014: esta acción pide la passkey de quien aprueba. */
export function pideFirma(estado: EstadoBroker, accion: Pick<AccionEstado, "id">): boolean {
  const verificacion = leerVerificacion(estado.aprobacion);
  return verificacion?.verificada === true && verificacion.acciones_siempre.includes(accion.id);
}

/** Lo que la pantalla de aprobación usa para avisar si una passkey no está en el broker. */
export function verificacionDe(estado: EstadoBroker | null): EstadoVerificacion | null {
  return estado ? leerVerificacion(estado.aprobacion) : null;
}

// ---------- Presentación ----------

export function tonoAccion(accion: AccionEstado): Tono {
  if (accion.bloqueada_por_egresos) return "bloquear";
  return accion.disponible ? "permitir" : "alerta";
}

/** Las cuatro cifras del broker. Nunca valores de secretos: solo cuántos están cargados. */
export function cifrasBroker(estado: EstadoBroker): Cifra[] {
  const disponibles = estado.acciones.filter((a) => a.disponible).length;
  const bloqueadas = estado.acciones.filter((a) => a.bloqueada_por_egresos).length;
  const cargados = estado.secretos.filter((s) => s.cargado).length;
  const faltan = estado.secretos.length - cargados;
  const sinToken = estado.agentes.filter((a) => !a.token_cargado).length;
  return [
    {
      id: "acciones",
      titulo: "Acciones disponibles",
      valor: disponibles,
      detalle: `de ${estado.acciones.length} configuradas`,
      tono: disponibles === estado.acciones.length ? "permitir" : "alerta",
    },
    {
      id: "secretos",
      titulo: "Secretos cargados",
      valor: cargados,
      detalle: faltan ? `faltan ${faltan}` : "todos presentes",
      tono: faltan ? "alerta" : "permitir",
    },
    {
      id: "agentes",
      titulo: "Agentes",
      valor: estado.agentes.length,
      detalle: sinToken ? `${plural(sinToken, "sin token", "sin token")}` : "todos con token",
      tono: sinToken ? "alerta" : "marca",
    },
    {
      id: "bloqueadas",
      titulo: "Bloqueadas por egresos",
      valor: bloqueadas,
      detalle: bloqueadas ? "host fuera de la allowlist" : "ninguna",
      tono: bloqueadas ? "bloquear" : "neutro",
    },
  ];
}
