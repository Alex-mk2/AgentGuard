"""Módulo 2: Secret Broker (SPEC-0003). Los demás módulos y `main` usan solo esto."""

from app.secretos.broker import ErrorBroker, RespuestaAccion, SecretBroker, crear_broker
from app.secretos.catalogo import catalogo_mcp
from app.secretos.config import PREFIJO_RESERVADO, ConfiguracionBroker
from app.secretos.rutas import router

__all__ = [
    "PREFIJO_RESERVADO",
    "ConfiguracionBroker",
    "ErrorBroker",
    "RespuestaAccion",
    "SecretBroker",
    "catalogo_mcp",
    "crear_broker",
    "router",
]
