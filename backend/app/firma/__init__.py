"""Firma de quien aprueba (SPEC-0014, SPEC-0015). Lo público del módulo.

La usan el broker (anuncios, firmas en su página, registro y consumo al ejecutar), la aprobación
(la huella) y el canal (los modelos). No importa ningún módulo de AgentGuard (SPEC-0014 P-01).
"""

from app.firma.anuncios import (
    MAX_POR_AGENTE,
    MAX_TOTAL,
    MAX_VIGENCIA,
    Anuncio,
    AnuncioRechazado,
    Anuncios,
    MotivoAnuncio,
)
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
    DesafioRegistro,
    EstadoVerificacion,
    FirmaAprobacion,
    FirmaDecision,
    PedidoRegistro,
    PedidoRegistroDesafio,
    VistaAnuncio,
)
from app.firma.registro import MotivoRegistro, Registro, RegistroRechazado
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
    "MAX_POR_AGENTE",
    "MAX_TOTAL",
    "MAX_VIGENCIA",
    "PATRON_SOLICITUD",
    "TOLERANCIA",
    "Anuncio",
    "AnuncioRechazado",
    "Anuncios",
    "Aprobadores",
    "Asercion",
    "ClaveInvalida",
    "ClavePublica",
    "ConfiguracionAprobadores",
    "ConfiguracionAprobadoresInvalida",
    "Credencial",
    "DesafioRegistro",
    "EstadoVerificacion",
    "FirmaAprobacion",
    "FirmaDecision",
    "FirmaInvalida",
    "FirmaNoVerifica",
    "MotivoAnuncio",
    "MotivoRechazo",
    "MotivoRegistro",
    "PedidoRegistro",
    "PedidoRegistroDesafio",
    "Registro",
    "RegistroRechazado",
    "Verificador",
    "VistaAnuncio",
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
