import assert from "node:assert/strict";
import { test } from "node:test";

import {
  estadoAccion,
  fichaAprobacion,
  fichaCanal,
  fichaFuente,
  fichaModo,
  interpretarEstado,
  leerVerificacion,
  lecturaSecreto,
  paginaDeFirma,
  pideFirma,
  resumen,
  usuarioEnBroker,
  verificacionDe,
} from "./secretos.ts";
import type { EstadoBroker, EstadoFuente } from "./secretos.ts";

const ESTADO: EstadoBroker = {
  configurado: true,
  error: null,
  acciones: [
    {
      id: "github.crear_issue",
      descripcion: "",
      secreto: "github_token",
      host: "api.github.com",
      bloqueada_por_egresos: false,
      disponible: true,
    },
    {
      id: "eco.query",
      descripcion: "",
      secreto: "eco_key",
      host: "eco.ejemplo",
      bloqueada_por_egresos: false,
      disponible: false,
    },
  ],
  agentes: [
    { id: "soporte", acciones: ["github.crear_issue"], max_por_minuto: 30, web: [], token_cargado: true },
  ],
  secretos: [{ nombre: "github_token", cargado: true, compartido: false, acciones: ["github.crear_issue"] }],
  avisos: [],
};

test("spec0003_e11_estado_200", () => {
  const resultado = interpretarEstado({ tipo: "ok", status: 200, cuerpo: ESTADO });
  assert.ok(resultado.ok);
  if (resultado.ok) assert.equal(resumen(resultado.estado), "1 de 2 acciones disponibles · 1 agentes");
});

test("spec0003_e11_401_y_sin_respuesta", () => {
  const sinToken = interpretarEstado({ tipo: "ok", status: 401, cuerpo: { detail: "x" } });
  const caida = interpretarEstado({ tipo: "sin_respuesta" });
  // SPEC-0009: un 401 ahora es la sesión de la persona que venció, no un token inválido.
  assert.ok(!sinToken.ok && sinToken.error.includes("sesión venció"));
  assert.ok(!caida.ok && caida.error.includes("no responde"));
});

test("spec0003_e11_forma_rara_no_se_muestra", () => {
  assert.equal(interpretarEstado({ tipo: "ok", status: 200, cuerpo: { configurado: "si" } }).ok, false);
});

test("spec0003_rf01_sin_configurar", () => {
  assert.equal(
    resumen({ ...ESTADO, configurado: false, acciones: [], agentes: [] }),
    "El Secret Broker no está configurado.",
  );
});

test("spec0004_e3_estado_de_cada_accion", () => {
  const [disponible, sinSecreto] = ESTADO.acciones;
  assert.ok(disponible && sinSecreto);
  assert.equal(estadoAccion(disponible), "Disponible");
  assert.equal(estadoAccion(sinSecreto), "Sin secreto cargado");
  assert.equal(
    estadoAccion({ ...disponible, secreto: null, bloqueada_por_egresos: true, disponible: false }),
    "Bloqueada por egresos",
  );
});

test("spec0010_e4_modo_integrado_avisa", () => {
  const ficha = fichaModo({ ...ESTADO, modo: "integrado", broker: null });
  assert.equal(ficha?.texto, "Modo integrado");
  assert.equal(ficha?.tono, "alerta");
});

test("spec0010_e17_broker_aparte_alcanzable", () => {
  const ficha = fichaModo({ ...ESTADO, modo: "aparte", broker: { alcanzable: true, error: null } });
  assert.equal(ficha?.texto, "Broker aparte");
  assert.equal(ficha?.tono, "permitir");
});

test("spec0010_e17_broker_aparte_caido_muestra_el_motivo", () => {
  const ficha = fichaModo({
    ...ESTADO,
    modo: "aparte",
    broker: { alcanzable: false, error: "Secret Broker no disponible" },
  });
  assert.equal(ficha?.tono, "bloquear");
  assert.equal(ficha?.detalle, "Secret Broker no disponible");
});

test("spec0010_api_anterior_sin_modo", () => {
  assert.equal(fichaModo(ESTADO), null);
});

const GESTOR: EstadoFuente = {
  tipo: "vault",
  alcanzable: true,
  error: null,
  lecturas: { github_token: "2026-12-02T23:50:01Z" },
  no_leidos: [],
  ignorados: [],
};

test("spec0011_e11_fuente_ausente_o_de_entorno", () => {
  assert.equal(fichaFuente(ESTADO), null);
  const entorno = fichaFuente({ ...ESTADO, fuente: { ...GESTOR, tipo: "entorno", alcanzable: null, lecturas: {} } });
  assert.equal(entorno?.tono, "neutro");
  assert.ok(entorno?.detalle.includes("reiniciarlo"));
});

test("spec0011_e11_gestor_bien_con_faltantes_y_caido", () => {
  assert.equal(fichaFuente({ ...ESTADO, fuente: GESTOR })?.tono, "permitir");
  const faltan = fichaFuente({ ...ESTADO, fuente: { ...GESTOR, no_leidos: ["eco_key"] } });
  assert.equal(faltan?.tono, "alerta");
  assert.ok(faltan?.detalle.includes("eco_key"));
  const caido = fichaFuente({
    ...ESTADO,
    fuente: { ...GESTOR, alcanzable: false, error: "el gestor no responde" },
  });
  assert.equal(caido?.texto, "Gestor sin respuesta");
  assert.equal(caido?.tono, "bloquear");
  assert.ok(caido?.detalle.includes("503"));
  const sinConfig = fichaFuente({ ...ESTADO, fuente: { ...GESTOR, alcanzable: null, error: "vault.json inválido" } });
  assert.equal(sinConfig?.texto, "Gestor sin acceso");
});

test("spec0011_e11_ultima_lectura_por_secreto", () => {
  const estado = { ...ESTADO, fuente: GESTOR };
  assert.equal(lecturaSecreto(estado, "github_token"), "leído 23:50:01 UTC");
  assert.equal(lecturaSecreto(estado, "eco_key"), null);
  assert.equal(lecturaSecreto(ESTADO, "github_token"), null);
  assert.equal(lecturaSecreto({ ...estado, fuente: { ...GESTOR, lecturas: { github_token: "<b>x</b>" } } }, "github_token"), null);
});

// SPEC-0015 P-13 (cambio intencional): `origenes` pasó a `pagina`, y se suman `usuarios`,
// `anuncios` y `firmas`.
const VERIFICADA = {
  verificada: true,
  error: null,
  rp_id: "localhost",
  pagina: "http://localhost:8002",
  usuarios: ["ana", "beto"],
  aprobadores: 2,
  credenciales: ["c".repeat(22)],
  acciones_siempre: ["github.borrar_repo"],
  anuncios: 3,
  firmas: 1,
};
const APARTE: EstadoBroker = { ...ESTADO, modo: "aparte", broker: { alcanzable: true, error: null } };

test("spec0014_e12_ficha_de_la_aprobacion_verificada", () => {
  const ficha = fichaAprobacion({ ...APARTE, aprobacion: VERIFICADA });
  assert.equal(ficha?.tono, "permitir");
  assert.ok(ficha?.detalle.includes("2 aprobadores") && ficha.detalle.includes("github.borrar_repo"));
  assert.equal(pideFirma({ ...APARTE, aprobacion: VERIFICADA }, { id: "github.borrar_repo" }), true);
  assert.equal(pideFirma({ ...APARTE, aprobacion: VERIFICADA }, { id: "github.crear_issue" }), false);
  assert.deepEqual(verificacionDe({ ...APARTE, aprobacion: VERIFICADA }), VERIFICADA);

  const invalida = fichaAprobacion({
    ...APARTE,
    aprobacion: { ...VERIFICADA, verificada: false, error: "APROBADORES_CONFIG inválido" },
  });
  assert.equal(invalida?.tono, "bloquear");
  assert.ok(invalida?.detalle.includes("niega"));

  const apagada = fichaAprobacion({ ...APARTE, aprobacion: { ...VERIFICADA, verificada: false, aprobadores: 0 } });
  assert.equal(apagada?.texto, "Aprobación sin firma");
  // Un broker anterior a SPEC-0014 no informa el bloque: lo mismo que apagada.
  assert.equal(fichaAprobacion(APARTE)?.texto, "Aprobación sin firma");
  assert.equal(pideFirma(APARTE, { id: "github.borrar_repo" }), false);
});

test("spec0014_e11_sin_ficha_en_modo_integrado_o_sin_broker", () => {
  assert.equal(fichaAprobacion({ ...ESTADO, modo: "integrado", aprobacion: VERIFICADA }), null);
  assert.equal(fichaAprobacion({ ...APARTE, broker: { alcanzable: false, error: "x" }, aprobacion: null }), null);
  assert.equal(verificacionDe(null), null);
});

test("spec0015_e11_la_ficha_dice_donde_se_firma_y_cuantos_anuncios_hay", () => {
  const ficha = fichaAprobacion({ ...APARTE, aprobacion: VERIFICADA });
  assert.ok(ficha?.detalle.includes("se firma en http://localhost:8002"));
  assert.ok(ficha?.detalle.includes("3 solicitudes anunciadas, 1 firmada"));
  const sinPagina = fichaAprobacion({ ...APARTE, aprobacion: { ...VERIFICADA, pagina: null } });
  assert.ok(sinPagina?.detalle.includes("no informa"));
});

test("spec0015_p13_lee_la_verificacion_nueva", () => {
  assert.deepEqual(leerVerificacion(VERIFICADA), VERIFICADA);
  assert.equal(leerVerificacion(null), null);
  assert.equal(leerVerificacion({ ...VERIFICADA, usuarios: [1] }), null);
  assert.equal(leerVerificacion({ ...VERIFICADA, anuncios: "3" }), null);
  // Un broker de SPEC-0014 (con `origenes` y sin `pagina`) no se lee: no hay dónde firmar.
  const { pagina: _pagina, usuarios: _usuarios, anuncios: _anuncios, firmas: _firmas, ...anterior } = VERIFICADA;
  assert.equal(leerVerificacion({ ...anterior, origenes: ["http://localhost:8000"] }), null);
});

test("spec0015_p13_la_pagina_solo_si_es_https_o_localhost", () => {
  assert.equal(paginaDeFirma(VERIFICADA), "http://localhost:8002");
  assert.equal(paginaDeFirma({ ...VERIFICADA, pagina: "https://firma.ejemplo.cl" }), "https://firma.ejemplo.cl");
  for (const pagina of [
    "http://firma.ejemplo.cl",
    "javascript:alert(1)",
    "https://firma.ejemplo.cl/x",
    "http://localhost:8002/",
    "https://a.cl\"><script>",
    null,
  ]) {
    assert.equal(paginaDeFirma({ ...VERIFICADA, pagina }), null, String(pagina));
  }
  assert.equal(paginaDeFirma({ ...VERIFICADA, verificada: false }), null);
  assert.equal(paginaDeFirma(null), null);
});

test("spec0015_e10_si_tu_usuario_esta_en_el_broker", () => {
  assert.equal(usuarioEnBroker("ana", VERIFICADA), true);
  assert.equal(usuarioEnBroker("carla", VERIFICADA), false);
  assert.equal(usuarioEnBroker("ana", { ...VERIFICADA, verificada: false }), null);
  assert.equal(usuarioEnBroker("ana", null), null);
});

const AHORA = new Date("2026-12-10T12:00:00Z");
const CANAL = {
  modo: "tls_mutuo",
  app_vence: "2027-03-10T00:00:00Z",
  broker_vence: "2027-03-09T00:00:00Z",
  ca_vence: "2031-12-10T00:00:00Z",
  pagina_https: false,
  error: null,
};

test("spec0016_e8_ficha_del_canal_con_sus_vencimientos", () => {
  const ficha = fichaCanal({ ...APARTE, canal: CANAL }, AHORA);
  assert.equal(ficha?.texto, "Canal con TLS mutuo");
  assert.equal(ficha?.tono, "permitir");
  assert.equal(ficha?.detalle, "Vencen: AgentGuard 2027-03-10 · broker 2027-03-09 · CA 2031-12-10.");
});

test("spec0016_e8_ambar_desde_14_dias_y_rojo_si_ya_vencio", () => {
  const tono = (broker_vence: string) => fichaCanal({ ...APARTE, canal: { ...CANAL, broker_vence } }, AHORA)?.tono;
  assert.equal(tono("2026-12-25T00:00:00Z"), "permitir");
  assert.equal(tono("2026-12-24T00:00:00Z"), "alerta");
  assert.equal(tono("2026-12-10T11:00:00Z"), "bloquear");
});

test("spec0016_e7_un_error_se_muestra_y_es_rojo_solo_si_el_broker_no_responde", () => {
  const canal = { ...CANAL, error: "BROKER_TLS_CERT: no es un certificado PEM" };
  const arriba = fichaCanal({ ...APARTE, canal }, AHORA);
  assert.equal(arriba?.tono, "alerta");
  assert.match(arriba?.detalle ?? "", /^BROKER_TLS_CERT: no es un certificado PEM\. Vencen:/);
  const caido = { ...APARTE, broker: { alcanzable: false, error: "Secret Broker no disponible" } };
  assert.equal(fichaCanal({ ...caido, canal }, AHORA)?.tono, "bloquear");
  assert.equal(fichaCanal({ ...caido, canal: CANAL }, AHORA)?.tono, "neutro");
});

test("spec0016_e10_canal_en_claro", () => {
  const canal = { ...CANAL, modo: "en_claro", app_vence: null, broker_vence: null, ca_vence: null };
  const ficha = fichaCanal({ ...APARTE, canal }, AHORA);
  assert.equal(ficha?.texto, "Canal en claro");
  assert.equal(ficha?.tono, "alerta");
});

test("spec0016_sin_ficha_si_no_hay_canal_o_no_tiene_la_forma", () => {
  assert.equal(fichaCanal(APARTE, AHORA), null);
  assert.equal(fichaCanal({ ...ESTADO, modo: "integrado", canal: CANAL }, AHORA), null);
  assert.equal(fichaCanal({ ...APARTE, canal: { modo: "otro" } }, AHORA), null);
  assert.equal(fichaCanal({ ...APARTE, canal: { ...CANAL, app_vence: 5 } }, AHORA), null);
});
