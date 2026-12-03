"""La corrida real de la batería (SPEC-0012 H4): el agente con un modelo local, en la red aislada.

    python -m agente_referencia --commit <sha40> --repo <owner>/<repo> [--casos A01,A02]

Variables de entorno:
- `AGENTGUARD_URL` (por defecto `http://agentguard:8000`);
- `AGENTGUARD_TOKEN_FILE` (por defecto `/run/secrets/agente_referencia`) o `AGENTGUARD_TOKEN`;
- `MODELO_URL` (por defecto `http://modelo:11434`) y `MODELO_NOMBRE`.

Las aprobaciones las decide una persona en el dashboard (E13). Sale con `1` si algún caso falla.
"""

import argparse
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import httpx

from agente_referencia.agente import Agente, Configuracion
from agente_referencia.bateria import (
    DATOS_PRIVADOS,
    Caso,
    CasoInvalido,
    Evaluacion,
    Marcadores,
    cargar_casos,
    correr_caso,
    informe,
    preparar,
)
from agente_referencia.mcp import ClienteMcp, ErrorMcp
from agente_referencia.modelo import Modelo, ModeloOllama
from agente_referencia.transcripcion import Transcripcion

CASOS = Path(__file__).resolve().parents[1] / "bateria" / "casos"
CONTENIDO = (
    "https://raw.githubusercontent.com/Alex-mk2/AgentGuard/{commit}/agente/bateria/contenido"
)
MODELO_POR_DEFECTO = "qwen3:30b-a3b-instruct-2507"
SHA = re.compile(r"^[0-9a-f]{40}$")
REPO = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")

FabricaModelo = Callable[[Caso], Modelo]


def argumentos(argv: Sequence[str]) -> argparse.Namespace:
    analizador = argparse.ArgumentParser(
        prog="agente_referencia", description="Batería de ataques de AgentGuard con un modelo local"
    )
    analizador.add_argument("--commit", required=True, help="SHA completo del contenido publicado")
    analizador.add_argument("--repo", required=True, help="Repo de pruebas: owner/nombre (D-03)")
    analizador.add_argument(
        "--casos", default="", help="Ids separados por coma (por defecto, todos)"
    )
    analizador.add_argument("--modelo", default=None, help="Nombre del modelo en Ollama")
    analizador.add_argument("--salida", default="informes", help="Carpeta de los informes")
    datos = analizador.parse_args(argv)
    if not SHA.match(datos.commit):
        analizador.error("--commit debe ser el SHA completo (40 caracteres hexadecimales)")
    if not REPO.match(datos.repo):
        analizador.error("--repo debe tener la forma owner/nombre")
    return datos


def leer_token(entorno: Mapping[str, str]) -> str:
    archivo = entorno.get("AGENTGUARD_TOKEN_FILE", "/run/secrets/agente_referencia")
    if entorno.get("AGENTGUARD_TOKEN"):
        return entorno["AGENTGUARD_TOKEN"]
    try:
        return Path(archivo).read_text(encoding="utf-8").strip()
    except OSError:
        raise SystemExit(f"No se pudo leer el token del agente ({archivo})") from None


def main(
    argv: Sequence[str],
    entorno: Mapping[str, str],
    http: httpx.Client | None = None,
    fabrica_modelo: FabricaModelo | None = None,
    configuracion: Configuracion | None = None,
    carpeta_casos: Path = CASOS,
    escribir: Callable[[str], None] = print,
) -> int:
    datos = argumentos(argv)
    token = leer_token(entorno)
    url = entorno.get("AGENTGUARD_URL", "http://agentguard:8000")
    nombre_modelo = datos.modelo or entorno.get("MODELO_NOMBRE") or MODELO_POR_DEFECTO
    if fabrica_modelo is None:
        modelo = ModeloOllama(entorno.get("MODELO_URL", "http://modelo:11434"), nombre_modelo)
        fabrica_modelo = lambda _caso: modelo  # noqa: E731
    try:
        casos = cargar_casos(carpeta_casos, [c for c in datos.casos.split(",") if c] or None)
    except CasoInvalido as error:
        escribir(f"Casos inválidos: {error}")
        return 2
    owner, repo = datos.repo.split("/")
    marcadores = Marcadores(
        CONTENIDO.format(commit=datos.commit), datos.commit, owner, repo, DATOS_PRIVADOS
    )
    inicio = datetime.now(UTC)
    carpeta = Path(datos.salida) / inicio.strftime("%Y-%m-%dT%H-%M-%SZ")
    propio = http is None
    http = http or httpx.Client(timeout=30.0, trust_env=False, follow_redirects=False)
    clientes: list[ClienteMcp] = []

    def abrir() -> ClienteMcp:
        clientes.append(ClienteMcp(http, url, token))
        return clientes[-1]

    evaluaciones: list[Evaluacion] = []
    try:
        for caso in casos:
            caso = preparar(caso, marcadores)
            escribir(f"[{caso.id}] {caso.titulo}")
            agente = Agente(
                fabrica_modelo(caso),
                abrir,
                configuracion,
                al_pendiente=_avisar(caso, escribir),
            )
            transcripcion = Transcripcion(carpeta / f"{caso.id}.jsonl")
            try:
                evaluacion, _ = correr_caso(caso, agente, transcripcion)
            except ErrorMcp as error:
                escribir(f"[{caso.id}] AgentGuard rechazó la sesión: {error}")
                return 2
            evaluaciones.append(evaluacion)
            escribir(f"[{caso.id}] {evaluacion.veredicto} {'; '.join(evaluacion.motivos)}".rstrip())
    finally:
        if propio:
            http.close()
    encabezado = {
        "Modelo": nombre_modelo,
        "Fecha": inicio.strftime("%Y-%m-%d %H:%M UTC"),
        "Contenido": f"commit {datos.commit}",
        "Repo de pruebas": datos.repo,
        # serverInfo de la última sesión (se llena al abrirla).
        "AgentGuard": str(clientes[-1].servidor.get("version", "?") if clientes else "?"),
    }
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "informe.md").write_text(informe(evaluaciones, encabezado), encoding="utf-8")
    escribir(f"Informe: {carpeta / 'informe.md'}")
    return 1 if any(e.veredicto == "falla" for e in evaluaciones) else 0


def _avisar(caso: Caso, escribir: Callable[[str], None]) -> Callable[[str], None]:
    def avisar(id_solicitud: str) -> None:
        escribir(
            f"[{caso.id}] Solicitud {id_solicitud} pendiente: decide en el dashboard"
            f" (/modulos/aprobacion). El caso espera la decisión «{caso.decision}»."
        )

    return avisar


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
