"""Segunda opinión de un modelo local (SPEC-0013). Lo público del módulo.

Lo usan la Tríada y la inspección; solo puede **sumar** patas y señales. No importa ningún módulo
de AgentGuard: el canal de red se lo pasa `main.py`.
"""

from app.opinion.cliente import (
    MAX_BYTES,
    Canal,
    MarcasModelo,
    PatasModelo,
    RespuestaCanal,
    SegundaOpinion,
    VeredictoModelo,
    crear_segunda_opinion,
)
from app.opinion.config import ConfiguracionOpinion, es_local, validar_url_local

__all__ = [
    "MAX_BYTES",
    "Canal",
    "ConfiguracionOpinion",
    "MarcasModelo",
    "PatasModelo",
    "RespuestaCanal",
    "SegundaOpinion",
    "VeredictoModelo",
    "crear_segunda_opinion",
    "es_local",
    "validar_url_local",
]
