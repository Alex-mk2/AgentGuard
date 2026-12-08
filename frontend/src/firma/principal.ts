// La página de firma del broker (SPEC-0015 H1, H3). Lo único que toca el DOM y `navigator.credentials`.
//
// Todo lo que decide está en `pagina.ts` y `webauthn.ts`, con pruebas. Aquí solo se lee la página, se
// pide al broker y se escribe con `textContent` (nunca `innerHTML`): la CSP de P-11 no deja correr
// nada en línea, y lo que viene del agente es siempre texto.

import "./firma.css";
import {
  API,
  avisoCortado,
  bloqueParaCopiar,
  cuerpoDesafioRegistro,
  idDelFragmento,
  interpretarDesafioRegistro,
  interpretarFirma,
  interpretarRegistro,
  leerVista,
  parametrosVisibles,
  SIN_PASSKEYS,
  textoVisible,
  venceTexto,
} from "./pagina.ts";
import type { Respuesta, Vista } from "./pagina.ts";
import { cuerpoFirma, cuerpoRegistro, mensajeNavegador, opcionesFirma, opcionesRegistro, sinSoporte } from "./webauthn.ts";
import type { Resultado } from "./webauthn.ts";

const TIMEOUT_MS = 10_000;

function elemento<T extends HTMLElement = HTMLElement>(id: string): T {
  const encontrado = document.getElementById(id);
  if (encontrado === null) throw new Error(`falta #${id}`);
  return encontrado as T;
}

/** Muestra el texto (o esconde el elemento si es `null`). */
function escribir(id: string, texto: string | null): void {
  const destino = elemento(id);
  destino.textContent = texto ?? "";
  destino.hidden = texto === null;
}

/** GET o POST de JSON a la API de la página. Nunca lanza: si el broker no contesta, `sin_respuesta`. */
async function pedir(ruta: string, cuerpo?: string): Promise<Respuesta> {
  try {
    const respuesta = await fetch(`${API}${ruta}`, {
      method: cuerpo === undefined ? "GET" : "POST",
      body: cuerpo,
      headers: cuerpo === undefined ? { Accept: "application/json" } : { Accept: "application/json", "Content-Type": "application/json" },
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
      referrerPolicy: "no-referrer",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    const leido: unknown = await respuesta.json().catch(() => null);
    return { tipo: "ok", status: respuesta.status, cuerpo: leido };
  } catch {
    return { tipo: "sin_respuesta" };
  }
}

function soporte(): string | null {
  return sinSoporte({
    seguro: window.isSecureContext,
    api: typeof PublicKeyCredential !== "undefined" && navigator.credentials !== undefined,
  });
}

// ---------- Firmar (E3, E4) ----------

let vigente: { id: string; vista: Vista } | null = null;

async function cargarSolicitud(): Promise<void> {
  vigente = null;
  elemento("titulo").textContent = "Firma en el broker"; // un cambio de fragmento no recarga la página
  escribir("firmar-error", null);
  escribir("firma-error", null);
  elemento("vista").hidden = true;
  const id = idDelFragmento(location.hash);
  if (id === null) {
    escribir("cargando", null);
    escribir(
      "firmar-error",
      "Falta la solicitud en la dirección. Ábrela desde «Revisar y firmar en el broker» en el dashboard.",
    );
    return;
  }
  escribir("cargando", "Consultando al broker…");
  const vista = leerVista(await pedir(`/solicitudes/${encodeURIComponent(id)}`));
  escribir("cargando", null);
  if (!vista.ok) {
    escribir("firmar-error", vista.error);
    return;
  }
  vigente = { id, vista: vista.valor };
  mostrar(vista.valor);
}

function mostrar(vista: Vista): void {
  elemento("titulo").textContent = "Revisa lo que vas a firmar";
  escribir("agente", textoVisible(vista.agente).texto);
  escribir("accion", textoVisible(vista.accion).texto);
  escribir("descripcion", textoVisible(vista.descripcion).texto);
  escribir("metodo", textoVisible(vista.metodo).texto);
  escribir("host", textoVisible(vista.host).texto);
  escribir("vence", venceTexto(vista.vence, new Date()));

  const lista = elemento("parametros");
  lista.replaceChildren();
  const parametros = parametrosVisibles(vista.parametros);
  for (const { clave, valor } of parametros) {
    const fila = document.createElement("div");
    const nombre = document.createElement("dt");
    nombre.className = "mono";
    nombre.textContent = clave;
    const dato = document.createElement("dd");
    const texto = document.createElement("pre");
    texto.textContent = valor.texto;
    dato.append(texto);
    if (valor.cortado) {
      const aviso = document.createElement("p");
      aviso.className = "aviso";
      aviso.textContent = avisoCortado();
      dato.append(aviso);
    }
    fila.append(nombre, dato);
    lista.append(fila);
  }
  elemento("sin-parametros").hidden = parametros.length > 0;

  const sinPasskeys = vista.credenciales.length === 0;
  escribir("sin-passkeys", sinPasskeys ? SIN_PASSKEYS : null);
  escribir(
    "firmante",
    vista.firmante === null
      ? null
      : `Firmada por ${textoVisible(vista.firmante).texto}. Vuelve al dashboard para aprobarla con esa cuenta.`,
  );
  const boton = elemento<HTMLButtonElement>("boton-firmar");
  boton.hidden = vista.firmante !== null;
  boton.disabled = sinPasskeys || soporte() !== null;
  elemento("vista").hidden = false;
}

async function firmar(): Promise<void> {
  if (vigente === null) return;
  const { id, vista } = vigente;
  const boton = elemento<HTMLButtonElement>("boton-firmar");
  boton.disabled = true;
  escribir("firma-error", null);
  const resultado = await obtenerFirma(id, vista);
  if (!resultado.ok) {
    escribir("firma-error", resultado.error);
    boton.disabled = false;
    return;
  }
  await cargarSolicitud(); // muestra quién firmó, tal como lo guardó el broker
}

async function obtenerFirma(id: string, vista: Vista): Promise<Resultado<string>> {
  const sinWebAuthn = soporte();
  if (sinWebAuthn) return { ok: false, error: sinWebAuthn };
  let credencial: Credential | null;
  try {
    credencial = await navigator.credentials.get({ publicKey: opcionesFirma(vista) });
  } catch (error) {
    return { ok: false, error: mensajeNavegador(error) };
  }
  if (!(credencial instanceof PublicKeyCredential) || !(credencial.response instanceof AuthenticatorAssertionResponse)) {
    return { ok: false, error: mensajeNavegador(null) };
  }
  const respuesta = credencial.response;
  const cuerpo = cuerpoFirma({
    rawId: credencial.rawId,
    authenticatorData: respuesta.authenticatorData,
    clientDataJSON: respuesta.clientDataJSON,
    signature: respuesta.signature,
  });
  return interpretarFirma(await pedir(`/solicitudes/${encodeURIComponent(id)}/firma`, cuerpo));
}

// ---------- Registrar (E9) ----------

async function registrar(evento: SubmitEvent): Promise<void> {
  evento.preventDefault();
  const boton = elemento<HTMLButtonElement>("boton-registrar");
  boton.disabled = true;
  escribir("registro-error", null);
  elemento("resultado-registro").hidden = true;
  const resultado = await obtenerBloque(
    elemento<HTMLInputElement>("usuario").value,
    elemento<HTMLInputElement>("nombre").value,
  );
  boton.disabled = false;
  if (!resultado.ok) {
    escribir("registro-error", resultado.error);
    return;
  }
  escribir("bloque", bloqueParaCopiar(resultado.valor));
  escribir("copiado", "");
  elemento("resultado-registro").hidden = false;
}

async function obtenerBloque(usuario: string, nombre: string): Promise<Resultado<Record<string, unknown>>> {
  const sinWebAuthn = soporte();
  if (sinWebAuthn) return { ok: false, error: sinWebAuthn };
  const pedido = cuerpoDesafioRegistro(usuario, nombre);
  if (!pedido.ok) return pedido;
  const desafio = interpretarDesafioRegistro(await pedir("/registro/desafio", pedido.valor));
  if (!desafio.ok) return desafio;
  let credencial: Credential | null;
  try {
    credencial = await navigator.credentials.create({ publicKey: opcionesRegistro(desafio.valor) });
  } catch (error) {
    return { ok: false, error: mensajeNavegador(error, true) };
  }
  if (!(credencial instanceof PublicKeyCredential) || !(credencial.response instanceof AuthenticatorAttestationResponse)) {
    return { ok: false, error: mensajeNavegador(null, true) };
  }
  const respuesta = credencial.response;
  const cuerpo = cuerpoRegistro(desafio.valor.id, {
    rawId: credencial.rawId,
    clientDataJSON: respuesta.clientDataJSON,
    clavePublica: respuesta.getPublicKey(),
    algoritmo: respuesta.getPublicKeyAlgorithm(),
  });
  if (!cuerpo.ok) return cuerpo;
  return interpretarRegistro(await pedir("/registro", cuerpo.valor));
}

async function copiar(): Promise<void> {
  try {
    await navigator.clipboard.writeText(elemento("bloque").textContent ?? "");
    escribir("copiado", "Bloque copiado.");
  } catch {
    escribir("copiado", "No se pudo copiar: selecciónalo a mano.");
  }
}

// ---------- Arranque ----------

function iniciar(): void {
  elemento("origen").textContent = location.origin;
  escribir("sin-soporte", soporte());
  if (location.pathname === "/registro") {
    elemento("titulo").textContent = "Registrar mi passkey";
    elemento("enlace-registro").hidden = true;
    elemento("registro").hidden = false;
    elemento<HTMLFormElement>("formulario-registro").addEventListener("submit", (evento) => void registrar(evento));
    elemento("boton-copiar").addEventListener("click", () => void copiar());
    return;
  }
  elemento("firmar").hidden = false;
  elemento("boton-firmar").addEventListener("click", () => void firmar());
  window.addEventListener("hashchange", () => void cargarSolicitud());
  void cargarSolicitud();
}

iniciar();
