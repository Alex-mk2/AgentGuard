"""Huellas (SPEC-0006 E8, RF-04): lo que ata un boleto a una acción exacta y a una sesión.

`huella()` vive en `app.firma` desde SPEC-0014 (P-02): el broker la recalcula para verificar la
firma de quien aprueba y no puede importar este módulo. Es la misma función.
"""

import hashlib

from app.firma import huella
from app.inyeccion import Sesion

__all__ = ["huella", "huella_sesion"]


def huella_sesion(sesion: Sesion) -> bytes:
    """El id de sesión es una capacidad del runtime: se guarda su hash, nunca el id. Lleva la hora
    de creación porque la sesión implícita reusa su id (`implicita:<agente>`) al vencer, y un
    boleto de la anterior no debe servir en la nueva."""
    texto = f"{sesion.id}\n{sesion.creada.isoformat()}"
    return hashlib.sha256(texto.encode("utf-8")).digest()
