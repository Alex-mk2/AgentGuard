"""`python -m app.broker`: el mismo arranque endurecido que el principal (SPEC-0010 E1, P-07).

Entorno limpio por `memfd` (los secretos no quedan en /proc/self/environ), sin volcados de memoria,
no dumpable, un solo worker (el límite global vive en memoria) y puerto 8001 salvo `PORT`.
"""

from app.arranque import principal
from app.broker.servicio import PUERTO


def main() -> None:
    principal("app.broker", "app.broker:crear_app_broker", PUERTO)


if __name__ == "__main__":
    main()
