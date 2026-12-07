import { useEffect, useState } from "react";

import { enviar, obtener } from "../api/cliente.ts";
import { Actualizar, Cifras, Esqueleto, Ficha, TituloPagina, Vacio } from "../componentes.tsx";
import {
  cifras,
  cuerpoDecision,
  decididas,
  esRiesgosa,
  estadoPuerta,
  horaDe,
  interpretarDecision,
  interpretarEstado,
  interpretarSolicitudes,
  MAX_NOTA,
  nombreEstado,
  nombreMotivo,
  parametrosVisibles,
  pendientes,
  pideFirma,
  resumenBandeja,
  tiempoRestante,
  tonoEstado,
} from "../aprobacion.ts";
import type { Decision, EstadoAprobacion, Solicitud } from "../aprobacion.ts";
import { puedeDecidir } from "../identidad.ts";
import type { Persona } from "../identidad.ts";
import { nombreRegla } from "../inyeccion.ts";
import type { FirmaDecision } from "../webauthn.ts";
import { firmarSolicitud, TuPasskey } from "./TuPasskey.tsx";

/** Bandeja de aprobación humana (SPEC-0006 E5–E7, E15). Carga con la sesión de la persona (SPEC-0009). */
export function Aprobacion({ persona }: { persona: Persona }) {
  const [solicitudes, setSolicitudes] = useState<Solicitud[] | null>(null);
  const [estado, setEstado] = useState<EstadoAprobacion | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [consultando, setConsultando] = useState(true);

  useEffect(() => {
    void cargar();
  }, []);

  async function cargar(): Promise<void> {
    setConsultando(true);
    const [bandeja, resumen] = await Promise.all([
      obtener("/aprobacion/solicitudes"),
      obtener("/aprobacion/estado"),
    ]);
    setConsultando(false);
    const lista = interpretarSolicitudes(bandeja);
    const datos = interpretarEstado(resumen);
    setSolicitudes(lista.ok ? lista.valor : null);
    setEstado(datos.ok ? datos.valor : null);
    setError(lista.ok ? null : lista.error);
  }

  async function decidir(id: string, decision: Decision, nota: string, firma?: FirmaDecision): Promise<string | null> {
    const resultado = interpretarDecision(
      await enviar(
        `/aprobacion/solicitudes/${encodeURIComponent(id)}/decision`,
        cuerpoDecision(decision, nota, firma),
      ),
    );
    await cargar();
    return resultado.ok ? null : resultado.error;
  }

  const puerta = solicitudes ? estadoPuerta(estado) : null;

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
        <Bandeja solicitudes={solicitudes} estado={estado} decidir={decidir} decide={puedeDecidir(persona)} />
      ) : consultando ? (
        <Esqueleto filas={4} />
      ) : (
        !error && (
          <Vacio icono="aprobacion" titulo="Sin datos todavía">
            Aquí esperan las acciones que necesitan que una persona las apruebe o las niegue.
          </Vacio>
        )
      )}

      {puedeDecidir(persona) && <TuPasskey />}
    </>
  );
}

interface PropsBandeja {
  solicitudes: Solicitud[];
  estado: EstadoAprobacion | null;
  decidir: (id: string, decision: Decision, nota: string, firma?: FirmaDecision) => Promise<string | null>;
  decide: boolean;
}

function Bandeja({ solicitudes, estado, decidir, decide }: PropsBandeja) {
  const abiertas = pendientes(solicitudes);
  const cerradas = decididas(solicitudes);
  return (
    <>
      <Cifras cifras={cifras(estado, solicitudes)} etiqueta="Resumen de solicitudes" />

      {estado?.avisos.map((aviso) => (
        <p key={aviso} className="aviso">
          {aviso}
        </p>
      ))}

      <div className="seccion-cabecera">
        <h2 role="status">{resumenBandeja(solicitudes)}</h2>
        {estado && (
          <p className="ayuda">
            Se decide en {estado.minutos_decision} min · aprobada, el agente tiene {estado.minutos_boleto} min para
            reintentar ·{" "}
            {estado.notificar ? (
              <>
                avisos por <code>{estado.notificar}</code>
              </>
            ) : (
              "sin aviso por webhook"
            )}
          </p>
        )}
      </div>

      {abiertas.length > 0 ? (
        abiertas.map((solicitud) => <TarjetaPendiente key={solicitud.id} solicitud={solicitud} decidir={decidir} decide={decide} />)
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
  decidir,
  decide,
}: {
  solicitud: Solicitud;
  decidir: PropsBandeja["decidir"];
  decide: boolean;
}) {
  const [nota, setNota] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const senales = Object.entries(solicitud.senales);
  const parametros = parametrosVisibles(solicitud.parametros);
  const idNota = `nota-${solicitud.id}`;

  const conFirma = pideFirma(solicitud);

  async function responder(decision: Decision) {
    setEnviando(true);
    setError(null);
    let firma: FirmaDecision | undefined;
    if (decision === "aprobar" && conFirma) {
      // SPEC-0014 E7, E8: sin la firma la solicitud sigue pendiente y se dice por qué.
      const firmada = await firmarSolicitud(solicitud.id);
      if (!firmada.ok) {
        setError(firmada.error);
        setEnviando(false);
        return;
      }
      firma = firmada.valor;
    }
    setError(await decidir(solicitud.id, decision, nota, firma));
    setEnviando(false);
  }

  return (
    <section className="tarjeta pendiente" aria-label={`Solicitud de ${solicitud.agente}`}>
      <div className="pendiente-cabecera">
        <h3>
          <span className="agente">{solicitud.agente}</span>
          <span className="metodo">{solicitud.metodo}</span>
          <span className="mono">{solicitud.destino}</span>
        </h3>
        <span className="mono suave">{tiempoRestante(solicitud.vence, new Date())}</span>
      </div>

      <p className="fichas">
        <Ficha tono="alerta">{nombreMotivo(solicitud)}</Ficha>
        <Ficha tono="neutro">
          sesión <span className="mono">{solicitud.sesion}</span>
        </Ficha>
        {conFirma && <Ficha tono="marca">el broker exige tu passkey</Ficha>}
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
          {conFirma ? "Aprobar con passkey" : "Aprobar una vez"}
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
