import { useState } from "react";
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

  async function entrar(evento: FormEvent) {
    evento.preventDefault();
    setEnviando(true);
    const respuesta = await enviar("/identidad/sesion", cuerpoIngreso(usuario, clave));
    setClave("");
    setEnviando(false);
    const problema = interpretarIngreso(respuesta);
    setError(problema);
    if (problema === null) alEntrar();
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
          autoCapitalize="none"
          spellCheck={false}
          maxLength={64}
          required
          value={usuario}
          onChange={(evento) => setUsuario(evento.target.value)}
        />
        <label htmlFor="ingreso-clave">Clave</label>
        <input
          id="ingreso-clave"
          className="campo"
          type="password"
          autoComplete="current-password"
          maxLength={1024}
          required
          value={clave}
          onChange={(evento) => setClave(evento.target.value)}
        />
        <button type="submit" className="principal" disabled={enviando}>
          {enviando ? "Entrando…" : "Entrar"}
        </button>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <p className="ayuda">
          ¿Sin cuenta? Quien opera AgentGuard la crea con{" "}
          <code>python -m app.identidad crear &lt;usuario&gt; --rol aprobador</code> dentro del contenedor.
        </p>
      </form>
    </main>
  );
}
