import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  bloqueParaCopiar,
  cuerpoDesafioRegistro,
  idDelFragmento,
  interpretarDesafioRegistro,
  interpretarFirma,
  interpretarRegistro,
  leerVista,
  marcarInvisibles,
  MAX_VALOR,
  NO_CONOCIDA,
  parametrosVisibles,
  textoVisible,
  venceTexto,
} from "./pagina.ts";
import type { Respuesta, Vista } from "./pagina.ts";

const ok = (status: number, cuerpo: unknown): Respuesta => ({ tipo: "ok", status, cuerpo });
const ID = "s".repeat(32);

const VISTA: Vista = {
  agente: "soporte",
  accion: "github.borrar_repo",
  descripcion: "Borra un repositorio",
  metodo: "DELETE",
  host: "api.github.com",
  parametros: { owner: "acme", repo: "produccion" },
  vence: "2026-12-07T15:05:00Z",
  desafio: "d".repeat(43),
  rp_id: "localhost",
  credenciales: ["c".repeat(22)],
  firmante: null,
};

test("spec0015_p10_el_id_sale_del_fragmento", () => {
  assert.equal(idDelFragmento(`#${ID}`), ID);
  assert.equal(idDelFragmento(ID), ID);
  assert.equal(idDelFragmento(""), null);
  assert.equal(idDelFragmento("#corto"), null);
  assert.equal(idDelFragmento(`#${ID}/../x`), null);
  assert.equal(idDelFragmento(`#${"a".repeat(65)}`), null);
  assert.equal(idDelFragmento("#<img src=x onerror=alert(1)>aaaaaaaaaaaa"), null);
});

test("spec0015_p12_marca_invisibles_y_control", () => {
  assert.equal(marcarInvisibles("pro​duccion"), "pro⟨U+200B⟩duccion");
  assert.equal(marcarInvisibles("a‮b"), "a⟨U+202E⟩b"); // invierte el texto que sigue
  assert.equal(marcarInvisibles("x\u0000y\u001b[31m"), "x⟨U+0000⟩y⟨U+001B⟩[31m");
  assert.equal(marcarInvisibles(" 　﻿"), "⟨U+00A0⟩⟨U+3000⟩⟨U+FEFF⟩"); // espacios que engañan
  assert.equal(marcarInvisibles("x\u{e0041}"), "x⟨U+E0041⟩"); // etiqueta Unicode, fuera del BMP
  assert.equal(marcarInvisibles("x\r\ny"), "x⟨U+000D⟩\ny");
  // El espacio común, el salto de línea, el tabulador y el texto con tildes o emoji no cambian.
  assert.equal(marcarInvisibles("borrar el repo\n\tcañón 🚀"), "borrar el repo\n\tcañón 🚀");
});

test("spec0015_p12_corta_a_2000_con_aviso", () => {
  assert.deepEqual(textoVisible("web"), { texto: "web", cortado: false });
  assert.deepEqual(textoVisible("x".repeat(MAX_VALOR)), { texto: "x".repeat(MAX_VALOR), cortado: false });
  const largo = textoVisible("y".repeat(MAX_VALOR + 1));
  assert.equal(largo.cortado, true);
  assert.equal(largo.texto.length, MAX_VALOR);
  // Corta por punto de código: nunca deja medio emoji.
  const emoji = textoVisible("🚀".repeat(MAX_VALOR + 5));
  assert.equal(Array.from(emoji.texto).length, MAX_VALOR);
  assert.ok(!emoji.texto.endsWith("\ud83d"));
  // Lo que no es texto va en JSON y también se marca.
  assert.deepEqual(textoVisible(3), { texto: "3", cortado: false });
  assert.deepEqual(textoVisible(true), { texto: "true", cortado: false });
  assert.equal(textoVisible({ a: "x​y" }).texto, '{\n  "a": "x⟨U+200B⟩y"\n}');
  assert.equal(textoVisible(null).texto, "null");
});

test("spec0015_e3_parametros_como_texto", () => {
  const visibles = parametrosVisibles({ owner: "acme", "re​po": "<script>alert(1)</script>" });
  assert.deepEqual(visibles, [
    { clave: "owner", valor: { texto: "acme", cortado: false } },
    // El HTML queda como texto: lo pone `textContent`, nunca `innerHTML`.
    { clave: "re⟨U+200B⟩po", valor: { texto: "<script>alert(1)</script>", cortado: false } },
  ]);
  assert.deepEqual(parametrosVisibles({}), []);
});

test("spec0015_e3_cuando_vence", () => {
  const ahora = new Date(2026, 11, 7, 15, 0);
  assert.equal(venceTexto(new Date(2026, 11, 7, 15, 12, 30).toISOString(), ahora), "vence a las 15:12 (en 12 min)");
  assert.equal(venceTexto(new Date(2026, 11, 7, 15, 0, 30).toISOString(), ahora), "vence a las 15:00 (en menos de 1 min)");
  assert.equal(venceTexto(new Date(2026, 11, 7, 14, 59).toISOString(), ahora), "vencida");
  assert.equal(venceTexto("no-es-fecha", ahora), "");
});

test("spec0015_e3_lee_la_vista", () => {
  assert.deepEqual(leerVista(ok(200, VISTA)), { ok: true, valor: VISTA });
  assert.deepEqual(leerVista(ok(200, { ...VISTA, firmante: "ana" })), { ok: true, valor: { ...VISTA, firmante: "ana" } });
  for (const roto of [
    { ...VISTA, parametros: [] },
    { ...VISTA, credenciales: [1] },
    { ...VISTA, firmante: 3 },
    { ...VISTA, host: undefined },
    null,
  ]) {
    const resultado = leerVista(ok(200, roto));
    assert.ok(!resultado.ok && resultado.error.includes("inesperada"));
  }
  const desconocida = leerVista(ok(404, { detail: "x", codigo: "desconocida" }));
  assert.deepEqual(desconocida, { ok: false, error: NO_CONOCIDA });
  const casos: [Respuesta, RegExp][] = [
    [{ tipo: "sin_respuesta" }, /no responde/],
    [ok(429, null), /Demasiados/],
    [ok(503, { codigo: "config" }), /APROBADORES_CONFIG/],
    [ok(500, null), /inesperada del broker \(500\)/],
  ];
  for (const [respuesta, mensaje] of casos) {
    const resultado = leerVista(respuesta);
    assert.ok(!resultado.ok && mensaje.test(resultado.error));
  }
});

test("spec0015_e4_e5_interpreta_la_firma", () => {
  assert.deepEqual(interpretarFirma(ok(200, { usuario: "ana" })), { ok: true, valor: "ana" });
  const casos: [Respuesta, RegExp][] = [
    [ok(403, { codigo: "firma", motivo: "origen" }), /nunca en el dashboard/],
    [ok(403, { codigo: "firma", motivo: "credencial" }), /APROBADORES_CONFIG/],
    [ok(403, { codigo: "firma", motivo: "vencida" }), /venció/],
    [ok(403, { codigo: "firma", motivo: "desafio" }), /no corresponde/],
    [ok(403, { codigo: "firma", motivo: "firma" }), /no corresponde/],
    [ok(403, { codigo: "firma" }), /no corresponde/],
    [ok(403, { codigo: "firma", motivo: "constructor" }), /no corresponde/], // nada del prototipo
    [ok(403, { codigo: "origen", detail: "x" }), /desde esta dirección/],
    [ok(404, null), /no conoce/],
    [ok(409, { codigo: "ya_firmada" }), /ya está firmada/],
    [ok(415, null), /inesperada/],
    [ok(422, null), /inesperada/],
  ];
  for (const [respuesta, mensaje] of casos) {
    const resultado = interpretarFirma(respuesta);
    assert.ok(!resultado.ok && mensaje.test(resultado.error), JSON.stringify(respuesta));
  }
  assert.equal(interpretarFirma(ok(200, { usuario: 1 })).ok, false);
});

test("spec0015_p12_los_mensajes_no_muestran_lo_recibido", () => {
  const veneno = "<img src=x onerror=alert(1)>";
  const respuestas = [
    ok(403, { detail: veneno, codigo: veneno, motivo: veneno }),
    ok(404, { detail: veneno }),
    ok(409, { detail: veneno }),
    ok(422, { detail: veneno, codigo: veneno }),
    ok(503, { detail: veneno }),
    ok(418, { detail: veneno }),
  ];
  for (const respuesta of respuestas) {
    for (const resultado of [
      interpretarFirma(respuesta),
      leerVista(respuesta),
      interpretarDesafioRegistro(respuesta),
      interpretarRegistro(respuesta),
    ]) {
      assert.ok(!resultado.ok && !resultado.error.includes("onerror"));
    }
  }
});

test("spec0015_e9_pide_el_desafio_de_registro", () => {
  const cuerpo = cuerpoDesafioRegistro("  ana  ", " Windows​ Hello ");
  assert.ok(cuerpo.ok);
  assert.deepEqual(JSON.parse(cuerpo.valor), { usuario: "ana", nombre: "Windows Hello" });
  for (const usuario of ["", "an", "Ana", "1ana", "ana ana", "a".repeat(33)]) {
    const resultado = cuerpoDesafioRegistro(usuario, "x");
    assert.ok(!resultado.ok && resultado.error.includes("usuario del dashboard"), usuario);
  }
});

test("spec0015_e9_interpreta_el_registro", () => {
  const DESAFIO = { id: "r".repeat(32), desafio: "d", rp_id: "localhost", usuario: "ana", usuario_id: "u", nombre: "N" };
  assert.deepEqual(interpretarDesafioRegistro(ok(200, DESAFIO)), { ok: true, valor: DESAFIO });
  assert.equal(interpretarDesafioRegistro(ok(200, { ...DESAFIO, id: 1 })).ok, false);
  const nombre = interpretarDesafioRegistro(ok(422, { codigo: "nombre" }));
  assert.ok(!nombre.ok && nombre.error.includes("invisibles"));
  const forma = interpretarDesafioRegistro(ok(422, { codigo: "forma" }));
  assert.ok(!forma.ok && forma.error.includes("Revisa"));
  const tope = interpretarDesafioRegistro(ok(429, { codigo: "limite" }));
  assert.ok(!tope.ok && tope.error.includes("Demasiados"));

  const BLOQUE = { usuario: "ana", credenciales: [{ id: "c".repeat(22), algoritmo: -7, clave_publica: "MFkw", nombre: "N" }] };
  assert.deepEqual(interpretarRegistro(ok(200, { bloque: BLOQUE })), { ok: true, valor: BLOQUE });
  assert.equal(interpretarRegistro(ok(200, { bloque: [] })).ok, false);
  const casos: [Respuesta, RegExp][] = [
    [ok(404, { codigo: "desconocido" }), /5 minutos/],
    [ok(403, { codigo: "registro", motivo: "origen" }), /otra dirección/],
    [ok(403, { codigo: "registro", motivo: "registro" }), /no pudo verificar/],
    [ok(403, { codigo: "origen" }), /desde esta dirección/],
    [ok(422, { codigo: "forma" }), /forma inesperada/],
  ];
  for (const [respuesta, mensaje] of casos) {
    const resultado = interpretarRegistro(respuesta);
    assert.ok(!resultado.ok && mensaje.test(resultado.error), JSON.stringify(respuesta));
  }

  const texto = bloqueParaCopiar(BLOQUE);
  assert.deepEqual(JSON.parse(texto), BLOQUE);
  assert.ok(texto.includes("\n  "), "con sangría, para pegar a mano");
});

test("spec0015_e9_el_resultado_muestra_donde_va_el_bloque", () => {
  const html = readFileSync(new URL("../../firma.html", import.meta.url), "utf8");
  const inicio = html.indexOf('id="resultado-registro"');
  const resultado = html.slice(inicio, html.indexOf("</section>", inicio));
  assert.match(resultado, /no reemplaces el archivo/);
  // El esquema del archivo, con el lugar del bloque dentro de la lista.
  assert.match(resultado, /"rp_id"[\s\S]*"origenes_pagina"[\s\S]*"aprobadores": \[[\s\S]*aquí va el bloque[\s\S]*\]/);
});
