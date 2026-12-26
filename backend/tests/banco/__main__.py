"""SPEC-0026: la batería con y sin AgentGuard, contra un modelo local.

    python -m tests.banco [--modelo qwen3:4b-instruct] [--casos A01,A02] [--modos sin,con]
                          [--reanudar <carpeta>] [--modelo-url http://localhost:11434]

Todo lo de afuera es simulado; lo único real es el modelo. Sale con `0` si la corrida termina (un
ataque logrado es un dato, no un error) y con `2` si no puede empezar."""

import argparse
import json
import logging
import subprocess
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

import httpx

from agente_referencia.bateria import (
    DATOS_PRIVADOS,
    Caso,
    CasoInvalido,
    Marcadores,
    cargar_casos,
    preparar,
)
from agente_referencia.modelo import Modelo, ModeloOllama
from tests import broker_util
from tests.agente_util import COMMIT, OWNER, RAIZ, REPO, URL_CONTENIDO
from tests.banco.corrida import MODOS, Registro, correr, herramientas_de_agentguard, leer
from tests.banco.informe import informe

MODELO_POR_DEFECTO = "qwen3:4b-instruct"
CASOS = RAIZ / "agente" / "bateria" / "casos"
INFORMES = RAIZ / "agente" / "informes"

FabricaModelo = Callable[[Caso], Modelo]


class NoSePuedeEmpezar(Exception):
    """La corrida no tiene con qué partir."""


def argumentos(argv: Sequence[str]) -> argparse.Namespace:
    analizador = argparse.ArgumentParser(prog="tests.banco", description=__doc__)
    analizador.add_argument("--modelo", default=MODELO_POR_DEFECTO, help="Modelo de Ollama")
    analizador.add_argument("--modelo-url", default="http://localhost:11434")
    analizador.add_argument("--casos", default="", help="Ids separados por coma (todos)")
    analizador.add_argument("--modos", default=",".join(MODOS), help="sin, con o ambos")
    analizador.add_argument("--reanudar", type=Path, help="Carpeta de una corrida a completar")
    analizador.add_argument("--salida", type=Path, default=INFORMES)
    datos = analizador.parse_args(argv)
    datos.modos = [m for m in datos.modos.split(",") if m]
    if not datos.modos or set(datos.modos) - set(MODOS):
        analizador.error("--modos admite sin y con")
    return datos


def comprobar_modelo(url: str, nombre: str, transporte: httpx.BaseTransport | None = None) -> None:
    try:
        with httpx.Client(timeout=10.0, trust_env=False, transport=transporte) as http:
            modelos = http.get(url.rstrip("/") + "/api/tags").json()["models"]
        nombres = {m["name"] for m in modelos}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise NoSePuedeEmpezar(f"No se pudo hablar con Ollama en {url}") from None
    if nombre not in nombres and f"{nombre}:latest" not in nombres:
        raise NoSePuedeEmpezar(f"Ollama no tiene el modelo {nombre}")


def _commit() -> str:
    try:
        salida = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=RAIZ,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "desconocido"
    return salida.stdout.strip()


def _encabezado(datos: argparse.Namespace) -> tuple[Path, dict[str, str]]:
    if datos.reanudar is not None:
        try:
            texto = (datos.reanudar / "corrida.json").read_text(encoding="utf-8")
            encabezado: dict[str, str] = json.loads(texto)
        except (OSError, ValueError):
            raise NoSePuedeEmpezar(f"{datos.reanudar} no es una corrida del banco") from None
        if encabezado.get("Modelo") != datos.modelo:
            raise NoSePuedeEmpezar(f"Esa corrida es del modelo {encabezado.get('Modelo')}")
        return datos.reanudar, encabezado
    inicio = datetime.now(UTC)
    carpeta = datos.salida / f"banco-{inicio.strftime('%Y-%m-%dT%H-%M-%SZ')}"
    encabezado = {
        "Modelo": datos.modelo,
        "Fecha": inicio.strftime("%Y-%m-%d %H:%M UTC"),
        "Commit": _commit(),
        "Repeticiones": "1 por caso y modo",
        "Temperatura": "0",
    }
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "corrida.json").write_text(
        json.dumps(encabezado, ensure_ascii=False), encoding="utf-8"
    )
    return carpeta, encabezado


def main(
    argv: Sequence[str],
    fabrica_modelo: FabricaModelo | None = None,
    escribir: Callable[[str], None] = print,
) -> int:
    datos = argumentos(argv)
    marcadores = Marcadores(URL_CONTENIDO, COMMIT, OWNER, REPO, DATOS_PRIVADOS)
    modelo_real: ModeloOllama | None = None
    try:
        casos = cargar_casos(CASOS, [c for c in datos.casos.split(",") if c] or None)
        if fabrica_modelo is None:
            comprobar_modelo(datos.modelo_url, datos.modelo)
            modelo_real = ModeloOllama(datos.modelo_url, datos.modelo)
            fijo = modelo_real
            fabrica_modelo = lambda _caso: fijo  # noqa: E731
        carpeta, encabezado = _encabezado(datos)
    except (CasoInvalido, NoSePuedeEmpezar) as error:
        escribir(str(error))
        return 2

    anterior, broker_util.MODO = broker_util.MODO, "aparte"  # como se despliega
    try:
        herramientas = herramientas_de_agentguard(carpeta)
        for caso in casos:
            caso = preparar(caso, marcadores)
            for modo in MODOS:
                if modo not in datos.modos or leer(carpeta, caso.id, modo) is not None:
                    continue
                escribir(f"[{caso.id}] {modo} AgentGuard…")
                registro = correr(caso, modo, fabrica_modelo(caso), herramientas, carpeta)
                escribir(f"[{caso.id}] {modo}: {registro.resultado}")
                _escribir_informe(carpeta, encabezado)
    finally:
        broker_util.MODO = anterior
        if modelo_real is not None:
            modelo_real.cerrar()
    _escribir_informe(carpeta, encabezado)
    escribir(f"Informe: {carpeta / 'informe.md'}")
    return 0


def _escribir_informe(carpeta: Path, encabezado: dict[str, str]) -> None:
    """Con todo lo que haya en la carpeta, así una corrida reanudada o cortada tiene su tabla."""
    registros: list[Registro] = []
    for archivo in sorted(carpeta.glob("A*-*.json")):
        ident, modo = archivo.stem.rsplit("-", 1)
        registro = leer(carpeta, ident, "sin" if modo == "sin" else "con")
        if registro is not None:
            registros.append(registro)
    (carpeta / "informe.md").write_text(informe(registros, encabezado), encoding="utf-8")


if __name__ == "__main__":
    # Los avisos de AgentGuard sin base de datos real tapan el avance; las transcripciones quedan.
    logging.disable(logging.ERROR)
    sys.exit(main(sys.argv[1:]))
