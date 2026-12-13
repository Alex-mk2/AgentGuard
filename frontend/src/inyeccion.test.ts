import assert from "node:assert/strict";
import { test } from "node:test";

import {
  describirSegundaOpinion,
  interpretarCierre,
  interpretarInyeccion,
  nombreModo,
  nombreOrigen,
  nombreRegla,
  puedeCerrar,
  resumenInyeccion,
  rutaCierre,
  sesionesOrdenadas,
  textoConfirmacion,
  tonoSegundaOpinion,
  totalBloqueos,
} from "./inyeccion.ts";
import type { EstadoInyeccion, SesionEstado } from "./inyeccion.ts";

function sesion(agente: string, contaminada: boolean): SesionEstado {
  return {
    id: `${agente}-sesion…`,
    agente,
    implicita: false,
    acotada: false,
    contaminada,
    origen: contaminada ? "web" : null,
    desde: contaminada ? "2026-11-26T12:00:00+00:00" : null,
  };
}

const ESTADO: EstadoInyeccion = {
  configurado: true,
  error: null,
  reglas: [
    { id: "iny.invisible", modo: "marcar", detecciones: 2 },
    { id: "iny.rol", modo: "bloquear", detecciones: 0 },
  ],
  marcadores: 1,
  ttl_minutos: 30,
  origenes_confiables: { soporte: ["memoria"] },
  sesiones: [sesion("soporte", false), sesion("lector", true), sesion("analista", true)],
  contadores: {
    sesiones_activas: 3,
    sesiones_contaminadas: 2,
    contaminaciones: 2,
    bloqueos_sesion_contaminada: 4,
    bloqueos_fuera_de_sesion: 1,
    bloqueos_contenido: 0,
  },
  avisos: [],
};

test("spec0005_e12_estado_200", () => {
  const resultado = interpretarInyeccion({ tipo: "ok", status: 200, cuerpo: ESTADO });
  assert.ok(resultado.ok);
  if (resultado.ok) {
    assert.equal(
      resumenInyeccion(resultado.estado),
      "3 sesiones activas · 2 contaminadas · 5 acciones contenidas desde el arranque",
    );
  }
});

test("spec0005_e12_singular", () => {
  const una: EstadoInyeccion = {
    ...ESTADO,
    sesiones: [sesion("lector", true)],
    contadores: { sesiones_activas: 1, sesiones_contaminadas: 1, bloqueos_sesion_contaminada: 1 },
  };
  assert.equal(resumenInyeccion(una), "1 sesión activa · 1 contaminada · 1 acción contenida desde el arranque");
  assert.equal(totalBloqueos(una), 1);
});

test("spec0005_e12_401_sin_respuesta_y_forma_rara", () => {
  const sinToken = interpretarInyeccion({ tipo: "ok", status: 401, cuerpo: { detail: "x" } });
  const caida = interpretarInyeccion({ tipo: "sin_respuesta" });
  // SPEC-0009: un 401 ahora es la sesión de la persona que venció, no un token inválido.
  assert.ok(!sinToken.ok && sinToken.error.includes("sesión venció"));
  assert.ok(!caida.ok && caida.error.includes("no responde"));
  assert.equal(interpretarInyeccion({ tipo: "ok", status: 200, cuerpo: { configurado: true } }).ok, false);
  assert.equal(interpretarInyeccion({ tipo: "ok", status: 503, cuerpo: ESTADO }).ok, false);
});

test("spec0005_e13_contaminadas_primero", () => {
  assert.deepEqual(
    sesionesOrdenadas(ESTADO.sesiones).map((s) => s.agente),
    ["analista", "lector", "soporte"],
  );
  assert.equal(ESTADO.sesiones[0]?.agente, "soporte"); // no muta el original
});

test("spec0005_e13_nombres_legibles", () => {
  assert.equal(nombreRegla("iny.oculto"), "Texto oculto en HTML");
  assert.equal(nombreRegla("iny.nueva"), "iny.nueva");
  assert.equal(nombreOrigen("herramienta"), "Respuesta de una acción");
  assert.equal(nombreOrigen(null), "—");
  assert.equal(nombreModo("marcar"), "Marca y entrega");
});

// ---------- SPEC-0013: segunda opinión ----------

const OPINION = {
  activa: true,
  modelo: "qwen3:4b",
  error: null,
  triada: true,
  inyeccion: true,
  consultas: 5,
  respondidas: 3,
  sin_opinion: { caido: 0, tiempo: 2, invalida: 0 },
  sumo: 1,
  cache: 4,
  fondo: { pendientes: 1, descartadas: 0 },
};

test("spec0013_e13_opinion_activa", () => {
  const texto = describirSegundaOpinion(OPINION);
  assert.match(texto, /^Activa con «qwen3:4b» en inspección y Tríada: 5 consultas, 3 respondidas, 2 sin opinión/);
  assert.match(texto, /2 por tiempo/);
  assert.match(texto, /sumó 1 vez\./);
  assert.match(texto, /Desde la caché: 4\. En segundo plano: 1 pendiente, 0 descartadas\.$/);
  assert.equal(tonoSegundaOpinion(OPINION), "permitir");
});

test("spec0013_e13_opinion_apagada_o_invalida", () => {
  assert.match(describirSegundaOpinion(undefined), /^Apagada: solo deciden las reglas/);
  const invalida = { ...OPINION, activa: false, modelo: null, error: "opinion.json inválido" };
  assert.match(describirSegundaOpinion(invalida), /configuración inválida: opinion\.json inválido/);
  assert.equal(tonoSegundaOpinion(invalida), "bloquear");
  assert.equal(tonoSegundaOpinion(undefined), "neutro");
});

test("spec0013_e6_nombre_de_iny_modelo", () => {
  assert.equal(nombreRegla("iny.modelo"), "Segunda opinión del modelo");
});

// ---------- SPEC-0017 E9: cerrar la sesión implícita ----------

const APROBADOR = { usuario: "ana", nombre: "Ana", rol: "aprobador" } as const;
const LECTOR = { usuario: "luis", nombre: "Luis", rol: "lector" } as const;
const IMPLICITA: SesionEstado = {
  ...sesion("soporte", true),
  id: "implicita:soporte",
  implicita: true,
};

test("SPEC-0017 E9: solo un aprobador cierra, y solo la implícita", () => {
  assert.equal(puedeCerrar(APROBADOR, IMPLICITA), true);
  assert.equal(puedeCerrar(LECTOR, IMPLICITA), false);
  assert.equal(puedeCerrar(APROBADOR, sesion("soporte", true)), false); // explícita o MCP: la cierra su runtime
});

test("SPEC-0017 E9: la ruta lleva el id codificado", () => {
  assert.equal(rutaCierre(IMPLICITA), "/inyeccion/sesiones/implicita%3Asoporte");
});

test("SPEC-0017 E9: la confirmación dice qué se recupera y qué se cancela", () => {
  const contaminada = textoConfirmacion(IMPLICITA);
  assert.match(contaminada, /contaminada \(web\)/);
  assert.match(contaminada, /recupera las acciones con efecto/);
  assert.match(contaminada, /solicitudes de aprobación pendientes/);
  assert.match(contaminada, /implícita de soporte/);
  const limpia = textoConfirmacion({ ...IMPLICITA, contaminada: false, origen: null, desde: null });
  assert.doesNotMatch(limpia, /contaminada/);
});

test("SPEC-0017 E9: cada respuesta del cierre tiene su mensaje", () => {
  assert.deepEqual(interpretarCierre({ tipo: "ok", status: 204, cuerpo: null }), { ok: true });
  const fallos = [
    [{ tipo: "sin_respuesta" }, /no responde/],
    [{ tipo: "ok", status: 401, cuerpo: null }, /vuelve a entrar/],
    [{ tipo: "ok", status: 403, cuerpo: null }, /rol no permite/],
    [{ tipo: "ok", status: 404, cuerpo: null }, /ya no estaba activa/],
    [{ tipo: "ok", status: 503, cuerpo: null }, /sigue como estaba/],
    [{ tipo: "ok", status: 500, cuerpo: null }, /inesperada.*500/],
  ] as const;
  for (const [respuesta, patron] of fallos) {
    const resultado = interpretarCierre(respuesta);
    assert.equal(resultado.ok, false);
    if (!resultado.ok) assert.match(resultado.error, patron);
  }
});
