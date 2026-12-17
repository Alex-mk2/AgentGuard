import assert from "node:assert/strict";
import { test } from "node:test";

import {
  cifras,
  cuerpoDecision,
  decididas,
  enlaceFirma,
  esperaOpinion,
  esRiesgosa,
  estadoPuerta,
  horaDe,
  interpretarDecision,
  interpretarEstado,
  interpretarSolicitudes,
  leerEnlace,
  MARCAS_POSIBLES,
  nombreEstado,
  nombreMotivo,
  parametrosVisibles,
  pendientes,
  pideFirma,
  resolverEnlace,
  resumenBandeja,
  resumenOpinion,
  textoCerrada,
  tiempoRestante,
  tonoEstado,
  vistaOpinion,
} from "./aprobacion.ts";
import type { EstadoAprobacion, Opinion, Solicitud } from "./aprobacion.ts";

function solicitud(estado: Solicitud["estado"], motivo: Solicitud["motivo"] = "sesion_contaminada"): Solicitud {
  return {
    id: `id-${estado}`,
    agente: "soporte",
    sesion: "abcdefgh…",
    destino: "github.crear_issue",
    metodo: "POST",
    motivo,
    origen: motivo === "siempre" ? null : "web",
    senales: { "iny.instruccion": 1 },
    parametros: estado === "pendiente" ? { titulo: "<script>x</script>", n: 3, anidado: { a: 1 } } : null,
    estado,
    nota: null,
    decidida_por: null,
    creada: "2026-11-26T12:00:00+00:00",
    vence: "2026-11-26T12:15:00+00:00",
    decidida: null,
    usada: null,
  };
}

const BANDEJA = [solicitud("pendiente"), solicitud("usada"), solicitud("pendiente", "siempre")];

test("spec0006_e5_interpreta_la_bandeja", () => {
  const ok = interpretarSolicitudes({ tipo: "ok", status: 200, cuerpo: { solicitudes: BANDEJA } });
  assert.deepEqual(ok, { ok: true, valor: BANDEJA });
  assert.equal(interpretarSolicitudes({ tipo: "ok", status: 401, cuerpo: null }).ok, false);
  const caida = interpretarSolicitudes({ tipo: "ok", status: 503, cuerpo: null });
  assert.ok(!caida.ok && caida.error.includes("no disponible"));
  assert.equal(interpretarSolicitudes({ tipo: "sin_respuesta" }).ok, false);
  assert.equal(interpretarSolicitudes({ tipo: "ok", status: 200, cuerpo: { solicitudes: [{ id: 1 }] } }).ok, false);
});

test("spec0006_e5_separa_y_resume", () => {
  assert.equal(pendientes(BANDEJA).length, 2);
  assert.deepEqual(
    decididas(BANDEJA).map((s) => s.estado),
    ["usada"],
  );
  assert.equal(resumenBandeja(BANDEJA), "2 solicitudes pendientes");
  assert.equal(resumenBandeja([BANDEJA[0]!]), "1 solicitud pendiente");
  assert.equal(resumenBandeja([]), "Sin solicitudes pendientes");
});

test("spec0006_e7_parametros_como_texto_plano", () => {
  assert.deepEqual(parametrosVisibles(BANDEJA[0]!.parametros), [
    ["titulo", "<script>x</script>"],
    ["n", "3"],
    ["anidado", '{"a":1}'],
  ]);
  assert.deepEqual(parametrosVisibles(null), []);
});

test("spec0006_e7_motivo_y_riesgo", () => {
  assert.equal(esRiesgosa(BANDEJA[0]!), true);
  assert.equal(esRiesgosa(BANDEJA[2]!), false);
  assert.match(nombreMotivo(BANDEJA[0]!), /contaminada por: web/);
  assert.match(nombreMotivo(BANDEJA[2]!), /siempre/);
  assert.equal(nombreEstado("usada"), "Aprobada y ejecutada");
});

test("spec0006_e11_tiempo_restante", () => {
  const vence = "2026-11-26T12:15:00+00:00";
  assert.equal(tiempoRestante(vence, new Date("2026-11-26T12:02:30+00:00")), "vence en 12 min");
  assert.equal(tiempoRestante(vence, new Date("2026-11-26T12:14:30+00:00")), "vence en menos de 1 min");
  assert.equal(tiempoRestante(vence, new Date("2026-11-26T12:15:00+00:00")), "vencida");
});

test("spec0006_e6_cuerpo_de_la_decision", () => {
  assert.equal(cuerpoDecision("aprobar", "  "), '{"decision":"aprobar"}');
  assert.equal(cuerpoDecision("negar", " no corresponde "), '{"decision":"negar","nota":"no corresponde"}');
  assert.equal(JSON.parse(cuerpoDecision("negar", "x".repeat(800))).nota.length, 500);
});

test("spec0006_e6_interpreta_la_decision", () => {
  const decidida = { ...solicitud("aprobada") };
  assert.deepEqual(interpretarDecision({ tipo: "ok", status: 200, cuerpo: decidida }), { ok: true, valor: decidida });
  const ya = interpretarDecision({ tipo: "ok", status: 409, cuerpo: null });
  assert.ok(!ya.ok && ya.error.includes("ya no está pendiente"));
  assert.equal(interpretarDecision({ tipo: "ok", status: 404, cuerpo: null }).ok, false);
});

test("spec0006_e15_interpreta_el_estado", () => {
  const estado = {
    configurado: true,
    error: null,
    minutos_decision: 15,
    minutos_boleto: 5,
    notificar: null,
    contadores: null,
    avisos: [],
  };
  assert.deepEqual(interpretarEstado({ tipo: "ok", status: 200, cuerpo: estado }), { ok: true, valor: estado });
  assert.equal(interpretarEstado({ tipo: "ok", status: 200, cuerpo: { configurado: "si" } }).ok, false);
});

function estadoCon(contadores: Record<string, number> | null, configurado = true): EstadoAprobacion {
  return { configurado, error: null, minutos_decision: 15, minutos_boleto: 5, notificar: null, contadores, avisos: [] };
}

test("diseno_verde_solo_para_lo_permitido_y_rojo_solo_para_lo_negado", () => {
  assert.equal(tonoEstado("pendiente"), "alerta");
  assert.equal(tonoEstado("aprobada"), "permitir");
  assert.equal(tonoEstado("usada"), "permitir");
  assert.equal(tonoEstado("negada"), "bloquear");
  assert.equal(tonoEstado("vencida"), "neutro");
  assert.equal(tonoEstado("cancelada"), "neutro");
});

test("diseno_cifras_salen_de_los_contadores_de_la_base", () => {
  const lista = cifras(estadoCon({ pendiente: 2, aprobada: 1, usada: 2, negada: 1, vencida: 1, cancelada: 1 }), []);
  assert.deepEqual(
    lista.map((c) => [c.id, c.valor]),
    // SPEC-0025 E10: las canceladas ya no se suman a «Vencidas».
    [["pendientes", 2], ["aprobadas", 3], ["negadas", 1], ["cerradas", 1]],
  );
  assert.equal(lista[1]?.detalle, "2 ejecutadas");
  assert.equal(lista[3]?.detalle, "1 cancelada aparte");
});

test("spec0025_e11_vencidas_cuenta_solo_lo_vencido", () => {
  const demo = cifras(estadoCon({ negada: 1, cancelada: 1 }), [])[3];
  assert.deepEqual([demo?.valor, demo?.detalle], [0, "1 cancelada aparte"]);
  assert.equal(cifras(estadoCon({ cancelada: 2 }), [])[3]?.detalle, "2 canceladas aparte");
  assert.equal(cifras(estadoCon({ vencida: 3 }), [])[3]?.detalle, "nadie decidió a tiempo");
});

test("diseno_cifras_sin_base_cuentan_la_lista", () => {
  const lista = cifras(estadoCon(null), [solicitud("pendiente"), solicitud("usada"), solicitud("negada")]);
  assert.deepEqual(lista.map((c) => c.valor), [1, 1, 1, 0]);
  assert.equal(lista[1]?.detalle, "1 ejecutada");
  assert.deepEqual(cifras(null, []).map((c) => c.valor), [0, 0, 0, 0]);
});

test("diseno_estado_de_la_puerta", () => {
  assert.equal(estadoPuerta(estadoCon({})).tono, "permitir");
  assert.equal(estadoPuerta(estadoCon(null)).tono, "alerta");
  assert.equal(estadoPuerta(estadoCon({}, false)).tono, "bloquear");
  assert.equal(estadoPuerta(null).tono, "neutro");
});

test("diseno_hora_de_la_decision_o_del_vencimiento", () => {
  const local = new Date(2026, 10, 27, 20, 56).toISOString();
  const nueve = new Date(2026, 10, 27, 9, 5).toISOString();
  assert.equal(horaDe({ estado: "negada", decidida: local, vence: "x" }), "20:56");
  assert.equal(horaDe({ estado: "vencida", decidida: null, vence: nueve }), "09:05");
  assert.equal(horaDe({ estado: "vencida", decidida: null, vence: "no-es-fecha" }), "—");
  // SPEC-0025: una aprobada que venció muestra cuándo venció; de una cancelada no se sabe.
  assert.equal(horaDe({ estado: "vencida", decidida: local, vence: nueve }), "09:05");
  assert.equal(horaDe({ estado: "cancelada", decidida: null, vence: nueve }), "—");
});

// SPEC-0015 (cambio intencional): la decisión ya no lleva la firma de la passkey ni hay `422` por
// firma (`falta_firma`, `firma_*`). Se firma en la página del broker y aprobar pregunta al broker.

test("spec0015_la_decision_nunca_lleva_firma", () => {
  assert.deepEqual(JSON.parse(cuerpoDecision("aprobar", " ok ")), { decision: "aprobar", nota: "ok" });
  assert.deepEqual(JSON.parse(cuerpoDecision("negar", "")), { decision: "negar" });
  assert.equal(pideFirma({ requiere_firma: true }), true);
  assert.equal(pideFirma({ requiere_firma: false }), false);
  assert.equal(pideFirma({}), false); // una API anterior a SPEC-0014
});

test("spec0015_e2_enlace_a_la_pagina_del_broker", () => {
  const id = "AbC_-".repeat(6) + "xy";
  // El id va en el fragmento: no llega a ningún log ni a un Referer (P-10).
  assert.equal(enlaceFirma("http://localhost:8002", id), `http://localhost:8002/firmar#${id}`);
  assert.equal(enlaceFirma("https://firma.ejemplo.cl", "a/b?c"), "https://firma.ejemplo.cl/firmar#a%2Fb%3Fc");
  assert.equal(enlaceFirma(null, id), null);
});

test("spec0015_e6_aprobar_sin_firma_dice_por_que", () => {
  const casos: [unknown, RegExp][] = [
    [{ detail: "Todavía no la firmaste en el broker", tipo: "sin_firma" }, /Revisar y firmar en el broker/],
    [
      { detail: "El broker no conoce esta solicitud (¿se reinició?): se vuelve a anunciar", tipo: "sin_firma" },
      /reintenta la acción/,
    ],
    [{ detail: "La firmó otra persona en el broker", tipo: "otro_firmante" }, /quien la firmó/],
    [{ detail: "La solicitud ya no está pendiente" }, /ya no está pendiente/],
    [{ detail: "x", tipo: "constructor" }, /ya no está pendiente/], // nada del prototipo
  ];
  for (const [cuerpo, mensaje] of casos) {
    const resultado = interpretarDecision({ tipo: "ok", status: 409, cuerpo });
    assert.ok(!resultado.ok && mensaje.test(resultado.error), JSON.stringify(cuerpo));
  }
  const sinBroker = interpretarDecision({
    tipo: "ok",
    status: 503,
    cuerpo: { detail: "El broker no responde: no se puede comprobar la firma" },
  });
  assert.ok(!sinBroker.ok && sinBroker.error.includes("sigue pendiente"));
  // Un 503 de la base sigue con el mensaje de siempre.
  const base = interpretarDecision({ tipo: "ok", status: 503, cuerpo: { detail: "Servicio no disponible" } });
  assert.ok(!base.ok && base.error.includes("no disponible"));
});

// ---------- SPEC-0021: el enlace del aviso ----------

function conId(id: string, estado: Solicitud["estado"], extra: Partial<Solicitud> = {}): Solicitud {
  return { ...solicitud(estado), id, ...extra };
}

test("SPEC-0021 RF-04: leerEnlace acepta solo un prefijo de 8 caracteres", () => {
  assert.deepEqual(leerEnlace(""), { tipo: "ninguno" });
  assert.deepEqual(leerEnlace("?otra=1"), { tipo: "ninguno" });
  assert.deepEqual(leerEnlace("?solicitud=ab12CD34"), { tipo: "prefijo", prefijo: "ab12CD34" });
  assert.deepEqual(leerEnlace("?x=1&solicitud=_b-2CD3z"), { tipo: "prefijo", prefijo: "_b-2CD3z" });
  for (const mala of [
    "?solicitud=",
    "?solicitud=ab12CD3", // de menos
    "?solicitud=ab12CD345", // de más
    "?solicitud=ab12CD3%20", // espacio
    "?solicitud=ab12CD3%0A", // salto de línea al final
    "?solicitud=%3Cscript%3E", // HTML
    "?solicitud=ab12CD3ñ",
    "?solicitud=ab12CD34&solicitud=ab12CD35", // repetido
    "?solicitud=ab12CD34&solicitud=",
  ]) {
    assert.deepEqual(leerEnlace(mala), { tipo: "invalido" }, mala);
  }
});

test("SPEC-0021 E3: una pendiente con ese prefijo se resalta", () => {
  const lista = [conId("aaaaaaaaXXXX", "pendiente"), conId("bbbbbbbbYYYY", "pendiente")];
  assert.deepEqual(resolverEnlace({ tipo: "prefijo", prefijo: "bbbbbbbb" }, lista), {
    tipo: "pendiente",
    id: "bbbbbbbbYYYY",
  });
});

test("SPEC-0021 E3: dos con el mismo prefijo no resaltan ninguna", () => {
  const lista = [conId("aaaaaaaa1", "pendiente"), conId("aaaaaaaa2", "pendiente")];
  const resultado = resolverEnlace({ tipo: "prefijo", prefijo: "aaaaaaaa" }, lista);
  assert.equal(resultado?.tipo, "aviso");
  // También cuenta la que ya se decidió: no se confunde una con otra.
  const mezcla = [conId("aaaaaaaa1", "pendiente"), conId("aaaaaaaa2", "negada")];
  assert.equal(resolverEnlace({ tipo: "prefijo", prefijo: "aaaaaaaa" }, mezcla)?.tipo, "aviso");
});

test("SPEC-0021 E4: una decidida, vencida o usada dice su estado y quién decidió", () => {
  for (const estado of ["aprobada", "negada", "vencida", "usada", "cancelada"] as const) {
    const lista = [conId("cccccccc1", estado, { decidida_por: estado === "negada" ? "ana" : null })];
    const resultado = resolverEnlace({ tipo: "prefijo", prefijo: "cccccccc" }, lista);
    assert.equal(resultado?.tipo, "cerrada", estado);
  }
  const negada = conId("cccccccc1", "negada", {
    decidida_por: "ana",
    decidida: "2026-11-26T12:30:00+00:00",
  });
  const texto = textoCerrada(negada);
  assert.ok(texto.includes("«soporte»") && texto.includes("POST github.crear_issue"));
  assert.ok(texto.includes(nombreEstado("negada")) && texto.includes("por ana") && texto.includes(horaDe(negada)));
  // Vencida: nadie decidió, no inventa un «por».
  assert.ok(!textoCerrada(conId("cccccccc1", "vencida")).includes(" por "));
});

test("SPEC-0021 E5: un prefijo desconocido, inválido o sin enlace no resalta nada ni repite el valor", () => {
  const lista = [conId("aaaaaaaa1", "pendiente")];
  assert.equal(resolverEnlace({ tipo: "ninguno" }, lista), null);

  const desconocida = resolverEnlace({ tipo: "prefijo", prefijo: "zzzzzzzz" }, lista);
  assert.equal(desconocida?.tipo, "aviso");
  const vacia = resolverEnlace({ tipo: "prefijo", prefijo: "zzzzzzzz" }, []);
  assert.equal(vacia?.tipo, "aviso");
  const invalida = resolverEnlace({ tipo: "invalido" }, lista);
  assert.equal(invalida?.tipo, "aviso");

  for (const resultado of [desconocida, vacia, invalida]) {
    assert.ok(resultado?.tipo === "aviso" && !resultado.texto.includes("zzzzzzzz"));
  }
});

test("SPEC-0021 RF-05: el estado acepta enlace_aviso presente o ausente, pero booleano", () => {
  const base = {
    configurado: true,
    error: null,
    minutos_decision: 15,
    minutos_boleto: 5,
    notificar: "avisos.aprobacion",
    contadores: null,
    avisos: [],
  };
  assert.equal(interpretarEstado({ tipo: "ok", status: 200, cuerpo: base }).ok, true);
  assert.equal(interpretarEstado({ tipo: "ok", status: 200, cuerpo: { ...base, enlace_aviso: true } }).ok, true);
  assert.equal(interpretarEstado({ tipo: "ok", status: 200, cuerpo: { ...base, enlace_aviso: "si" } }).ok, false);
});

// ---------- Opinión del modelo (SPEC-0022) ----------

const opinion = (estado: Opinion["estado"], ...marcas: string[]): Opinion => ({ estado, marcas });

test("SPEC-0022 RF-01: sin pedirla no se muestra nada", () => {
  assert.equal(vistaOpinion(undefined), null);
  assert.equal(resumenOpinion(undefined), "—");
});

test("SPEC-0022 E4: consultando, sin opinión y con marcas", () => {
  assert.match(vistaOpinion(opinion("consultando"))?.texto ?? "", /Consultando/);
  assert.match(vistaOpinion(opinion("sin_opinion"))?.texto ?? "", /sin opinión/);
  const marcada = vistaOpinion(opinion("lista", "destructiva", "dirige"));
  assert.equal(marcada?.marcas.length, 2);
  assert.match(marcada?.marcas[0] ?? "", /borrar/);
  assert.equal(resumenOpinion(opinion("lista", "datos_sensibles")), "datos sensibles");
});

test("SPEC-0022 E3: sin marcas nunca dice que es segura", () => {
  const vista = vistaOpinion(opinion("lista"));
  assert.match(vista?.texto ?? "", /no significa que la acción sea segura/);
  assert.equal(resumenOpinion(opinion("lista")), "sin marcas");
});

test("SPEC-0022: una marca desconocida se ignora y no cuenta como «no marcó nada»", () => {
  assert.equal(vistaOpinion(opinion("lista", "destructiva", "toString"))?.marcas.length, 1);
  assert.match(vistaOpinion(opinion("lista", "segura"))?.texto ?? "", /sin opinión/);
  assert.equal(resumenOpinion(opinion("lista", "segura")), "sin opinión");
});

test("SPEC-0022 E6: se vuelve a pedir solo mientras una pendiente esté consultando", () => {
  const pendiente = { ...solicitud("pendiente"), opinion: opinion("consultando") };
  assert.equal(esperaOpinion([pendiente]), true);
  assert.equal(esperaOpinion([{ ...pendiente, opinion: opinion("lista") }]), false);
  assert.equal(esperaOpinion([{ ...solicitud("negada"), opinion: opinion("consultando") }]), false);
  assert.equal(esperaOpinion([solicitud("pendiente")]), false);
});

test("SPEC-0022: la bandeja acepta la opinión y rechaza una mal formada", () => {
  const leer = (valor: unknown) =>
    interpretarSolicitudes({
      tipo: "ok",
      status: 200,
      cuerpo: { solicitudes: [{ ...solicitud("pendiente"), opinion: valor }] },
    }).ok;
  assert.equal(leer(opinion("lista", "dirige")), true);
  assert.equal(leer({ estado: "segura", marcas: [] }), false);
  assert.equal(leer({ estado: "lista", marcas: [1] }), false);
});

test("spec0025_e17_el_molde_cubre_todas_las_marcas", () => {
  const todas = vistaOpinion(opinion("lista", "datos_sensibles", "destructiva", "dirige"));
  assert.deepEqual(todas?.marcas, MARCAS_POSIBLES);
});

test("spec0025_el_enlace_a_una_aprobada_que_vencio_no_dice_vencida_por_nadie", () => {
  const texto = textoCerrada({ ...solicitud("vencida"), decidida_por: "maria" });
  assert.match(texto, /Aprobada por maria, venció sin usarse$/);
  assert.doesNotMatch(textoCerrada(solicitud("cancelada")), /·/);
});
