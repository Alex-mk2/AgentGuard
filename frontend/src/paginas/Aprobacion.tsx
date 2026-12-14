import { useEffect, useRef, useState } from "react";

import { enviar, obtener } from "../api/cliente.ts";
import { Actualizar, Cifras, Esqueleto, Ficha, TituloPagina, Vacio } from "../componentes.tsx";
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
  MAX_NOTA,
  nombreEstado,
  nombreMotivo,
  parametrosVisibles,
  pendientes,
  pideFirma,
  REFRESCO_OPINION_MS,
  resolverEnlace,
  resumenOpinion,
  resumenBandeja,
  textoCerrada,
  tiempoRestante,
  tonoEstado,
  vistaOpinion,
} from "../aprobacion.ts";
import type { Decision, EstadoAprobacion, ResultadoEnlace, Solicitud } from "../aprobacion.ts";
import { puedeDecidir } from "../identidad.ts";
import type { Persona } from "../identidad.ts";
import { nombreRegla } from "../inyeccion.ts";
import { interpretarEstado as interpretarBroker, paginaDeFirma, verificacionDe } from "../secretos.ts";
import type { EstadoVerificacion } from "../secretos.ts";
import { TuPasskey } from "./TuPasskey.tsx";

/** Bandeja de aprobación humana (SPEC-0006 E5–E7, E15). Carga con la sesión de la persona (SPEC-0009).
 *
 * SPEC-0021: el aviso trae `?solicitud=<prefijo>`. Se lee una vez al montar y se resuelve en cada render
 * contra la lista, así tras decidir la tarjeta pasa sola a «ya no está pendiente». Abrir el enlace no
 * decide nada: la decisión sigue siendo un botón de la tarjeta. */
export function Aprobacion({ persona }: { persona: Persona }) {
  const [enlace] = useState(() => leerEnlace(window.location.search));
  const [solicitudes, setSolicitudes] = useState<Solicitud[] | null>(null);
  const [estado, setEstado] = useState<EstadoAprobacion | null>(null);
  const [verificacion, setVerificacion] = useState<EstadoVerificacion | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [consultando, setConsultando] = useState(true);
  const version = useRef(0); // una carga nueva descarta los refrescos que iban en camino

  useEffect(() => {
    void cargar();
  }, []);

  // SPEC-0022 E6: mientras el modelo no responda, se vuelve a pedir solo la bandeja. Las tarjetas se
  // identifican por `id`: la nota que se está escribiendo no se pierde.
  const esperando = solicitudes !== null && esperaOpinion(solicitudes);
  useEffect(() => {
    if (!esperando) return;
    const intervalo = window.setInterval(() => void refrescarBandeja(), REFRESCO_OPINION_MS);
    return () => window.clearInterval(intervalo);
  }, [esperando]);

  /** Silencioso: sin tocar «Actualizar», y si falla se queda lo que había. */
  async function refrescarBandeja(): Promise<void> {
    const antes = version.current;
    const lista = interpretarSolicitudes(await obtener("/aprobacion/solicitudes"));
    if (lista.ok && version.current === antes) setSolicitudes(lista.valor);
  }

  async function cargar(): Promise<void> {
    version.current += 1;
    setConsultando(true);
    // SPEC-0015 P-13: la dirección de la página de firma la informa el broker en `/secretos/estado`.
    const [bandeja, resumen, broker] = await Promise.all([
      obtener("/aprobacion/solicitudes"),
      obtener("/aprobacion/estado"),
      obtener("/secretos/estado"),
    ]);
    setConsultando(false);
    const lista = interpretarSolicitudes(bandeja);
    const datos = interpretarEstado(resumen);
    const informe = interpretarBroker(broker);
    setSolicitudes(lista.ok ? lista.valor : null);
    setEstado(datos.ok ? datos.valor : null);
    setVerificacion(verificacionDe(informe.ok ? informe.estado : null));
    setError(lista.ok ? null : lista.error);
  }

  async function decidir(id: string, decision: Decision, nota: string): Promise<string | null> {
    const resultado = interpretarDecision(
      await enviar(`/aprobacion/solicitudes/${encodeURIComponent(id)}/decision`, cuerpoDecision(decision, nota)),
    );
    await cargar();
    return resultado.ok ? null : resultado.error;
  }

  const puerta = solicitudes ? estadoPuerta(estado) : null;
  const delEnlace = solicitudes ? resolverEnlace(enlace, solicitudes) : null;

  return (
    <>
      <TituloPagina
        titulo="Aprobación humana"
        bajada={
          <>
            Las acciones irreversibles, las que tocan el plano de control y las de una sesión contaminada esperan
            aquí una decisión. Una aprobación vale una sola vez y solo para esa acción exacta; si nadie decide, vence
            y se niega.
            {puerta && (
              <span className={`linea-estado tono-${puerta.tono}`}>
                <span className="punto" aria-hidden="true" />
                {puerta.texto}
              </span>
            )}
          </>
        }
      >
        <Actualizar
          consultando={consultando}
          cargado={solicitudes !== null}
          alEnviar={() => void cargar()}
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
          estado={estado}
          pagina={paginaDeFirma(verificacion)}
          decidir={decidir}
          decide={puedeDecidir(persona)}
          delEnlace={delEnlace}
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
  estado: EstadoAprobacion | null;
  pagina: string | null; // SPEC-0015: el origen de la página de firma del broker
  decidir: (id: string, decision: Decision, nota: string) => Promise<string | null>;
  decide: boolean;
  delEnlace: ResultadoEnlace | null; // SPEC-0021
}

function Bandeja({ solicitudes, estado, pagina, decidir, decide, delEnlace }: PropsBandeja) {
  const abiertas = pendientes(solicitudes);
  const cerradas = decididas(solicitudes);
  const conOpinion = cerradas.some((s) => s.opinion !== undefined); // sin ella, la tabla de siempre
  return (
    <>
      <Cifras cifras={cifras(estado, solicitudes)} etiqueta="Resumen de solicitudes" />

      {estado?.avisos.map((aviso) => (
        <p key={aviso} className="aviso">
          {aviso}
        </p>
      ))}

      {delEnlace?.tipo === "aviso" && (
        <p className="aviso" role="status">
          {delEnlace.texto}
        </p>
      )}
      {delEnlace?.tipo === "cerrada" && (
        <p className="aviso" role="status">
          {textoCerrada(delEnlace.solicitud)}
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

      {abiertas.length > 0 ? (
        abiertas.map((solicitud) => (
          <TarjetaPendiente
            key={solicitud.id}
            solicitud={solicitud}
            pagina={pagina}
            decidir={decidir}
            decide={decide}
            resaltada={delEnlace?.tipo === "pendiente" && delEnlace.id === solicitud.id}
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
  solicitud,
  pagina,
  decidir,
  decide,
  resaltada,
}: {
  solicitud: Solicitud;
  pagina: string | null;
  decidir: PropsBandeja["decidir"];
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

  const [nota, setNota] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const senales = Object.entries(solicitud.senales);
  const parametros = parametrosVisibles(solicitud.parametros);
  const opinion = vistaOpinion(solicitud.opinion);
  const idNota = `nota-${solicitud.id}`;

  const conFirma = pideFirma(solicitud);
  const enlace = conFirma ? enlaceFirma(pagina, solicitud.id) : null;

  async function responder(decision: Decision) {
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
      className={`tarjeta pendiente${resaltada ? " resaltada" : ""}`}
      aria-label={`Solicitud de ${solicitud.agente}`}
      tabIndex={resaltada ? -1 : undefined}
    >
      <div className="pendiente-cabecera">
        <h3>
          <span className="agente">{solicitud.agente}</span>
          <span className="metodo">{solicitud.metodo}</span>
          <span className="mono">{solicitud.destino}</span>
        </h3>
        <span className="mono suave">{tiempoRestante(solicitud.vence, new Date())}</span>
      </div>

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
          <p role="status">{opinion.texto}</p>
          {opinion.marcas.length > 0 && (
            <ul>
              {opinion.marcas.map((marca) => (
                <li key={marca}>{marca}</li>
              ))}
            </ul>
          )}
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
          {enlace ? (
            <>
              <p className="ayuda">
                Antes de aprobar, revisa y firma con tu passkey en la página del broker: muestra la acción tal como el
                broker la va a ejecutar. Si no coincide con lo que ves aquí, niégala. Verás la dirección{" "}
                <span className="mono">{pagina}</span>.
              </p>
              <a className="boton" href={enlace} target="_blank" rel="noopener noreferrer">
                Revisar y firmar en el broker
              </a>
            </>
          ) : (
            <p className="aviso">
              El broker no informa su página de firma: no se puede firmar ahora. Puedes negar la solicitud.
            </p>
          )}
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
          onChange={(evento) => setNota(evento.target.value)}
        />
        <button type="button" className="aprobar" disabled={enviando} onClick={() => void responder("aprobar")}>
          {conFirma ? "Aprobar (ya la firmé)" : "Aprobar una vez"}
        </button>
        <button type="button" className="negar" disabled={enviando} onClick={() => void responder("negar")}>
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
