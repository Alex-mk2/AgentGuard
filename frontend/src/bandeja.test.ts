import assert from "node:assert/strict";
import { test } from "node:test";

import { resolverEnlace } from "./aprobacion.ts";
import type { Solicitud } from "./aprobacion.ts";
import {
  abierta,
  avisoDeEnlace,
  fusionar,
  idDelEnlace,
  intervaloRefresco,
  opinionDeTarjeta,
  quitar,
  REFRESCO_BANDEJA_MS,
  tarjetasDe,
  textoCierre,
  textoDesactualizada,
} from "./bandeja.ts";

function pendiente(id: string, extra: Partial<Solicitud> = {}): Solicitud {
  return {
    id,
    agente: "soporte",
    sesion: "abcdefgh…",
    destino: "github.crear_issue",
    metodo: "POST",
    motivo: "sesion_contaminada",
    origen: "web",
    senales: { "iny.instruccion": 1 },
    parametros: { titulo: id },
    estado: "pendiente",
    nota: null,
    decidida_por: null,
    creada: "2026-12-16T12:00:00+00:00",
    vence: new Date(2026, 11, 16, 20, 56).toISOString(),
    decidida: null,
    usada: null,
    ...extra,
  };
}

/** Lo que devuelve la API una vez decidida: sin parámetros ni señales (SPEC-0006 E14). */
function cerrada(id: string, estado: Solicitud["estado"], por: string | null = null): Solicitud {
  return pendiente(id, {
    estado,
    decidida_por: por,
    decidida: por ? new Date(2026, 11, 16, 21, 5).toISOString() : null,
    parametros: null,
    senales: {},
  });
}

const ids = (tarjetas: ReturnType<typeof tarjetasDe>) => tarjetas.map((t) => t.solicitud.id);

test("spec0025_e6_las_nuevas_van_al_final_y_ninguna_se_reordena", () => {
  const antes = tarjetasDe([pendiente("b"), pendiente("c")]);
  const despues = fusionar(antes, [pendiente("a"), pendiente("c"), pendiente("b"), pendiente("d")]);
  assert.deepEqual(ids(despues), ["b", "c", "a", "d"]);
  assert.deepEqual(despues.map((t) => t.recien), [false, false, true, true]);
});

test("spec0025_e6_las_decididas_no_entran_como_tarjetas", () => {
  assert.deepEqual(ids(tarjetasDe([cerrada("x", "negada", "ana"), pendiente("a")])), ["a"]);
  assert.deepEqual(ids(fusionar([], [cerrada("x", "negada", "ana")])), []);
});

test("spec0025_e6_una_pendiente_toma_los_datos_nuevos", () => {
  const opinion = { estado: "lista", marcas: ["destructiva"] } as const;
  const [t] = fusionar(tarjetasDe([pendiente("a")]), [pendiente("a", { opinion: { ...opinion, marcas: ["destructiva"] } })]);
  assert.deepEqual(t?.solicitud.opinion, opinion);
});

test("spec0025_e7_la_cerrada_se_queda_en_su_lugar_con_lo_que_mostraba", () => {
  const antes = tarjetasDe([pendiente("a"), pendiente("b")]);
  const despues = fusionar(antes, [pendiente("b"), cerrada("a", "vencida")]);
  assert.deepEqual(ids(despues), ["a", "b"]);
  const primera = despues[0]!;
  assert.equal(abierta(primera), false);
  assert.equal(primera.solicitud.estado, "vencida");
  assert.deepEqual(primera.solicitud.parametros, { titulo: "a" }); // no se encoge
  assert.deepEqual(primera.solicitud.senales, { "iny.instruccion": 1 });
});

test("spec0025_e7_la_que_ya_no_viene_queda_cerrada", () => {
  const [t] = fusionar(tarjetasDe([pendiente("a")]), []);
  assert.equal(abierta(t!), false);
  assert.equal(textoCierre(t!), "Ya no aparece en la bandeja");
});

test("spec0025_e7_una_cerrada_no_vuelve_a_abrirse", () => {
  const cerradas = fusionar(tarjetasDe([pendiente("a")]), [cerrada("a", "negada", "ana")]);
  assert.equal(abierta(fusionar(cerradas, [pendiente("a")])[0]!), false);
});

test("spec0025_e7_el_texto_dice_que_paso_y_quien", () => {
  const texto = (estado: Solicitud["estado"], por: string | null = null) =>
    textoCierre(fusionar(tarjetasDe([pendiente("a")]), [cerrada("a", estado, por)])[0]!);
  assert.equal(texto("negada", "luis"), "Negada por luis · 21:05");
  assert.equal(texto("aprobada", "luis"), "Aprobada por luis · 21:05");
  assert.equal(texto("usada", "luis"), "Aprobada por luis · 21:05");
  assert.equal(texto("vencida"), "Vencida · 20:56");
  // La API no guarda cuándo se canceló: su `vence` es una hora que todavía no llegó.
  assert.equal(texto("cancelada"), "Cancelada (sesión cerrada)");
  assert.equal(texto("cancelada", "luis"), "Cancelada (sesión cerrada)");
  assert.equal(texto("vencida", "luis"), "Aprobada por luis, venció sin usarse");
});

test("spec0025_e8_la_decidida_por_uno_sale_y_las_demas_cerradas_siguen", () => {
  const antes = fusionar(tarjetasDe([pendiente("a"), pendiente("b")]), [cerrada("a", "vencida"), pendiente("b")]);
  assert.deepEqual(ids(quitar(antes, "b")), ["a"]);
});

test("spec0025_actualizar_reconstruye_solo_con_las_pendientes", () => {
  assert.deepEqual(ids(tarjetasDe([cerrada("a", "vencida"), pendiente("b")])), ["b"]);
});

test("spec0025_d1_el_intervalo_cumple_los_5_segundos", () => {
  assert.ok(REFRESCO_BANDEJA_MS <= 4000); // deja 1 s para que llegue la respuesta
  assert.equal(intervaloRefresco([pendiente("a")]), REFRESCO_BANDEJA_MS);
  assert.equal(intervaloRefresco(null), REFRESCO_BANDEJA_MS);
  assert.equal(intervaloRefresco([pendiente("a", { opinion: { estado: "consultando", marcas: [] } })]), 3000);
});

test("spec0025_d5_el_aviso_del_enlace_no_repite_lo_que_dice_la_tarjeta", () => {
  const enlace = { tipo: "prefijo", prefijo: "aaaaaaaa" } as const;
  const id = "aaaaaaaa-1";
  const final = cerrada(id, "negada", "ana");
  const resultado = resolverEnlace(enlace, [final]);
  // Con tarjeta a la vista (se cerró mientras se miraba), sin aviso encima; sin tarjeta, con aviso.
  assert.equal(avisoDeEnlace(resultado, fusionar(tarjetasDe([pendiente(id)]), [final])), null);
  assert.match(avisoDeEnlace(resultado, []) ?? "", /ya no está pendiente/);
  assert.equal(idDelEnlace(resultado), id); // sigue resaltada: no cambia de tamaño
  assert.equal(idDelEnlace(resolverEnlace(enlace, [pendiente(id)])), id);
  assert.equal(idDelEnlace(null), null);
  assert.equal(avisoDeEnlace(null, []), null);
  assert.match(avisoDeEnlace(resolverEnlace(enlace, []), []) ?? "", /no aparece/);
});

test("spec0025_e9_dice_desde_que_hora", () => {
  assert.equal(
    textoDesactualizada(new Date(2026, 11, 16, 9, 5)),
    "Puede estar desactualizada desde las 09:05",
  );
});

test("spec0025_e17_la_opinion_llega_aunque_la_tarjeta_ya_este_cerrada", () => {
  const consultando = { estado: "consultando", marcas: [] as string[] } as const;
  const abierta1 = tarjetasDe([pendiente("a", { opinion: consultando })]);
  const final = cerrada("a", "negada", "ana");
  const cerradas = fusionar(abierta1, [{ ...final, opinion: consultando }]);
  assert.match(opinionDeTarjeta(cerradas[0]!)?.texto ?? "", /antes de que respondiera/);
  const lista = { estado: "lista", marcas: ["dirige"] } as const;
  const luego = fusionar(cerradas, [{ ...final, opinion: { ...lista, marcas: ["dirige"] } }]);
  assert.deepEqual(luego[0]?.solicitud.opinion, lista);
  assert.equal(opinionDeTarjeta(luego[0]!)?.texto, "El modelo marcó:");
});
