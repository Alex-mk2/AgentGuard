"""Lo que viaja (SPEC-0014): la firma de quien aprueba y el estado de la verificación.

Todo viene de un navegador o del proceso principal, que el broker no confía: formas cerradas,
topes de tamaño y nada de esto se refleja en un error.
"""

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.firma.webauthn import B64URL

PATRON_SOLICITUD = r"^[A-Za-z0-9_-]{16,64}$"


class _Cerrado(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Asercion(_Cerrado):
    """La respuesta de `navigator.credentials.get`, en base64url."""

    credencial: str = Field(pattern=B64URL, min_length=16, max_length=1366)
    autenticador: str = Field(pattern=B64URL, min_length=50, max_length=1366)
    cliente: str = Field(pattern=B64URL, min_length=20, max_length=5462)
    firma: str = Field(pattern=B64URL, min_length=16, max_length=1366)


class FirmaDecision(Asercion):
    """Lo que manda el dashboard al aprobar: la aserción y el vencimiento que se firmó."""

    vence: AwareDatetime


class FirmaAprobacion(FirmaDecision):
    """Lo que el proceso principal le manda al broker junto con la acción (P-02, contrato)."""

    solicitud: str = Field(pattern=PATRON_SOLICITUD)


class EstadoVerificacion(_Cerrado):
    """El bloque `aprobacion` del `/estado` del broker (E12, P-05). Ids de credenciales sí (no son
    secretos y la app los usa para ofrecer la passkey correcta); claves públicas, nunca."""

    verificada: bool
    error: str | None = None
    rp_id: str | None = None
    origenes: list[str] = Field(default_factory=list, max_length=10)
    aprobadores: int = 0
    credenciales: list[str] = Field(default_factory=list, max_length=250)
    acciones_siempre: list[str] = Field(default_factory=list, max_length=500)
