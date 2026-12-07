// Lógica pura de la firma de quien aprueba (SPEC-0014 E5, E7, E8), sin JSX ni llamadas al navegador.
//
// Los componentes llaman a `navigator.credentials` y pasan aquí lo que devuelve: así todo lo que
// decide (opciones, conversión, mensajes) se prueba con `node --test`. Ningún mensaje muestra
// detalles de la firma (E8).

import type { Respuesta } from "./api/cliente.ts";
import type { Resultado } from "./aprobacion.ts";
import { mensajeAcceso } from "./identidad.ts";

/** Lo que pide la passkey; el navegador elige el primero que su autenticador sabe hacer. */
export const ALGORITMOS_PREFERIDOS: readonly number[] = [-7, -8, -257];
const NOMBRES_ALGORITMO: Readonly<Record<number, string>> = { [-7]: "ES256", [-8]: "EdDSA", [-257]: "RS256" };
const TIMEOUT_MS = 120_000;
export const MAX_NOMBRE = 40;

// ---------- base64url ----------

export function aB64url(bytes: ArrayBuffer | Uint8Array): string {
  return aBase64(bytes).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
}

/** base64 estándar con relleno: la clave pública va así en `APROBADORES_CONFIG`. */
export function aBase64(bytes: ArrayBuffer | Uint8Array): string {
  const datos = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let binario = "";
  for (const byte of datos) binario += String.fromCharCode(byte);
  return btoa(binario);
}

/** Lanza `Error` si el texto no es base64url. */
export function deB64url(texto: string): Uint8Array<ArrayBuffer> {
  if (!/^[A-Za-z0-9_-]*$/.test(texto) || texto.length % 4 === 1) throw new Error("base64url inválido");
  const binario = atob(texto.replaceAll("-", "+").replaceAll("_", "/").padEnd(Math.ceil(texto.length / 4) * 4, "="));
  const bytes = new Uint8Array(binario.length);
  for (let i = 0; i < binario.length; i++) bytes[i] = binario.charCodeAt(i);
  return bytes;
}

// ---------- Lo que entrega la API ----------

export interface DesafioRegistro {
  desafio: string;
  usuario_id: string;
  usuario: string;
  nombre: string;
  rp_id: string;
  algoritmos: number[];
  excluir: string[];
}

export interface DesafioFirma {
  desafio: string;
  vence: string;
  rp_id: string;
  credenciales: string[]; // las passkeys de esta persona que el broker conoce
}

export interface Passkey {
  id: string;
  nombre: string;
  algoritmo: number;
  creada: string;
  bloque: Record<string, unknown>; // la entrada para `aprobadores` en APROBADORES_CONFIG
}

/** Lo que va en `firma` al decidir (contrato de la decisión, sin `solicitud`). */
export interface FirmaDecision {
  credencial: string;
  autenticador: string;
  cliente: string;
  firma: string;
  vence: string;
}

/** SPEC-0014 E12: el bloque `aprobacion` del informe del broker. Nunca claves. */
export interface EstadoVerificacion {
  verificada: boolean;
  error: string | null;
  rp_id: string | null;
  origenes: string[];
  aprobadores: number;
  credenciales: string[];
  acciones_siempre: string[];
}

// ---------- Opciones para el navegador ----------

export function opcionesRegistro(d: DesafioRegistro): PublicKeyCredentialCreationOptions {
  const ofrecidos = new Set(d.algoritmos);
  return {
    challenge: deB64url(d.desafio),
    rp: { id: d.rp_id, name: "AgentGuard" },
    user: { id: deB64url(d.usuario_id), name: d.usuario, displayName: d.nombre },
    pubKeyCredParams: ALGORITMOS_PREFERIDOS.filter((alg) => ofrecidos.has(alg)).map((alg) => ({
      type: "public-key",
      alg,
    })),
    excludeCredentials: d.excluir.map((id) => ({ type: "public-key", id: deB64url(id) })),
    authenticatorSelection: { userVerification: "required", residentKey: "preferred" },
    attestation: "none",
    timeout: TIMEOUT_MS,
  };
}

export function opcionesFirma(d: DesafioFirma): PublicKeyCredentialRequestOptions {
  return {
    challenge: deB64url(d.desafio),
    rpId: d.rp_id,
    allowCredentials: d.credenciales.map((id) => ({ type: "public-key", id: deB64url(id) })),
    userVerification: "required",
    timeout: TIMEOUT_MS,
  };
}

// ---------- Lo que devuelve el navegador ----------

/** De `navigator.credentials.create`: `rawId` y lo que da su `AuthenticatorAttestationResponse`. */
export interface Creada {
  rawId: ArrayBuffer;
  clientDataJSON: ArrayBuffer;
  clavePublica: ArrayBuffer | null; // getPublicKey(): null si el navegador no sabe exportarla
  algoritmo: number; // getPublicKeyAlgorithm()
}

/** De `navigator.credentials.get`: `rawId` y su `AuthenticatorAssertionResponse`. */
export interface Firmada {
  rawId: ArrayBuffer;
  authenticatorData: ArrayBuffer;
  clientDataJSON: ArrayBuffer;
  signature: ArrayBuffer;
}

/** El cuerpo de `POST /identidad/passkeys` (P-06: sin attestation, la clave en SPKI). */
export function cuerpoRegistro(creada: Creada, nombre: string): Resultado<string> {
  if (creada.clavePublica === null || !ALGORITMOS_PREFERIDOS.includes(creada.algoritmo)) {
    return {
      ok: false,
      error: "Este navegador no entrega la clave de la passkey en un formato que AgentGuard acepte.",
    };
  }
  return {
    ok: true,
    valor: JSON.stringify({
      id: aB64url(creada.rawId),
      cliente: aB64url(creada.clientDataJSON),
      clave_publica: aBase64(creada.clavePublica),
      algoritmo: creada.algoritmo,
      nombre: nombrePasskey(nombre),
    }),
  };
}

/** El nombre visible de la passkey: sin caracteres de control y de hasta 40. */
export function nombrePasskey(nombre: string): string {
  const limpio = nombre.replace(/[\u0000-\u001f\u007f]/g, "").trim().slice(0, MAX_NOMBRE).trim();
  return limpio || "Passkey";
}

/** `vence` es el del desafío: el broker recalcula el desafío con ese valor (P-03). */
export function firmaDecision(firmada: Firmada, vence: string): FirmaDecision {
  return {
    credencial: aB64url(firmada.rawId),
    autenticador: aB64url(firmada.authenticatorData),
    cliente: aB64url(firmada.clientDataJSON),
    firma: aB64url(firmada.signature),
    vence,
  };
}

// ---------- Presentación ----------

/** E5: el bloque listo para pegar en la lista `aprobadores` de APROBADORES_CONFIG. */
export function bloqueParaCopiar(passkey: Pick<Passkey, "bloque">): string {
  return JSON.stringify(passkey.bloque, null, 2);
}

export function nombreAlgoritmo(algoritmo: number): string {
  return NOMBRES_ALGORITMO[algoritmo] ?? `alg ${algoritmo}`;
}

/** WebAuthn exige un contexto seguro: https o `http://localhost`. `null` si se puede usar. */
export function sinSoporte(entorno: { seguro: boolean; api: boolean }): string | null {
  if (!entorno.seguro) {
    return "Las passkeys necesitan https o http://localhost: entra al dashboard por una de esas direcciones.";
  }
  if (!entorno.api) return "Este navegador no soporta passkeys (WebAuthn).";
  return null;
}

/** E8: por qué el navegador no entregó la passkey. Nunca el mensaje crudo del navegador. */
export function mensajeNavegador(error: unknown, registrando = false): string {
  const nombre = error instanceof Error || error instanceof DOMException ? error.name : "";
  switch (nombre) {
    case "NotAllowedError":
    case "AbortError":
      return registrando
        ? "Se canceló la passkey o se acabó el tiempo. No se registró nada."
        : "Se canceló la passkey o se acabó el tiempo. La solicitud sigue pendiente.";
    case "InvalidStateError":
      return "Esa passkey ya está registrada en tu cuenta.";
    case "SecurityError":
      return "El navegador no acepta passkeys en esta dirección: usa https o http://localhost (no una IP).";
    case "NotSupportedError":
      return "Tu equipo no ofrece una passkey con los algoritmos que acepta AgentGuard.";
    default:
      return "La passkey no respondió. Inténtalo otra vez.";
  }
}

export const SIN_CREDENCIAL_EN_BROKER =
  "Ninguna de tus passkeys está en APROBADORES_CONFIG del broker. Registra una en «Tu passkey de aprobación» y " +
  "pide a quien opera el broker que copie su bloque. La solicitud sigue pendiente.";

const MENSAJES_FIRMA: Readonly<Record<string, string>> = {
  falta_firma: "Esta acción pide la firma con tu passkey.",
  firma_vencida: "La firma venció: vuelve a aprobar.",
  firma_credencial: "Esa passkey no es tuya o no está en APROBADORES_CONFIG del broker.",
  firma_desafio: "La firma no corresponde a esta solicitud: vuelve a aprobar.",
  firma_firma: "La firma no corresponde a esta solicitud: vuelve a aprobar.",
};

/** E8: el motivo de un `422` al decidir. La solicitud sigue pendiente. */
export function mensajeFirma(tipo: string | null): string {
  return (tipo && MENSAJES_FIRMA[tipo]) ?? "La decisión no tiene la forma esperada: vuelve a intentarlo.";
}

const MENSAJES_REGISTRO: Readonly<Record<string, string>> = {
  clave: "Tu passkey usa una clave que AgentGuard no acepta.",
  registro_firma: "El registro no corresponde a este dashboard: vuelve a intentarlo desde la misma dirección.",
  registro_desafio: "El registro no corresponde a este dashboard: vuelve a intentarlo desde la misma dirección.",
};

/** El `type` del primer error de un `422` de FastAPI, o `null`. */
export function tipoError(cuerpo: unknown): string | null {
  if (!esObjeto(cuerpo) || !Array.isArray(cuerpo["detail"])) return null;
  const primero: unknown = cuerpo["detail"][0];
  return esObjeto(primero) && typeof primero["type"] === "string" ? primero["type"] : null;
}

/** El `detail` de texto de un error. Lo escribe el backend y nunca refleja lo recibido. */
export function detalleTexto(cuerpo: unknown): string | null {
  return esObjeto(cuerpo) && typeof cuerpo["detail"] === "string" ? cuerpo["detail"] : null;
}

// ---------- Respuestas de la API ----------

function comun<T>(respuesta: Respuesta): Resultado<T> | null {
  if (respuesta.tipo === "sin_respuesta") {
    return { ok: false, error: "La API no responde. Revisa que AgentGuard esté en marcha." };
  }
  const acceso = mensajeAcceso(respuesta.status);
  return acceso ? { ok: false, error: acceso } : null;
}

function inesperada<T>(respuesta: Respuesta): Resultado<T> {
  return {
    ok: false,
    error: `Respuesta inesperada de la API (${respuesta.tipo === "ok" ? respuesta.status : "sin respuesta"}).`,
  };
}

/** `POST /aprobacion/solicitudes/{id}/desafio` (E7, E8). */
export function interpretarDesafioFirma(respuesta: Respuesta): Resultado<DesafioFirma> {
  const fallo = comun<DesafioFirma>(respuesta);
  if (fallo) return fallo;
  if (respuesta.tipo !== "ok") return inesperada(respuesta);
  if (respuesta.status === 503) {
    return {
      ok: false,
      error: "El broker no informa la verificación de aprobaciones: no se puede firmar ahora. La solicitud sigue pendiente.",
    };
  }
  if (respuesta.status === 409) {
    return { ok: false, error: "La solicitud ya no está pendiente o no pide firma." };
  }
  if (respuesta.status === 404) return { ok: false, error: "La solicitud no existe." };
  const c = respuesta.cuerpo;
  if (
    respuesta.status === 200 &&
    esObjeto(c) &&
    typeof c["desafio"] === "string" &&
    typeof c["vence"] === "string" &&
    typeof c["rp_id"] === "string" &&
    esListaDeTextos(c["credenciales"])
  ) {
    return {
      ok: true,
      valor: { desafio: c["desafio"], vence: c["vence"], rp_id: c["rp_id"], credenciales: c["credenciales"] },
    };
  }
  return inesperada(respuesta);
}

/** `POST /identidad/passkeys/desafio` (E5). */
export function interpretarDesafioRegistro(respuesta: Respuesta): Resultado<DesafioRegistro> {
  const fallo = comun<DesafioRegistro>(respuesta);
  if (fallo) return fallo;
  if (respuesta.tipo !== "ok") return inesperada(respuesta);
  const c = respuesta.cuerpo;
  if (respuesta.status === 429) return { ok: false, error: detalleTexto(c) ?? "Demasiados registros en curso." };
  if (
    respuesta.status === 200 &&
    esObjeto(c) &&
    ["desafio", "usuario_id", "usuario", "nombre", "rp_id"].every((clave) => typeof c[clave] === "string") &&
    Array.isArray(c["algoritmos"]) &&
    c["algoritmos"].every((alg) => typeof alg === "number") &&
    esListaDeTextos(c["excluir"])
  ) {
    return { ok: true, valor: c as unknown as DesafioRegistro };
  }
  return inesperada(respuesta);
}

/** `GET /identidad/passkeys`. */
export function interpretarPasskeys(respuesta: Respuesta): Resultado<Passkey[]> {
  const fallo = comun<Passkey[]>(respuesta);
  if (fallo) return fallo;
  if (respuesta.tipo !== "ok") return inesperada(respuesta);
  const c = respuesta.cuerpo;
  if (respuesta.status === 503) return { ok: false, error: "La base no responde: no se pueden leer tus passkeys." };
  if (respuesta.status === 200 && esObjeto(c) && Array.isArray(c["passkeys"]) && c["passkeys"].every(esPasskey)) {
    return { ok: true, valor: c["passkeys"] };
  }
  return inesperada(respuesta);
}

/** `POST /identidad/passkeys`. */
export function interpretarRegistro(respuesta: Respuesta): Resultado<Passkey> {
  const fallo = comun<Passkey>(respuesta);
  if (fallo) return fallo;
  if (respuesta.tipo !== "ok") return inesperada(respuesta);
  const c = respuesta.cuerpo;
  if (respuesta.status === 201 && esPasskey(c)) return { ok: true, valor: c };
  if (respuesta.status === 409) return { ok: false, error: detalleTexto(c) ?? "No se pudo registrar la passkey." };
  if (respuesta.status === 422) {
    const tipo = tipoError(c);
    return {
      ok: false,
      error: (tipo && MENSAJES_REGISTRO[tipo]) ?? "El navegador entregó un registro con una forma inesperada.",
    };
  }
  return inesperada(respuesta);
}

/** `DELETE /identidad/passkeys/{id}`. */
export function interpretarBorrado(respuesta: Respuesta): Resultado<null> {
  const fallo = comun<null>(respuesta);
  if (fallo) return fallo;
  if (respuesta.tipo !== "ok") return inesperada(respuesta);
  if (respuesta.status === 204) return { ok: true, valor: null };
  if (respuesta.status === 404) return { ok: false, error: "Esa passkey ya no está registrada." };
  return inesperada(respuesta);
}

/** El bloque `aprobacion` de `/secretos/estado`, o `null` si no viene o no tiene la forma. */
export function leerVerificacion(valor: unknown): EstadoVerificacion | null {
  if (
    esObjeto(valor) &&
    typeof valor["verificada"] === "boolean" &&
    (valor["error"] === null || typeof valor["error"] === "string") &&
    (valor["rp_id"] === null || typeof valor["rp_id"] === "string") &&
    esListaDeTextos(valor["origenes"]) &&
    typeof valor["aprobadores"] === "number" &&
    esListaDeTextos(valor["credenciales"]) &&
    esListaDeTextos(valor["acciones_siempre"])
  ) {
    return valor as unknown as EstadoVerificacion;
  }
  return null;
}

/** Si el broker conoce esta passkey: sabe a tiempo si una firma no va a pasar (E8). */
export function enBroker(passkey: Pick<Passkey, "id">, verificacion: EstadoVerificacion | null): boolean | null {
  if (verificacion === null || !verificacion.verificada) return null;
  return verificacion.credenciales.includes(passkey.id);
}

function esObjeto(valor: unknown): valor is Record<string, unknown> {
  return typeof valor === "object" && valor !== null && !Array.isArray(valor);
}

function esListaDeTextos(valor: unknown): valor is string[] {
  return Array.isArray(valor) && valor.every((item) => typeof item === "string");
}

function esPasskey(valor: unknown): valor is Passkey {
  return (
    esObjeto(valor) &&
    typeof valor["id"] === "string" &&
    typeof valor["nombre"] === "string" &&
    typeof valor["algoritmo"] === "number" &&
    typeof valor["creada"] === "string" &&
    esObjeto(valor["bloque"])
  );
}
