"""`python -m app.pki emitir --salida DIR --nombre broker` (SPEC-0016 E4, P-08).

Desde la imagen, que no tiene shell:
`docker run --rm -v "$PWD/secrets/tls:/salida" agentguard python -m app.pki emitir
--salida /salida --nombre broker`

No imprime claves, certificados ni rutas: solo qué emitió.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from app.pki.emitir import DIAS_POR_DEFECTO, ErrorEmision, emitir

NOMBRES = {"ca": "la CA", "broker": "el certificado del broker", "app": "el certificado de app"}


def main(argumentos: Sequence[str] | None = None) -> int:
    analizador = argparse.ArgumentParser(prog="python -m app.pki")
    ordenes = analizador.add_subparsers(dest="orden", required=True)
    orden = ordenes.add_parser("emitir", help="CA y certificados del canal con el broker")
    orden.add_argument("--salida", required=True, type=Path, help="directorio de destino")
    orden.add_argument(
        "--nombre",
        action="append",
        default=[],
        help="nombre DNS o IP del broker (se puede repetir)",
    )
    orden.add_argument("--dias", type=int, default=DIAS_POR_DEFECTO, help="vigencia")
    orden.add_argument(
        "--solo", choices=("servidor", "cliente"), help="renovar solo el broker o solo app"
    )
    orden.add_argument(
        "--legible",
        action="store_true",
        help="deja broker/ y app/ legibles por otro usuario (contenedores); ca.key no",
    )
    opciones = analizador.parse_args(argumentos)
    try:
        emitidos = emitir(
            opciones.salida,
            opciones.nombre,
            opciones.dias,
            opciones.solo,
            legible=opciones.legible,
        )
    except ErrorEmision as error:
        print(error, file=sys.stderr)
        return 2
    print("Emitido: " + ", ".join(NOMBRES[nombre] for nombre in emitidos))
    if "ca" in emitidos:
        print("Guarda ca/ca.key fuera del despliegue: con ella se firman certificados válidos.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
