"""Cuentas de personas por línea de comandos (SPEC-0009 H4, E12 a E16).

Dentro del contenedor (la imagen distroless no tiene shell, pero sí `python`):

    docker exec -it <app> python -m app.identidad crear ana --rol aprobador --nombre "Ana Pérez"
    docker exec -it <app> python -m app.identidad clave ana
    docker exec <app> python -m app.identidad listar

La clave se lee sin eco (dos veces, para confirmar) o, sin terminal, de una línea de la entrada
estándar. Nunca va como argumento: quedaría en el historial y en `/proc/<pid>/cmdline`. La base
viene de `DATABASE_URL` o `DATABASE_URL_FILE`; antes de operar se aplican las migraciones.
"""

import argparse
import asyncio
import getpass
import os
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import TextIO

from pydantic import SecretStr

from app.auditoria import AlmacenHistorialPostgres, Evento, evento_de_cuenta
from app.base import ConexionPostgres
from app.core.config import Settings
from app.core.errores import ServicioNoDisponible
from app.identidad import claves
from app.identidad.almacen import ROLES, AlmacenPersonas, AlmacenPostgres, Cuenta, Rol


class ErrorCli(Exception):
    """Un problema de la orden: se informa sin traza y sale con 1."""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.identidad", description="Cuentas de personas del dashboard."
    )
    ordenes = parser.add_subparsers(dest="orden", required=True)
    crear = ordenes.add_parser("crear", help="crea una cuenta y pide su clave")
    crear.add_argument("usuario")
    crear.add_argument("--rol", required=True, choices=ROLES)
    crear.add_argument("--nombre")
    ordenes.add_parser("clave", help="cambia la clave y cierra sus sesiones").add_argument(
        "usuario"
    )
    rol = ordenes.add_parser("rol", help="cambia el rol y cierra sus sesiones")
    rol.add_argument("usuario")
    rol.add_argument("rol", choices=ROLES)
    ordenes.add_parser("desactivar", help="impide entrar y cierra sus sesiones").add_argument(
        "usuario"
    )
    ordenes.add_parser("activar", help="vuelve a permitir entrar").add_argument("usuario")
    ordenes.add_parser("listar", help="usuario, rol y estado de cada cuenta")
    return parser


def leer_clave(entrada: TextIO = sys.stdin) -> str:
    """Con terminal, sin eco y dos veces; sin terminal, una línea (para automatizar)."""
    if entrada.isatty():
        primera = getpass.getpass("Clave: ")
        if getpass.getpass("Repite la clave: ") != primera:
            raise ErrorCli("Las claves no coinciden.")
        return primera
    return entrada.readline().removesuffix("\n").removesuffix("\r")


def _ahora() -> datetime:
    return datetime.now(UTC)


async def ejecutar(
    argumentos: list[str],
    almacen: AlmacenPersonas,
    pedir_clave: Callable[[], str] = leer_clave,
    salida: TextIO = sys.stdout,
    parametros: claves.Parametros = claves.PARAMETROS,
    anotar: Callable[[Evento], Awaitable[None]] | None = None,
) -> None:
    datos = _parser().parse_args(argumentos)
    orden: str = datos.orden
    if orden == "listar":
        for cuenta in await almacen.listar():
            estado = "activa" if cuenta.activa else "desactivada"
            print(f"{cuenta.usuario}\t{cuenta.rol}\t{estado}\t{cuenta.nombre}", file=salida)
        return
    usuario: str = datos.usuario
    if orden == "crear":
        _exigir(claves.problema_usuario(usuario))
        nombre = datos.nombre if datos.nombre is not None else usuario
        _exigir(claves.problema_nombre(nombre))
        if await almacen.cuenta(usuario) is not None:
            raise ErrorCli(f"La cuenta «{usuario}» ya existe.")
        hash_clave = _nueva_clave(usuario, pedir_clave, parametros)
        rol: Rol = datos.rol
        if not await almacen.crear(Cuenta(usuario, nombre, rol, hash_clave, True), _ahora()):
            raise ErrorCli(f"La cuenta «{usuario}» ya existe.")
    elif orden == "clave":
        await _existente(almacen, usuario)
        hash_clave = _nueva_clave(usuario, pedir_clave, parametros)
        await almacen.cambiar(usuario, _ahora(), clave=hash_clave)
    elif orden == "rol":
        await _existente(almacen, usuario)
        await almacen.cambiar(usuario, _ahora(), rol=datos.rol)
    else:  # activar / desactivar
        await _existente(almacen, usuario)
        await almacen.cambiar(usuario, _ahora(), activa=orden == "activar")
    print(f"ok: {orden} {usuario}", file=salida)
    if anotar is not None:  # SPEC-0023 E9: el cambio ya está hecho; si no se anota, se avisa
        rol_nuevo = getattr(datos, "rol", None)
        try:
            await anotar(evento_de_cuenta(orden, usuario, rol_nuevo, _ahora()))
        except ServicioNoDisponible:
            print("aviso: el cambio se hizo, pero no quedó en el historial", file=sys.stderr)


def _exigir(problema: str | None) -> None:
    if problema is not None:
        raise ErrorCli(problema)


async def _existente(almacen: AlmacenPersonas, usuario: str) -> None:
    if await almacen.cuenta(usuario) is None:
        raise ErrorCli(f"No existe la cuenta «{usuario}».")


def _nueva_clave(
    usuario: str, pedir_clave: Callable[[], str], parametros: claves.Parametros
) -> str:
    clave = pedir_clave()
    _exigir(claves.problema_clave(usuario, clave))
    return claves.derivar(clave, parametros)


def _url_base() -> str:
    from app.arranque import leer_archivo  # solo aquí: el resto del módulo no lo necesita

    ruta = os.environ.get("DATABASE_URL_FILE")
    if ruta:
        return leer_archivo("DATABASE_URL_FILE", ruta)
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        raise ErrorCli("Falta DATABASE_URL o DATABASE_URL_FILE.")
    return url


async def _principal(argumentos: list[str]) -> None:
    _parser().parse_args(argumentos)  # una orden inválida no espera a la base
    settings = Settings(_env_file=None, database_url=SecretStr(_url_base()))
    conexion = ConexionPostgres(settings)
    await conexion.abrir()
    try:
        await conexion.migrar()
        historial = AlmacenHistorialPostgres(conexion)

        async def anotar(evento: Evento) -> None:
            await historial.guardar([evento])

        await ejecutar(argumentos, AlmacenPostgres(conexion), anotar=anotar)
    finally:
        await conexion.cerrar()


def main(argumentos: list[str] | None = None) -> int:
    try:
        asyncio.run(_principal(sys.argv[1:] if argumentos is None else argumentos))
    except ErrorCli as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except ServicioNoDisponible:
        print("error: la base no responde", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
