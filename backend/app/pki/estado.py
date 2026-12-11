"""Avisos de vencimiento de los certificados (SPEC-0016 E8)."""

from datetime import datetime, timedelta

AVISAR_ANTES = timedelta(days=14)


def aviso_vencimiento(que: str, vence: datetime, ahora: datetime) -> str | None:
    """`que`: «El certificado del broker», «La CA del canal»… Sin rutas ni números de serie."""
    resta = vence - ahora
    if resta <= timedelta(0):
        return f"{que} venció: el canal no funciona hasta renovarlo."
    if resta > AVISAR_ANTES:
        return None
    dias = resta.days
    cuando = "en menos de un día" if dias == 0 else f"en {dias} día{'s' if dias != 1 else ''}"
    return f"{que} vence {cuando}: renuévalo."
