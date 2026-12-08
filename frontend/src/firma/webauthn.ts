// Lógica pura de WebAuthn para la página de firma del broker (SPEC-0015 P-10), sin DOM.
//
// Viene de `src/webauthn.ts` (SPEC-0014), que usaba el dashboard. Desde SPEC-0015 la passkey se
// usa solo en la página del broker: `principal.ts` llama a `navigator.credentials` y pasa aquí lo
// que devuelve, para que todo lo que decide se pruebe con `node --test`. No importa nada del
// dashboard: la página es otro build y otro origen. Ningún mensaje muestra detalles de la firma.

/** Lo que pide la passkey; el navegador elige el primero que su autenticador sabe hacer. */
export const ALGORITMOS_PREFERIDOS: readonly number[] = [-7, -8, -257];
const NOMBRES_ALGORITMO: Readonly<Record<number, string>> = { [-7]: "ES256", [-8]: "EdDSA", [-257]: "RS256" };
const TIMEOUT_MS = 120_000;
export const MAX_NOMBRE = 40;

export type Resultado<T> = { ok: true; valor: T } | { ok: false; error: string };

// ---------- base64url ----------

export function aB64url(bytes: ArrayBuffer | Uint8Array): string {
  return aBase64(bytes).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
}

/** base64 estándar con relleno. */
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

// ---------- Lo que entrega el broker (contratos de la página, plan de SPEC-0015) ----------

/** `POST /pagina/v1/registro/desafio`. */
export interface DesafioRegistro {
  id: string;
  desafio: string;
  rp_id: string;
  usuario: string;
  usuario_id: string;
  nombre: string;
}

/** Lo que hace falta de `GET /pagina/v1/solicitudes/{id}` para firmar. */
export interface DesafioFirma {
  desafio: string;
  rp_id: string;
  credenciales: string[]; // las passkeys de APROBADORES_CONFIG
}

// ---------- Opciones para el navegador ----------

export function opcionesRegistro(d: DesafioRegistro): PublicKeyCredentialCreationOptions {
  return {
    challenge: deB64url(d.desafio),
    rp: { id: d.rp_id, name: "AgentGuard" },
    user: { id: deB64url(d.usuario_id), name: d.usuario, displayName: d.nombre },
    pubKeyCredParams: ALGORITMOS_PREFERIDOS.map((alg) => ({ type: "public-key", alg })),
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

/** El cuerpo de `POST /pagina/v1/registro`: sin attestation, la clave en SPKI y en base64url. */
export function cuerpoRegistro(id: string, creada: Creada): Resultado<string> {
  if (creada.clavePublica === null || !ALGORITMOS_PREFERIDOS.includes(creada.algoritmo)) {
    return {
      ok: false,
      error: "Este navegador no entrega la clave de la passkey en un formato que AgentGuard acepte.",
    };
  }
  return {
    ok: true,
    valor: JSON.stringify({
      id,
      credencial: aB64url(creada.rawId),
      cliente: aB64url(creada.clientDataJSON),
      clave_publica: aB64url(creada.clavePublica),
      algoritmo: creada.algoritmo,
    }),
  };
}

/** El cuerpo de `POST /pagina/v1/solicitudes/{id}/firma`. El broker ya conoce el desafío. */
export function cuerpoFirma(firmada: Firmada): string {
  return JSON.stringify({
    credencial: aB64url(firmada.rawId),
    autenticador: aB64url(firmada.authenticatorData),
    cliente: aB64url(firmada.clientDataJSON),
    firma: aB64url(firmada.signature),
  });
}

/** El nombre visible de la passkey: sin caracteres de control ni invisibles, de hasta 40. */
export function nombrePasskey(nombre: string): string {
  const limpio = nombre.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, "").trim().slice(0, MAX_NOMBRE).trim();
  return limpio || "Passkey";
}

export function nombreAlgoritmo(algoritmo: number): string {
  return NOMBRES_ALGORITMO[algoritmo] ?? `alg ${algoritmo}`;
}

/** WebAuthn exige un contexto seguro: https o `http://localhost`. `null` si se puede usar. */
export function sinSoporte(entorno: { seguro: boolean; api: boolean }): string | null {
  if (!entorno.seguro) {
    return "Las passkeys necesitan https o http://localhost: abre esta página por una de esas direcciones.";
  }
  if (!entorno.api) return "Este navegador no soporta passkeys (WebAuthn).";
  return null;
}

/** Por qué el navegador no entregó la passkey. Nunca el mensaje crudo del navegador. */
export function mensajeNavegador(error: unknown, registrando = false): string {
  const nombre = error instanceof Error || error instanceof DOMException ? error.name : "";
  switch (nombre) {
    case "NotAllowedError":
    case "AbortError":
      return registrando
        ? "Se canceló la passkey o se acabó el tiempo. No se registró nada."
        : "Se canceló la passkey o se acabó el tiempo. La solicitud sigue sin firmar.";
    case "InvalidStateError":
      return "Esa passkey ya está registrada en este equipo.";
    case "SecurityError":
      return "El navegador no acepta passkeys en esta dirección: usa https o http://localhost (no una IP).";
    case "NotSupportedError":
      return "Tu equipo no ofrece una passkey con los algoritmos que acepta AgentGuard.";
    default:
      return "La passkey no respondió. Inténtalo otra vez.";
  }
}
