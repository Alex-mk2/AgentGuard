import { Ficha } from "../componentes.tsx";
import { paginaDeFirma, usuarioEnBroker } from "../secretos.ts";
import type { EstadoVerificacion } from "../secretos.ts";

/** SPEC-0015 E10: «Tu passkey de aprobación», solo para aprobadores. El dashboard ya no registra ni
 * guarda passkeys: se registran en la página del broker, que calcula el bloque para
 * APROBADORES_CONFIG (P-09). Aquí solo el enlace y si tu usuario está en el broker. */
export function TuPasskey({ usuario, verificacion }: { usuario: string; verificacion: EstadoVerificacion | null }) {
  const pagina = paginaDeFirma(verificacion);
  const enBroker = usuarioEnBroker(usuario, verificacion);
  return (
    <section className="tarjeta" aria-labelledby="titulo-passkey">
      <h2 id="titulo-passkey">Tu passkey de aprobación</h2>
      <p className="ayuda">
        Las acciones que el broker protege se firman con tu passkey en la página del broker, no aquí. Registra tu
        passkey en esa página y pide a quien opera el broker que copie el bloque en la lista <code>aprobadores</code>{" "}
        de <code>APROBADORES_CONFIG</code> y lo reinicie.
      </p>
      {enBroker !== null && (
        <p className="fichas">
          <Ficha tono={enBroker ? "permitir" : "alerta"}>
            {enBroker ? "Tu usuario está en el broker" : "Tu usuario todavía no está en el broker"}
          </Ficha>{" "}
          <span className="mono suave">{usuario}</span>
        </p>
      )}
      {pagina ? (
        <p>
          <a href={`${pagina}/registro`} target="_blank" rel="noopener noreferrer">
            Registrar mi passkey en el broker
          </a>{" "}
          <span className="mono suave">{pagina}/registro</span>
        </p>
      ) : (
        <p className="suave">El broker no informa su página de firma: sin APROBADORES_CONFIG no hay dónde registrarla.</p>
      )}
    </section>
  );
}
