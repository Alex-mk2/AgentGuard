"""Certificados y TLS del canal entre `app` y el broker (SPEC-0016). No importa ningún módulo."""

from app.pki.contexto import (
    CADA_S,
    ArchivoTls,
    ConfiguracionTlsInvalida,
    ContextoRotativo,
    Papel,
)
from app.pki.emitir import DIAS_POR_DEFECTO, ErrorEmision, emitir
from app.pki.estado import AVISAR_ANTES, aviso_vencimiento

__all__ = [
    "AVISAR_ANTES",
    "CADA_S",
    "DIAS_POR_DEFECTO",
    "ArchivoTls",
    "ConfiguracionTlsInvalida",
    "ContextoRotativo",
    "ErrorEmision",
    "Papel",
    "aviso_vencimiento",
    "emitir",
]
