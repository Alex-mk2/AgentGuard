// Lógica pura del historial de auditoría (SPEC-0023 E5–E7, RF-07), sin JSX ni DOM.
// Todo lo que viene de un agente (destino, detalle…) se muestra como texto plano.

import type { Respuesta } from "./api/cliente.ts";
import type { Tono } from "./diseno.ts";
import { mensajeAcceso } from "./identidad.ts";

export interface EventoHistorial {
  id: number;
  cuando: string; // en una fila agrupada, la última vez
  desde: string | null; // y la primera
  veces: number;
  parte: string;
  resultado: string;
  agente: string | null;
  destino: string | null;
  sesion: string | null;
  solicitud: string | null;
  persona: string | null;
  detalle: Record<string, unknown>;
}

export interface Pagina {
  eventos: EventoHistorial[];
  siguiente: number | null;
}

export interface Horas {
  horas: string[];
  veces: number;
}

export interface EstadoHistorial {
  guardando: boolean;
  no_guardados: number;
  retencion_dias: number;
}

/** Los filtros tal como los escribe la persona; `desde` y `hasta` vienen de `datetime-local`. */
export interface Filtros {
  agente: string;
  parte: string;
  resultado: string;
  desde: string;
  hasta: string;
  solicitud: string;
  sesion: string;
}

export type Resultado<T> = { ok: true; valor: T } | { ok: false; error: string };

export const SIN_FILTROS: Filtros = {
  agente: "",
  parte: "",
  resultado: "",
  desde: "",
  hasta: "",
  solicitud: "",
  sesion: "",
};

const PARTES: Readonly<Record<string, string>> = {
  secretos: "Secretos",
  egresos: "Egresos",
  inyeccion: "Inyección",
  aprobacion: "Aprobación",
  mcp: "MCP",
  identidad: "Ingresos",
  cuentas: "Cuentas",
};

export const OPCIONES_PARTE: readonly [string, string][] = Object.entries(PARTES);

export function nombreParte(parte: string): string {
  return Object.hasOwn(PARTES, parte) ? PARTES[parte]! : parte;
}

/** Solo lo que se negó o falló llama la atención; lo demás va en neutro. */
export function tonoResultado(resultado: string): Tono {
  if (/^(403|409|429)|negada|fallido|bloqueado|destino-alterado|dlp/.test(resultado)) return "bloquear";
  if (/^(5\d\d|422|404|424)|error|contaminada|pendiente/.test(resultado)) return "alerta";
  return "neutro";
}

/** La ruta de la consulta. Un filtro vacío o una fecha que no se entiende no se manda. */
export function rutaEventos(filtros: Filtros, antes: number | null = null): string {
  const consulta = new URLSearchParams();
  for (const [clave, valor] of Object.entries(filtros)) {
    const texto = valor.trim();
    if (texto === "") continue;
    if (clave === "desde" || clave === "hasta") {
      const momento = new Date(texto); // hora local de la persona
      if (!Number.isNaN(momento.getTime())) consulta.set(clave, momento.toISOString());
    } else {
      consulta.set(clave, texto);
    }
  }
  if (antes !== null) consulta.set("antes", String(antes));
  const cola = consulta.toString();
  return `/auditoria/eventos${cola ? `?${cola}` : ""}`;
}

export function hayFiltros(filtros: Filtros): boolean {
  return Object.values(filtros).some((valor) => valor.trim() !== "");
}

export function fechaHora(iso: string): string {
  const momento = new Date(iso);
  if (Number.isNaN(momento.getTime())) return iso;
  return momento.toLocaleString("es", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  });
}

/** Con milisegundos: son las horas de cada repetición. */
export function horaExacta(iso: string): string {
  const momento = new Date(iso);
  if (Number.isNaN(momento.getTime())) return iso;
  const dos = (n: number) => String(n).padStart(2, "0");
  const ms = String(momento.getMilliseconds()).padStart(3, "0");
  return `${dos(momento.getHours())}:${dos(momento.getMinutes())}:${dos(momento.getSeconds())}.${ms}`;
}

export function cuandoFue(evento: Pick<EventoHistorial, "cuando" | "desde">): string {
  return evento.desde === null || evento.desde === evento.cuando
    ? fechaHora(evento.cuando)
    : `${fechaHora(evento.desde)} a ${fechaHora(evento.cuando)}`;
}

/** Si se guardaron menos horas que repeticiones (RF-06), se dice. */
export function resumenHoras(horas: Horas): string {
  return horas.horas.length < horas.veces
    ? `Se guardaron ${horas.horas.length} de ${horas.veces} horas; la primera y la última están en la fila.`
    : `${horas.veces} horas`;
}

export function detalleVisible(detalle: Record<string, unknown>): [string, string][] {
  return Object.entries(detalle).map(([clave, valor]) => [
    clave,
    typeof valor === "string" ? valor : JSON.stringify(valor),
  ]);
}

export function textoGuardado(estado: EstadoHistorial): { tono: Tono; texto: string } {
  const perdidos = estado.no_guardados;
  const cola = perdidos > 0 ? ` · ${perdidos} sin guardar desde el arranque (están en el log)` : "";
  return estado.guardando
    ? { tono: perdidos > 0 ? "alerta" : "permitir", texto: `Guardando · se conservan ${estado.retencion_dias} días${cola}` }
    : { tono: "bloquear", texto: `No se está guardando: la base no responde${cola}` };
}

export function interpretarEventos(respuesta: Respuesta): Resultado<Pagina> {
  return interpretar(respuesta, esPagina);
}

export function interpretarHoras(respuesta: Respuesta): Resultado<Horas> {
  return interpretar(
    respuesta,
    (c): c is Horas => esObjeto(c) && Array.isArray(c.horas) && typeof c.veces === "number",
  );
}

export function interpretarEstadoHistorial(respuesta: Respuesta): Resultado<EstadoHistorial> {
  return interpretar(
    respuesta,
    (c): c is EstadoHistorial =>
      esObjeto(c) && typeof c.guardando === "boolean" && typeof c.no_guardados === "number",
  );
}

function interpretar<T>(respuesta: Respuesta, valido: (cuerpo: unknown) => cuerpo is T): Resultado<T> {
  if (respuesta.tipo === "sin_respuesta") return { ok: false, error: "La API no responde." };
  if (respuesta.status === 200 && valido(respuesta.cuerpo)) return { ok: true, valor: respuesta.cuerpo };
  if (respuesta.status === 503) return { ok: false, error: "La base no responde: el historial no se puede leer." };
  return { ok: false, error: mensajeAcceso(respuesta.status) ?? `Respuesta inesperada (${respuesta.status}).` };
}

function esObjeto(valor: unknown): valor is Record<string, unknown> {
  return typeof valor === "object" && valor !== null && !Array.isArray(valor);
}

function esPagina(cuerpo: unknown): cuerpo is Pagina {
  return (
    esObjeto(cuerpo) &&
    Array.isArray(cuerpo.eventos) &&
    cuerpo.eventos.every(
      (e) => esObjeto(e) && typeof e.id === "number" && typeof e.cuando === "string" && esObjeto(e.detalle),
    ) &&
    (cuerpo.siguiente === null || typeof cuerpo.siguiente === "number")
  );
}
