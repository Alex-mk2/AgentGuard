"""Lo que viaja (SPEC-0014, SPEC-0015): firmas, anuncios, registros y el estado de la verificación.

Todo viene de un navegador o del proceso principal, que el broker no confía: formas cerradas,
topes de tamaño y nada de esto se refleja en un error.
"""

from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.firma.webauthn import B64URL

PATRON_SOLICITUD = r"^[A-Za-z0-9_-]{16,64}$"
PATRON_USUARIO = r"^[a-z][a-z0-9._-]{2,31}$"  # el de las cuentas del dashboard (SPEC-0009)
MAX_NOMBRE = 40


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
    secretos y la app los usa para ofrecer la passkey correcta); claves públicas, nunca.

    SPEC-0015 P-13: `pagina` (el origen del enlace de firma), `usuarios` (los aprobadores del
    archivo) y cuántos anuncios y firmas vigentes tiene (E11). Nunca firmas ni parámetros."""

    verificada: bool
    error: str | None = None
    rp_id: str | None = None
    origenes: list[str] = Field(default_factory=list, max_length=10)  # se retira en SPEC-0015 T13
    pagina: str | None = None
    usuarios: list[str] = Field(default_factory=list, max_length=50)
    aprobadores: int = 0
    credenciales: list[str] = Field(default_factory=list, max_length=250)
    acciones_siempre: list[str] = Field(default_factory=list, max_length=500)
    anuncios: int = 0
    firmas: int = 0


# --- SPEC-0015: la página de firma del broker


class VistaAnuncio(_Cerrado):
    """Lo que muestra la página (E3): los datos que el broker validó y va a ejecutar, y lo que el
    navegador necesita para firmar. La página los inserta como texto."""

    agente: str
    accion: str
    descripcion: str
    metodo: str
    host: str
    parametros: dict[str, Any]
    vence: AwareDatetime
    desafio: str
    rp_id: str
    credenciales: list[str]
    firmante: str | None = None


class PedidoRegistroDesafio(_Cerrado):
    """El usuario del dashboard y un nombre para reconocer la passkey (P-09)."""

    usuario: str = Field(pattern=PATRON_USUARIO)
    nombre: str = Field(min_length=1, max_length=MAX_NOMBRE)


class DesafioRegistro(_Cerrado):
    id: str
    desafio: str
    rp_id: str
    usuario: str
    usuario_id: str
    nombre: str


class PedidoRegistro(_Cerrado):
    """Lo que entrega `navigator.credentials.create`, sin attestation (SPEC-0014 P-06)."""

    id: str = Field(pattern=PATRON_SOLICITUD)
    credencial: str = Field(pattern=B64URL, min_length=16, max_length=1366)
    cliente: str = Field(pattern=B64URL, min_length=20, max_length=5462)
    clave_publica: str = Field(pattern=B64URL, min_length=40, max_length=1366)  # SPKI DER
    algoritmo: Literal[-7, -8, -257]
