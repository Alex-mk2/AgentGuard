"""Firma de quien aprueba (SPEC-0014). Lo público del módulo.

La usan el broker (verifica), la aprobación (calcula el desafío y adelanta la verificación) e
identidad (registra passkeys). No importa ningún módulo de AgentGuard (P-01).
"""

from app.firma.aprobadores import (
    Aprobadores,
    ConfiguracionAprobadores,
    ConfiguracionAprobadoresInvalida,
    Credencial,
    cargar,
    desde_config,
)
from app.firma.canonico import desafio, huella, instante
from app.firma.modelos import (
    PATRON_SOLICITUD,
    Asercion,
    EstadoVerificacion,
    FirmaAprobacion,
    FirmaDecision,
)
from app.firma.verificador import (
    MAX_ADELANTO,
    TOLERANCIA,
    FirmaInvalida,
    MotivoRechazo,
    Verificador,
)
from app.firma.webauthn import (
    ALGORITMOS,
    MAX_AUTENTICADOR,
    MAX_CLIENTE,
    ClaveInvalida,
    ClavePublica,
    FirmaNoVerifica,
    b64url,
    cargar_clave,
    de_b64url,
    verificar_asercion,
    verificar_registro,
)

__all__ = [
    "ALGORITMOS",
    "MAX_ADELANTO",
    "MAX_AUTENTICADOR",
    "MAX_CLIENTE",
    "PATRON_SOLICITUD",
    "TOLERANCIA",
    "Aprobadores",
    "Asercion",
    "ClaveInvalida",
    "ClavePublica",
    "ConfiguracionAprobadores",
    "ConfiguracionAprobadoresInvalida",
    "Credencial",
    "EstadoVerificacion",
    "FirmaAprobacion",
    "FirmaDecision",
    "FirmaInvalida",
    "FirmaNoVerifica",
    "MotivoRechazo",
    "Verificador",
    "b64url",
    "cargar",
    "cargar_clave",
    "de_b64url",
    "desafio",
    "desde_config",
    "huella",
    "instante",
    "verificar_asercion",
    "verificar_registro",
]
