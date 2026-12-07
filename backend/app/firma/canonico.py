"""Huella y desafío (SPEC-0014 P-02): lo que ata una firma a una acción exacta.

`huella()` es la de SPEC-0006 (E8, RF-04), movida aquí sin cambios para que el broker la pueda
recalcular sin importar `aprobacion`. Una prueba fija su vector: no puede cambiar nunca, o los
boletos y las firmas dejarían de calzar.
"""

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any


def _canonico(datos: Mapping[str, Any]) -> bytes:
    texto = json.dumps(datos, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return texto.encode("utf-8")


def huella(datos: Mapping[str, Any]) -> bytes:
    """SHA-256 del JSON canónico: claves ordenadas, sin espacios, UTF-8. La misma llamada da
    siempre la misma huella, y cualquier valor distinto da otra."""
    return hashlib.sha256(_canonico(datos)).digest()


def instante(momento: datetime) -> str:
    """El vencimiento tal como entra al desafío: UTC, al segundo, con `Z`. Sin zona horaria es un
    error de programación, no una entrada del agente."""
    if momento.tzinfo is None:
        raise ValueError("el vencimiento debe tener zona horaria")
    return momento.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def desafio(huella_accion: bytes, agente: str, solicitud: str, vence: datetime) -> bytes:
    """Lo que firma la persona: la huella de la acción (acción, método y valores validados), el
    agente, la solicitud y el vencimiento. El broker lo recalcula con lo suyo (P-02)."""
    return hashlib.sha256(
        _canonico(
            {
                "huella": huella_accion.hex(),
                "agente": agente,
                "solicitud": solicitud,
                "vence": instante(vence),
            }
        )
    ).digest()
