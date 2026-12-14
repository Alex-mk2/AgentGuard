import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

import { obtener } from "../api/cliente.ts";
import { Actualizar, Esqueleto, Ficha, TituloPagina, Vacio } from "../componentes.tsx";
import {
  cuandoFue,
  detalleVisible,
  hayFiltros,
  horaExacta,
  interpretarEstadoHistorial,
  interpretarEventos,
  interpretarHoras,
  nombreParte,
  OPCIONES_PARTE,
  resumenHoras,
  rutaEventos,
  SIN_FILTROS,
  textoGuardado,
  tonoResultado,
} from "../historial.ts";
import type { EstadoHistorial, EventoHistorial, Filtros, Horas } from "../historial.ts";

/** Historial de auditoría (SPEC-0023). Solo lectura: aquí no hay nada que editar ni borrar (E8). */
export function Historial() {
  const [borrador, setBorrador] = useState<Filtros>(SIN_FILTROS);
  const [filtros, setFiltros] = useState<Filtros>(SIN_FILTROS); // los aplicados
  const [eventos, setEventos] = useState<EventoHistorial[] | null>(null);
  const [siguiente, setSiguiente] = useState<number | null>(null);
  const [estado, setEstado] = useState<EstadoHistorial | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [consultando, setConsultando] = useState(true);
  const version = useRef(0); // una consulta nueva descarta las que iban en camino

  useEffect(() => {
    void cargar(SIN_FILTROS);
  }, []);

  async function cargar(nuevos: Filtros): Promise<void> {
    const mia = ++version.current;
    setFiltros(nuevos);
    setBorrador(nuevos);
    setConsultando(true);
    const [pagina, resumen] = await Promise.all([obtener(rutaEventos(nuevos)), obtener("/auditoria/estado")]);
    if (version.current !== mia) return;
    setConsultando(false);
    const lista = interpretarEventos(pagina);
    const datos = interpretarEstadoHistorial(resumen);
    setEventos(lista.ok ? lista.valor.eventos : null);
    setSiguiente(lista.ok ? lista.valor.siguiente : null);
    setEstado(datos.ok ? datos.valor : null);
    setError(lista.ok ? null : lista.error);
  }

  async function verMas(): Promise<void> {
    if (siguiente === null) return;
    const mia = version.current;
    setConsultando(true);
    const lista = interpretarEventos(await obtener(rutaEventos(filtros, siguiente)));
    if (version.current !== mia) return;
    setConsultando(false);
    if (!lista.ok) {
      setError(lista.error);
      return;
    }
    setError(null);
    setEventos((anteriores) => [...(anteriores ?? []), ...lista.valor.eventos]);
    setSiguiente(lista.valor.siguiente);
  }

  function filtrar(evento: FormEvent) {
    evento.preventDefault();
    void cargar(borrador);
  }

  const guardado = estado ? textoGuardado(estado) : null;
  const campo = (clave: keyof Filtros) => ({
    id: `filtro-${clave}`,
    className: "campo",
    value: borrador[clave],
    onChange: (e: { target: { value: string } }) => setBorrador({ ...borrador, [clave]: e.target.value }),
  });

  return (
    <>
      <TituloPagina
        titulo="Historial"
        bajada={
          <>
            Qué pidió cada agente, qué se le permitió o negó y quién lo decidió. Es el mismo registro que va al log,
            sin parámetros ni secretos; solo sirve para mirar.
            {guardado && (
              <span className={`linea-estado tono-${guardado.tono}`}>
                <span className="punto" aria-hidden="true" />
                {guardado.texto}
              </span>
            )}
          </>
        }
      >
        <Actualizar consultando={consultando} cargado={eventos !== null} alEnviar={() => void cargar(filtros)} />
      </TituloPagina>

      <form className="tarjeta filtros" onSubmit={filtrar}>
        <label>
          Agente
          <input {...campo("agente")} maxLength={256} />
        </label>
        <label>
          Parte
          <select {...campo("parte")}>
            <option value="">Todas</option>
            {OPCIONES_PARTE.map(([valor, nombre]) => (
              <option key={valor} value={valor}>
                {nombre}
              </option>
            ))}
          </select>
        </label>
        <label>
          Resultado
          <input {...campo("resultado")} maxLength={256} placeholder="201, 429, negada…" />
        </label>
        <label>
          Desde
          <input {...campo("desde")} type="datetime-local" />
        </label>
        <label>
          Hasta
          <input {...campo("hasta")} type="datetime-local" />
        </label>
        <div className="filtros-acciones">
          <button type="submit" className="principal" disabled={consultando}>
            Filtrar
          </button>
          {hayFiltros(filtros) && (
            <button type="button" onClick={() => void cargar(SIN_FILTROS)}>
              Quitar filtros
            </button>
          )}
        </div>
        {(filtros.solicitud || filtros.sesion) && (
          <p className="ayuda">
            Solo los eventos de {filtros.solicitud ? "la solicitud" : "la sesión"}{" "}
            <span className="mono">{filtros.solicitud || filtros.sesion}</span>.
          </p>
        )}
      </form>

      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      {eventos === null ? (
        consultando ? (
          <Esqueleto cifras={0} filas={6} />
        ) : null
      ) : eventos.length === 0 ? (
        <Vacio icono="historial" titulo="Sin eventos">
          {hayFiltros(filtros) ? "Ningún evento coincide con los filtros." : "Aún no se ha registrado nada."}
        </Vacio>
      ) : (
        <section className="tarjeta" aria-label="Eventos">
          <div className="tabla-contenedor">
            <table className="tabla">
              <thead>
                <tr>
                  <th scope="col">Cuándo</th>
                  <th scope="col">Parte</th>
                  <th scope="col">Quién</th>
                  <th scope="col">Qué</th>
                  <th scope="col">Resultado</th>
                  <th scope="col">Detalle</th>
                </tr>
              </thead>
              <tbody>
                {eventos.map((evento) => (
                  <Fila key={evento.id} evento={evento} filtrar={(cambios) => void cargar({ ...SIN_FILTROS, ...cambios })} />
                ))}
              </tbody>
            </table>
          </div>
          {siguiente !== null && (
            <button type="button" className="ver-mas" disabled={consultando} onClick={() => void verMas()}>
              Ver más antiguos
            </button>
          )}
        </section>
      )}
    </>
  );
}

function Fila({ evento, filtrar }: { evento: EventoHistorial; filtrar: (cambios: Partial<Filtros>) => void }) {
  const [horas, setHoras] = useState<Horas | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function desplegar(): Promise<void> {
    if (horas) {
      setHoras(null);
      return;
    }
    const respuesta = interpretarHoras(await obtener(`/auditoria/eventos/${evento.id}/horas`));
    setHoras(respuesta.ok ? respuesta.valor : null);
    setError(respuesta.ok ? null : respuesta.error);
  }

  return (
    <tr>
      <td className="mono suave">
        {cuandoFue(evento)}
        {evento.desde !== null && (
          <>
            <br />
            <button type="button" className="enlace" aria-expanded={horas !== null} onClick={() => void desplegar()}>
              {evento.veces} {evento.veces === 1 ? "vez" : "veces"}
            </button>
          </>
        )}
        {horas && (
          <div className="horas">
            <p>{resumenHoras(horas)}</p>
            <ol>
              {horas.horas.map((hora, i) => (
                <li key={`${i}-${hora}`}>{horaExacta(hora)}</li>
              ))}
            </ol>
          </div>
        )}
        {error && <p className="error">{error}</p>}
      </td>
      <td>{nombreParte(evento.parte)}</td>
      <td>
        {evento.agente && <span className="agente">{evento.agente}</span>}
        {evento.persona && <span className="mono"> {evento.persona}</span>}
        {!evento.agente && !evento.persona && "—"}
      </td>
      <td className="mono">
        {evento.destino ?? "—"}
        {evento.solicitud && (
          <p>
            <button type="button" className="enlace" onClick={() => filtrar({ solicitud: evento.solicitud! })}>
              solicitud {evento.solicitud}
            </button>
          </p>
        )}
        {evento.sesion && (
          <p>
            <button type="button" className="enlace" onClick={() => filtrar({ sesion: evento.sesion! })}>
              sesión {evento.sesion}
            </button>
          </p>
        )}
      </td>
      <td>
        <Ficha tono={tonoResultado(evento.resultado)}>{evento.resultado}</Ficha>
      </td>
      <td className="mono suave detalle">
        {detalleVisible(evento.detalle).map(([clave, valor]) => (
          <span key={clave}>
            {clave}: {valor}
          </span>
        ))}
      </td>
    </tr>
  );
}
