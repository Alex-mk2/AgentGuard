"""Deja la demo lista para levantar (SPEC-0024). Lo corren los servicios `preparar` y `cuenta` de
`demo/compose.yml`, dentro de la imagen de AgentGuard. Solo biblioteca estándar.

    python preparar.py secretos   # tokens, contraseña de Postgres y certificados del canal
    python preparar.py cuenta     # la cuenta `demo` del dashboard

`secretos` reparte cada valor en un volumen por quien lo usa (P-03): `db`, `app`, `broker` y
`agente`. **No pisa lo que ya existe**, así que correrlo otra vez no cambia nada (E10). Nunca
imprime un valor.
"""

import os
import secrets
import subprocess  # nosec B404 - solo ejecuta módulos de AgentGuard, sin shell ni datos de fuera
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

VOLUMENES = ("db", "app", "broker", "agente")
TLS = ("ca.pem", "cert.pem", "clave.pem")
USUARIO = "demo"

Correr = Callable[[Sequence[str], str], "subprocess.CompletedProcess[str]"]


def correr(argumentos: Sequence[str], entrada: str = "") -> "subprocess.CompletedProcess[str]":
    return subprocess.run(  # nosec B603 - argumentos fijos de este archivo, sin shell
        [sys.executable, "-m", *argumentos],
        input=entrada,
        capture_output=True,
        text=True,
        check=False,
    )


def escribir(archivo: Path, contenido: str) -> None:
    """Entero o nada, y legible por los otros contenedores, que corren con otros usuarios."""
    temporal = archivo.with_name(f".{archivo.name}.tmp")
    temporal.write_text(contenido, encoding="utf-8")
    temporal.chmod(0o644)
    os.replace(temporal, archivo)


def asegurar(archivos: Sequence[Path], generar: Callable[[], str]) -> str:
    """El mismo valor en todos los archivos: el que ya haya en alguno, o uno nuevo."""
    existentes = [a.read_text(encoding="utf-8") for a in archivos if a.is_file()]
    valor = existentes[0] if existentes else generar() + "\n"
    for archivo in archivos:
        if not archivo.is_file() or archivo.read_text(encoding="utf-8") != valor:
            escribir(archivo, valor)
    return valor.strip()


def secretos(base: Path, ejecutar: Correr = correr) -> None:
    carpetas = {nombre: base / nombre for nombre in VOLUMENES}
    for carpeta in carpetas.values():
        carpeta.mkdir(parents=True, exist_ok=True)
    db, app, broker, agente = (carpetas[n] for n in VOLUMENES)

    def azar() -> str:
        return secrets.token_hex(32)

    clave_db = asegurar([db / "db_password"], azar)
    asegurar(
        [app / "database_url"],
        lambda: f"postgresql://agentguard:{clave_db}@db:5432/agentguard",
    )
    asegurar([app / "agente_demo", agente / "agente_demo"], azar)
    asegurar([app / "broker_token", broker / "broker_token"], azar)
    # Los secretos «de terceros» de la demo son inventados y solo los tiene el broker.
    asegurar([broker / "demo_token"], lambda: f"demo-{azar()}")
    asegurar([broker / "notas_token"], lambda: f"demo-{azar()}")
    asegurar([agente / "cuenta_clave"], lambda: secrets.token_hex(12))
    certificados(app, broker, ejecutar)


def certificados(app: Path, broker: Path, ejecutar: Correr) -> None:
    """TLS mutuo entre `app` y el broker (P-04). La clave de la CA queda en la carpeta temporal."""
    destinos = {"app": app, "broker": broker}
    if all((d / f"tls_{n}").is_file() for d in destinos.values() for n in TLS):
        return
    with tempfile.TemporaryDirectory() as temporal:
        hecho = ejecutar(
            ["app.pki", "emitir", "--salida", temporal, "--nombre", "broker", "--legible"], ""
        )
        if hecho.returncode != 0:
            raise RuntimeError(f"No se pudieron emitir los certificados: {hecho.stderr.strip()}")
        for lado, destino in destinos.items():
            for nombre in TLS:
                escribir(
                    destino / f"tls_{nombre}",
                    (Path(temporal) / lado / nombre).read_text(encoding="utf-8"),
                )


def cuenta(clave: Path, ejecutar: Correr = correr) -> None:
    """La cuenta `demo`, con la clave de su archivo. Si ya existe, queda como está."""
    listado = ejecutar(["app.identidad", "listar"], "")
    if listado.returncode != 0:
        raise RuntimeError(f"No se pudieron leer las cuentas: {listado.stderr.strip()}")
    if any(linea.split("\t")[0] == USUARIO for linea in listado.stdout.splitlines()):
        return
    creada = ejecutar(
        ["app.identidad", "crear", USUARIO, "--rol", "aprobador", "--nombre", "Demo"],
        clave.read_text(encoding="utf-8").strip() + "\n",
    )
    if creada.returncode != 0:
        raise RuntimeError(f"No se pudo crear la cuenta: {creada.stderr.strip()}")


def main(argumentos: Sequence[str], entorno: Mapping[str, str]) -> int:
    base = Path(entorno.get("DEMO_SECRETOS", "/secretos"))
    try:
        if list(argumentos) == ["secretos"]:
            secretos(base)
            print("Secretos y certificados de la demo listos.")
        elif list(argumentos) == ["cuenta"]:
            cuenta(Path(entorno["DEMO_CLAVE_FILE"]))
            print(f"Cuenta «{USUARIO}» lista.")
        else:
            print("Uso: preparar.py secretos|cuenta", file=sys.stderr)
            return 2
    except (OSError, KeyError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
