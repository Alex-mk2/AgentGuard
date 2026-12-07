import assert from "node:assert/strict";
import { test } from "node:test";

import {
  aB64url,
  aBase64,
  bloqueParaCopiar,
  cuerpoRegistro,
  deB64url,
  enBroker,
  firmaDecision,
  interpretarBorrado,
  interpretarDesafioFirma,
  interpretarDesafioRegistro,
  interpretarPasskeys,
  interpretarRegistro,
  leerVerificacion,
  mensajeFirma,
  mensajeNavegador,
  nombreAlgoritmo,
  nombrePasskey,
  opcionesFirma,
  opcionesRegistro,
  SIN_CREDENCIAL_EN_BROKER,
  sinSoporte,
  tipoError,
} from "./webauthn.ts";
import type { DesafioFirma, DesafioRegistro, EstadoVerificacion, Passkey } from "./webauthn.ts";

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
  desafio: aB64url(new Uint8Array(32).fill(7)),
  usuario_id: aB64url(new Uint8Array(32).fill(9)),
  usuario: "ana",
  nombre: "Ana",
  rp_id: "localhost",
  algoritmos: [-257, -8, -7],
  excluir: [aB64url(new Uint8Array(16).fill(1))],
};

test("spec0014_e5_opciones_de_registro", () => {
  const opciones = opcionesRegistro(REGISTRO);
  assert.deepEqual(opciones.challenge, new Uint8Array(32).fill(7));
  assert.deepEqual(opciones.rp, { id: "localhost", name: "AgentGuard" });
  assert.deepEqual(opciones.user.id, new Uint8Array(32).fill(9));
  assert.equal(opciones.user.name, "ana");
  // Por preferencia, y solo los que ofrece el backend.
  assert.deepEqual(
    opciones.pubKeyCredParams.map((p) => p.alg),
    [-7, -8, -257],
  );
  assert.deepEqual(opcionesRegistro({ ...REGISTRO, algoritmos: [-257, -99] }).pubKeyCredParams, [
    { type: "public-key", alg: -257 },
  ]);
  assert.deepEqual(opciones.excludeCredentials?.[0]?.id, new Uint8Array(16).fill(1));
  assert.equal(opciones.authenticatorSelection?.userVerification, "required");
  assert.equal(opciones.attestation, "none");
});

const DESAFIO: DesafioFirma = {
  desafio: aB64url(new Uint8Array(32).fill(3)),
  vence: "2026-12-07T15:05:00Z",
  rp_id: "localhost",
  credenciales: [aB64url(new Uint8Array(16).fill(4)), aB64url(new Uint8Array(20).fill(5))],
};

test("spec0014_e7_opciones_de_firma", () => {
  const opciones = opcionesFirma(DESAFIO);
  assert.deepEqual(opciones.challenge, new Uint8Array(32).fill(3));
  assert.equal(opciones.rpId, "localhost");
  assert.equal(opciones.userVerification, "required");
  assert.deepEqual(
    opciones.allowCredentials?.map((c) => c.id),
    [new Uint8Array(16).fill(4), new Uint8Array(20).fill(5)],
  );
});

test("spec0014_e5_cuerpo_de_registro", () => {
  const creada = {
    rawId: new Uint8Array(16).fill(0xfb).buffer,
    clientDataJSON: new TextEncoder().encode('{"type":"webauthn.create"}').buffer,
    clavePublica: buffer(0xff, 0xfe, 0x01),
    algoritmo: -7,
  };
  const cuerpo = cuerpoRegistro(creada, "  Windows Hello  ");
  assert.ok(cuerpo.ok);
  assert.deepEqual(JSON.parse(cuerpo.valor), {
    id: aB64url(creada.rawId),
    cliente: aB64url(creada.clientDataJSON),
    clave_publica: "//4B", // base64 estándar, como en APROBADORES_CONFIG
    algoritmo: -7,
    nombre: "Windows Hello",
  });
  // Sin la clave exportable o con un algoritmo que el backend no acepta: no se manda nada.
  assert.equal(cuerpoRegistro({ ...creada, clavePublica: null }, "x").ok, false);
  assert.equal(cuerpoRegistro({ ...creada, algoritmo: -35 }, "x").ok, false);
});

test("spec0014_e5_nombre_de_la_passkey", () => {
  assert.equal(nombrePasskey("  Llave \u0007USB\n "), "Llave USB");
  assert.equal(nombrePasskey("   "), "Passkey");
  assert.equal(nombrePasskey("x".repeat(60)).length, 40);
});

test("spec0014_e7_firma_desde_la_asercion", () => {
  const firma = firmaDecision(
    {
      rawId: buffer(1, 2, 3),
      authenticatorData: buffer(4, 5),
      clientDataJSON: buffer(6),
      signature: buffer(0xfb, 0xff),
    },
    DESAFIO.vence,
  );
  assert.deepEqual(firma, {
    credencial: "AQID",
    autenticador: "BAU",
    cliente: "Bg",
    firma: "-_8",
    vence: "2026-12-07T15:05:00Z",
  });
});

const PASSKEY: Passkey = {
  id: "c".repeat(22),
  nombre: "Windows Hello",
  algoritmo: -257,
  creada: "2026-12-07T15:00:00+00:00",
  bloque: { usuario: "ana", credenciales: [{ id: "c".repeat(22), algoritmo: -257, clave_publica: "MIIB" }] },
};

test("spec0014_e5_bloque_para_copiar", () => {
  const texto = bloqueParaCopiar(PASSKEY);
  assert.deepEqual(JSON.parse(texto), PASSKEY.bloque);
  assert.ok(texto.includes("\n  "), "con sangría, para pegar a mano");
  assert.equal(nombreAlgoritmo(-7), "ES256");
  assert.equal(nombreAlgoritmo(-8), "EdDSA");
  assert.equal(nombreAlgoritmo(-257), "RS256");
  assert.equal(nombreAlgoritmo(-1), "alg -1");
});

test("spec0014_sin_contexto_seguro_o_sin_webauthn", () => {
  assert.equal(sinSoporte({ seguro: true, api: true }), null);
  assert.match(sinSoporte({ seguro: false, api: true }) ?? "", /localhost/);
  assert.match(sinSoporte({ seguro: true, api: false }) ?? "", /no soporta/);
});

test("spec0014_e8_mensajes_del_navegador", () => {
  const error = (name: string) => new DOMException("detalle interno del navegador", name);
  assert.match(mensajeNavegador(error("NotAllowedError")), /sigue pendiente/);
  assert.match(mensajeNavegador(error("NotAllowedError"), true), /No se registró/);
  assert.match(mensajeNavegador(error("InvalidStateError")), /ya está registrada/);
  assert.match(mensajeNavegador(error("SecurityError")), /localhost/);
  assert.match(mensajeNavegador(error("NotSupportedError")), /algoritmos/);
  assert.match(mensajeNavegador(new Error("x")), /no respondió/);
  assert.match(mensajeNavegador("cualquier cosa"), /no respondió/);
  // Nunca el mensaje crudo.
  assert.ok(!mensajeNavegador(error("NotAllowedError")).includes("detalle interno"));
  assert.match(SIN_CREDENCIAL_EN_BROKER, /APROBADORES_CONFIG/);
});

test("spec0014_e8_mensajes_por_motivo", () => {
  assert.match(mensajeFirma("falta_firma"), /passkey/);
  assert.match(mensajeFirma("firma_vencida"), /venció/);
  assert.match(mensajeFirma("firma_credencial"), /APROBADORES_CONFIG/);
  assert.match(mensajeFirma("firma_desafio"), /no corresponde/);
  assert.match(mensajeFirma("firma_firma"), /no corresponde/);
  assert.match(mensajeFirma(null), /forma esperada/);
  assert.equal(tipoError({ detail: [{ loc: ["body", "firma"], msg: "x", type: "firma_vencida" }] }), "firma_vencida");
  assert.equal(tipoError({ detail: "texto" }), null);
  assert.equal(tipoError(null), null);
});

test("spec0014_e7_interpreta_el_desafio", () => {
  assert.deepEqual(interpretarDesafioFirma({ tipo: "ok", status: 200, cuerpo: DESAFIO }), { ok: true, valor: DESAFIO });
  const casos: [number, RegExp][] = [
    [503, /no se puede firmar/],
    [409, /ya no está pendiente/],
    [404, /no existe/],
    [401, /sesión venció/],
    [403, /rol/],
  ];
  for (const [status, mensaje] of casos) {
    const resultado = interpretarDesafioFirma({ tipo: "ok", status, cuerpo: null });
    assert.ok(!resultado.ok && mensaje.test(resultado.error), String(status));
  }
  assert.equal(interpretarDesafioFirma({ tipo: "sin_respuesta" }).ok, false);
  assert.equal(interpretarDesafioFirma({ tipo: "ok", status: 200, cuerpo: { ...DESAFIO, credenciales: [1] } }).ok, false);
});

test("spec0014_e5_interpreta_el_registro", () => {
  assert.deepEqual(interpretarDesafioRegistro({ tipo: "ok", status: 200, cuerpo: REGISTRO }), {
    ok: true,
    valor: REGISTRO,
  });
  assert.equal(interpretarDesafioRegistro({ tipo: "ok", status: 200, cuerpo: { ...REGISTRO, rp_id: 1 } }).ok, false);
  const saturado = interpretarDesafioRegistro({ tipo: "ok", status: 429, cuerpo: { detail: "Demasiados" } });
  assert.ok(!saturado.ok && saturado.error === "Demasiados");

  assert.deepEqual(interpretarRegistro({ tipo: "ok", status: 201, cuerpo: PASSKEY }), { ok: true, valor: PASSKEY });
  const tope = interpretarRegistro({ tipo: "ok", status: 409, cuerpo: { detail: "Llegaste al tope de 5" } });
  assert.ok(!tope.ok && tope.error.includes("tope"));
  const origen = interpretarRegistro({
    tipo: "ok",
    status: 422,
    cuerpo: { detail: [{ loc: ["body"], msg: "x", type: "registro_firma" }] },
  });
  assert.ok(!origen.ok && origen.error.includes("misma dirección"));
  const clave = interpretarRegistro({ tipo: "ok", status: 422, cuerpo: { detail: [{ type: "clave" }] } });
  assert.ok(!clave.ok && clave.error.includes("no acepta"));
  const forma = interpretarRegistro({ tipo: "ok", status: 422, cuerpo: { detail: "x" } });
  assert.ok(!forma.ok && forma.error.includes("forma inesperada"));
});

test("spec0014_e5_interpreta_la_lista_y_la_baja", () => {
  assert.deepEqual(interpretarPasskeys({ tipo: "ok", status: 200, cuerpo: { passkeys: [PASSKEY] } }), {
    ok: true,
    valor: [PASSKEY],
  });
  assert.equal(interpretarPasskeys({ tipo: "ok", status: 200, cuerpo: { passkeys: [{ id: 1 }] } }).ok, false);
  assert.equal(interpretarPasskeys({ tipo: "ok", status: 503, cuerpo: null }).ok, false);
  assert.deepEqual(interpretarBorrado({ tipo: "ok", status: 204, cuerpo: null }), { ok: true, valor: null });
  assert.equal(interpretarBorrado({ tipo: "ok", status: 404, cuerpo: null }).ok, false);
});

const VERIFICACION: EstadoVerificacion = {
  verificada: true,
  error: null,
  rp_id: "localhost",
  origenes: ["http://localhost:8000"],
  aprobadores: 1,
  credenciales: [PASSKEY.id],
  acciones_siempre: ["github.borrar_repo"],
};

test("spec0014_e12_lee_la_verificacion_y_si_el_broker_conoce_la_passkey", () => {
  assert.deepEqual(leerVerificacion(VERIFICACION), VERIFICACION);
  assert.equal(leerVerificacion(null), null);
  assert.equal(leerVerificacion(undefined), null);
  assert.equal(leerVerificacion({ ...VERIFICACION, credenciales: "x" }), null);
  assert.equal(enBroker(PASSKEY, VERIFICACION), true);
  assert.equal(enBroker({ id: "otra" }, VERIFICACION), false);
  assert.equal(enBroker(PASSKEY, { ...VERIFICACION, verificada: false }), null);
  assert.equal(enBroker(PASSKEY, null), null);
});
