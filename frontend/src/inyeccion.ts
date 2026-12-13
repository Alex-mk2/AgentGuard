// Lógica pura de la pantalla de contención de prompt injection (SPEC-0005 E12, E13), sin JSX ni DOM.

import type { Respuesta } from "./api/cliente.ts";
import type { Cifra, Tono } from "./diseno.ts";
import { plural } from "./diseno.ts";
import { mensajeAcceso, puedeDecidir } from "./identidad.ts";
import type { Persona } from "./identidad.ts";

export interface ReglaInyeccion {
  id: string;
  modo: "marcar" | "bloquear" | "observar";
  detecciones: number;
}

export interface SesionEstado {
  id: string; // abreviado: el id completo es una capacidad del runtime y nunca sale
  agente: string;
  implicita: boolean;
  acotada: boolean;
  contaminada: boolean;
  origen: string | null;
  desde: string | null;
}

/** SPEC-0013 E13: la segunda opinión del modelo local. */
export interface EstadoOpinion {
  activa: boolean;
  modelo: string | null;
  error: string | null;
  triada: boolean;
  inyeccion: boolean;
  consultas: number;
  respondidas: number;
  sin_opinion: { caido: number; tiempo: number; invalida: number };
  sumo: number;
  /** SPEC-0018 E12: respuestas sin consultar al modelo, y lo que espera en segundo plano. */
  cache: number;
  fondo: { pendientes: number; descartadas: number };
}

export interface EstadoInyeccion {
  configurado: boolean;
  error: string | null;
  reglas: ReglaInyeccion[];
  marcadores: number;
  ttl_minutos: number;
  origenes_confiables: Record<string, string[]>;
  sesiones: SesionEstado[];
  contadores: Record<string, number>;
  avisos: string[];
  segunda_opinion?: EstadoOpinion;
}

export type ResultadoInyeccion = { ok: true; estado: EstadoInyeccion } | { ok: false; error: string };

export const NOMBRES_REGLAS: Readonly<Record<string, string>> = {
  "iny.invisible": "Caracteres invisibles",
  "iny.rol": "Marcas de rol o plantilla",
  "iny.instruccion": "Frases de secuestro",
  "iny.herramienta": "Llamada a herramienta imitada",
  "iny.exfil_markdown": "Imagen hacia una URL con datos",
  "iny.oculto": "Texto oculto en HTML",
  "iny.marcador": "Marcador propio",
  "iny.modelo": "Segunda opinión del modelo",
};

export const NOMBRES_ORIGENES: Readonly<Record<string, string>> = {
  web: "Web",
  correo: "Correo",
  documento: "Documento",
  memoria: "Memoria",
  agente: "Otro agente",
  herramienta: "Respuesta de una acción",
};

const MODOS: Readonly<Record<ReglaInyeccion["modo"], string>> = {
  marcar: "Marca y entrega",
  bloquear: "Bloquea el contenido",
  observar: "Solo auditoría",
};

export function nombreRegla(id: string): string {
  return NOMBRES_REGLAS[id] ?? id;
}

export function nombreOrigen(id: string | null): string {
  return id === null ? "—" : (NOMBRES_ORIGENES[id] ?? id);
}

export function nombreModo(modo: ReglaInyeccion["modo"]): string {
  return MODOS[modo];
}

export function interpretarInyeccion(respuesta: Respuesta): ResultadoInyeccion {
  if (respuesta.tipo === "sin_respuesta") {
    return { ok: false, error: "La API no responde. Revisa que AgentGuard esté en marcha." };
  }
  const acceso = mensajeAcceso(respuesta.status);
  if (acceso) return { ok: false, error: acceso };
  if (respuesta.status === 200 && esEstado(respuesta.cuerpo)) return { ok: true, estado: respuesta.cuerpo };
  return { ok: false, error: `Respuesta inesperada de la API (${respuesta.status}).` };
}

function esEstado(cuerpo: unknown): cuerpo is EstadoInyeccion {
  return (
    typeof cuerpo === "object" &&
    cuerpo !== null &&
    "configurado" in cuerpo &&
    typeof cuerpo.configurado === "boolean" &&
    "reglas" in cuerpo &&
    Array.isArray(cuerpo.reglas) &&
    "sesiones" in cuerpo &&
    Array.isArray(cuerpo.sesiones) &&
    "contadores" in cuerpo &&
    typeof cuerpo.contadores === "object" &&
    "origenes_confiables" in cuerpo &&
    typeof cuerpo.origenes_confiables === "object" &&
    "avisos" in cuerpo &&
    Array.isArray(cuerpo.avisos)
  );
}

/** Resumen de una línea: cuántas sesiones hay y cuántas quedaron contenidas. */
export function resumenInyeccion(estado: EstadoInyeccion): string {
  const activas = estado.contadores["sesiones_activas"] ?? estado.sesiones.length;
  const contaminadas = estado.contadores["sesiones_contaminadas"] ?? 0;
  const bloqueos = totalBloqueos(estado);
  return `${activas} ${activas === 1 ? "sesión activa" : "sesiones activas"} · ${contaminadas} ${
    contaminadas === 1 ? "contaminada" : "contaminadas"
  } · ${bloqueos} ${bloqueos === 1 ? "acción contenida" : "acciones contenidas"} desde el arranque`;
}

export function totalBloqueos(estado: EstadoInyeccion): number {
  return (
    (estado.contadores["bloqueos_sesion_contaminada"] ?? 0) +
    (estado.contadores["bloqueos_fuera_de_sesion"] ?? 0) +
    (estado.contadores["bloqueos_contenido"] ?? 0)
  );
}

/** Las contaminadas primero y, dentro de cada grupo, por agente. */
export function sesionesOrdenadas(sesiones: readonly SesionEstado[]): SesionEstado[] {
  return [...sesiones].sort(
    (a, b) => Number(b.contaminada) - Number(a.contaminada) || a.agente.localeCompare(b.agente),
  );
}

// ---------- Cerrar una sesión (SPEC-0017 E9) ----------

/**
 * Solo las implícitas, solo un aprobador. Las explícitas y las de MCP las cierra su runtime: el id
 * completo es una capacidad que el dashboard nunca ve, y el estado solo trae la forma abreviada.
 * El backend igual responde 403 a quien no puede.
 */
export function puedeCerrar(persona: Persona, sesion: SesionEstado): boolean {
  return puedeDecidir(persona) && sesion.implicita;
}

/** La ruta de `DELETE`. El id de una implícita es `implicita:<agente>`, no un secreto. */
export function rutaCierre(sesion: SesionEstado): string {
  return `/inyeccion/sesiones/${encodeURIComponent(sesion.id)}`;
}

/** Lo que se le dice a la persona antes de confirmar: qué se pierde y qué no. */
export function textoConfirmacion(sesion: SesionEstado): string {
  const marca = sesion.contaminada
    ? `Hoy está contaminada (${nombreOrigen(sesion.origen).toLowerCase()}): al cerrarla, la siguiente petición de ${sesion.agente} empieza limpia y recupera las acciones con efecto. `
    : "";
  return `${marca}Se cancelan sus solicitudes de aprobación pendientes. ¿Cerrar la sesión implícita de ${sesion.agente}?`;
}

export type ResultadoCierre = { ok: true } | { ok: false; error: string };

export function interpretarCierre(respuesta: Respuesta): ResultadoCierre {
  if (respuesta.tipo === "sin_respuesta") {
    return { ok: false, error: "La API no responde. Revisa que AgentGuard esté en marcha." };
  }
  const acceso = mensajeAcceso(respuesta.status);
  if (acceso) return { ok: false, error: acceso };
  switch (respuesta.status) {
    case 204:
      return { ok: true };
    case 404:
      return { ok: false, error: "La sesión ya no estaba activa: venció o la cerró otra persona." };
    case 503:
      return { ok: false, error: "La base no responde: la sesión sigue como estaba. Reintenta en un momento." };
    default:
      return { ok: false, error: `Respuesta inesperada de la API (${respuesta.status}).` };
  }
}

// ---------- Presentación ----------

const TONO_MODO: Readonly<Record<ReglaInyeccion["modo"], Tono>> = {
  bloquear: "bloquear",
  marcar: "alerta",
  observar: "neutro",
};

export function tonoModo(modo: ReglaInyeccion["modo"]): Tono {
  return TONO_MODO[modo];
}

export function cifrasInyeccion(estado: EstadoInyeccion): Cifra[] {
  const activas = estado.contadores["sesiones_activas"] ?? estado.sesiones.length;
  const contaminadas = estado.contadores["sesiones_contaminadas"] ?? estado.sesiones.filter((s) => s.contaminada).length;
  const detecciones = estado.reglas.reduce((total, regla) => total + regla.detecciones, 0);
  const contenidas = totalBloqueos(estado);
  return [
    { id: "sesiones", titulo: "Sesiones activas", valor: activas, detalle: `cierran tras ${estado.ttl_minutos} min sin uso`, tono: "marca" },
    {
      id: "contaminadas",
      titulo: "Contaminadas",
      valor: contaminadas,
      detalle: "solo lectura",
      tono: contaminadas ? "alerta" : "neutro",
    },
    {
      id: "detecciones",
      titulo: "Detecciones",
      valor: detecciones,
      detalle: plural(estado.reglas.length, "regla activa", "reglas activas"),
      tono: detecciones ? "alerta" : "neutro",
    },
    {
      id: "contenidas",
      titulo: "Acciones contenidas",
      valor: contenidas,
      detalle: "desde el arranque",
      tono: contenidas ? "bloquear" : "neutro",
    },
  ];
}

// ---------- Segunda opinión (SPEC-0013 E13) ----------

/** Una línea con lo que hizo el modelo, o por qué está apagado. */
export function describirSegundaOpinion(opinion: EstadoOpinion | undefined): string {
  if (!opinion || (!opinion.activa && !opinion.error)) {
    return "Apagada: solo deciden las reglas. Se enciende con SEGUNDA_OPINION_CONFIG.";
  }
  if (!opinion.activa) return `Apagada por una configuración inválida: ${opinion.error}`;
  const usos = [opinion.inyeccion && "inspección", opinion.triada && "Tríada"].filter(Boolean).join(" y ");
  const sin = opinion.sin_opinion.caido + opinion.sin_opinion.tiempo + opinion.sin_opinion.invalida;
  return (
    `Activa con «${opinion.modelo}» en ${usos || "ningún uso"}: ${plural(opinion.consultas, "consulta", "consultas")}, ` +
    `${opinion.respondidas} ${opinion.respondidas === 1 ? "respondida" : "respondidas"}, ${sin} sin opinión ` +
    `(${opinion.sin_opinion.caido} caído, ${opinion.sin_opinion.tiempo} por tiempo, ${opinion.sin_opinion.invalida} inválidas); ` +
    `sumó ${plural(opinion.sumo, "vez", "veces")}. ` +
    `Desde la caché: ${opinion.cache}. En segundo plano: ${plural(opinion.fondo.pendientes, "pendiente", "pendientes")}, ` +
    `${plural(opinion.fondo.descartadas, "descartada", "descartadas")}.`
  );
}

export function tonoSegundaOpinion(opinion: EstadoOpinion | undefined): Tono {
  if (opinion?.error) return "bloquear";
  return opinion?.activa ? "permitir" : "neutro";
}
