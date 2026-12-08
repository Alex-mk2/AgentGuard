"""Punto de entrada de la imagen: `python -m app.arranque` (SPEC-0003 E17).

Reemplaza al `sh -c "exec uvicorn ..."`: la app ya no necesita una shell para arrancar. Endurece el
proceso antes de cargar cualquier secreto y lanza uvicorn con un solo worker (los límites y el
estado viven en memoria, SPEC-0001) y sin su log de acceso, que registra la IP (RF-08).

**Entorno limpio** (`fix/entorno-secretos`): borrar una variable de `os.environ` no la saca de
`/proc/self/environ`, que muestra la copia del entorno que el kernel guardó al iniciar el proceso.
Por eso, si hay variables sensibles (secretos, tokens, `DATABASE_URL`), el arranque las pasa a un
`memfd` y se vuelve a ejecutar sin ellas (mismo PID). El proceso nuevo las lee del `memfd` y las
deja solo en `os.environ`, de donde el broker, las identidades y la configuración las toman como
siempre. Cada una acepta también `<VARIABLE>_FILE` con la ruta de un archivo (los *secrets* de
Docker o Compose), así no aparecen en `docker inspect` ni en `docker exec`.
"""

import json
import logging
import os
import stat
import sys
from collections.abc import Mapping, MutableMapping, Sequence
from typing import NoReturn

import uvicorn

from app.core.endurecer import endurecer_proceso
from app.core.registro import configurar_logging

logger = logging.getLogger("agentguard.arranque")

PREFIJOS_SENSIBLES = ("AGENTGUARD_SECRETO_", "AGENTGUARD_AGENTE_")
# SPEC-0010: el token de servicio entre el proceso principal y el broker aparte.
# SPEC-0011: la identidad AppRole del broker ante el gestor de secretos.
SENSIBLES = frozenset(
    {
        "AGENTGUARD_ADMIN_TOKEN",
        "AGENTGUARD_BROKER_TOKEN",
        "AGENTGUARD_VAULT_ROLE_ID",
        "AGENTGUARD_VAULT_SECRET_ID",
        "DATABASE_URL",
    }
)
SUFIJO_ARCHIVO = "_FILE"
VARIABLE_FD = "AGENTGUARD_FD_ENTORNO"  # solo entre las dos ejecuciones del arranque
MAX_ARCHIVO = 64 * 1024


def puerto(
    entorno: dict[str, str] | None = None, por_defecto: int = 8000, variable: str = "PORT"
) -> int:
    valor = (entorno if entorno is not None else dict(os.environ)).get(variable, str(por_defecto))
    if not valor.isdigit() or not 1 <= int(valor) <= 65535:
        raise SystemExit(f"{variable} debe ser un número entre 1 y 65535")
    return int(valor)


def puertos(
    por_defecto: int,
    extra: Sequence[tuple[str, int]] = (),
    entorno: dict[str, str] | None = None,
) -> list[int]:
    """`PORT` y los adicionales (SPEC-0015 P-01: `FIRMA_PUERTO` en el broker), todos distintos."""
    lista = [puerto(entorno, por_defecto)]
    lista += [puerto(entorno, defecto, variable) for variable, defecto in extra]
    if len(set(lista)) != len(lista):
        nombres = ", ".join(["PORT", *(variable for variable, _ in extra)])
        raise SystemExit(f"{nombres} deben ser distintos")
    return lista


def es_sensible(nombre: str) -> bool:
    return nombre in SENSIBLES or nombre.startswith(PREFIJOS_SENSIBLES)


def leer_archivo(variable: str, ruta: str) -> str:
    """El valor de un `<VARIABLE>_FILE`. Los errores nombran solo la variable: ni la ruta ni el
    contenido."""
    try:
        # O_NONBLOCK: abrir un FIFO no se queda esperando a quien escriba.
        fd = os.open(ruta, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as archivo:
            if not stat.S_ISREG(os.fstat(archivo.fileno()).st_mode):
                raise SystemExit(f"{variable}: no apunta a un archivo regular")
            datos = archivo.read(MAX_ARCHIVO + 1)
    except OSError:
        raise SystemExit(f"{variable}: no se pudo leer el archivo") from None
    if len(datos) > MAX_ARCHIVO:
        raise SystemExit(f"{variable}: el archivo pasa de {MAX_ARCHIVO // 1024} KB")
    try:
        valor = datos.decode("utf-8")
    except UnicodeDecodeError:
        raise SystemExit(f"{variable}: el archivo no es UTF-8") from None
    # Los archivos de secretos suelen terminar con un salto de línea que no es parte del valor.
    return valor.removesuffix("\n").removesuffix("\r")


def separar(entorno: Mapping[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """(entorno sin nada sensible, variables sensibles con los `_FILE` ya leídos)."""
    limpio: dict[str, str] = {}
    sensibles: dict[str, str] = {}
    for nombre, valor in entorno.items():
        base = nombre.removesuffix(SUFIJO_ARCHIVO)
        if base != nombre and es_sensible(base):
            if base in entorno:
                raise SystemExit(f"{base} y {nombre} a la vez: usa solo una")
            sensibles[base] = leer_archivo(nombre, valor)
        elif es_sensible(nombre):
            sensibles[nombre] = valor
        else:
            limpio[nombre] = valor
    return limpio, sensibles


def reejecutar(
    limpio: dict[str, str], sensibles: Mapping[str, str], argv: Sequence[str]
) -> NoReturn:
    """Pasa lo sensible por un `memfd` y reemplaza el proceso por `argv` con el entorno limpio."""
    try:
        fd = os.memfd_create("agentguard-entorno")
        datos = json.dumps(dict(sensibles)).encode("utf-8")
        escritos = 0
        while escritos < len(datos):
            escritos += os.write(fd, datos[escritos:])
        os.lseek(fd, 0, os.SEEK_SET)
        os.set_inheritable(fd, True)
        # B606: reemplaza el proceso por el mismo Python y `-m app.arranque`, sin shell.
        os.execve(argv[0], list(argv), {**limpio, VARIABLE_FD: str(fd)})  # nosec B606
    except OSError as error:
        # Mejor no arrancar que arrancar con los secretos en /proc/self/environ.
        raise SystemExit(
            f"No se pudo reiniciar sin las variables sensibles ({type(error).__name__})"
        ) from None


def recuperar(entorno: MutableMapping[str, str]) -> int:
    """En la segunda ejecución: lee el `memfd`, lo cierra y repone las variables en `entorno`.
    Devuelve cuántas repuso."""
    valor = entorno.pop(VARIABLE_FD)
    if not valor.isdigit():
        raise SystemExit(f"{VARIABLE_FD} inválida")
    fd = int(valor)
    try:
        partes = []
        while bloque := os.read(fd, 65536):
            partes.append(bloque)
        os.close(fd)
        sensibles = json.loads(b"".join(partes))
    except (OSError, ValueError):
        raise SystemExit(f"{VARIABLE_FD}: no se pudo leer el entorno") from None
    if not isinstance(sensibles, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and es_sensible(k) for k, v in sensibles.items()
    ):
        raise SystemExit(f"{VARIABLE_FD}: contenido inesperado")
    entorno.update(sensibles)
    return len(sensibles)


def preparar_entorno(entorno: MutableMapping[str, str], argv: Sequence[str]) -> str:
    """Deja lo sensible solo en `entorno` (no en /proc/self/environ). Puede no volver: en Linux,
    la primera ejecución se reemplaza a sí misma. Devuelve qué hizo, para el log."""
    if VARIABLE_FD in entorno:
        return f"{recuperar(entorno)} variables sensibles fuera del entorno del proceso"
    limpio, sensibles = separar(entorno)
    if not sensibles:
        return "sin variables sensibles"
    if sys.platform == "linux":
        reejecutar(limpio, sensibles, argv)
    # Fuera de Linux no hay /proc: solo se resuelven los `_FILE`.
    for nombre in [n for n in entorno if es_sensible(n.removesuffix(SUFIJO_ARCHIVO))]:
        del entorno[nombre]
    entorno.update(sensibles)
    return "sin /proc: solo se leyeron los _FILE"


def principal(
    modulo: str,
    fabrica: str,
    puerto_por_defecto: int,
    puertos_extra: Sequence[tuple[str, int]] = (),
) -> None:
    """Lo comparten el proceso principal y el broker aparte (SPEC-0010 E1): mismo endurecimiento,
    mismo entorno limpio. `modulo` es el que se vuelve a ejecutar tras pasar lo sensible al
    `memfd`; `fabrica`, la app que sirve uvicorn. `puertos_extra`: `(variable, por defecto)` de
    otros sockets del mismo servidor (SPEC-0015 P-01, la página de firma del broker)."""
    aplicado = endurecer_proceso()
    configurar_logging()
    entorno = preparar_entorno(os.environ, [sys.executable, "-m", modulo])
    logger.info("Proceso endurecido: %s", ", ".join(aplicado) or "nada (no es Linux)")
    logger.info("Entorno: %s", entorno)
    servir(fabrica, puertos(puerto_por_defecto, puertos_extra))


def servir(fabrica: str, lista: Sequence[int]) -> None:
    """Un solo `uvicorn.Server` (un worker, un ciclo de vida) con un socket por puerto."""
    configuraciones = [
        uvicorn.Config(
            fabrica,
            factory=True,
            # Dentro del contenedor debe escuchar en todas las interfaces; afuera, compose solo
            # publica los puertos en 127.0.0.1.
            host="0.0.0.0",  # nosec B104
            port=numero,
            workers=1,
            access_log=False,
        )
        for numero in lista
    ]
    if len(configuraciones) == 1:
        uvicorn.Server(configuraciones[0]).run()
        return
    sockets = [configuracion.bind_socket() for configuracion in configuraciones]
    uvicorn.Server(configuraciones[0]).run(sockets=sockets)


def main() -> None:
    principal("app.arranque", "app.main:crear_app", 8000)


if __name__ == "__main__":
    main()
