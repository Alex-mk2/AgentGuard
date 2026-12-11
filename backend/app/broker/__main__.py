"""`python -m app.broker`: el mismo arranque endurecido que el principal (SPEC-0010 E1, P-07).

Entorno limpio por `memfd` (los secretos no quedan en /proc/self/environ), sin volcados de memoria,
no dumpable, un solo worker (el límite global vive en memoria) y puerto 8001 salvo `PORT`.

SPEC-0015 P-01: un segundo socket para la página de firma, 8002 salvo `FIRMA_PUERTO`, en el mismo
servidor; el despacho de `crear_app_broker` reparte por el socket que recibió cada conexión.

SPEC-0016: el despacho dice además qué TLS lleva cada socket (`escuchas`).
"""

from app.arranque import preparar, puertos, servir_escuchas
from app.broker.servicio import PUERTO, PUERTO_FIRMA, crear_app_broker


def main() -> None:
    preparar("app.broker")
    puertos(PUERTO, [("FIRMA_PUERTO", PUERTO_FIRMA)])  # un puerto inválido, con mensaje claro
    despacho = crear_app_broker()
    servir_escuchas(despacho, despacho.escuchas)


if __name__ == "__main__":
    main()
