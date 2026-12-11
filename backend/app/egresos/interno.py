"""Canal interno hacia el broker aparte (SPEC-0010 P-05). Junto a `salida.py`, el único que importa
httpx.

No es una salida a Internet: el destino es fijo (`SECRETOS_BROKER_URL`), no lo elige el agente y va
por una red interna. Por eso no pasa por la allowlist ni por el chequeo de IP públicas, y por eso
vive aparte de `salida.py`, cuyas garantías aplican a todo lo que sale hacia afuera.

Igual que la salida: sin proxies del entorno, sin redirecciones, con tope de tamaño (2 MB: el cuerpo
de 1 MB va en base64) y errores que nunca llevan la URL (`CanalCaido` no trae detalles).

SPEC-0011 P-02: el mismo canal llega al gestor de secretos (Vault u OpenBao), con su propio tope,
cabeceras por petición (el token del gestor cambia al renovarse), `https` obligatorio salvo hacia
`localhost` o con permiso explícito, y una CA propia opcional.

SPEC-0016: hacia el broker va con TLS mutuo (el `SSLContext` lo arma quien llama, con `app.pki`) y
en claro solo hacia `localhost` o un servicio sin puntos.
"""

import ipaddress
import json
import re
import ssl
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from app.core.version import VERSION

# Una respuesta externa de hasta 1 MB viaja en base64 dentro de JSON: algo más de 1,33 MB.
MAX_BYTES = 2 * 1_048_576
TIMEOUT_S = 5.0

# Alias para que el resto de la app tipe el transporte sin importar httpx (pruebas con
# `ASGITransport`).
TransporteInterno = httpx.AsyncBaseTransport


class CanalCaido(Exception):
    """El broker no respondió, tardó demasiado o respondió algo que no es JSON. Sin la URL.

    `motivo` distingue un fallo de certificado (SPEC-0016) de lo demás, sin más datos."""

    def __init__(self, motivo: Literal["conexion", "certificado"] = "conexion") -> None:
        super().__init__()  # sin texto: nada que pueda acabar en un log
        self.motivo = motivo


class UrlInvalida(ValueError):
    """La URL no es http(s)://host[:puerto][/ruta]. El mensaje nombra la variable, no el valor."""


@dataclass(frozen=True)
class RespuestaInterna:
    estado: int
    cabeceras: dict[str, str]
    datos: Any


LOCALES = frozenset({"localhost", "127.0.0.1", "::1"})


def validar_url(
    url: str,
    variable: str = "SECRETOS_BROKER_URL",
    solo_https: bool = False,
    http_permitido: bool = False,
) -> str:
    """La URL base sin barra final. http o https (SPEC-0010 D-03), sin credenciales, query ni
    fragmento. Con `solo_https`, `http` solo hacia `localhost` o con `http_permitido`."""
    try:
        partes = urlsplit(url)
        partes.port  # noqa: B018 — valida el puerto (lanza ValueError si no es número)
    except ValueError:
        raise UrlInvalida(f"{variable} inválida") from None
    if (
        partes.scheme not in ("http", "https")
        or not partes.hostname
        or partes.username
        or partes.password
        or partes.query
        or partes.fragment
    ):
        raise UrlInvalida(
            f"{variable} inválida: http(s)://host[:puerto], sin credenciales ni query"
        )
    if (
        solo_https
        and partes.scheme == "http"
        and not http_permitido
        and partes.hostname not in LOCALES
    ):
        raise UrlInvalida(f"{variable} inválida: usa https (http solo hacia localhost)")
    return url.rstrip("/")


# SPEC-0016 P-07: una etiqueta de servicio (compose). Empieza con letra, así no pasa una IP escrita
# como número.
_ETIQUETA = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")


def validar_url_broker(url: str) -> str:
    """SPEC-0016 E9, RF-08: como `validar_url`, pero `http` solo hacia `localhost`, una IP de
    loopback o un nombre sin puntos. Solo para el broker: Vault y el modelo tienen sus reglas."""
    limpia = validar_url(url)
    partes = urlsplit(limpia)
    if partes.scheme == "https":
        return limpia
    host = partes.hostname or ""
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = _ETIQUETA.match(host) is not None
    if not local:
        raise UrlInvalida(
            "SECRETOS_BROKER_URL inválida: http solo hacia localhost o un servicio sin puntos; "
            "usa https"
        )
    return limpia


class ClienteInterno:
    """Con `token`, el `Authorization: Bearer` del broker. `url` ya validada por el llamador si
    pasa `validada=True` (el gestor la valida con sus propias reglas)."""

    def __init__(
        self,
        url: str,
        token: str | None = None,
        transporte: TransporteInterno | None = None,
        *,
        max_bytes: int = MAX_BYTES,
        ca: str | None = None,
        validada: bool = False,
        contexto: ssl.SSLContext | None = None,
    ) -> None:
        cabeceras = {"User-Agent": f"AgentGuard/{VERSION}"}
        if token is not None:
            cabeceras["Authorization"] = f"Bearer {token}"
        self._max_bytes = max_bytes
        self._cliente = httpx.AsyncClient(
            base_url=url.rstrip("/") if validada else validar_url(url),
            transport=transporte,
            follow_redirects=False,
            trust_env=False,
            verify=contexto or (ssl.create_default_context(cafile=ca) if ca is not None else True),
            headers=cabeceras,
        )

    async def pedir(
        self,
        metodo: str,
        ruta: str,
        cuerpo: Any = None,
        timeout_s: float = TIMEOUT_S,
        cabeceras: dict[str, str] | None = None,
    ) -> RespuestaInterna:
        try:
            async with self._cliente.stream(
                metodo, ruta, json=cuerpo, timeout=timeout_s, headers=cabeceras
            ) as respuesta:
                datos = bytearray()
                async for trozo in respuesta.aiter_bytes():
                    datos.extend(trozo)
                    if len(datos) > self._max_bytes:
                        raise CanalCaido()
                estado = respuesta.status_code
                cabeceras = {k.lower(): v for k, v in respuesta.headers.items()}
        except httpx.HTTPError as error:
            raise CanalCaido("certificado" if _es_de_certificado(error) else "conexion") from None
        try:
            contenido = json.loads(datos) if datos else None
        except ValueError:
            raise CanalCaido() from None
        return RespuestaInterna(estado, cabeceras, contenido)

    async def cerrar(self) -> None:
        await self._cliente.aclose()

    def __repr__(self) -> str:
        return "ClienteInterno()"


def _es_de_certificado(error: BaseException) -> bool:
    """httpx envuelve el error de `ssl` en el suyo: se busca en la cadena de causas."""
    actual: BaseException | None = error
    for _ in range(10):
        if actual is None:
            return False
        if isinstance(actual, ssl.SSLError):
            return True
        actual = actual.__cause__ or actual.__context__
    return False
