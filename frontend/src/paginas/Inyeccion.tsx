import { useEffect, useState } from "react";

import { borrar, obtener } from "../api/cliente.ts";
import { Actualizar, Cifras, Esqueleto, Ficha, TituloPagina, Vacio } from "../componentes.tsx";
import type { Persona } from "../identidad.ts";
import {
  cifrasInyeccion,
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
  tonoModo,
  tonoSegundaOpinion,
} from "../inyeccion.ts";
import type { EstadoInyeccion, SesionEstado } from "../inyeccion.ts";

/**
 * Contención de prompt injection (SPEC-0005 E12, E13). Carga con la sesión de la persona (SPEC-0009).
 * Un aprobador puede cerrar la sesión implícita de un agente (SPEC-0017 E9).
 */
export function Inyeccion({ persona }: { persona: Persona }) {
  const [estado, setEstado] = useState<EstadoInyeccion | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [consultando, setConsultando] = useState(true);

  useEffect(() => {
    void consultar();
  }, []);

  async function consultar() {
    setConsultando(true);
    const resultado = interpretarInyeccion(await obtener("/inyeccion/estado"));
    setConsultando(false);
    setEstado(resultado.ok ? resultado.estado : null);
    setError(resultado.ok ? null : resultado.error);
  }

  /** `null` si se cerró; si no, el mensaje. Vuelve a consultar: se ve lo que quedó. */
  async function cerrar(sesion: SesionEstado): Promise<string | null> {
    const resultado = interpretarCierre(await borrar(rutaCierre(sesion)));
    await consultar();
    return resultado.ok ? null : resultado.error;
  }

  return (
    <>
      <TituloPagina
        titulo="Contención de prompt injection"
        bajada="Todo contenido externo que entra al contexto de un agente contamina su sesión, y una sesión contaminada pierde las acciones con efecto, se haya detectado la inyección o no. Aquí se ve qué se contuvo, nunca el contenido."
      >
        <Actualizar
          consultando={consultando}
          cargado={estado !== null}
          alEnviar={() => void consultar()}
        />
      </TituloPagina>

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      {estado ? (
        <VistaInyeccion estado={estado} persona={persona} cerrar={cerrar} />
      ) : consultando ? (
        <Esqueleto />
      ) : (
        !error && (
          <Vacio icono="inyeccion" titulo="Sin datos todavía">
            Sesiones activas, cuáles quedaron contaminadas y qué detectó cada regla.
          </Vacio>
        )
      )}
    </>
  );
}

interface PropsVista {
  estado: EstadoInyeccion;
  persona: Persona;
  cerrar: (sesion: SesionEstado) => Promise<string | null>;
}

function VistaInyeccion({ estado, persona, cerrar }: PropsVista) {
  const sesiones = sesionesOrdenadas(estado.sesiones);
  const [confirmando, setConfirmando] = useState<string | null>(null);
  const [cerrando, setCerrando] = useState(false);
  const [errorCierre, setErrorCierre] = useState<string | null>(null);
  const hayAcciones = sesiones.some((sesion) => puedeCerrar(persona, sesion));

  async function confirmar(sesion: SesionEstado) {
    setCerrando(true);
    setErrorCierre(await cerrar(sesion));
    setCerrando(false);
    setConfirmando(null);
  }

  const confiables = Object.entries(estado.origenes_confiables).filter(([, origenes]) => origenes.length > 0);
  return (
    <div role="status" aria-label={resumenInyeccion(estado)}>
      {estado.error && (
        <p className="error">Configuración inválida, la contención sigue con los valores por defecto: {estado.error}</p>
      )}
      {estado.avisos.map((aviso) => (
        <p key={aviso} className="aviso">
          {aviso}
        </p>
      ))}

      <Cifras cifras={cifrasInyeccion(estado)} etiqueta="Resumen de la contención" />

      <section className="tarjeta" aria-labelledby="titulo-opinion">
        <h2 id="titulo-opinion">
          Segunda opinión{" "}
          <Ficha tono={tonoSegundaOpinion(estado.segunda_opinion)}>
            {estado.segunda_opinion?.activa ? "Activa" : "Apagada"}
          </Ficha>
        </h2>
        <p>{describirSegundaOpinion(estado.segunda_opinion)}</p>
        <p className="ayuda nota-pie">
          Un modelo local revisa el contenido que las reglas dejan pasar. Solo puede sumar la señal{" "}
          <code>iny.modelo</code>: nunca limpia una sesión ni quita una señal, y si falla o tarda, decide la regla sola. Si su respuesta ya no puede
          cambiar qué se permite, no se la espera: la señal se anota después en la sesión.
        </p>
      </section>

      <section className="tarjeta" aria-labelledby="titulo-sesiones">
        <h2 id="titulo-sesiones">Sesiones</h2>
        {sesiones.length > 0 ? (
          <div className="tabla-contenedor">
            <table className="tabla">
              <thead>
                <tr>
                  <th scope="col">Sesión</th>
                  <th scope="col">Agente</th>
                  <th scope="col">Estado</th>
                  <th scope="col">Contaminada por</th>
                  {hayAcciones && <th scope="col">Acciones</th>}
                </tr>
              </thead>
              <tbody>
                {sesiones.map((sesion) => (
                  <tr key={sesion.id}>
                    <td>
                      <span className="mono">{sesion.id}</span>
                      {sesion.acotada && <span className="suave"> · acotada</span>}
                    </td>
                    <td>
                      <span className="agente">{sesion.agente}</span>
                    </td>
                    <td>
                      <Ficha tono={sesion.contaminada ? "alerta" : "permitir"}>
                        {sesion.contaminada ? "Contaminada: solo lectura" : "Limpia"}
                      </Ficha>
                    </td>
                    <td className="suave">{sesion.contaminada ? nombreOrigen(sesion.origen) : "—"}</td>
                    {hayAcciones && (
                      <td>
                        {puedeCerrar(persona, sesion) &&
                          (confirmando === sesion.id ? (
                            <div className="decision" role="group" aria-label={`Cerrar la sesión de ${sesion.agente}`}>
                              <p className="ayuda">{textoConfirmacion(sesion)}</p>
                              <button
                                type="button"
                                className="negar"
                                disabled={cerrando}
                                onClick={() => void confirmar(sesion)}
                              >
                                Sí, cerrar
                              </button>
                              <button type="button" disabled={cerrando} onClick={() => setConfirmando(null)}>
                                Cancelar
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              onClick={() => {
                                setErrorCierre(null);
                                setConfirmando(sesion.id);
                              }}
                            >
                              Cerrar
                            </button>
                          ))}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Vacio icono="escudo" titulo="Ninguna sesión activa">
            El runtime abre una por conversación con <code>POST /api/v1/inyeccion/sesiones</code>.
          </Vacio>
        )}
        {errorCierre && (
          <p className="error" role="alert">
            {errorCierre}
          </p>
        )}
        <p className="ayuda nota-pie">
          Una sesión se cierra por el runtime, por la administración o tras {estado.ttl_minutos} min sin uso. Las
          sesiones sobreviven a un reinicio de AgentGuard: una contaminada sigue contenida. Solo la implícita (la de
          un agente que no abre sesiones) se cierra desde aquí; las demás, su runtime.
        </p>
      </section>

      <div className="columnas">
        <section className="tarjeta" aria-labelledby="titulo-reglas">
          <h2 id="titulo-reglas">Reglas de inspección</h2>
          <ul className="lista-filas">
            {estado.reglas.map((regla) => (
              <li key={regla.id}>
                <div className="lista-fila-cabecera">
                  <span>{nombreRegla(regla.id)}</span>
                  <span className="mono suave">{regla.detecciones}</span>
                  <Ficha tono={tonoModo(regla.modo)}>{nombreModo(regla.modo)}</Ficha>
                </div>
                <p className="evidencia mono">{regla.id}</p>
              </li>
            ))}
          </ul>
          <p className="ayuda nota-pie">
            {estado.marcadores} {estado.marcadores === 1 ? "marcador configurado" : "marcadores configurados"}. Los
            caracteres invisibles se eliminan siempre, sea cual sea el modo.
          </p>
        </section>

        <section className="tarjeta" aria-labelledby="titulo-confiables">
          <h2 id="titulo-confiables">Orígenes confiables</h2>
          {confiables.length > 0 ? (
            <ul className="lista-filas">
              {confiables.map(([agente, origenes]) => (
                <li key={agente}>
                  <div className="lista-fila-cabecera">
                    <span className="agente">{agente}</span>
                  </div>
                  <p className="evidencia">{origenes.map((origen) => nombreOrigen(origen)).join(" · ")}</p>
                </li>
              ))}
            </ul>
          ) : (
            <Vacio icono="inyeccion" titulo="Ninguno">
              Todo lo que entra contamina la sesión: es lo más seguro.
            </Vacio>
          )}
        </section>
      </div>
    </div>
  );
}
