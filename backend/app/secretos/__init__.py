"""Módulo 2: Secret Broker (SPEC-0003). Los demás módulos y `main` usan solo esto.

Desde SPEC-0010 también exporta lo que usa el broker aparte (`app.broker`): el ejecutor local, la
configuración validada y el protocolo del canal interno.
"""

from app.secretos.broker import (
    ErrorBroker,
    RespuestaAccion,
    SecretBroker,
    cargar_validada,
    crear_broker,
)
from app.secretos.canal import PREFIJO as PREFIJO_CANAL
from app.secretos.canal import (
    InformeBroker,
    PedidoAccion,
    PedidoContiene,
    PedidoLimpiar,
    RespuestaEjecucion,
    RespuestaLimpieza,
    TokenServicioInvalido,
    leer_token,
    token_coincide,
)
from app.secretos.catalogo import catalogo_mcp
from app.secretos.config import PREFIJO_RESERVADO, ConfiguracionBroker, ConfiguracionBrokerInvalida
from app.secretos.ejecutor import EjecutorLocal, SinSecreto
from app.secretos.fuentes import FuenteEntorno
from app.secretos.peticion import DestinoAlterado, ParametrosInvalidos, validar_parametros
from app.secretos.remoto import EjecutorRemoto, FiltroRemoto, crear_ejecutor_remoto
from app.secretos.rutas import router

__all__ = [
    "PREFIJO_CANAL",
    "PREFIJO_RESERVADO",
    "ConfiguracionBroker",
    "ConfiguracionBrokerInvalida",
    "DestinoAlterado",
    "EjecutorLocal",
    "EjecutorRemoto",
    "ErrorBroker",
    "FiltroRemoto",
    "FuenteEntorno",
    "InformeBroker",
    "ParametrosInvalidos",
    "PedidoAccion",
    "PedidoContiene",
    "PedidoLimpiar",
    "RespuestaAccion",
    "RespuestaEjecucion",
    "RespuestaLimpieza",
    "SecretBroker",
    "SinSecreto",
    "TokenServicioInvalido",
    "cargar_validada",
    "catalogo_mcp",
    "crear_broker",
    "crear_ejecutor_remoto",
    "leer_token",
    "router",
    "token_coincide",
    "validar_parametros",
]
