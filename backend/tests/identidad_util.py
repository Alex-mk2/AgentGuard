"""Ayudas para las pruebas de SPEC-0009: identidad en memoria y cabeceras de una persona.

Las claves de prueba usan scrypt con parámetros bajos: la seguridad de scrypt no es lo que se prueba
aquí, y con los reales cada ingreso tardaría 100 ms.
"""

import secrets
from datetime import UTC, datetime

from app.identidad import CABECERA_CSRF, COOKIE, Identidad
from app.identidad import claves as modulo_claves
from app.identidad.almacen import Cuenta, Rol
from app.identidad.servicio import huella_sesion
from tests.dobles.personas import AlmacenPersonasMemoria, _Sesion

PARAMETROS_PRUEBA = modulo_claves.Parametros(log2_n=10, r=8, p=1)
CLAVE = "clave-de-prueba-no-real-123"  # gitleaks:allow
INICIO = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


# Sesiones fijas que siembra `identidad_de_prueba()`: las pruebas de los módulos usan estas
# cabeceras como antes usaban el token de administración.
COOKIE_APROBADOR = "a" * 43
COOKIE_LECTOR = "l" * 43
APROBADOR = {"Cookie": f"{COOKIE}={COOKIE_APROBADOR}", CABECERA_CSRF: "1"}
LECTOR = {"Cookie": f"{COOKIE}={COOKIE_LECTOR}", CABECERA_CSRF: "1"}


def identidad_de_prueba(
    almacen: AlmacenPersonasMemoria | None = None, sembrar: bool = True, **extra: object
) -> Identidad:
    """Con `sembrar`, ya existen `ana` (aprobador) y `luis` (lector) con sesión abierta."""
    almacen = almacen or AlmacenPersonasMemoria()
    if sembrar:
        ahora = datetime.now(UTC)
        for usuario, rol, cookie in (
            ("ana", "aprobador", COOKIE_APROBADOR),
            ("luis", "lector", COOKIE_LECTOR),
        ):
            crear_cuenta(almacen, usuario, rol)  # type: ignore[arg-type]
            almacen.sesiones[huella_sesion(cookie)] = _Sesion(usuario, ahora, ahora)
    return Identidad(almacen, parametros=PARAMETROS_PRUEBA, **extra)  # type: ignore[arg-type]


def crear_cuenta(
    almacen: AlmacenPersonasMemoria,
    usuario: str,
    rol: Rol = "aprobador",
    clave: str = CLAVE,
    activa: bool = True,
) -> None:
    almacen.cuentas[usuario] = Cuenta(
        usuario,
        usuario.capitalize(),
        rol,
        modulo_claves.derivar(clave, PARAMETROS_PRUEBA),
        activa,
    )


def cookie_de(almacen: AlmacenPersonasMemoria, usuario: str, ahora: datetime | None = None) -> str:
    """Una sesión abierta directo en el almacén, sin pasar por el ingreso."""
    cookie = secrets.token_urlsafe(32)
    momento = ahora or datetime.now(UTC)
    almacen.sesiones[huella_sesion(cookie)] = _Sesion(usuario, momento, momento)
    return cookie
