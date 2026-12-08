// Lógica pura de la página de firma del broker (SPEC-0015 E3, E4, E9; P-10, P-12), sin DOM.
//
// Lo que se muestra viene del broker: los valores que validó y que va a ejecutar. Aquí se prepara
// como texto (`principal.ts` lo pone con `textContent`, nunca como HTML): se marcan los caracteres
// invisibles y de control, y cada valor se corta a 2000 con aviso. Los mensajes de error los elige
// la página por el código de la respuesta: nunca muestran lo recibido.

import { nombrePasskey } from "./webauthn.ts";
import type { DesafioRegistro, Resultado } from "./webauthn.ts";

export type Respuesta = { tipo: "ok"; status: number; cuerpo: unknown } | { tipo: "sin_respuesta" };

export const API = "/pagina/v1";
export const MAX_VALOR = 2000;
const PATRON_ID = /^[A-Za-z0-9_-]{16,64}$/; // PATRON_SOLICITUD del broker
const PATRON_USUARIO = /^[a-z][a-z0-9._-]{2,31}$/; // el de las cuentas del dashboard (SPEC-0009)

/** `GET /pagina/v1/solicitudes/{id}`: lo que el broker va a ejecutar. */
export interface Vista {
  agente: string;
  accion: string;
  descripcion: string;
  metodo: string;
  host: string;
  parametros: Record<string, unknown>;
  vence: string;
  desafio: string;
  rp_id: string;
  credenciales: string[];
  firmante: string | null;
}

export interface TextoVisible {
  texto: string;
  cortado: boolean; // el valor pasaba de MAX_VALOR caracteres
}

// ---------- El id de la solicitud ----------

/** P-10: el id va en el fragmento (`/firmar#<id>`), que no llega a ningún log ni a un `Referer`. */
export function idDelFragmento(fragmento: string): string | null {
  const id = fragmento.startsWith("#") ? fragmento.slice(1) : fragmento;
  return PATRON_ID.test(id) ? id : null;
}

// ---------- Texto visible (P-12) ----------

// Control, formato (incluye U+200B a U+200F, U+202A a U+202E y U+2060 a U+206F), separadores de
// línea y de párrafo, espacios que no son el espacio común y rellenos que se ven en blanco. El salto
// de línea y el tabulador se muestran tal cual.
const INVISIBLE =
  /(?![\n\t ])[\p{Cc}\p{Cf}\p{Zl}\p{Zp}\p{Zs}͏ᅟᅠ឴឵᠋-᠏⠀ㅤ︀-️ﾠ\u{E0100}-\u{E01EF}]/gu;

/** `⟨U+200B⟩` en lugar de cada carácter invisible o de control. */
export function marcarInvisibles(texto: string): string {
  return texto.replace(INVISIBLE, (caracter) => {
    const punto = caracter.codePointAt(0) ?? 0;
    return `⟨U+${punto.toString(16).toUpperCase().padStart(4, "0")}⟩`;
  });
}

/** Un valor como texto: los que no son texto, en JSON; cortado a MAX_VALOR y con lo invisible marcado. */
export function textoVisible(valor: unknown): TextoVisible {
  const crudo = typeof valor === "string" ? valor : (JSON.stringify(valor, null, 2) ?? String(valor));
  const puntos = Array.from(crudo); // por punto de código: nunca parte un par sustituto
  const cortado = puntos.length > MAX_VALOR;
  return { texto: marcarInvisibles(cortado ? puntos.slice(0, MAX_VALOR).join("") : crudo), cortado };
}

/** E3: cada parámetro con su valor, en el orden en que llegan. */
export function parametrosVisibles(parametros: Record<string, unknown>): { clave: string; valor: TextoVisible }[] {
  return Object.entries(parametros).map(([clave, valor]) => ({
    clave: marcarInvisibles(clave),
    valor: textoVisible(valor),
  }));
}

export function avisoCortado(): string {
  return `Valor cortado: muestra los primeros ${MAX_VALOR} caracteres. El broker ejecuta el valor completo.`;
}

/** «vence a las 15:05 (en 12 min)», «vence a las 15:05 (en menos de 1 min)» o «vencida». */
export function venceTexto(vence: string, ahora: Date): string {
  const fecha = new Date(vence);
  if (Number.isNaN(fecha.getTime())) return "";
  const restante = fecha.getTime() - ahora.getTime();
  if (restante <= 0) return "vencida";
  const minutos = Math.floor(restante / 60000);
  const hora = `${String(fecha.getHours()).padStart(2, "0")}:${String(fecha.getMinutes()).padStart(2, "0")}`;
  return `vence a las ${hora} (${minutos < 1 ? "en menos de 1 min" : `en ${minutos} min`})`;
}

export const SIN_PASSKEYS =
  "Nadie tiene una passkey en APROBADORES_CONFIG del broker, así que nadie puede firmar. Registra la tuya en " +
  "«Registrar mi passkey» y pide a quien opera el broker que copie el bloque y lo reinicie.";

// ---------- Respuestas del broker ----------

export const NO_CONOCIDA =
  "El broker no conoce esta solicitud: ya venció, ya se usó o el broker se reinició. Si el agente vuelve a " +
  "intentar la acción, el broker la recibe de nuevo.";

/** Lo que vale igual para las cuatro operaciones. `null` si la respuesta es de la operación. */
function comun<T>(respuesta: Respuesta): Resultado<T> | null {
  if (respuesta.tipo === "sin_respuesta") return { ok: false, error: "El broker no responde. Inténtalo otra vez." };
  const codigo = codigoDe(respuesta.cuerpo);
  if (respuesta.status === 429) return { ok: false, error: "Demasiados pedidos: espera un momento y vuelve a intentarlo." };
  if (respuesta.status === 503) {
    return {
      ok: false,
      error: "La verificación de firmas no está configurada en el broker: revisa APROBADORES_CONFIG.",
    };
  }
  if (respuesta.status === 403 && codigo === "origen") {
    return {
      ok: false,
      error: "El broker no acepta pedidos desde esta dirección: abre la página por la dirección de APROBADORES_CONFIG.",
    };
  }
  return null;
}

function inesperada<T>(respuesta: Respuesta): Resultado<T> {
  return {
    ok: false,
    error: `Respuesta inesperada del broker (${respuesta.tipo === "ok" ? respuesta.status : "sin respuesta"}).`,
  };
}

/** E3: lo que se va a firmar. Desconocida, vencida o usada: el mismo mensaje (el broker no distingue). */
export function leerVista(respuesta: Respuesta): Resultado<Vista> {
  const fallo = comun<Vista>(respuesta);
  if (fallo) return fallo;
  if (respuesta.tipo !== "ok") return inesperada(respuesta);
  if (respuesta.status === 404) return { ok: false, error: NO_CONOCIDA };
  const c = respuesta.cuerpo;
  if (
    respuesta.status === 200 &&
    esObjeto(c) &&
    ["agente", "accion", "descripcion", "metodo", "host", "vence", "desafio", "rp_id"].every(
      (clave) => typeof c[clave] === "string",
    ) &&
    esObjeto(c["parametros"]) &&
    esListaDeTextos(c["credenciales"]) &&
    (c["firmante"] === null || typeof c["firmante"] === "string")
  ) {
    return { ok: true, valor: c as unknown as Vista };
  }
  return inesperada(respuesta);
}

const MOTIVOS_FIRMA: Readonly<Record<string, string>> = {
  origen:
    "La firma se hizo en otra dirección. El broker solo acepta firmas hechas en su propia página, nunca en el " +
    "dashboard.",
  credencial:
    "Esa passkey no está en APROBADORES_CONFIG del broker. Registra la tuya en «Registrar mi passkey» y pide a " +
    "quien opera el broker que copie el bloque.",
  vencida: "La solicitud venció mientras firmabas. Si el agente la vuelve a intentar, aparece una nueva.",
};
const FIRMA_NO_CORRESPONDE = "La firma no corresponde a esta solicitud. Recarga la página y vuelve a firmar.";

/** E4, E5: `POST /pagina/v1/solicitudes/{id}/firma`. Devuelve el usuario que firmó. */
export function interpretarFirma(respuesta: Respuesta): Resultado<string> {
  const fallo = comun<string>(respuesta);
  if (fallo) return fallo;
  if (respuesta.tipo !== "ok") return inesperada(respuesta);
  const c = respuesta.cuerpo;
  if (respuesta.status === 200 && esObjeto(c) && typeof c["usuario"] === "string") return { ok: true, valor: c["usuario"] };
  if (respuesta.status === 404) return { ok: false, error: NO_CONOCIDA };
  if (respuesta.status === 409) return { ok: false, error: "La solicitud ya está firmada." };
  if (respuesta.status === 403) {
    const motivo = esObjeto(c) && typeof c["motivo"] === "string" ? c["motivo"] : "";
    return { ok: false, error: (Object.hasOwn(MOTIVOS_FIRMA, motivo) && MOTIVOS_FIRMA[motivo]) || FIRMA_NO_CORRESPONDE };
  }
  return inesperada(respuesta);
}

// ---------- Registro (E9) ----------

/** El cuerpo de `POST /pagina/v1/registro/desafio`, o por qué no se puede pedir. */
export function cuerpoDesafioRegistro(usuario: string, nombre: string): Resultado<string> {
  const limpio = usuario.trim();
  if (!PATRON_USUARIO.test(limpio)) {
    return {
      ok: false,
      error:
        "Escribe tu usuario del dashboard: de 3 a 32 caracteres en minúscula, empieza con una letra y solo lleva " +
        "letras, números, punto, guion o guion bajo.",
    };
  }
  return { ok: true, valor: JSON.stringify({ usuario: limpio, nombre: nombrePasskey(nombre) }) };
}

export function interpretarDesafioRegistro(respuesta: Respuesta): Resultado<DesafioRegistro> {
  const fallo = comun<DesafioRegistro>(respuesta);
  if (fallo) return fallo;
  if (respuesta.tipo !== "ok") return inesperada(respuesta);
  const c = respuesta.cuerpo;
  if (
    respuesta.status === 200 &&
    esObjeto(c) &&
    ["id", "desafio", "rp_id", "usuario", "usuario_id", "nombre"].every((clave) => typeof c[clave] === "string")
  ) {
    return { ok: true, valor: c as unknown as DesafioRegistro };
  }
  if (respuesta.status === 422) {
    return {
      ok: false,
      error:
        codigoDe(c) === "nombre"
          ? "El nombre no puede tener caracteres de control ni invisibles."
          : "Revisa tu usuario y el nombre de la passkey.",
    };
  }
  return inesperada(respuesta);
}

/** `POST /pagina/v1/registro`: el bloque para `aprobadores` de APROBADORES_CONFIG. */
export function interpretarRegistro(respuesta: Respuesta): Resultado<Record<string, unknown>> {
  const fallo = comun<Record<string, unknown>>(respuesta);
  if (fallo) return fallo;
  if (respuesta.tipo !== "ok") return inesperada(respuesta);
  const c = respuesta.cuerpo;
  if (respuesta.status === 200 && esObjeto(c) && esObjeto(c["bloque"])) return { ok: true, valor: c["bloque"] };
  if (respuesta.status === 404) {
    return { ok: false, error: "El registro tardó más de 5 minutos o ya se intentó: vuelve a empezar." };
  }
  if (respuesta.status === 403) {
    const origen = esObjeto(c) && c["motivo"] === "origen";
    return {
      ok: false,
      error: origen
        ? "El registro se hizo en otra dirección: regístrate en la página del broker."
        : "El broker no pudo verificar el registro: vuelve a empezar.",
    };
  }
  if (respuesta.status === 422) return { ok: false, error: "El navegador entregó un registro con una forma inesperada." };
  return inesperada(respuesta);
}

/** E9: el bloque listo para pegar en la lista `aprobadores` de APROBADORES_CONFIG. */
export function bloqueParaCopiar(bloque: Record<string, unknown>): string {
  return JSON.stringify(bloque, null, 2);
}

// ---------- Formas ----------

function codigoDe(cuerpo: unknown): string | null {
  return esObjeto(cuerpo) && typeof cuerpo["codigo"] === "string" ? cuerpo["codigo"] : null;
}

function esObjeto(valor: unknown): valor is Record<string, unknown> {
  return typeof valor === "object" && valor !== null && !Array.isArray(valor);
}

function esListaDeTextos(valor: unknown): valor is string[] {
  return Array.isArray(valor) && valor.every((item) => typeof item === "string");
}
