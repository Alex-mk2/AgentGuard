import assert from "node:assert/strict";
import { test } from "node:test";

import {
  aB64url,
  aBase64,
  cuerpoFirma,
  cuerpoRegistro,
  deB64url,
  mensajeNavegador,
  nombreAlgoritmo,
  nombrePasskey,
  opcionesFirma,
  opcionesRegistro,
  sinSoporte,
} from "./webauthn.ts";
import type { DesafioFirma, DesafioRegistro } from "./webauthn.ts";

// SPEC-0014 → SPEC-0015: el módulo pasó a la página del broker. Las pruebas de la firma en el
// dashboard (desafío, `firma` en la decisión, passkeys en la base) se fueron con esas rutas.

const bytes = (...valores: number[]) => new Uint8Array(valores);
const buffer = (...valores: number[]) => bytes(...valores).buffer;

test("spec0014_base64url_ida_y_vuelta", () => {
  for (let largo = 0; largo < 40; largo++) {
    const datos = new Uint8Array(largo).map((_, i) => (i * 37 + largo) % 256);
    const texto = aB64url(datos);
    assert.match(texto, /^[A-Za-z0-9_-]*$/);
    assert.deepEqual(deB64url(texto), datos);
  }
  // Los caracteres que distinguen base64url de base64.
  assert.equal(aB64url(bytes(0xfb, 0xff, 0xbf)), "-_-_");
  assert.equal(aBase64(bytes(0xfb, 0xff, 0xbf)), "+/+/");
  assert.equal(aBase64(buffer(1)), "AQ==");
  assert.equal(aB64url(buffer(1)), "AQ");
  assert.throws(() => deB64url("ab+c"));
  assert.throws(() => deB64url("abcde"));
});

const REGISTRO: DesafioRegistro = {
  id: "r".repeat(32),
  desafio: aB64url(new Uint8Array(32).fill(7)),
  rp_id: "localhost",
  usuario: "ana",
  usuario_id: aB64url(new Uint8Array(16).fill(9)),
  nombre: "Windows Hello",
};

test("spec0015_e9_opciones_de_registro", () => {
  const opciones = opcionesRegistro(REGISTRO);
  assert.deepEqual(opciones.challenge, new Uint8Array(32).fill(7));
  assert.deepEqual(opciones.rp, { id: "localhost", name: "AgentGuard" });
  assert.deepEqual(opciones.user.id, new Uint8Array(16).fill(9));
  assert.equal(opciones.user.name, "ana");
  assert.equal(opciones.user.displayName, "Windows Hello");
  // Por preferencia: los tres que acepta el broker.
  assert.deepEqual(
    opciones.pubKeyCredParams.map((p) => p.alg),
    [-7, -8, -257],
  );
  assert.equal(opciones.authenticatorSelection?.userVerification, "required");
  assert.equal(opciones.attestation, "none");
});

const DESAFIO: DesafioFirma = {
  desafio: aB64url(new Uint8Array(32).fill(3)),
  rp_id: "localhost",
  credenciales: [aB64url(new Uint8Array(16).fill(4)), aB64url(new Uint8Array(20).fill(5))],
};

test("spec0015_e4_opciones_de_firma", () => {
  const opciones = opcionesFirma(DESAFIO);
  assert.deepEqual(opciones.challenge, new Uint8Array(32).fill(3));
  assert.equal(opciones.rpId, "localhost");
  assert.equal(opciones.userVerification, "required");
  assert.deepEqual(
    opciones.allowCredentials?.map((c) => c.id),
    [new Uint8Array(16).fill(4), new Uint8Array(20).fill(5)],
  );
});

test("spec0015_e9_cuerpo_de_registro", () => {
  const creada = {
    rawId: new Uint8Array(16).fill(0xfb).buffer,
    clientDataJSON: new TextEncoder().encode('{"type":"webauthn.create"}').buffer,
    clavePublica: buffer(0xff, 0xfe, 0x01),
    algoritmo: -7,
  };
  const cuerpo = cuerpoRegistro(REGISTRO.id, creada);
  assert.ok(cuerpo.ok);
  // El contrato de `POST /pagina/v1/registro`: la clave en base64url (el broker arma el bloque).
  assert.deepEqual(JSON.parse(cuerpo.valor), {
    id: REGISTRO.id,
    credencial: aB64url(creada.rawId),
    cliente: aB64url(creada.clientDataJSON),
    clave_publica: "__4B",
    algoritmo: -7,
  });
  // Sin la clave exportable o con un algoritmo que el broker no acepta: no se manda nada.
  assert.equal(cuerpoRegistro(REGISTRO.id, { ...creada, clavePublica: null }).ok, false);
  assert.equal(cuerpoRegistro(REGISTRO.id, { ...creada, algoritmo: -35 }).ok, false);
});

test("spec0015_e4_cuerpo_de_la_firma", () => {
  const cuerpo = cuerpoFirma({
    rawId: buffer(1, 2, 3),
    authenticatorData: buffer(4, 5),
    clientDataJSON: buffer(6),
    signature: buffer(0xfb, 0xff),
  });
  // Sin `vence` ni `solicitud`: el broker ya conoce el desafío del anuncio.
  assert.deepEqual(JSON.parse(cuerpo), { credencial: "AQID", autenticador: "BAU", cliente: "Bg", firma: "-_8" });
});

test("spec0014_e5_nombre_de_la_passkey", () => {
  assert.equal(nombrePasskey("  Llave \u0007USB\n "), "Llave USB");
  assert.equal(nombrePasskey("Llave​ USB "), "Llave USB"); // invisibles: el broker los rechaza
  assert.equal(nombrePasskey("   "), "Passkey");
  assert.equal(nombrePasskey("x".repeat(60)).length, 40);
});

test("spec0014_nombre_del_algoritmo", () => {
  assert.equal(nombreAlgoritmo(-7), "ES256");
  assert.equal(nombreAlgoritmo(-8), "EdDSA");
  assert.equal(nombreAlgoritmo(-257), "RS256");
  assert.equal(nombreAlgoritmo(-1), "alg -1");
});

test("spec0015_sin_contexto_seguro_o_sin_webauthn", () => {
  assert.equal(sinSoporte({ seguro: true, api: true }), null);
  assert.match(sinSoporte({ seguro: false, api: true }) ?? "", /localhost/);
  assert.match(sinSoporte({ seguro: true, api: false }) ?? "", /no soporta/);
});

test("spec0015_mensajes_del_navegador", () => {
  const error = (name: string) => new DOMException("detalle interno del navegador", name);
  assert.match(mensajeNavegador(error("NotAllowedError")), /sin firmar/);
  assert.match(mensajeNavegador(error("AbortError")), /sin firmar/);
  assert.match(mensajeNavegador(error("NotAllowedError"), true), /No se registró/);
  assert.match(mensajeNavegador(error("InvalidStateError")), /ya está registrada/);
  assert.match(mensajeNavegador(error("SecurityError")), /localhost/);
  assert.match(mensajeNavegador(error("NotSupportedError")), /algoritmos/);
  assert.match(mensajeNavegador(new Error("x")), /no respondió/);
  assert.match(mensajeNavegador("cualquier cosa"), /no respondió/);
  // Nunca el mensaje crudo.
  assert.ok(!mensajeNavegador(error("NotAllowedError")).includes("detalle interno"));
});
