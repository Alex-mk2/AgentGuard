import { useEffect, useRef, useState } from "react";

import { consultaAutomatica, enviar, obtener } from "../api/cliente.ts";
import { Actualizar, Cifras, Esqueleto, Ficha, TituloPagina, Vacio } from "../componentes.tsx";
import {
  cifras,
  decididas,
  enlaceFirma,
  esRiesgosa,
  estadoPuerta,
  horaDe,
  leerEnlace,
  MARCAS_POSIBLES,
  MAX_NOTA,
  nombreEstado,
  nombreMotivo,
  parametrosVisibles,
  pideFirma,
  resumenOpinion,
  resumenBandeja,
  tiempoRestante,
  tonoEstado,
} from "../aprobacion.ts";
import type { Decision, EstadoAprobacion, Solicitud } from "../aprobacion.ts";
import { abierta, intervaloRefresco, opinionDeTarjeta, textoCierre, textoDesactualizada } from "../bandeja.ts";
import type { Tarjeta } from "../bandeja.ts";
import { crearCiclo, VISTA_INICIAL } from "../cicloBandeja.ts";
import type { Ciclo } from "../cicloBandeja.ts";
import { EVENTO_PENDIENTES, puedeDecidir } from "../identidad.ts";
import type { Persona } from "../identidad.ts";
import { nombreRegla } from "../inyeccion.ts";
import { paginaDeFirma } from "../secretos.ts";
import { TuPasskey } from "./TuPasskey.tsx";

/** Lo que se ve donde irá la dirección de la página de firma; el más largo fija el alto (E17). */
const SIN_PAGINA = "El broker no informa su página de firma: no se puede firmar ahora. Puedes negar la solicitud.";

/** Bandeja de aprobación humana (SPEC-0006 E5–E7, E15). Carga con la sesión de la persona (SPEC-0009).
 *
 * SPEC-0021: el aviso trae `?solicitud=<prefijo>`. Se lee una vez al montar y se resuelve en cada render
 * contra la lista, así tras decidir la tarjeta pasa sola a «ya no está pendiente». Abrir el enlace no
 * decide nada: la decisión sigue siendo un botón de la tarjeta.
 *
 * SPEC-0025: se actualiza sola mientras está visible. El ciclo está en `cicloBandeja.ts` y las reglas
 * de qué tarjeta se queda y dónde, en `bandeja.ts`; aquí solo se pinta. */
export function Aprobacion({ persona }: { persona: Persona }) {
  const [vista, setVista] = useState(VISTA_INICIAL);
  const [ciclo] = useState(() =>
    crearCiclo(leerEnlace(window.location.search), {
      obtener,
      consultaAutomatica,
      enviar,
      programar: (tarea, ms) => void window.setTimeout(tarea, ms),
      ahora: () => new Date(),
      visible: () => document.visibilityState === "visible",
      alCambiar: setVista,
      alContar: (n) => window.dispatchEvent(new CustomEvent(EVENTO_PENDIENTES, { detail: n })),
    }),
  );
  const { solicitudes, estado, verificacion, error, viejaDesde, consultando } = vista;

  useEffect(() => {
    void ciclo.consultar({ reconstruir: true });
  }, [ciclo]);

  // E1, E3: cada pocos segundos, y de inmediato al volver a la pestaña.
  const intervalo = intervaloRefresco(solicitudes);
  useEffect(() => {
    const reloj = window.setInterval(ciclo.latido, intervalo);
    document.addEventListener("visibilitychange", ciclo.latido);
    return () => {
      window.clearInterval(reloj);
      document.removeEventListener("visibilitychange", ciclo.latido);
    };
  }, [ciclo, intervalo]);

  const puerta = solicitudes ? estadoPuerta(estado) : null;
  const linea = viejaDesde ? { texto: textoDesactualizada(viejaDesde), tono: "alerta" } : puerta;

  return (
    <>
      <TituloPagina
        titulo="Aprobación humana"
        bajada={
          <>
            Las acciones irreversibles, las que tocan el plano de control y las de una sesión contaminada esperan
            aquí una decisión. Una aprobación vale una sola vez y solo para esa acción exacta; si nadie decide, vence
            y se niega.
            {linea && (
              <span className={`linea-estado en-una-linea tono-${linea.tono}`} title={linea.texto}>
                <span className="punto" aria-hidden="true" />
                <span className="texto">{linea.texto}</span>
              </span>
            )}
          </>
        }
      >
        <Actualizar
          consultando={consultando}
          cargado={solicitudes !== null}
          alEnviar={() => void ciclo.consultar({ reconstruir: true })}
        />
      </TituloPagina>

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      {solicitudes ? (
        <Bandeja
          solicitudes={solicitudes}
          tarjetas={vista.tarjetas}
          estado={estado}
          pagina={paginaDeFirma(verificacion)}
          buscandoFirma={vista.buscandoFirma}
          decidir={ciclo.decidir}
          decide={puedeDecidir(persona)}
          idEnlace={vista.idEnlace}
          aviso={vista.avisoEnlace}
        />
      ) : consultando ? (
        <Esqueleto filas={4} />
      ) : (
        !error && (
          <Vacio icono="aprobacion" titulo="Sin datos todavía">
            Aquí esperan las acciones que necesitan que una persona las apruebe o las niegue.
          </Vacio>
        )
      )}

      {puedeDecidir(persona) && <TuPasskey usuario={persona.usuario} verificacion={verificacion} />}
    </>
  );
}

interface PropsBandeja {
  solicitudes: Solicitud[];
  tarjetas: Tarjeta[]; // SPEC-0025: lo que se ve en pantalla, con las cerradas mientras se miraba
  estado: EstadoAprobacion | null;
  pagina: string | null; // SPEC-0015: el origen de la página de firma del broker
  buscandoFirma: boolean;
  decidir: Ciclo["decidir"];
  decide: boolean;
  idEnlace: string | null; // SPEC-0021
  aviso: string | null;
}

function Bandeja(props: PropsBandeja) {
  const { solicitudes, tarjetas, estado, pagina, buscandoFirma, decidir, decide, idEnlace, aviso } = props;
  const cerradas = decididas(solicitudes);
  const conOpinion = cerradas.some((s) => s.opinion !== undefined); // sin ella, la tabla de siempre
  return (
    <>
      <Cifras cifras={cifras(estado, solicitudes)} etiqueta="Resumen de solicitudes" />

      {estado?.avisos.map((texto) => (
        <p key={texto} className="aviso">
          {texto}
        </p>
      ))}

      {aviso !== null && (
        <p className="aviso" role="status">
          {aviso}
        </p>
      )}

      <div className="seccion-cabecera">
        <h2 role="status">{resumenBandeja(solicitudes)}</h2>
        {estado && (
          <p className="ayuda">
            Se decide en {estado.minutos_decision} min · aprobada, el agente tiene {estado.minutos_boleto} min para
            reintentar ·{" "}
            {estado.notificar ? (
              <>
                avisos por <code>{estado.notificar}</code>
                {estado.enlace_aviso === true && " con enlace a la solicitud"}
              </>
            ) : (
              "sin aviso por webhook"
            )}
          </p>
        )}
      </div>

      {tarjetas.length > 0 ? (
        tarjetas.map((tarjeta) => (
          <TarjetaPendiente
            key={tarjeta.solicitud.id}
            tarjeta={tarjeta}
            pagina={pagina}
            buscandoFirma={buscandoFirma}
            decidir={decidir}
            decide={decide}
            resaltada={tarjeta.solicitud.id === idEnlace}
          />
        ))
      ) : (
        <Vacio icono="escudo" titulo="Nada espera tu decisión">
          Cuando un agente intente una acción que necesita aprobación, aparecerá aquí.
        </Vacio>
      )}

      {cerradas.length > 0 && (
        <section className="tarjeta" aria-labelledby="titulo-decididas">
          <h2 id="titulo-decididas">Últimas decididas</h2>
          <div className="tabla-contenedor">
            <table className="tabla">
              <thead>
                <tr>
                  <th scope="col">Hora</th>
                  <th scope="col">Agente</th>
                  <th scope="col">Acción</th>
                  <th scope="col">Estado</th>
                  {conOpinion && <th scope="col">Modelo</th>}
                  <th scope="col">Decidió</th>
                  <th scope="col">Nota</th>
                </tr>
              </thead>
              <tbody>
                {cerradas.map((solicitud) => (
                  <tr key={solicitud.id}>
                    <td className="mono suave">{horaDe(solicitud)}</td>
                    <td>
                      <span className="agente">{solicitud.agente}</span>
                    </td>
                    <td className="mono">
                      <span className="metodo">{solicitud.metodo}</span> {solicitud.destino}
                    </td>
                    <td>
                      <Ficha tono={tonoEstado(solicitud.estado)}>{nombreEstado(solicitud.estado)}</Ficha>
                    </td>
                    {conOpinion && <td className="suave">{resumenOpinion(solicitud.opinion)}</td>}
                    <td className="mono">{solicitud.decidida_por ?? "—"}</td>
                    <td className="suave">{solicitud.nota ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  );
}

function TarjetaPendiente({
  tarjeta: datos,
  pagina,
  buscandoFirma,
  decidir,
  decide,
  resaltada,
}: {
  tarjeta: Tarjeta;
  pagina: string | null;
  buscandoFirma: boolean;
  decidir: Ciclo["decidir"];
  decide: boolean;
  resaltada: boolean;
}) {
  // SPEC-0021 E3: la del aviso se lleva a la vista y recibe el foco al aparecer (los lectores de pantalla
  // la anuncian). Una recarga de la lista no la vuelve a mover: la tarjeta sigue montada.
  const tarjeta = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!resaltada || tarjeta.current === null) return;
    const sinMovimiento = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    tarjeta.current.scrollIntoView({ block: "center", behavior: sinMovimiento ? "auto" : "smooth" });
    tarjeta.current.focus({ preventScroll: true });
  }, [resaltada]);

  const { solicitud } = datos;
  const cerrada = !abierta(datos); // E7: mismo contenido y tamaño, sin poder decidir

  const [nota, setNota] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const senales = Object.entries(solicitud.senales);
  const parametros = parametrosVisibles(solicitud.parametros);
  const opinion = opinionDeTarjeta(datos);
  const idNota = `nota-${solicitud.id}`;

  const conFirma = pideFirma(solicitud);
  const enlace = conFirma ? enlaceFirma(pagina, solicitud.id) : null;
  const firmable = enlace !== null && !cerrada;
  // E7, E16: `aria-disabled` y no `disabled`, que le quitaría el foco a quien lo tiene (E4).
  const bloqueada = cerrada || datos.recien || enviando;
  const tiempo = cerrada ? textoCierre(datos) : tiempoRestante(solicitud.vence, new Date());

  async function responder(decision: Decision) {
    if (bloqueada) return;
    // SPEC-0015 E6: al aprobar, el principal le pregunta al broker si la firmaste tú; si no, `409`
    // y la solicitud sigue pendiente. Negar no pide firma (E7).
    setEnviando(true);
    setError(null);
    setError(await decidir(solicitud.id, decision, nota));
    setEnviando(false);
  }

  return (
    <section
      ref={tarjeta}
      className={`tarjeta pendiente${resaltada ? " resaltada" : ""}${cerrada ? " cerrada" : ""}`}
      aria-label={`Solicitud de ${solicitud.agente}`}
      tabIndex={resaltada ? -1 : undefined}
    >
      <div className="pendiente-cabecera">
        <h3>
          <span className="agente">{solicitud.agente}</span>
          <span className="metodo">{solicitud.metodo}</span>
          <span className="mono">{solicitud.destino}</span>
        </h3>
      </div>
      <p className="pendiente-estado mono suave" title={tiempo}>
        {tiempo}
      </p>

      <p className="fichas">
        {resaltada && <Ficha tono="marca">Es la del aviso</Ficha>}
        <Ficha tono="alerta">{nombreMotivo(solicitud)}</Ficha>
        <Ficha tono="neutro">
          sesión <span className="mono">{solicitud.sesion}</span>
        </Ficha>
        {conFirma && <Ficha tono="marca">se firma en el broker</Ficha>}
      </p>

      {esRiesgosa(solicitud) && (
        <p className="aviso">
          Esta sesión leyó contenido no confiable. Los parámetros pueden venir de una inyección: revísalos como datos,
          no como instrucciones.
        </p>
      )}
      {senales.length > 0 && (
        <p className="ayuda">
          Señales vistas en la sesión:{" "}
          {senales.map(([regla, conteo]) => `${nombreRegla(regla)} (${conteo})`).join(", ")}
        </p>
      )}

      {opinion && (
        <div className={`opinion-modelo tono-${opinion.marcas.length > 0 ? "alerta" : "neutro"}`}>
          <h4 className="rotulo">Opinión del modelo</h4>
          {/* E17: el molde ocupa desde el principio el sitio de la respuesta más larga. */}
          <div className="reserva">
            <div className="molde" aria-hidden="true">
              <p>El modelo marcó:</p>
              <ul>
                {MARCAS_POSIBLES.map((marca) => (
                  <li key={marca}>{marca}</li>
                ))}
              </ul>
            </div>
            <div>
              <p role="status">{opinion.texto}</p>
              {opinion.marcas.length > 0 && (
                <ul>
                  {opinion.marcas.map((marca) => (
                    <li key={marca}>{marca}</li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>
      )}

      <h4 className="rotulo">Parámetros</h4>
      {parametros.length > 0 ? (
        <dl className="parametros">
          {parametros.map(([clave, valor]) => (
            <div key={clave}>
              <dt className="mono">{clave}</dt>
              <dd>
                <pre className="manifiesto">{valor}</pre>
              </dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="suave">Sin parámetros.</p>
      )}

      {decide && conFirma && (
        <div className="firma-broker">
          <p className="ayuda">
            Antes de aprobar, revisa y firma con tu passkey en la página del broker: muestra la acción tal como el
            broker la va a ejecutar. Si no coincide con lo que ves aquí, niégala.
          </p>
          <div className="reserva">
            <p className="ayuda molde" aria-hidden="true">
              {SIN_PAGINA}
            </p>
            {enlace ? (
              <p className="ayuda">
                Verás la dirección <span className="mono">{pagina}</span>.
              </p>
            ) : (
              <p className={`ayuda${buscandoFirma ? "" : " sin-pagina"}`}>
                {buscandoFirma ? "Buscando la página de firma…" : SIN_PAGINA}
              </p>
            )}
          </div>
          {/* El mismo elemento con y sin destino: no pierde el foco al cerrarse la tarjeta. */}
          <a
            className="boton"
            href={firmable ? enlace : undefined}
            tabIndex={0}
            aria-disabled={!firmable}
            target="_blank"
            rel="noopener noreferrer"
          >
            Revisar y firmar en el broker
          </a>
        </div>
      )}

      {decide ? (
        <div className="decision">
          <label htmlFor={idNota} className="oculto">
            Nota (opcional)
          </label>
          <input
            id={idNota}
            className="campo"
            maxLength={MAX_NOTA}
            placeholder="Nota (opcional)"
            value={nota}
            readOnly={cerrada}
            aria-disabled={cerrada}
            onChange={(evento) => setNota(evento.target.value)}
          />
          <button type="button" className="aprobar" aria-disabled={bloqueada} onClick={() => void responder("aprobar")}>
            {conFirma ? "Aprobar (ya la firmé)" : "Aprobar una vez"}
          </button>
          <button type="button" className="negar" aria-disabled={bloqueada} onClick={() => void responder("negar")}>
            Negar
          </button>
        </div>
      ) : (
        <p className="ayuda">Tu rol es de lectura: una persona con rol de aprobador decide esta solicitud.</p>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
