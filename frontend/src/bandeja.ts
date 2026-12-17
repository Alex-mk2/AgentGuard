// La bandeja que se actualiza sola (SPEC-0025), sin JSX ni DOM. La regla que manda: una
// actualización automática nunca pone el botón de otra solicitud donde estaba el que se iba a
// pulsar. Por eso las tarjetas no se quitan, no se reordenan ni cambian de tamaño solas.

import {
  describirCierre,
  esperaOpinion,
  pendientes,
  REFRESCO_OPINION_MS,
  textoCerrada,
  vistaOpinion,
} from "./aprobacion.ts";
import type { EstadoSolicitud, ResultadoEnlace, Solicitud } from "./aprobacion.ts";

/** E1: menos de 5 s, contando lo que tarda la respuesta. */
export const REFRESCO_BANDEJA_MS = 4000;
/** E16: lo que tardan en activarse los botones de una tarjeta que llegó sola. */
export const ACTIVAR_BOTONES_MS = 1000;

export interface Tarjeta {
  solicitud: Solicitud; // cerrada: conserva lo que mostraba, con el estado nuevo
  ausente: boolean; // ya no viene en la respuesta
  recien: boolean; // llegó por una actualización automática (E16)
}

export function abierta(tarjeta: Tarjeta): boolean {
  return !tarjeta.ausente && tarjeta.solicitud.estado === "pendiente";
}

/** Al entrar a la pantalla y al pulsar «Actualizar»: solo las pendientes. */
export function tarjetasDe(solicitudes: readonly Solicitud[]): Tarjeta[] {
  return pendientes(solicitudes).map((solicitud) => ({ solicitud, ausente: false, recien: false }));
}

/** E6, E7: cada tarjeta conserva su lugar; las nuevas van al final. */
export function fusionar(tarjetas: readonly Tarjeta[], recibidas: readonly Solicitud[]): Tarjeta[] {
  const porId = new Map(recibidas.map((solicitud) => [solicitud.id, solicitud]));
  const actuales = tarjetas.map((tarjeta) => alDia(tarjeta, porId.get(tarjeta.solicitud.id)));
  const conTarjeta = new Set(tarjetas.map((tarjeta) => tarjeta.solicitud.id));
  const nuevas = pendientes(recibidas)
    .filter((solicitud) => !conTarjeta.has(solicitud.id))
    .map((solicitud) => ({ solicitud, ausente: false, recien: true }));
  return [...actuales, ...nuevas];
}

function alDia(tarjeta: Tarjeta, recibida: Solicitud | undefined): Tarjeta {
  if (!abierta(tarjeta)) return conOpinion(tarjeta, recibida);
  if (recibida === undefined) return { ...tarjeta, ausente: true };
  if (recibida.estado === "pendiente") return { ...tarjeta, solicitud: recibida };
  // La API borra parámetros y señales al decidir (SPEC-0006 E14): la tarjeta se encogería.
  const { estado, decidida, decidida_por } = recibida;
  return conOpinion({ ...tarjeta, solicitud: { ...tarjeta.solicitud, estado, decidida, decidida_por } }, recibida);
}

/** La opinión puede llegar con la tarjeta ya cerrada: su sitio está reservado (E17). */
function conOpinion(tarjeta: Tarjeta, recibida: Solicitud | undefined): Tarjeta {
  if (tarjeta.solicitud.opinion?.estado !== "consultando" || recibida?.opinion === undefined) return tarjeta;
  return { ...tarjeta, solicitud: { ...tarjeta.solicitud, opinion: recibida.opinion } };
}

/** Lo que dice el bloque de opinión. Una tarjeta cerrada no se queda «consultando». */
export function opinionDeTarjeta(tarjeta: Tarjeta): ReturnType<typeof vistaOpinion> {
  const { opinion } = tarjeta.solicitud;
  if (!abierta(tarjeta) && opinion?.estado === "consultando") {
    return { texto: "Se cerró antes de que respondiera el modelo.", marcas: [] };
  }
  return vistaOpinion(opinion);
}

/** E8: la que la persona acaba de decidir. */
export function quitar(tarjetas: readonly Tarjeta[], id: string): Tarjeta[] {
  return tarjetas.filter((tarjeta) => tarjeta.solicitud.id !== id);
}

const CIERRES: Readonly<Record<Exclude<EstadoSolicitud, "pendiente">, string>> = {
  aprobada: "Aprobada",
  usada: "Aprobada",
  negada: "Negada",
  vencida: "Vencida",
  cancelada: "Cancelada (sesión cerrada)",
};

/** E7: ocupa el lugar de «vence en N min», en la misma línea. */
export function textoCierre(tarjeta: Tarjeta): string {
  const { solicitud } = tarjeta;
  if (solicitud.estado === "pendiente") return "Ya no aparece en la bandeja";
  return describirCierre(solicitud, CIERRES[solicitud.estado]);
}

/** E9: la hora de los últimos datos buenos. */
export function textoDesactualizada(desde: Date): string {
  const hora = `${String(desde.getHours()).padStart(2, "0")}:${String(desde.getMinutes()).padStart(2, "0")}`;
  return `Puede estar desactualizada desde las ${hora}`;
}

/** D-1: un solo temporizador; mientras el modelo no responde, el ritmo de SPEC-0022. */
export function intervaloRefresco(solicitudes: readonly Solicitud[] | null): number {
  return solicitudes !== null && esperaOpinion(solicitudes) ? REFRESCO_OPINION_MS : REFRESCO_BANDEJA_MS;
}

/** RF-03: la solicitud del aviso sigue resaltada aunque se cierre. */
export function idDelEnlace(resultado: ResultadoEnlace | null): string | null {
  if (resultado?.tipo === "pendiente") return resultado.id;
  return resultado?.tipo === "cerrada" ? resultado.solicitud.id : null;
}

/** D-5: un aviso nuevo encima movería los botones; si hay tarjeta, ella ya dice qué pasó. */
export function avisoDeEnlace(resultado: ResultadoEnlace | null, tarjetas: readonly Tarjeta[]): string | null {
  if (resultado === null || resultado.tipo === "pendiente") return null;
  if (resultado.tipo === "aviso") return resultado.texto;
  return tarjetas.some((t) => t.solicitud.id === resultado.solicitud.id) ? null : textoCerrada(resultado.solicitud);
}
