import { useEffect, useState } from "react";

import { borrar, enviar, obtener } from "../api/cliente.ts";
import { Ficha } from "../componentes.tsx";
import type { Resultado } from "../aprobacion.ts";
import { interpretarEstado, verificacionDe } from "../secretos.ts";
import {
  bloqueParaCopiar,
  cuerpoRegistro,
  enBroker,
  firmaDecision,
  interpretarBorrado,
  interpretarDesafioFirma,
  interpretarDesafioRegistro,
  interpretarPasskeys,
  interpretarRegistro,
  MAX_NOMBRE,
  mensajeNavegador,
  nombreAlgoritmo,
  opcionesFirma,
  opcionesRegistro,
  SIN_CREDENCIAL_EN_BROKER,
  sinSoporte,
} from "../webauthn.ts";
import type { EstadoVerificacion, FirmaDecision, Passkey } from "../webauthn.ts";

// SPEC-0014: lo único que llama a `navigator.credentials`. Todo lo que decide está en webauthn.ts.

function soporte(): string | null {
  return sinSoporte({
    seguro: window.isSecureContext,
    api: typeof PublicKeyCredential !== "undefined" && navigator.credentials !== undefined,
  });
}

/** E7, E8: pide el desafío de la solicitud y la firma con la passkey de quien aprueba. */
export async function firmarSolicitud(id: string): Promise<Resultado<FirmaDecision>> {
  const sinWebAuthn = soporte();
  if (sinWebAuthn) return { ok: false, error: sinWebAuthn };
  const desafio = interpretarDesafioFirma(
    await enviar(`/aprobacion/solicitudes/${encodeURIComponent(id)}/desafio`, "{}"),
  );
  if (!desafio.ok) return desafio;
  if (desafio.valor.credenciales.length === 0) return { ok: false, error: SIN_CREDENCIAL_EN_BROKER };
  try {
    const credencial = await navigator.credentials.get({ publicKey: opcionesFirma(desafio.valor) });
    if (!(credencial instanceof PublicKeyCredential) || !(credencial.response instanceof AuthenticatorAssertionResponse)) {
      return { ok: false, error: mensajeNavegador(null) };
    }
    const respuesta = credencial.response;
    return {
      ok: true,
      valor: firmaDecision(
        {
          rawId: credencial.rawId,
          authenticatorData: respuesta.authenticatorData,
          clientDataJSON: respuesta.clientDataJSON,
          signature: respuesta.signature,
        },
        desafio.valor.vence,
      ),
    };
  } catch (error) {
    return { ok: false, error: mensajeNavegador(error) };
  }
}

async function registrar(nombre: string): Promise<Resultado<Passkey>> {
  const desafio = interpretarDesafioRegistro(await enviar("/identidad/passkeys/desafio", "{}"));
  if (!desafio.ok) return desafio;
  let credencial: Credential | null;
  try {
    credencial = await navigator.credentials.create({ publicKey: opcionesRegistro(desafio.valor) });
  } catch (error) {
    return { ok: false, error: mensajeNavegador(error, true) };
  }
  if (!(credencial instanceof PublicKeyCredential) || !(credencial.response instanceof AuthenticatorAttestationResponse)) {
    return { ok: false, error: mensajeNavegador(null, true) };
  }
  const respuesta = credencial.response;
  const cuerpo = cuerpoRegistro(
    {
      rawId: credencial.rawId,
      clientDataJSON: respuesta.clientDataJSON,
      clavePublica: respuesta.getPublicKey(),
      algoritmo: respuesta.getPublicKeyAlgorithm(),
    },
    nombre,
  );
  if (!cuerpo.ok) return cuerpo;
  return interpretarRegistro(await enviar("/identidad/passkeys", cuerpo.valor));
}

/** E5: la sección «Tu passkey de aprobación», solo para aprobadores. */
export function TuPasskey() {
  const [passkeys, setPasskeys] = useState<Passkey[] | null>(null);
  const [verificacion, setVerificacion] = useState<EstadoVerificacion | null>(null);
  const [nombre, setNombre] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [aviso, setAviso] = useState<string | null>(null);
  const sinWebAuthn = soporte();

  useEffect(() => {
    void cargar();
  }, []);

  async function cargar(): Promise<void> {
    const [lista, broker] = await Promise.all([obtener("/identidad/passkeys"), obtener("/secretos/estado")]);
    const propias = interpretarPasskeys(lista);
    const estado = interpretarEstado(broker);
    setPasskeys(propias.ok ? propias.valor : null);
    setVerificacion(verificacionDe(estado.ok ? estado.estado : null));
    if (!propias.ok) setError(propias.error);
  }

  async function alRegistrar(): Promise<void> {
    setEnviando(true);
    setError(null);
    setAviso(null);
    const resultado = await registrar(nombre);
    setEnviando(false);
    if (!resultado.ok) {
      setError(resultado.error);
      return;
    }
    setNombre("");
    setAviso("Passkey registrada. Copia su bloque en APROBADORES_CONFIG del broker y reinícialo.");
    await cargar();
  }

  async function quitar(passkey: Passkey): Promise<void> {
    setError(null);
    setAviso(null);
    const resultado = interpretarBorrado(await borrar(`/identidad/passkeys/${encodeURIComponent(passkey.id)}`));
    if (!resultado.ok) setError(resultado.error);
    else setAviso("Passkey quitada. Si estaba en APROBADORES_CONFIG, sácala también del broker.");
    await cargar();
  }

  return (
    <section className="tarjeta" aria-labelledby="titulo-passkey">
      <h2 id="titulo-passkey">Tu passkey de aprobación</h2>
      <p className="ayuda">
        Las acciones que el broker protege piden tu passkey al aprobarlas. Regístrala aquí y pide a quien opera el
        broker que copie su bloque en la lista <code>aprobadores</code> de <code>APROBADORES_CONFIG</code> y lo
        reinicie. La copia que guarda el dashboard no aprueba nada por sí sola.
      </p>
      {sinWebAuthn && <p className="aviso">{sinWebAuthn}</p>}

      {passkeys && passkeys.length > 0 && (
        <ul className="lista-filas">
          {passkeys.map((passkey) => (
            <FilaPasskey key={passkey.id} passkey={passkey} conocida={enBroker(passkey, verificacion)} quitar={quitar} />
          ))}
        </ul>
      )}
      {passkeys?.length === 0 && <p className="suave">Todavía no registraste ninguna passkey.</p>}

      <div className="decision">
        <label htmlFor="nombre-passkey" className="oculto">
          Nombre de la passkey
        </label>
        <input
          id="nombre-passkey"
          className="campo"
          maxLength={MAX_NOMBRE}
          placeholder="Nombre (por ejemplo, Windows Hello)"
          value={nombre}
          onChange={(evento) => setNombre(evento.target.value)}
        />
        <button type="button" className="principal" disabled={enviando || sinWebAuthn !== null} onClick={() => void alRegistrar()}>
          Registrar passkey
        </button>
      </div>
      {aviso && <p role="status">{aviso}</p>}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

function FilaPasskey({
  passkey,
  conocida,
  quitar,
}: {
  passkey: Passkey;
  conocida: boolean | null;
  quitar: (passkey: Passkey) => Promise<void>;
}) {
  const [confirmar, setConfirmar] = useState(false);
  const [copiada, setCopiada] = useState<string | null>(null);
  const bloque = bloqueParaCopiar(passkey);

  async function copiar(): Promise<void> {
    try {
      await navigator.clipboard.writeText(bloque);
      setCopiada("Bloque copiado.");
    } catch {
      setCopiada("No se pudo copiar: selecciónalo a mano.");
    }
  }

  return (
    <li>
      <div className="lista-fila-cabecera">
        <span>{passkey.nombre}</span>
        <Ficha tono="neutro">{nombreAlgoritmo(passkey.algoritmo)}</Ficha>
        {conocida !== null && (
          <Ficha tono={conocida ? "permitir" : "alerta"}>{conocida ? "En el broker" : "Falta copiarla al broker"}</Ficha>
        )}
        <span className="mono suave">{passkey.creada.slice(0, 10)}</span>
      </div>
      <pre className="manifiesto" aria-label={`Bloque de ${passkey.nombre} para APROBADORES_CONFIG`}>
        {bloque}
      </pre>
      <div className="decision">
        <button type="button" onClick={() => void copiar()}>
          Copiar bloque
        </button>
        {confirmar ? (
          <>
            <button type="button" className="negar" onClick={() => void quitar(passkey)}>
              Sí, quitarla
            </button>
            <button type="button" onClick={() => setConfirmar(false)}>
              Cancelar
            </button>
          </>
        ) : (
          <button type="button" className="negar" onClick={() => setConfirmar(true)}>
            Quitar
          </button>
        )}
        {copiada && <span className="suave" role="status">{copiada}</span>}
      </div>
    </li>
  );
}
