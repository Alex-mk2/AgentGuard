"""El verificador del broker (SPEC-0014 E2, E13, D-03): firma → aprobador, o el motivo del rechazo.

Síncrono a propósito: entre comprobar que una solicitud no se usó y marcarla no hay `await`, así
dos pedidos simultáneos con la misma firma no pasan los dos. Las usadas viven en memoria (el broker
tiene un solo worker y no tiene base); al reiniciar se pierden, y el vencimiento acota el reuso.
"""

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.firma.aprobadores import Aprobadores
from app.firma.canonico import desafio
from app.firma.modelos import EstadoVerificacion, FirmaAprobacion
from app.firma.webauthn import (
    MAX_AUTENTICADOR,
    MAX_CLIENTE,
    FirmaNoVerifica,
    de_b64url,
    verificar_asercion,
)

MotivoRechazo = Literal[
    "config",
    "sin-firma",
    "credencial",
    "firma",
    "desafio",
    "origen",
    "vencida",
    "usada",
    "desconocida",
    "ya-firmada",
]
TOLERANCIA = timedelta(seconds=30)
# El máximo de `minutos_boleto` (60) más la tolerancia: una firma no vale para más adelante.
MAX_ADELANTO = timedelta(minutes=61)
MAX_FIRMA = 1024
Reloj = Callable[[], datetime]


def _ahora() -> datetime:
    return datetime.now(UTC)


class FirmaInvalida(Exception):
    """El broker no ejecuta. `motivo` va al log y al proceso principal, nunca al agente."""

    def __init__(self, motivo: MotivoRechazo) -> None:
        super().__init__(motivo)
        self.motivo: MotivoRechazo = motivo


class Verificador:
    def __init__(
        self,
        aprobadores: Aprobadores | None = None,
        error: str | None = None,
        reloj: Reloj = _ahora,
    ) -> None:
        """Sin aprobadores ni error: la verificación está apagada (E4, P-1). Con error: niega."""
        self.aprobadores, self.error, self.reloj = aprobadores, error, reloj
        self._usadas: dict[str, datetime] = {}

    @property
    def activo(self) -> bool:
        return self.aprobadores is not None or self.error is not None

    def estado(
        self, acciones_siempre: Iterable[str], anuncios: int = 0, firmas: int = 0
    ) -> EstadoVerificacion:
        aprobadores = self.aprobadores
        return EstadoVerificacion(
            verificada=aprobadores is not None and self.error is None,
            error=self.error,
            rp_id=None if aprobadores is None else aprobadores.rp_id,
            origenes=[] if aprobadores is None else sorted(aprobadores.origenes),
            pagina=None if aprobadores is None else aprobadores.origenes_pagina[0],
            usuarios=[] if aprobadores is None else aprobadores.usuarios,
            aprobadores=0 if aprobadores is None else aprobadores.cantidad,
            credenciales=[] if aprobadores is None else sorted(aprobadores.credenciales),
            acciones_siempre=sorted(acciones_siempre) if self.activo else [],
            anuncios=anuncios,
            firmas=firmas,
        )

    def verificar(self, firma: FirmaAprobacion | None, huella: bytes, agente: str) -> str:
        """Devuelve el usuario que aprobó y marca la solicitud como usada. Si no, lanza
        `FirmaInvalida`. `huella`: la que calculó el broker con sus valores validados."""
        if self.error is not None or self.aprobadores is None:
            raise FirmaInvalida("config")
        if firma is None:
            raise FirmaInvalida("sin-firma")
        credencial = self.aprobadores.credenciales.get(firma.credencial)
        if credencial is None:
            raise FirmaInvalida("credencial")
        ahora = self.reloj()
        self._purgar(ahora)
        if firma.vence + TOLERANCIA < ahora or firma.vence > ahora + MAX_ADELANTO:
            raise FirmaInvalida("vencida")
        if firma.solicitud in self._usadas:
            raise FirmaInvalida("usada")
        try:
            verificar_asercion(
                credencial.clave,
                credencial.algoritmo,
                de_b64url(firma.autenticador, MAX_AUTENTICADOR),
                de_b64url(firma.cliente, MAX_CLIENTE),
                de_b64url(firma.firma, MAX_FIRMA),
                desafio(huella, agente, firma.solicitud, firma.vence),
                self.aprobadores.rp_id,
                self.aprobadores.origenes,
            )
        except FirmaNoVerifica as error:
            raise FirmaInvalida(error.motivo) from None
        except ValueError:
            raise FirmaInvalida("firma") from None
        self._usadas[firma.solicitud] = firma.vence + TOLERANCIA
        return credencial.usuario

    def _purgar(self, ahora: datetime) -> None:
        for solicitud in [s for s, hasta in self._usadas.items() if hasta < ahora]:
            del self._usadas[solicitud]
