import { useEffect, useState } from "react";

import { obtener } from "../api/cliente.ts";
import { Actualizar, Cifras, Esqueleto, Ficha, TituloPagina, Vacio } from "../componentes.tsx";
import {
  cifrasBroker,
  estadoAccion,
  fichaAprobacion,
  fichaCanal,
  fichaFuente,
  fichaModo,
  interpretarEstado,
  lecturaSecreto,
  pideFirma,
  resumen,
  tonoAccion,
} from "../secretos.ts";
import type { EstadoBroker } from "../secretos.ts";
import { cifrasMcp, interpretarEstadoMcp } from "../mcp.ts";
import type { EstadoMcp } from "../mcp.ts";

/** Estado del Secret Broker (SPEC-0003 E11, E13). Carga con la sesión de la persona (SPEC-0009). Nunca se muestran valores de secretos. */
export function Secretos() {
  const [estado, setEstado] = useState<EstadoBroker | null>(null);
  const [mcp, setMcp] = useState<EstadoMcp | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [consultando, setConsultando] = useState(true);

  useEffect(() => {
    void consultar();
  }, []);

  async function consultar() {
    setConsultando(true);
    const [broker, servidor] = await Promise.all([
      obtener("/secretos/estado"),
      obtener("/mcp/estado"),
    ]);
    const resultado = interpretarEstado(broker);
    const deMcp = interpretarEstadoMcp(servidor);
    setMcp(deMcp.ok ? deMcp.estado : null);
    setConsultando(false);
    if (resultado.ok) {
      setEstado(resultado.estado);
      setError(null);
    } else {
      setEstado(null);
      setError(resultado.error);
    }
  }

  return (
    <>
      <TituloPagina
        titulo="Secret Broker"
        bajada="El agente pide una acción por su nombre y AgentGuard inyecta la credencial al ejecutarla: el modelo nunca la ve. Aquí se ven acciones, agentes y qué secretos están cargados, nunca sus valores."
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
        <VistaEstado estado={estado} mcp={mcp} />
      ) : consultando ? (
        <Esqueleto />
      ) : (
        !error && (
          <Vacio icono="secretos" titulo="Sin datos todavía">
            Solo verás nombres y estados: los valores de los secretos nunca salen de AgentGuard.
          </Vacio>
        )
      )}
    </>
  );
}

function VistaEstado({ estado, mcp }: { estado: EstadoBroker; mcp: EstadoMcp | null }) {
  const modo = fichaModo(estado);
  const canal = fichaCanal(estado);
  const fuente = fichaFuente(estado);
  const aprobacion = fichaAprobacion(estado);
  return (
    <div role="status" aria-label={resumen(estado)}>
      {modo && (
        <p className="modo-broker">
          <Ficha tono={modo.tono}>{modo.texto}</Ficha> <span className="suave">{modo.detalle}</span>
        </p>
      )}
      {canal && (
        <p className="modo-broker">
          <Ficha tono={canal.tono}>{canal.texto}</Ficha> <span className="suave">{canal.detalle}</span>
        </p>
      )}
      {fuente && (
        <p className="modo-broker">
          <Ficha tono={fuente.tono}>{fuente.texto}</Ficha> <span className="suave">{fuente.detalle}</span>
        </p>
      )}
      {aprobacion && (
        <p className="modo-broker">
          <Ficha tono={aprobacion.tono}>{aprobacion.texto}</Ficha> <span className="suave">{aprobacion.detalle}</span>
        </p>
      )}
      {estado.error && <p className="error">{estado.error}</p>}
      {estado.avisos.map((aviso) => (
        <p key={aviso} className="aviso">
          {aviso}
        </p>
      ))}

      {!estado.configurado ? (
        <Vacio icono="secretos" titulo="El Secret Broker no está configurado">
          Sin <code>SECRETOS_CONFIG</code> no hay acciones que ejecutar.
        </Vacio>
      ) : (
        <>
          <Cifras cifras={cifrasBroker(estado)} etiqueta="Resumen del broker" />
          {mcp && <Cifras cifras={cifrasMcp(mcp)} etiqueta="Servidor MCP (SPEC-0007)" />}

          <section className="tarjeta" aria-labelledby="titulo-acciones">
            <h2 id="titulo-acciones">Acciones</h2>
            <div className="tabla-contenedor">
              <table className="tabla">
                <thead>
                  <tr>
                    <th scope="col">Acción</th>
                    <th scope="col">Destino</th>
                    <th scope="col">Secreto</th>
                    <th scope="col">Estado</th>
                  </tr>
                </thead>
                <tbody>
                  {estado.acciones.map((accion) => (
                    <tr key={accion.id}>
                      <td>
                        <span className="mono">{accion.id}</span>
                        {accion.descripcion && <div className="evidencia">{accion.descripcion}</div>}
                      </td>
                      <td className="mono suave">{accion.host ?? "—"}</td>
                      <td>
                        {accion.secreto ? (
                          <span className="mono">{accion.secreto}</span>
                        ) : (
                          <span className="suave">sin credencial</span>
                        )}
                      </td>
                      <td>
                        <Ficha tono={tonoAccion(accion)}>{estadoAccion(accion)}</Ficha>
                        {pideFirma(estado, accion) && <Ficha tono="marca">pide passkey</Ficha>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <div className="columnas">
            <section className="tarjeta" aria-labelledby="titulo-agentes">
              <h2 id="titulo-agentes">Agentes</h2>
              <ul className="lista-filas">
                {estado.agentes.map((agente) => (
                  <li key={agente.id}>
                    <div className="lista-fila-cabecera">
                      <span className="agente">{agente.id}</span>
                      <span className="mono suave">{agente.max_por_minuto}/min</span>
                      <Ficha tono={agente.token_cargado ? "permitir" : "alerta"}>
                        {agente.token_cargado ? "Token cargado" : "Falta el token"}
                      </Ficha>
                    </div>
                    <p className="evidencia">
                      {agente.acciones.length ? agente.acciones.join(" · ") : "sin acciones permitidas"}
                    </p>
                  </li>
                ))}
              </ul>
            </section>

            <section className="tarjeta" aria-labelledby="titulo-secretos-lista">
              <h2 id="titulo-secretos-lista">Secretos</h2>
              <ul className="lista-filas">
                {estado.secretos.map((secreto) => (
                  <li key={secreto.nombre}>
                    <div className="lista-fila-cabecera">
                      <span className="mono">{secreto.nombre}</span>
                      {secreto.compartido && <Ficha tono="neutro">compartido</Ficha>}
                      <Ficha tono={secreto.cargado ? "permitir" : "alerta"}>
                        {secreto.cargado ? "Cargado" : "Falta"}
                      </Ficha>
                    </div>
                    <p className="evidencia">
                      {[secreto.acciones.join(" · "), lecturaSecreto(estado, secreto.nombre)]
                        .filter(Boolean)
                        .join(" · ")}
                    </p>
                  </li>
                ))}
              </ul>
            </section>
          </div>
        </>
      )}
    </div>
  );
}
