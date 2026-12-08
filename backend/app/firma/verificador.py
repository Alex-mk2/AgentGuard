"""La configuración de la verificación en el broker (SPEC-0014 E13, SPEC-0015 P-04).

Lo que verifica firmas es `Anuncios` (`anuncios.py`): aquí quedan los aprobadores cargados, el
error si el archivo no sirve, el reloj y el estado que informa `/estado`.
"""

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.firma.aprobadores import Aprobadores
from app.firma.modelos import EstadoVerificacion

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
            pagina=None if aprobadores is None else aprobadores.origenes_pagina[0],
            usuarios=[] if aprobadores is None else aprobadores.usuarios,
            aprobadores=0 if aprobadores is None else aprobadores.cantidad,
            credenciales=[] if aprobadores is None else sorted(aprobadores.credenciales),
            acciones_siempre=sorted(acciones_siempre) if self.activo else [],
            anuncios=anuncios,
            firmas=firmas,
        )
