// Lo que hace la pantalla al actualizarse, con una API de mentira cuyas respuestas se pueden retener
// para cambiar el orden en que llegan.
import assert from "node:assert/strict";
import { test } from "node:test";

import type { Respuesta } from "./api/cliente.ts";
import { leerEnlace } from "./aprobacion.ts";
import type { Solicitud } from "./aprobacion.ts";
import { abierta, ACTIVAR_BOTONES_MS } from "./bandeja.ts";
import { crearCiclo, VISTA_INICIAL } from "./cicloBandeja.ts";
import type { Vista } from "./cicloBandeja.ts";

const LISTA = "/aprobacion/solicitudes";
const ESTADO = "/aprobacion/estado";
const BROKER = "/secretos/estado";
const PAGINA = "http://localhost:8002";

function pendiente(id: string, extra: Partial<Solicitud> = {}): Solicitud {
  return {
    id,
    agente: "soporte",
    sesion: "abcdefgh…",
    destino: "github.crear_issue",
    metodo: "POST",
    motivo: "sesion_contaminada",
    origen: "web",
    senales: {},
    parametros: { titulo: id },
    estado: "pendiente",
    nota: null,
    decidida_por: null,
    creada: "2026-12-17T12:00:00+00:00",
    vence: "2026-12-17T12:10:00+00:00",
    decidida: null,
    usada: null,
    ...extra,
  };
}

const vencida = (s: Solicitud): Solicitud => ({ ...s, estado: "vencida", parametros: null });

function informeBroker(conAprobacion: boolean): unknown {
  return {
    configurado: true,
    acciones: [],
    agentes: [],
    secretos: [],
    avisos: [],
    ...(conAprobacion && {
      aprobacion: {
        verificada: true,
        error: null,
        rp_id: "localhost",
        pagina: PAGINA,
        usuarios: ["ana"],
        aprobadores: 1,
        credenciales: [],
        acciones_siempre: [],
        anuncios: 0,
        firmas: 0,
      },
    }),
  };
}

const asentar = () => new Promise<void>((listo) => setImmediate(listo));

function montar(busqueda = "") {
  const api = {
    solicitudes: [] as Solicitud[],
    avisos: [] as string[],
    broker: informeBroker(true),
    caidas: new Set<string>(),
    retener: new Set<string>(),
  };
  const retenidas: { ruta: string; soltar: () => void }[] = [];
  const pedidos: { ruta: string; automatica: boolean }[] = [];
  const contados: number[] = [];
  const programadas: { tarea: () => void; ms: number }[] = [];
  const pantalla = { vista: VISTA_INICIAL as Vista, visible: true };

  function cuerpoDe(ruta: string): unknown {
    if (ruta === LISTA) return { solicitudes: api.solicitudes };
    if (ruta === BROKER) return api.broker;
    const contadores: Record<string, number> = {};
    for (const s of api.solicitudes) contadores[s.estado] = (contadores[s.estado] ?? 0) + 1;
    return {
      configurado: true,
      error: null,
      minutos_decision: 10,
      minutos_boleto: 10,
      notificar: null,
      contadores,
      avisos: api.avisos,
    };
  }

  // La respuesta se fija al pedirla, como una lectura de la base, y puede entregarse más tarde.
  function pedir(ruta: string, automatica: boolean): Promise<Respuesta> {
    pedidos.push({ ruta, automatica });
    const respuesta: Respuesta = {
      tipo: "ok",
      status: api.caidas.has(ruta) ? 503 : 200,
      cuerpo: structuredClone(cuerpoDe(ruta)),
    };
    if (!api.retener.has(ruta)) return Promise.resolve(respuesta);
    return new Promise((listo) => retenidas.push({ ruta, soltar: () => listo(respuesta) }));
  }

  const ciclo = crearCiclo(leerEnlace(busqueda), {
    obtener: (ruta) => pedir(ruta, false),
    consultaAutomatica: (ruta) => pedir(ruta, true),
    enviar: (ruta) => {
      const id = ruta.split("/")[3] ?? "";
      api.solicitudes = api.solicitudes.map((s) =>
        s.id === id ? { ...s, estado: "negada", decidida_por: "ana", parametros: null } : s,
      );
      const cuerpo = api.solicitudes.find((s) => s.id === id);
      return Promise.resolve({ tipo: "ok", status: 200, cuerpo: structuredClone(cuerpo) });
    },
    programar: (tarea, ms) => programadas.push({ tarea, ms }),
    ahora: () => new Date(2026, 11, 17, 9, 5),
    visible: () => pantalla.visible,
    alCambiar: (vista) => (pantalla.vista = vista),
    alContar: (n) => contados.push(n),
  });

  return {
    api,
    ciclo,
    pedidos,
    contados,
    programadas,
    pantalla,
    async entrar(...solicitudes: Solicitud[]) {
      api.solicitudes = solicitudes;
      await ciclo.consultar({ reconstruir: true });
      await asentar();
      pedidos.length = 0;
    },
    async latido() {
      ciclo.latido();
      await asentar();
    },
    async soltar(ruta: string) {
      const i = retenidas.findIndex((r) => r.ruta === ruta);
      assert.notEqual(i, -1, `no hay respuesta retenida de ${ruta}`);
      retenidas.splice(i, 1)[0]!.soltar();
      await asentar();
    },
    ids: () => pantalla.vista.tarjetas.map((t) => t.solicitud.id),
  };
}

test("spec0025_e14_solo_lo_que_pide_la_persona_renueva_la_sesion", async () => {
  const m = montar();
  await m.entrar(pendiente("a"));
  await m.latido();
  assert.deepEqual(m.pedidos, [
    { ruta: LISTA, automatica: true },
    { ruta: ESTADO, automatica: true },
  ]);
  m.pedidos.length = 0;
  await m.ciclo.consultar({ reconstruir: true });
  assert.ok(m.pedidos.length > 0 && m.pedidos.every((p) => !p.automatica));
});

test("spec0025_e3_con_la_pestana_oculta_no_consulta", async () => {
  const m = montar();
  await m.entrar(pendiente("a"));
  m.pantalla.visible = false;
  await m.latido();
  assert.deepEqual(m.pedidos, []);
  m.pantalla.visible = true;
  await m.latido();
  assert.equal(m.pedidos.length, 2);
});

test("spec0025_rf02_no_hay_dos_automaticas_a_la_vez", async () => {
  const m = montar();
  await m.entrar(pendiente("a"));
  m.api.retener.add(LISTA);
  await m.latido();
  await m.latido();
  assert.equal(m.pedidos.filter((p) => p.ruta === LISTA).length, 1);
});

test("spec0025_rf02_una_respuesta_atrasada_no_reemplaza_la_nueva", async () => {
  const m = montar();
  await m.entrar(pendiente("a"));
  m.api.retener.add(LISTA);
  await m.latido(); // lee solo «a»
  m.api.retener.clear();
  m.api.solicitudes = [pendiente("a"), pendiente("b")];
  await m.ciclo.consultar();
  await m.soltar(LISTA);
  assert.deepEqual(m.ids(), ["a", "b"]);
  assert.equal(m.pantalla.vista.solicitudes?.length, 2);
});

test("spec0025_e16_la_que_llega_sola_espera_un_segundo", async () => {
  const m = montar();
  await m.entrar(pendiente("a"));
  assert.equal(m.pantalla.vista.tarjetas[0]?.recien, false);
  m.api.solicitudes = [pendiente("a"), pendiente("b")];
  await m.latido();
  assert.deepEqual(m.pantalla.vista.tarjetas.map((t) => t.recien), [false, true]);
  assert.deepEqual(m.programadas.map((p) => p.ms), [ACTIVAR_BOTONES_MS]);
  await m.latido(); // no vuelve a empezar la cuenta
  assert.equal(m.programadas.length, 1);
  m.programadas[0]!.tarea();
  assert.equal(m.pantalla.vista.tarjetas[1]?.recien, false);
});

test("spec0025_e8_decidir_mientras_actualizar_consulta_no_anula_la_actualizacion", async () => {
  const m = montar();
  await m.entrar(pendiente("a"), pendiente("b"));
  m.api.solicitudes = [vencida(pendiente("a")), pendiente("b")];
  await m.latido(); // «a» queda cerrada en su lugar
  assert.deepEqual(m.ids(), ["a", "b"]);
  m.api.retener.add(LISTA);
  void m.ciclo.consultar({ reconstruir: true });
  m.api.retener.clear();
  await m.ciclo.decidir("b", "negar", "");
  await m.soltar(LISTA);
  assert.deepEqual(m.ids(), []);
  assert.equal(m.pantalla.vista.consultando, false);
});

test("spec0025_e6_un_actualizar_que_fallo_no_hace_que_la_automatica_quite_tarjetas", async () => {
  const m = montar();
  await m.entrar(pendiente("a"));
  m.api.solicitudes = [vencida(pendiente("a"))];
  await m.latido();
  m.api.caidas.add(LISTA);
  await m.ciclo.consultar({ reconstruir: true });
  m.api.caidas.clear();
  await m.latido();
  assert.deepEqual(m.ids(), ["a"]);
});

test("spec0025_e1_un_broker_lento_no_atrasa_la_lista", async () => {
  const m = montar();
  m.api.retener.add(BROKER);
  m.api.solicitudes = [pendiente("a", { requiere_firma: true })];
  void m.ciclo.consultar({ reconstruir: true }); // sin esperarla: si la lista esperara al broker, fallaría
  await asentar();
  assert.deepEqual(m.ids(), ["a"]);
  assert.equal(m.pantalla.vista.buscandoFirma, true);
  await m.latido(); // no se suma otra petición al broker
  assert.equal(m.pedidos.filter((p) => p.ruta === BROKER).length, 1);
  await m.soltar(BROKER);
  assert.equal(m.pantalla.vista.buscandoFirma, false);
  assert.equal(m.pantalla.vista.verificacion?.pagina, PAGINA);
});

test("spec0025_la_pagina_de_firma_se_vuelve_a_pedir_solo_mientras_haga_falta", async () => {
  const m = montar();
  m.api.broker = informeBroker(false);
  await m.entrar(pendiente("a", { requiere_firma: true }));
  m.api.broker = informeBroker(true);
  await m.latido();
  assert.equal(m.pantalla.vista.verificacion?.pagina, PAGINA);
  m.pedidos.length = 0;
  await m.latido();
  assert.ok(m.pedidos.every((p) => p.ruta !== BROKER));
});

test("spec0025_sin_nada_que_firmar_no_se_pregunta_al_broker", async () => {
  const m = montar();
  m.api.broker = informeBroker(false);
  await m.entrar(pendiente("a"));
  await m.latido();
  assert.ok(m.pedidos.every((p) => p.ruta !== BROKER));
});

test("spec0025_e9_con_la_base_caida_no_cambia_lo_de_arriba", async () => {
  const m = montar();
  await m.entrar(pendiente("a"));
  const antes = m.pantalla.vista.estado;
  m.api.caidas.add(LISTA);
  m.api.avisos = ["La base no responde: lo que pida aprobación responde 503."];
  await m.latido();
  assert.deepEqual(m.pantalla.vista.estado, antes);
  assert.equal(m.pantalla.vista.viejaDesde?.getHours(), 9);
  assert.equal(m.pantalla.vista.error, null);
  assert.deepEqual(m.ids(), ["a"]);
});

test("spec0025_e17_con_pendientes_un_aviso_nuevo_espera_a_actualizar", async () => {
  const m = montar();
  await m.entrar(pendiente("a"));
  m.api.avisos = ["algo"];
  await m.latido();
  assert.deepEqual(m.pantalla.vista.estado?.avisos, []);
  await m.ciclo.consultar({ reconstruir: true });
  assert.deepEqual(m.pantalla.vista.estado?.avisos, ["algo"]);
});

test("spec0025_e17_sin_botones_que_mover_el_aviso_se_muestra_solo", async () => {
  const m = montar();
  await m.entrar();
  m.api.avisos = ["algo"];
  await m.latido();
  assert.deepEqual(m.pantalla.vista.estado?.avisos, ["algo"]);
});

test("spec0025_e17_la_del_enlace_que_sale_de_la_lista_no_agrega_un_aviso", async () => {
  const m = montar("?solicitud=aaaaaaaa");
  await m.entrar(pendiente("aaaaaaaa-1"), pendiente("b"));
  assert.equal(m.pantalla.vista.idEnlace, "aaaaaaaa-1");
  m.api.solicitudes = [pendiente("b")];
  await m.latido();
  assert.equal(m.pantalla.vista.avisoEnlace, null);
  assert.equal(m.pantalla.vista.idEnlace, "aaaaaaaa-1");
  assert.equal(abierta(m.pantalla.vista.tarjetas[0]!), false);
});

test("spec0025_si_la_relectura_falla_lo_decidido_no_se_contradice", async () => {
  const m = montar();
  await m.entrar(pendiente("a"));
  m.api.caidas.add(LISTA);
  assert.equal(await m.ciclo.decidir("a", "negar", ""), null);
  assert.deepEqual(m.ids(), []);
  assert.equal(m.pantalla.vista.solicitudes?.[0]?.estado, "negada");
  assert.equal(m.pantalla.vista.estado?.contadores?.["pendiente"], 0);
  assert.equal(m.pantalla.vista.estado?.contadores?.["negada"], 1);
  assert.equal(m.contados.at(-1), 0);
});

test("spec0025_si_la_primera_carga_falla_se_dice_y_se_reintenta", async () => {
  const m = montar();
  m.api.caidas.add(LISTA);
  await m.entrar(pendiente("a"));
  assert.notEqual(m.pantalla.vista.error, null);
  assert.equal(m.pantalla.vista.solicitudes, null);
  m.api.caidas.clear();
  await m.latido();
  assert.equal(m.pantalla.vista.error, null);
  assert.deepEqual(m.ids(), ["a"]);
});
