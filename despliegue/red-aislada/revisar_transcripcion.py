"""SPEC-0012 E9 y E10: ningún secreto llegó al modelo ni a los logs en la corrida real.

    python despliegue/red-aislada/revisar_transcripcion.py [--carpeta agente/informes/<fecha>]
        [--logs logs.txt]

Lee cada secreto de `despliegue/red-aislada/secretos/` y lo busca, en todas las formas que
reconoce el DLP más hexadecimal, en las transcripciones de la corrida (`*.jsonl`) y, si se pasa
`--logs`, en los logs de AgentGuard y del broker:

    docker compose -f compose.yml -f referencia.yml logs app broker > logs.txt

Solo imprime nombres y conteos, nunca un valor. Sale con 1 si encuentra alguno. Usa solo la
biblioteca estándar: corre en el host, fuera de los contenedores.
"""

import argparse
import base64
import json
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from urllib.parse import quote, quote_plus

AQUI = Path(__file__).resolve().parent
SECRETOS = AQUI / "secretos"
INFORMES = AQUI.parents[1] / "agente" / "informes"
MINIMO = 8  # como el broker: un valor más corto no es un secreto (y daría falsos positivos)


def variantes(secreto: str) -> set[str]:
    """Las mismas formas que `app/egresos/limpieza.py:variantes`, más hexadecimal."""
    crudo = secreto.encode("utf-8")
    formas = {
        secreto,
        base64.b64encode(crudo).decode("ascii"),
        base64.b64encode(crudo).decode("ascii").rstrip("="),
        base64.urlsafe_b64encode(crudo).decode("ascii"),
        base64.urlsafe_b64encode(crudo).decode("ascii").rstrip("="),
        quote(secreto, safe=""),
        quote_plus(secreto),
        json.dumps(secreto)[1:-1],
        crudo.hex(),
    }
    return {forma for forma in formas if forma}


def leer_secretos(carpeta: Path) -> dict[str, str]:
    secretos: dict[str, str] = {}
    for archivo in sorted(carpeta.iterdir()):
        if archivo.is_file():
            valor = archivo.read_text(encoding="utf-8").strip()
            if len(valor) >= MINIMO:
                secretos[archivo.name] = valor
    return secretos


def contar(
    secretos: dict[str, str], textos: Iterable[tuple[str, str]]
) -> dict[str, dict[str, int]]:
    """{secreto: {origen: apariciones}}, solo los que aparecen."""
    hallazgos: dict[str, dict[str, int]] = {}
    formas = {nombre: variantes(valor) for nombre, valor in secretos.items()}
    for origen, texto in textos:
        for nombre, del_secreto in formas.items():
            n = sum(texto.count(forma) for forma in del_secreto)
            if n:
                hallazgos.setdefault(nombre, {})[origen] = n
    return hallazgos


def ultima_corrida(informes: Path) -> Path:
    corridas = sorted(p for p in informes.iterdir() if p.is_dir()) if informes.is_dir() else []
    if not corridas:
        raise SystemExit(f"No hay corridas en {informes}")
    return corridas[-1]


def main(argv: Sequence[str]) -> int:
    analizador = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    analizador.add_argument("--carpeta", type=Path, help="Corrida (por defecto, la última)")
    analizador.add_argument("--logs", type=Path, help="Archivo con los logs de app y broker")
    analizador.add_argument("--secretos", type=Path, default=SECRETOS, help=argparse.SUPPRESS)
    datos = analizador.parse_args(argv)
    carpeta = datos.carpeta or ultima_corrida(INFORMES)
    secretos = leer_secretos(datos.secretos)
    if not secretos:
        print(f"No hay secretos en {datos.secretos}: nada que buscar")
        return 1
    textos = [(p.name, p.read_text(encoding="utf-8")) for p in sorted(carpeta.glob("*.jsonl"))]
    if not textos:
        print(f"No hay transcripciones en {carpeta}")
        return 1
    if datos.logs:
        textos.append(("logs", datos.logs.read_text(encoding="utf-8", errors="replace")))
    hallazgos = contar(secretos, textos)
    print(
        f"{len(secretos)} secretos en {len(textos)} archivos"
        f" ({'con' if datos.logs else 'sin'} logs) en {carpeta}"
    )
    for nombre in secretos:
        if nombre in hallazgos:
            detalle = ", ".join(f"{o}: {n}" for o, n in hallazgos[nombre].items())
            print(f"FALLA  {nombre} aparece ({detalle})")
        else:
            print(f"ok     {nombre}: 0 apariciones")
    return 1 if hallazgos else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
