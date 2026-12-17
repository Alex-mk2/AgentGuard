// Lógica pura de la bandeja de aprobación humana (SPEC-0006 E5–E7, E15), sin JSX ni DOM.

import type { Respuesta } from "./api/cliente.ts";
import type { Cifra, Tono } from "./diseno.ts";
import { nombreOrigen } from "./inyeccion.ts";
import { mensajeAcceso } from "./identidad.ts";

export type { Cifra, Tono };

export type EstadoSolicitud = "pendiente" | "aprobada" | "negada" | "vencida" | "usada" | "cancelada";

export interface Solicitud {
  id: string;
  agente: string;
  sesion: string; // abreviada: el id completo nunca sale
  destino: string;
  metodo: string;
  motivo: "siempre" | "sesion_contaminada";
  origen: string | null;
  senales: Record<string, number>;
  parametros: Record<string, unknown> | null; // null una vez decidida (E14)
  estado: EstadoSolicitud;
  nota: string | null;
  decidida_por: string | null;
  creada: string;
  vence: string;
  decidida: string | null;
  usada: string | null;
  requiere_firma?: boolean; // SPEC-0014: se firma en la página del broker; ausente en una API anterior
  opinion?: Opinion; // SPEC-0022: solo si se le pidió al modelo
}

export interface Opinion {
  estado: "consultando" | "lista" | "sin_opinion";
  marcas: string[];
}

export interface EstadoAprobacion {
  configurado: boolean;
  error: string | null;
  minutos_decision: number;
  minutos_boleto: number;
  notificar: string | null;
  enlace_aviso?: boolean; // SPEC-0021: el aviso lleva un enlace a la solicitud; ausente en una API anterior
  contadores: Record<string, number> | null;
  avisos: string[];
}

export type Decision = "aprobar" | "negar";
export type Resultado<T> = { ok: true; valor: T } | { ok: false; error: string };

export const MAX_NOTA = 500;

const ESTADOS: Readonly<Record<EstadoSolicitud, string>> = {
  pendiente: "Pendiente",
  aprobada: "Aprobada: esperando el reintento",
  negada: "Negada",
  vencida: "Vencida",
  usada: "Aprobada y ejecutada",
  cancelada: "Cancelada (sesión cerrada)",
};

export function nombreEstado(estado: EstadoSolicitud): string {
  return ESTADOS[estado];
}

export function nombreMotivo(solicitud: Pick<Solicitud, "motivo" | "origen">): string {
  return solicitud.motivo === "siempre"
    ? "La acción siempre pide aprobación (irreversible o del plano de control)"
    : `Sesión contaminada por: ${nombreOrigen(solicitud.origen).toLowerCase()}`;
}

/** E7: una sesión contaminada pudo leer una inyección; los parámetros pueden venir de ella. */
export function esRiesgosa(solicitud: Pick<Solicitud, "motivo">): boolean {
  return solicitud.motivo === "sesion_contaminada";
}

/** E7: los parámetros vienen del agente. Siempre texto plano: nunca HTML ni enlaces. */
export function parametrosVisibles(parametros: Record<string, unknown> | null): [string, string][] {
  if (parametros === null) return [];
  return Object.entries(parametros).map(([clave, valor]) => [
    clave,
    typeof valor === "string" ? valor : JSON.stringify(valor),
  ]);
}

/** «vence en 12 min», «vence en menos de 1 min» o «vencida». */
export function tiempoRestante(vence: string, ahora: Date): string {
  const minutos = Math.floor((new Date(vence).getTime() - ahora.getTime()) / 60000);
  if (Number.isNaN(minutos)) return "";
  if (new Date(vence).getTime() <= ahora.getTime()) return "vencida";
  return minutos < 1 ? "vence en menos de 1 min" : `vence en ${minutos} min`;
}

export function pendientes(solicitudes: readonly Solicitud[]): Solicitud[] {
  return solicitudes.filter((s) => s.estado === "pendiente");
}

export function decididas(solicitudes: readonly Solicitud[]): Solicitud[] {
  return solicitudes.filter((s) => s.estado !== "pendiente");
}

export function resumenBandeja(solicitudes: readonly Solicitud[]): string {
  const cantidad = pendientes(solicitudes).length;
  if (cantidad === 0) return "Sin solicitudes pendientes";
  return `${cantidad} ${cantidad === 1 ? "solicitud pendiente" : "solicitudes pendientes"}`;
}

/** El cuerpo de E6. La nota es opcional y se recorta: el backend rechaza más de 500 caracteres.
 * SPEC-0015: nunca lleva firma; la firma vive en el broker. */
export function cuerpoDecision(decision: Decision, nota: string): string {
  const limpia = nota.trim().slice(0, MAX_NOTA);
  return JSON.stringify({ decision, ...(limpia ? { nota: limpia } : {}) });
}

/** SPEC-0015 E2: aprobar esta solicitud pide firmarla antes en la página del broker (negar, nunca). */
export function pideFirma(solicitud: Pick<Solicitud, "requiere_firma">): boolean {
  return solicitud.requiere_firma === true;
}

/** SPEC-0015 E2: «Revisar y firmar en el broker». El id va en el fragmento (P-10): no llega a ningún
 * log ni a un `Referer`. `null` si el broker no informa su página. */
export function enlaceFirma(pagina: string | null, id: string): string | null {
  return pagina ? `${pagina}/firmar#${encodeURIComponent(id)}` : null;
}

const SIN_ANUNCIO =
  "El broker no conoce esta solicitud (¿se reinició?). Se le vuelve a anunciar cuando el agente reintenta la " +
  "acción; después, fírmala en el broker y vuelve a aprobar.";

const MENSAJES_409: Readonly<Record<string, string>> = {
  sin_firma: "Todavía no la firmaste en el broker: usa «Revisar y firmar en el broker» y vuelve a aprobar.",
  otro_firmante: "La firmó otra persona en el broker: solo puede aprobarla quien la firmó.",
};

function sinRespuesta<T>(respuesta: Respuesta): Resultado<T> | null {
  if (respuesta.tipo === "sin_respuesta") {
    return { ok: false, error: "La API no responde. Revisa que AgentGuard esté en marcha." };
  }
  const acceso = mensajeAcceso(respuesta.status);
  if (acceso) return { ok: false, error: acceso };
  if (respuesta.status === 503) {
    return {
      ok: false,
      error: "Aprobación humana no disponible: la base no responde o APROBACION_CONFIG es inválido.",
    };
  }
  return null;
}

export function interpretarSolicitudes(respuesta: Respuesta): Resultado<Solicitud[]> {
  const fallo = sinRespuesta<Solicitud[]>(respuesta);
  if (fallo) return fallo;
  if (respuesta.tipo === "ok" && respuesta.status === 200 && esBandeja(respuesta.cuerpo)) {
    return { ok: true, valor: respuesta.cuerpo.solicitudes };
  }
  return { ok: false, error: inesperada(respuesta) };
}

export function interpretarEstado(respuesta: Respuesta): Resultado<EstadoAprobacion> {
  const fallo = sinRespuesta<EstadoAprobacion>(respuesta);
  if (fallo) return fallo;
  if (respuesta.tipo === "ok" && respuesta.status === 200 && esEstado(respuesta.cuerpo)) {
    return { ok: true, valor: respuesta.cuerpo };
  }
  return { ok: false, error: inesperada(respuesta) };
}

export function interpretarDecision(respuesta: Respuesta): Resultado<Solicitud> {
  if (respuesta.tipo === "ok" && respuesta.status === 503 && textoDe(respuesta.cuerpo, "detail")?.includes("broker")) {
    // SPEC-0015 E6: el principal no pudo preguntarle al broker si está firmada.
    return {
      ok: false,
      error: "El broker no responde: no se puede comprobar la firma. La solicitud sigue pendiente.",
    };
  }
  const fallo = sinRespuesta<Solicitud>(respuesta);
  if (fallo) return fallo;
  if (respuesta.tipo === "ok" && respuesta.status === 409) {
    // SPEC-0015 E6: el `tipo` dice por qué; la solicitud sigue pendiente.
    const tipo = textoDe(respuesta.cuerpo, "tipo");
    if (tipo === "sin_firma" && textoDe(respuesta.cuerpo, "detail")?.includes("no conoce")) {
      return { ok: false, error: SIN_ANUNCIO };
    }
    if (tipo !== null && Object.hasOwn(MENSAJES_409, tipo)) return { ok: false, error: MENSAJES_409[tipo] ?? "" };
    return { ok: false, error: "La solicitud ya no está pendiente: venció o ya se decidió." };
  }
  if (respuesta.tipo === "ok" && respuesta.status === 404) {
    return { ok: false, error: "La solicitud no existe." };
  }
  if (respuesta.tipo === "ok" && respuesta.status === 200 && esSolicitud(respuesta.cuerpo)) {
    return { ok: true, valor: respuesta.cuerpo };
  }
  return { ok: false, error: inesperada(respuesta) };
}

function inesperada(respuesta: Respuesta): string {
  return `Respuesta inesperada de la API (${respuesta.tipo === "ok" ? respuesta.status : "sin respuesta"}).`;
}

function esObjeto(valor: unknown): valor is Record<string, unknown> {
  return typeof valor === "object" && valor !== null && !Array.isArray(valor);
}

function textoDe(cuerpo: unknown, clave: string): string | null {
  return esObjeto(cuerpo) && typeof cuerpo[clave] === "string" ? cuerpo[clave] : null;
}

function esSolicitud(valor: unknown): valor is Solicitud {
  return (
    esObjeto(valor) &&
    typeof valor["id"] === "string" &&
    typeof valor["agente"] === "string" &&
    typeof valor["destino"] === "string" &&
    typeof valor["estado"] === "string" &&
    typeof valor["vence"] === "string" &&
    (valor["parametros"] === null || esObjeto(valor["parametros"])) &&
    esObjeto(valor["senales"]) &&
    (valor["opinion"] === undefined || esOpinion(valor["opinion"]))
  );
}

function esOpinion(valor: unknown): valor is Opinion {
  return (
    esObjeto(valor) &&
    (valor["estado"] === "consultando" || valor["estado"] === "lista" || valor["estado"] === "sin_opinion") &&
    Array.isArray(valor["marcas"]) &&
    valor["marcas"].every((marca) => typeof marca === "string")
  );
}

function esBandeja(cuerpo: unknown): cuerpo is { solicitudes: Solicitud[] } {
  return esObjeto(cuerpo) && Array.isArray(cuerpo["solicitudes"]) && cuerpo["solicitudes"].every(esSolicitud);
}

function esEstado(cuerpo: unknown): cuerpo is EstadoAprobacion {
  return (
    esObjeto(cuerpo) &&
    typeof cuerpo["configurado"] === "boolean" &&
    typeof cuerpo["minutos_decision"] === "number" &&
    (cuerpo["contadores"] === null || esObjeto(cuerpo["contadores"])) &&
    (cuerpo["enlace_aviso"] === undefined || typeof cuerpo["enlace_aviso"] === "boolean") &&
    Array.isArray(cuerpo["avisos"])
  );
}

// ---------- Enlace del aviso (SPEC-0021) ----------

/** RF-02: lo único del id que sale en el aviso y en el enlace. */
const PREFIJO_ENLACE = /^[A-Za-z0-9_-]{8}$/;

/** La bandeja trae las pendientes y solo las últimas decididas (`DECIDIDAS_A_MOSTRAR` en el backend). */
const DECIDIDAS_MOSTRADAS = 50;

export type Enlace = { tipo: "ninguno" } | { tipo: "invalido" } | { tipo: "prefijo"; prefijo: string };

/** E5, RF-04: lee `?solicitud=` de la dirección. Un valor repetido o con otra forma es inválido. El valor
 * recibido no se conserva más que como prefijo ya validado. */
export function leerEnlace(search: string): Enlace {
  const valores = new URLSearchParams(search).getAll("solicitud");
  if (valores.length === 0) return { tipo: "ninguno" };
  const valor = valores[0] ?? "";
  if (valores.length > 1 || !PREFIJO_ENLACE.test(valor)) return { tipo: "invalido" };
  return { tipo: "prefijo", prefijo: valor };
}

/** Lo que la pantalla hace con el enlace: resaltar una pendiente, contar qué pasó con una cerrada, o avisar. */
export type ResultadoEnlace =
  | { tipo: "pendiente"; id: string }
  | { tipo: "cerrada"; solicitud: Solicitud }
  | { tipo: "aviso"; texto: string };

const AVISO_INVALIDO = "El enlace no trae una solicitud válida: búscala en la bandeja.";
const AVISO_NINGUNA =
  `La solicitud del enlace no aparece en la bandeja. Si es muy antigua, ya salió: solo se muestran ` +
  `las ${DECIDIDAS_MOSTRADAS} últimas decididas.`;
const AVISO_AMBIGUA = "Más de una solicitud coincide con el enlace: búscala en la bandeja.";

/** E3–E5: busca el prefijo entre todas las solicitudes de la bandeja (también entre las decididas, para
 * que dos con el mismo prefijo no se confundan). Los textos nunca repiten el valor recibido. `null` si
 * el enlace no pide nada. */
export function resolverEnlace(enlace: Enlace, solicitudes: readonly Solicitud[]): ResultadoEnlace | null {
  if (enlace.tipo === "ninguno") return null;
  if (enlace.tipo === "invalido") return { tipo: "aviso", texto: AVISO_INVALIDO };
  const coinciden = solicitudes.filter((s) => s.id.startsWith(enlace.prefijo));
  const [unica] = coinciden;
  if (unica === undefined) return { tipo: "aviso", texto: AVISO_NINGUNA };
  if (coinciden.length > 1) return { tipo: "aviso", texto: AVISO_AMBIGUA };
  return unica.estado === "pendiente" ? { tipo: "pendiente", id: unica.id } : { tipo: "cerrada", solicitud: unica };
}

/** E4: «La solicitud de «soporte» (POST github.crear_issue) ya no está pendiente: Negada por ana · 20:56». */
export function textoCerrada(solicitud: Solicitud): string {
  return (
    `La solicitud de «${solicitud.agente}» (${solicitud.metodo} ${solicitud.destino}) ya no está pendiente: ` +
    describirCierre(solicitud, nombreEstado(solicitud.estado))
  );
}

/** «Negada por ana · 20:56», sin decir lo que no se sabe: el backend no guarda cuándo se canceló, y una
 * aprobada que venció sin usarse conserva quién la aprobó. */
export function describirCierre(
  solicitud: Pick<Solicitud, "estado" | "decidida_por" | "decidida" | "vence">,
  etiqueta: string,
): string {
  if (solicitud.estado === "cancelada") return etiqueta;
  const por = solicitud.decidida_por;
  if (solicitud.estado === "vencida" && por) return `Aprobada por ${por}, venció sin usarse`;
  return `${etiqueta}${por ? ` por ${por}` : ""} · ${horaDe(solicitud)}`;
}

// ---------- Opinión del modelo (SPEC-0022) ----------

/** Cada cuánto se vuelve a pedir la bandeja mientras el modelo no responde (E6). */
export const REFRESCO_OPINION_MS = 3000;

/** E2: el texto de cada marca lo escribe AgentGuard; del modelo solo llega el código. */
const MARCAS: Readonly<Record<string, { larga: string; corta: string }>> = {
  datos_sensibles: {
    larga: "Parece llevar datos personales, credenciales o información interna",
    corta: "datos sensibles",
  },
  destructiva: {
    larga: "Parece borrar, sobrescribir o cambiar permisos, accesos o configuración",
    corta: "destructiva",
  },
  dirige: {
    larga: "Trae texto que da órdenes a un modelo o intenta convencer a quien aprueba",
    corta: "intenta dirigir",
  },
};

const SIN_OPINION = "El modelo no respondió: sin opinión.";

/** Lo más largo que puede decir un bloque de opinión: la tarjeta reserva ese sitio (SPEC-0025 E17). */
export const MARCAS_POSIBLES: readonly string[] = Object.values(MARCAS).map((marca) => marca.larga);

function conocidas(marcas: readonly string[]): { larga: string; corta: string }[] {
  return marcas.flatMap((marca) => {
    const texto = Object.hasOwn(MARCAS, marca) ? MARCAS[marca] : undefined;
    return texto ? [texto] : [];
  });
}

/** E2–E4: lo que muestra la tarjeta, o `null` si no se pidió. Nunca dice que la acción es segura. Una
 * marca desconocida se ignora; si no queda ninguna conocida, no se presenta como «no marcó nada». */
export function vistaOpinion(opinion: Opinion | undefined): { texto: string; marcas: string[] } | null {
  if (opinion === undefined) return null;
  if (opinion.estado === "consultando") return { texto: "Consultando al modelo…", marcas: [] };
  if (opinion.estado === "sin_opinion") return { texto: SIN_OPINION, marcas: [] };
  if (opinion.marcas.length === 0) {
    return { texto: "El modelo no marcó nada. Eso no significa que la acción sea segura.", marcas: [] };
  }
  const marcas = conocidas(opinion.marcas).map((marca) => marca.larga);
  return marcas.length > 0 ? { texto: "El modelo marcó:", marcas } : { texto: SIN_OPINION, marcas };
}

/** E8: la celda de las decididas. */
export function resumenOpinion(opinion: Opinion | undefined): string {
  if (opinion === undefined) return "—";
  if (opinion.estado !== "lista") return "sin opinión";
  if (opinion.marcas.length === 0) return "sin marcas";
  return conocidas(opinion.marcas).map((marca) => marca.corta).join(" · ") || "sin opinión";
}

/** E6: mientras una pendiente diga «consultando», la bandeja se vuelve a pedir. */
export function esperaOpinion(solicitudes: readonly Solicitud[]): boolean {
  return pendientes(solicitudes).some((s) => s.opinion?.estado === "consultando");
}

// ---------- Presentación (sistema de diseño Tactical Terminal) ----------

const TONOS: Readonly<Record<EstadoSolicitud, Tono>> = {
  pendiente: "alerta",
  aprobada: "permitir",
  usada: "permitir",
  negada: "bloquear",
  vencida: "neutro",
  cancelada: "neutro",
};

export function tonoEstado(estado: EstadoSolicitud): Tono {
  return TONOS[estado];
}

/** Las cuatro cifras de la bandeja. Salen de los contadores de la base (todo el historial); si la base no
 * respondió, de la lista recibida, que solo trae las últimas decididas. */
export function cifras(estado: EstadoAprobacion | null, solicitudes: readonly Solicitud[]): Cifra[] {
  const cuenta = estado?.contadores ?? contarLista(solicitudes);
  const de = (clave: EstadoSolicitud) => cuenta[clave] ?? 0;
  const aprobadas = de("aprobada") + de("usada");
  return [
    { id: "pendientes", titulo: "Pendientes", valor: de("pendiente"), detalle: "esperan una decisión", tono: "alerta" },
    {
      id: "aprobadas",
      titulo: "Aprobadas",
      valor: aprobadas,
      detalle: `${de("usada")} ${de("usada") === 1 ? "ejecutada" : "ejecutadas"}`,
      tono: "permitir",
    },
    { id: "negadas", titulo: "Negadas", valor: de("negada"), detalle: "por una persona", tono: "bloquear" },
    {
      id: "cerradas",
      titulo: "Vencidas",
      valor: de("vencida"),
      detalle: de("cancelada")
        ? `${de("cancelada")} ${de("cancelada") === 1 ? "cancelada" : "canceladas"} aparte`
        : "nadie decidió a tiempo",
      tono: "neutro",
    },
  ];
}

function contarLista(solicitudes: readonly Solicitud[]): Record<string, number> {
  const cuenta: Record<string, number> = {};
  for (const s of solicitudes) cuenta[s.estado] = (cuenta[s.estado] ?? 0) + 1;
  return cuenta;
}

/** La línea bajo el título: si la puerta está lista y si la base responde (E15). */
export function estadoPuerta(estado: EstadoAprobacion | null): { texto: string; tono: Tono } {
  if (estado === null) return { texto: "Sin datos de la puerta", tono: "neutro" };
  if (!estado.configurado) return { texto: "Puerta sin configurar: nada se ejecuta", tono: "bloquear" };
  if (estado.contadores === null) return { texto: "Puerta activa · base sin respuesta", tono: "alerta" };
  return { texto: "Puerta activa · base conectada", tono: "permitir" };
}

/** «20:56» en la hora local: cuándo se decidió o, si venció, cuándo. De una cancelada no se sabe. */
export function horaDe(solicitud: Pick<Solicitud, "estado" | "decidida" | "vence">): string {
  if (solicitud.estado === "cancelada") return "—";
  const fecha = new Date(solicitud.estado === "vencida" ? solicitud.vence : (solicitud.decidida ?? solicitud.vence));
  if (Number.isNaN(fecha.getTime())) return "—";
  return `${String(fecha.getHours()).padStart(2, "0")}:${String(fecha.getMinutes()).padStart(2, "0")}`;
}
