"""Del log de auditoría a un `Evento` (SPEC-0023 P-01): se guarda exactamente lo que ya va al
log, sin que los módulos que auditan sepan que existe el historial.

Los loggers `*.auditoria` escriben una línea JSON; identidad escribe texto y pasa los mismos datos
en `extra={"auditoria": {...}}`."""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.auditoria.modelos import Evento, detalle_limpio, limpio
from app.core.registro import AUDITADOS


def evento_de(registro: logging.LogRecord) -> Evento | None:
    """`None`: esa línea no es un evento. Nunca lanza."""
    parte = AUDITADOS.get(registro.name)
    if parte is None:
        return None
    try:
        datos = getattr(registro, "auditoria", None)
        if datos is None and registro.name.endswith(".auditoria"):
            datos = json.loads(registro.getMessage())
        if not isinstance(datos, dict) or not isinstance(datos.get("resultado"), str):
            return None
        resto: dict[str, Any] = dict(datos)
        resultado = limpio(resto.pop("resultado"))
        agente = _texto(resto.pop("agente", None))
        destino = _texto(resto.pop("destino", None))
        accion = _texto(resto.pop("accion", None))
        sesion = _texto(resto.pop("sesion", None))
        solicitud = _texto(resto.pop("solicitud", None))
        por = _texto(resto.pop("por", None))
        persona = _texto(resto.pop("persona", None))
        return Evento(
            cuando=datetime.fromtimestamp(registro.created, UTC),
            parte=parte,
            resultado=resultado,
            agente=agente,
            destino=destino or accion,
            sesion=sesion,
            solicitud=solicitud,
            persona=por or persona,
            detalle=detalle_limpio(resto),
        )
    except Exception:  # una línea rara no puede romper a quien la escribe
        return None


def _texto(valor: Any) -> str | None:
    """`-` es «nadie» en los logs: aquí es la ausencia del dato."""
    if valor is None or valor == "" or valor == "-":
        return None
    return limpio(str(valor)) or None


class Oyente(logging.Handler):
    """No hace E/S: solo entrega el evento, así la petición no espera (P-03)."""

    def __init__(self, anotar: Callable[[Evento], None]) -> None:
        super().__init__()
        self._anotar = anotar

    def emit(self, record: logging.LogRecord) -> None:
        evento = evento_de(record)
        if evento is not None:
            self._anotar(evento)
