// El ciclo de actualización de la bandeja (SPEC-0025), sin React ni DOM: el reloj, la visibilidad y el
// cliente REST se le pasan, así las pruebas ven lo que hace la pantalla y no solo sus piezas.
//
// Tres reglas: la actualización automática solo lee y no renueva la sesión; una respuesta atrasada no
// reemplaza datos más nuevos; y con solicitudes pendientes a la vista, nada de lo que llegue solo les
// cambia de lugar los botones.

import type { Respuesta } from "./api/cliente.ts";
import {
  cuerpoDecision,
  interpretarDecision,
  interpretarEstado,
  interpretarSolicitudes,
  pendientes,
  resolverEnlace,
} from "./aprobacion.ts";
import type { Decision, Enlace, EstadoAprobacion, EstadoSolicitud, Solicitud } from "./aprobacion.ts";
import {
  abierta,
  ACTIVAR_BOTONES_MS,
  avisoDeEnlace,
  fusionar,
  idDelEnlace,
  quitar,
  tarjetasDe,
} from "./bandeja.ts";
import type { Tarjeta } from "./bandeja.ts";
import { interpretarEstado as interpretarBroker, paginaDeFirma, verificacionDe } from "./secretos.ts";
import type { EstadoVerificacion } from "./secretos.ts";

export interface Vista {
  solicitudes: Solicitud[] | null; // null hasta la primera lista buena
  estado: EstadoAprobacion | null;
  tarjetas: Tarjeta[]; // lo que se ve, con las cerradas mientras se miraba
  verificacion: EstadoVerificacion | null;
  buscandoFirma: boolean; // el broker todavía no respondió
  error: string | null;
  viejaDesde: Date | null; // E9
  consultando: boolean; // la primera carga o «Actualizar»
  idEnlace: string | null; // SPEC-0021: la tarjeta resaltada
  avisoEnlace: string | null;
}

export const VISTA_INICIAL: Vista = {
  solicitudes: null,
  estado: null,
  tarjetas: [],
  verificacion: null,
  buscandoFirma: true,
  error: null,
  viejaDesde: null,
  consultando: true,
  idEnlace: null,
  avisoEnlace: null,
};

export interface Puertos {
  obtener: (ruta: string) => Promise<Respuesta>;
  consultaAutomatica: (ruta: string) => Promise<Respuesta>; // no renueva la sesión (E14)
  enviar: (ruta: string, cuerpo: string) => Promise<Respuesta>;
  programar: (tarea: () => void, ms: number) => void;
  ahora: () => Date;
  visible: () => boolean;
  alCambiar: (vista: Vista) => void;
  alContar: (pendientes: number) => void; // el contador del menú
}

export interface Ciclo {
  /** `reconstruir` (entrar y «Actualizar») deja solo las pendientes. */
  consultar: (opciones?: { sola?: boolean; reconstruir?: boolean }) => Promise<void>;
  /** Lo que hace el temporizador, y la vuelta a la pestaña. */
  latido: () => void;
  /** `null` si se decidió; si no, por qué. */
  decidir: (id: string, decision: Decision, nota: string) => Promise<string | null>;
}

export function crearCiclo(enlace: Enlace, puertos: Puertos): Ciclo {
  let vista = VISTA_INICIAL;
  let version = 0; // una consulta nueva descarta las que iban en camino
  let enCamino = 0; // la automática no se suma a otra
  let brokerEnCamino = false;
  let porReconstruir = false; // lo pidió la persona y todavía no se aplicó
  let datosDe: Date | null = null; // la última respuesta completa

  function publicar(cambios: Partial<Vista>): void {
    vista = { ...vista, ...cambios };
    puertos.alCambiar(vista);
  }

  function enLaPagina(tarjetas: Tarjeta[], solicitudes: Solicitud[]) {
    const resultado = resolverEnlace(enlace, solicitudes);
    return {
      idEnlace: idDelEnlace(resultado) ?? vista.idEnlace,
      avisoEnlace: avisoDeEnlace(resultado, tarjetas),
    };
  }

  // SPEC-0015 P-13: la dirección de la página de firma la informa el broker. Va aparte: si tarda, la
  // lista no espera (E1); su sitio en la tarjeta ya está reservado (E17).
  async function consultarFirma(pedir: Puertos["obtener"], sola: boolean): Promise<void> {
    if (brokerEnCamino) return;
    brokerEnCamino = true;
    const informe = interpretarBroker(await pedir("/secretos/estado"));
    brokerEnCamino = false;
    if (informe.ok || !sola || vista.buscandoFirma) {
      publicar({ verificacion: verificacionDe(informe.ok ? informe.estado : null), buscandoFirma: false });
    }
  }

  /** Alguna tarjeta pide firma y no se sabe dónde firmarla. */
  function faltaFirma(): boolean {
    return (
      paginaDeFirma(vista.verificacion) === null &&
      vista.tarjetas.some((t) => abierta(t) && t.solicitud.requiere_firma === true)
    );
  }

  async function consultar({ sola = false, reconstruir = false } = {}): Promise<void> {
    if (reconstruir) {
      porReconstruir = true;
      publicar({ consultando: true });
    }
    const mia = ++version;
    const pedir = sola ? puertos.consultaAutomatica : puertos.obtener;
    if (!sola || faltaFirma()) void consultarFirma(pedir, sola);

    enCamino += 1;
    const [bandeja, resumen] = await Promise.all([pedir("/aprobacion/solicitudes"), pedir("/aprobacion/estado")]);
    enCamino -= 1;
    if (mia !== version) return;

    const rehacer = porReconstruir;
    porReconstruir = false;
    const lista = interpretarSolicitudes(bandeja);
    if (!lista.ok) {
      // Con datos a la vista se conservan y se dice desde cuándo son; sin ellos, el error.
      publicar(datosDe ? { viejaDesde: datosDe, consultando: false } : { error: lista.error, consultando: false });
      return;
    }
    const datos = interpretarEstado(resumen);
    if (datos.ok || datosDe === null) datosDe = puertos.ahora();

    const tarjetas = rehacer ? tarjetasDe(lista.valor) : fusionar(vista.tarjetas, lista.valor);
    const yaEstaban = new Set(vista.tarjetas.map((t) => t.solicitud.id));
    const llegadas = new Set(tarjetas.filter((t) => t.recien && !yaEstaban.has(t.solicitud.id)).map((t) => t.solicitud.id));
    // E17: con botones que se pueden estar por pulsar, lo de arriba de las tarjetas no cambia solo.
    const quieta = sola && vista.tarjetas.some(abierta);
    const nuevo = datos.ok ? datos.valor : vista.estado;
    publicar({
      solicitudes: lista.valor,
      tarjetas,
      estado: quieta ? vista.estado && nuevo && { ...nuevo, avisos: vista.estado.avisos } : nuevo,
      ...(quieta ? {} : enLaPagina(tarjetas, lista.valor)),
      error: null,
      viejaDesde: datos.ok ? null : datosDe,
      consultando: false,
    });
    puertos.alContar(pendientes(lista.valor).length);
    if (llegadas.size > 0) puertos.programar(() => activar(llegadas), ACTIVAR_BOTONES_MS); // E16
  }

  function activar(ids: ReadonlySet<string>): void {
    publicar({ tarjetas: vista.tarjetas.map((t) => (ids.has(t.solicitud.id) ? { ...t, recien: false } : t)) });
  }

  function latido(): void {
    if (puertos.visible() && enCamino === 0) void consultar({ sola: true });
  }

  async function decidir(id: string, decision: Decision, nota: string): Promise<string | null> {
    const resultado = interpretarDecision(
      await puertos.enviar(`/aprobacion/solicitudes/${encodeURIComponent(id)}/decision`, cuerpoDecision(decision, nota)),
    );
    if (resultado.ok && vista.solicitudes !== null) {
      // E8: las demás no se tocan. Lo decidido se anota ya: si la relectura falla, nada se contradice.
      const solicitudes = vista.solicitudes.map((s) => (s.id === id ? resultado.valor : s));
      const tarjetas = quitar(vista.tarjetas, id);
      publicar({
        solicitudes,
        tarjetas,
        estado: anotarDecision(vista.estado, resultado.valor.estado),
        ...enLaPagina(tarjetas, solicitudes),
      });
      puertos.alContar(pendientes(solicitudes).length);
    }
    await consultar();
    return resultado.ok ? null : resultado.error;
  }

  return { consultar, latido, decidir };
}

function anotarDecision(estado: EstadoAprobacion | null, nuevo: EstadoSolicitud): EstadoAprobacion | null {
  if (!estado?.contadores) return estado;
  const contadores = { ...estado.contadores };
  contadores["pendiente"] = Math.max(0, (contadores["pendiente"] ?? 0) - 1);
  contadores[nuevo] = (contadores[nuevo] ?? 0) + 1;
  return { ...estado, contadores };
}
