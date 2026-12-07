"""`python -m app.broker`: el mismo arranque endurecido que el principal (SPEC-0010 E1, P-07).

Entorno limpio por `memfd` (los secretos no quedan en /proc/self/environ), sin volcados de memoria,
no dumpable, un solo worker (el límite global vive en memoria) y puerto 8001 salvo `PORT`.

SPEC-0015 P-01: un segundo socket para la página de firma, 8002 salvo `FIRMA_PUERTO`, en el mismo
servidor; el despacho de `crear_app_broker` reparte por el socket que recibió cada conexión.
"""

from app.arranque import principal
from app.broker.servicio import PUERTO, PUERTO_FIRMA


def main() -> None:
    principal(
        "app.broker",
        "app.broker:crear_app_broker",
        PUERTO,
        [("FIRMA_PUERTO", PUERTO_FIRMA)],
    )


if __name__ == "__main__":
    main()
