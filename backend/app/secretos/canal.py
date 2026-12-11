"""El protocolo entre el proceso principal y el broker aparte (SPEC-0010 P-04).

Lo comparten los dos lados: las rutas, el token de servicio y los modelos. El broker trata todo lo
que recibe como entrada hostil (RF-04): modelos estrictos, topes de cantidad y errores sin el valor.
"""

import hmac
from collections.abc import Mapping, MutableMapping
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.firma import PATRON_SOLICITUD, EstadoVerificacion

PREFIJO = "/interno/v1"
# B105: es el nombre de la variable de entorno, no un valor.
VARIABLE_TOKEN = "AGENTGUARD_BROKER_TOKEN"  # nosec B105
MIN_TOKEN = 32
MAX_TOKEN = 512


class TokenServicioInvalido(Exception):
    """Falta el token o no sirve. El mensaje nunca trae el valor ni su largo."""


def leer_token(entorno: Mapping[str, str]) -> str:
    """Lo retira del entorno si se puede (como los secretos) y lo valida: 32 o más caracteres
    ASCII visibles, sin espacios."""
    valor = entorno.get(VARIABLE_TOKEN, "")
    if isinstance(entorno, MutableMapping):
        entorno.pop(VARIABLE_TOKEN, None)
    if not valor:
        raise TokenServicioInvalido(f"{VARIABLE_TOKEN} no está definido")
    if not MIN_TOKEN <= len(valor) <= MAX_TOKEN or not all("!" <= c <= "~" for c in valor):
        raise TokenServicioInvalido(
            f"{VARIABLE_TOKEN} inválido: de {MIN_TOKEN} a {MAX_TOKEN} caracteres ASCII visibles"
        )
    return valor


def token_coincide(esperado: str, autorizacion: str | None) -> bool:
    """`Authorization: Bearer <token>`, comparado en tiempo constante (E9)."""
    if autorizacion is None or not autorizacion.startswith("Bearer "):
        return False
    recibido = autorizacion.removeprefix("Bearer ")
    return hmac.compare_digest(esperado.encode("utf-8"), recibido.encode("utf-8", "replace"))


class _Estricto(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


PATRON_AGENTE = r"^[a-z0-9][a-z0-9._-]{0,63}$"


class PedidoAccion(_Estricto):
    """E8: solo el id (en la ruta), los parámetros y el agente, para la auditoría. Nunca una URL,
    una cabecera, un método ni el nombre de un secreto."""

    agente: str = Field(pattern=PATRON_AGENTE)
    parametros: dict[str, Any] = Field(default_factory=dict, max_length=50)
    # SPEC-0015 E8: el id de la solicitud aprobada. En las `siempre` con la verificación activa, el
    # broker consume el anuncio firmado en su página; en el resto lo ignora.
    solicitud: str | None = Field(default=None, pattern=PATRON_SOLICITUD)


class PedidoAnuncio(_Estricto):
    """SPEC-0015 E1: lo que el principal anuncia de una solicitud que pide firma. La acción va en
    la ruta; el broker valida los parámetros con su configuración y calcula la huella."""

    solicitud: str = Field(pattern=PATRON_SOLICITUD)
    agente: str = Field(pattern=PATRON_AGENTE)
    parametros: dict[str, Any] = Field(default_factory=dict, max_length=50)
    vence: AwareDatetime  # el último momento en que la acción puede ejecutarse


class EstadoAnuncio(_Estricto):
    """SPEC-0015 E6: si el broker conoce la solicitud y quién la firmó. Nada más."""

    conocida: bool
    firmante: str | None = None


class PedidoContiene(_Estricto):
    operacion: Literal["contiene"]
    textos: list[str] = Field(max_length=1000)


class PedidoLimpiar(_Estricto):
    operacion: Literal["limpiar"]
    cuerpo_base64: str = Field(max_length=1_500_000)
    cabeceras: list[tuple[str, str]] = Field(max_length=200)


class RespuestaEjecucion(_Estricto):
    estado: int
    cabeceras: dict[str, str]
    cuerpo_base64: str
    limpiado: bool


class RespuestaLimpieza(_Estricto):
    cuerpo_base64: str
    cabeceras: list[tuple[str, str]]
    limpiado: bool


class EstadoFuente(_Estricto):
    """SPEC-0011 E11: de dónde salen los secretos. Solo nombres y textos fijos: nunca rutas del
    gestor, valores ni tokens."""

    tipo: Literal["entorno", "vault"]
    alcanzable: bool | None = None  # None: la fuente no tiene un servicio detrás
    error: str | None = Field(default=None, max_length=200)
    lecturas: dict[str, str] = Field(default_factory=dict, max_length=500)  # nombre → ISO 8601 UTC
    no_leidos: list[str] = Field(default_factory=list, max_length=500)
    # E1: `AGENTGUARD_SECRETO_*` que se retiraron sin usar porque la fuente es el gestor.
    ignorados: list[str] = Field(default_factory=list, max_length=500)


class EstadoCanal(_Estricto):
    """SPEC-0016 E8, E10: cómo va el canal y cuándo vencen sus certificados. Nunca rutas, claves ni
    números de serie."""

    modo: Literal["tls_mutuo", "en_claro"]
    app_vence: AwareDatetime | None = None  # lo completa `app`; el broker no lo conoce
    broker_vence: AwareDatetime | None = None
    ca_vence: AwareDatetime | None = None
    pagina_https: bool = False  # SPEC-0016 D-03: la página de firma se sirve con TLS
    error: str | None = Field(default=None, max_length=300)


class InformeBroker(_Estricto):
    """`GET /estado`: nombres, nunca valores (E3)."""

    secretos: list[str]
    acciones: list[str]
    max_por_minuto: int
    error: str | None = None
    fuente: EstadoFuente | None = None  # SPEC-0011: opcional, un broker anterior no lo trae
    aprobacion: EstadoVerificacion | None = None  # SPEC-0014 E12: ídem
    canal: EstadoCanal | None = None  # SPEC-0016: ídem
