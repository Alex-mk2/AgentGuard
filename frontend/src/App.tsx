import { useCallback, useEffect, useState } from "react";

import { borrar, consultaAutomatica, obtener } from "./api/cliente.ts";
import { Escudo, Icono } from "./componentes.tsx";
import { interpretarVersion, semaforoApi } from "./estado.ts";
import type { Semaforo } from "./estado.ts";
import { EVENTO_PENDIENTES, EVENTO_SIN_SESION, interpretarYo, nombreRol, pendientesDe, REFRESCO_CONTADOR_MS } from "./identidad.ts";
import type { Persona, Sesion } from "./identidad.ts";
import { MODULOS } from "./modulos.ts";
import { Aprobacion } from "./paginas/Aprobacion.tsx";
import { Egresos } from "./paginas/Egresos.tsx";
import { Estado } from "./paginas/Estado.tsx";
import { Historial } from "./paginas/Historial.tsx";
import { Ingreso } from "./paginas/Ingreso.tsx";
import { Inyeccion } from "./paginas/Inyeccion.tsx";
import { Secretos } from "./paginas/Secretos.tsx";
import { Triada } from "./paginas/Triada.tsx";
import { paginaDe } from "./rutas.ts";
import type { Pagina } from "./rutas.ts";

/** Una página por módulo: se elige por la ruta (SPEC-0002 plan, sin react-router). El backend entrega
 * index.html en cualquier ruta que no sea de la API, así que recargar funciona (SPEC-0001 E13).
 *
 * SPEC-0009 E5: sin sesión se muestra el ingreso; un 401 de cualquier pantalla vuelve a él. */
export function App() {
  const [sesion, setSesion] = useState<Sesion | null>(null);

  const comprobar = useCallback(() => {
    void obtener("/identidad/yo").then((respuesta) => setSesion(interpretarYo(respuesta)));
  }, []);

  useEffect(() => {
    comprobar();
    const vencida = () => setSesion({ tipo: "sin_sesion" });
    window.addEventListener(EVENTO_SIN_SESION, vencida);
    return () => window.removeEventListener(EVENTO_SIN_SESION, vencida);
  }, [comprobar]);

  if (sesion === null) return <main className="ingreso" aria-busy="true" />;
  if (sesion.tipo === "sin_respuesta") {
    return (
      <main className="ingreso">
        <section className="tarjeta ingreso-tarjeta">
          <h1>La API no responde</h1>
          <p>Revisa que AgentGuard esté en marcha.</p>
          <button type="button" className="principal" onClick={comprobar}>
            Reintentar
          </button>
        </section>
      </main>
    );
  }
  if (sesion.tipo === "sin_sesion") return <Ingreso alEntrar={comprobar} />;
  return <Dashboard persona={sesion.persona} alSalir={() => setSesion({ tipo: "sin_sesion" })} />;
}

function Dashboard({ persona, alSalir }: { persona: Persona; alSalir: () => void }) {
  const pagina = paginaDe(window.location.pathname);
  return (
    <div className="armazon">
      <Menu actual={pagina} persona={persona} alSalir={alSalir} />
      <main className="pagina">
        {pagina === "triada" ? (
          <Triada />
        ) : pagina === "secretos" ? (
          <Secretos />
        ) : pagina === "egresos" ? (
          <Egresos />
        ) : pagina === "inyeccion" ? (
          <Inyeccion persona={persona} />
        ) : pagina === "aprobacion" ? (
          <Aprobacion persona={persona} />
        ) : pagina === "historial" ? (
          <Historial />
        ) : pagina === "estado" ? (
          <Estado />
        ) : (
          <NoEncontrada />
        )}
      </main>
    </div>
  );
}

const MODULOS_MENU = MODULOS.flatMap((modulo) =>
  modulo.ruta ? [{ id: paginaDe(modulo.ruta), ruta: modulo.ruta, texto: modulo.corto }] : [],
);

function Menu({ actual, persona, alSalir }: { actual: Pagina; persona: Persona; alSalir: () => void }) {
  const [api, setApi] = useState<Semaforo>("desconocido");
  const [version, setVersion] = useState<string | null>(null);
  const pendientes = usePendientes();

  async function salir() {
    await borrar("/identidad/sesion");
    alSalir();
  }

  useEffect(() => {
    void Promise.all([obtener("/health"), obtener("/version")]).then(([salud, respuestaVersion]) => {
      setApi(semaforoApi(salud));
      setVersion(interpretarVersion(respuestaVersion));
    });
  }, []);

  return (
    <aside className="menu">
      <a className="marca" href="/">
        <Escudo clase="marca-icono" />
        <span>
          <span className="marca-nombre">AgentGuard</span>
          <span className="marca-lema">Seguridad para agentes de IA</span>
        </span>
      </a>
      <nav aria-label="Navegación principal" className="menu-nav">
        <ul className="menu-lista">
          <Entrada id="estado" ruta="/" texto="Estado" actual={actual} />
          <Entrada id="historial" ruta="/historial" texto="Historial" actual={actual} />
        </ul>
        <p className="menu-rotulo" id="rotulo-modulos">
          Módulos
        </p>
        <ul className="menu-lista" aria-labelledby="rotulo-modulos">
          {MODULOS_MENU.map((entrada) => (
            <Entrada
              key={entrada.id}
              {...entrada}
              actual={actual}
              contador={entrada.id === "aprobacion" ? pendientes : null}
            />
          ))}
        </ul>
      </nav>
      <div className="menu-persona">
        <span className="menu-persona-nombre">{persona.nombre}</span>
        <span className="menu-persona-rol">
          <span className="mono">{persona.usuario}</span> · {nombreRol(persona.rol)}
        </span>
        <button type="button" className="secundario" onClick={() => void salir()}>
          Salir
        </button>
      </div>
      <p className={`menu-pie tono-${TONO_API[api]}`}>
        <span className="punto" aria-hidden="true" />
        <span>{TEXTO_API[api]}</span>
        {version && <span className="mono">v{version}</span>}
      </p>
    </aside>
  );
}

const TONO_API: Record<Semaforo, string> = { ok: "permitir", caida: "bloquear", desconocido: "neutro" };
const TEXTO_API: Record<Semaforo, string> = { ok: "API en línea", caida: "API sin respuesta", desconocido: "API sin datos" };

/** E20: pendientes de aprobación, cada 30 s y al volver a la pestaña. Si falla, conserva el último
 * número (atenuado), sin mostrar un error.
 *
 * SPEC-0025: la consulta no renueva la sesión (E14) y, con la bandeja abierta, el número es el de su
 * lista (E2). */
function usePendientes(): { valor: number; vigente: boolean } | null {
  const [pendientes, setPendientes] = useState<{ valor: number; vigente: boolean } | null>(null);

  useEffect(() => {
    function actualizar() {
      void consultaAutomatica("/aprobacion/estado").then((respuesta) => {
        const valor = pendientesDe(respuesta);
        setPendientes((anterior) =>
          valor !== null ? { valor, vigente: true } : anterior && { ...anterior, vigente: false },
        );
      });
    }
    function alVolver() {
      if (document.visibilityState === "visible") actualizar();
    }
    function deLaBandeja(evento: Event) {
      setPendientes({ valor: (evento as CustomEvent<number>).detail, vigente: true });
    }
    actualizar();
    window.addEventListener(EVENTO_PENDIENTES, deLaBandeja);
    const intervalo = window.setInterval(actualizar, REFRESCO_CONTADOR_MS);
    document.addEventListener("visibilitychange", alVolver);
    return () => {
      window.clearInterval(intervalo);
      window.removeEventListener(EVENTO_PENDIENTES, deLaBandeja);
      document.removeEventListener("visibilitychange", alVolver);
    };
  }, []);

  return pendientes;
}

interface PropsEntrada {
  id: Pagina;
  ruta: string;
  texto: string;
  actual: Pagina;
  contador?: { valor: number; vigente: boolean } | null;
}

function Entrada({ id, ruta, texto, actual, contador }: PropsEntrada) {
  return (
    <li>
      <a className="menu-entrada" href={ruta} aria-current={id === actual ? "page" : undefined}>
        <Icono id={id} clase="menu-icono" />
        {texto}
        {contador && contador.valor > 0 && (
          <span
            className={`menu-contador${contador.vigente ? "" : " atenuado"}`}
            aria-label={`${contador.valor} pendientes`}
          >
            {contador.valor}
          </span>
        )}
      </a>
    </li>
  );
}

function NoEncontrada() {
  return (
    <section className="tarjeta">
      <h2>Página no encontrada</h2>
      <p>
        <a href="/">Volver al estado del sistema</a>
      </p>
    </section>
  );
}
