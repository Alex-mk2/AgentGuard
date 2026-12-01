"""Claves de las personas con scrypt (SPEC-0009 E13, E14, D-01).

El hash lleva sus parámetros (`scrypt$<log2 n>$<r>$<p>$<sal>$<hash>`): se pueden subir después sin
invalidar las claves guardadas. Nada de este módulo registra ni devuelve una clave.
"""

import base64
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass

MINIMO_CLAVE = 12
MAXIMO_CLAVE = 1024  # acota el trabajo por intento; nadie escribe una clave más larga
USUARIO = re.compile(r"^[a-z][a-z0-9._-]{2,31}$")
RESERVADO = "admin"  # las decisiones anteriores a SPEC-0009 dicen "admin" (E8, E16)
MAXIMO_NOMBRE = 80
_LARGO_HASH = 32
_LARGO_SAL = 16


@dataclass(frozen=True)
class Parametros:
    log2_n: int = 15  # n = 32768: unos 32 MB y de 50 a 100 ms por intento
    r: int = 8
    p: int = 1


PARAMETROS = Parametros()


def _b64(datos: bytes) -> str:
    return base64.b64encode(datos).decode("ascii")


def _scrypt(clave: str, sal: bytes, parametros: Parametros) -> bytes:
    n = 1 << parametros.log2_n
    return hashlib.scrypt(
        clave.encode("utf-8"),
        salt=sal,
        n=n,
        r=parametros.r,
        p=parametros.p,
        dklen=_LARGO_HASH,
        maxmem=2 * 128 * parametros.r * n + 1_048_576,  # el doble de lo que usa, con margen
    )


def derivar(clave: str, parametros: Parametros = PARAMETROS) -> str:
    sal = secrets.token_bytes(_LARGO_SAL)
    calculado = _scrypt(clave, sal, parametros)
    p = parametros
    return f"scrypt${p.log2_n}${p.r}${p.p}${_b64(sal)}${_b64(calculado)}"


def verificar(clave: str, guardado: str) -> bool:
    """Compara en tiempo constante. Un hash con otra forma es `False`, nunca una excepción."""
    partes = guardado.split("$")
    if len(partes) != 6 or partes[0] != "scrypt":
        return False
    try:
        parametros = Parametros(int(partes[1]), int(partes[2]), int(partes[3]))
        sal = base64.b64decode(partes[4], validate=True)
        esperado = base64.b64decode(partes[5], validate=True)
    except ValueError:
        return False
    if not (10 <= parametros.log2_n <= 20 and 1 <= parametros.r <= 16 and 1 <= parametros.p <= 4):
        return False  # un hash manipulado no puede pedir minutos o gigas de cálculo
    if len(clave) > MAXIMO_CLAVE:
        return False
    return hmac.compare_digest(_scrypt(clave, sal, parametros), esperado)


def relleno(parametros: Parametros = PARAMETROS) -> str:
    """Hash de una clave al azar: se verifica contra él cuando el usuario no existe (E1)."""
    return derivar(secrets.token_urlsafe(24), parametros)


def problema_clave(usuario: str, clave: str) -> str | None:
    """E13. El motivo, sin repetir la clave."""
    if len(clave) < MINIMO_CLAVE:
        return f"La clave debe tener al menos {MINIMO_CLAVE} caracteres."
    if len(clave) > MAXIMO_CLAVE:
        return f"La clave debe tener a lo sumo {MAXIMO_CLAVE} caracteres."
    if clave.strip().lower() == usuario.lower():
        return "La clave no puede ser igual al usuario."
    return None


def problema_usuario(usuario: str) -> str | None:
    """E16."""
    if not USUARIO.match(usuario):
        return (
            "Usuario inválido: minúsculas, dígitos, «.», «_» o «-»; de 3 a 32; empieza con letra."
        )
    if usuario == RESERVADO:
        return f"El usuario «{RESERVADO}» está reservado."
    return None


def problema_nombre(nombre: str) -> str | None:
    """E16: imprimible y de largo acotado."""
    if not 1 <= len(nombre) <= MAXIMO_NOMBRE or not nombre.isprintable():
        return f"El nombre debe tener de 1 a {MAXIMO_NOMBRE} caracteres imprimibles."
    return None
