"""Los cambios de cuentas por línea de comandos (SPEC-0023 E9, P-06). No pasan por un log: la
CLI corre en otro proceso y los guarda ella."""

from datetime import datetime

from app.auditoria.modelos import Evento, limpio

RESULTADOS = {
    "crear": "cuenta-creada",
    "clave": "clave-cambiada",
    "rol": "rol-cambiado",
    "activar": "cuenta-activada",
    "desactivar": "cuenta-desactivada",
}


def evento_de_cuenta(orden: str, usuario: str, rol: str | None, cuando: datetime) -> Evento:
    """`usuario` es la cuenta afectada: en la línea de comandos no hay una persona autenticada."""
    detalle = {"origen": "linea-de-comandos"}
    if rol is not None:
        detalle["rol"] = rol
    return Evento(
        cuando=cuando,
        parte="cuentas",
        resultado=RESULTADOS[orden],
        persona=limpio(usuario),
        detalle=detalle,
    )
