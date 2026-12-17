import { useRef, useState } from "react";
import type { FormEvent } from "react";

import { enviar } from "../api/cliente.ts";
import { Escudo } from "../componentes.tsx";
import { cuerpoIngreso, interpretarIngreso } from "../identidad.ts";

/** Ingreso de una persona (SPEC-0009 E1, E5). La clave vive solo en este componente y se borra al
 * enviar; la sesión queda en una cookie HttpOnly que el frontend no ve. */
export function Ingreso({ alEntrar }: { alEntrar: () => void }) {
  const [usuario, setUsuario] = useState("");
  const [clave, setClave] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);
  const [claveVisible, setClaveVisible] = useState(false); // SPEC-0025 E12, E13
  const campoClave = useRef<HTMLInputElement>(null);

  async function entrar(evento: FormEvent) {
    evento.preventDefault();
    setEnviando(true);
    setClaveVisible(false);
    const respuesta = await enviar("/identidad/sesion", cuerpoIngreso(usuario, clave));
    setClave("");
    setEnviando(false);
    const problema = interpretarIngreso(respuesta);
    setError(problema);
    if (problema === null) alEntrar();
    else campoClave.current?.focus();
  }

  return (
    <main className="ingreso">
      <form className="tarjeta ingreso-tarjeta" onSubmit={(evento) => void entrar(evento)}>
        <div className="marca">
          <Escudo clase="marca-icono" />
          <span>
            <span className="marca-nombre">AgentGuard</span>
            <span className="marca-lema">Seguridad para agentes de IA</span>
          </span>
        </div>
        <h1>Entrar al dashboard</h1>
        <label htmlFor="ingreso-usuario">Usuario</label>
        <input
          id="ingreso-usuario"
          className="campo"
          autoComplete="username"
          aria-describedby={error ? "ingreso-error" : undefined}
          autoCapitalize="none"
          spellCheck={false}
          maxLength={64}
          required
          value={usuario}
          onChange={(evento) => setUsuario(evento.target.value)}
        />
        <label htmlFor="ingreso-clave">Clave</label>
        <div className="clave">
          <input
            id="ingreso-clave"
            className="campo"
            ref={campoClave}
            type={claveVisible ? "text" : "password"}
            aria-describedby={error ? "ingreso-error" : undefined}
            autoComplete="current-password"
            autoCapitalize="none"
            spellCheck={false}
            maxLength={1024}
            required
            value={clave}
            onChange={(evento) => setClave(evento.target.value)}
          />
          {/* E13: mientras se envía no cambia nada; si falla, la clave siguiente empieza oculta. */}
          <button
            type="button"
            aria-controls="ingreso-clave"
            aria-disabled={enviando}
            onClick={() => enviando || setClaveVisible(!claveVisible)}
          >
            {claveVisible ? "Ocultar" : "Mostrar"}
            <span className="oculto"> clave</span>
          </button>
        </div>
        {error && (
          <p id="ingreso-error" className="error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="principal" disabled={enviando}>
          {enviando ? "Entrando…" : "Entrar"}
        </button>
        <p className="ayuda ingreso-ayuda">¿Sin cuenta? Pídela a quien administra AgentGuard.</p>
      </form>
    </main>
  );
}
