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
"""

import json
import ssl
from dataclasses import dataclass
from typing import Any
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
    """El broker no respondió, tardó demasiado o respondió algo que no es JSON. Sin la URL."""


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
            verify=ssl.create_default_context(cafile=ca) if ca is not None else True,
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
        except httpx.HTTPError:
            raise CanalCaido() from None
        try:
            contenido = json.loads(datos) if datos else None
        except ValueError:
            raise CanalCaido() from None
        return RespuestaInterna(estado, cabeceras, contenido)

    async def cerrar(self) -> None:
        await self._cliente.aclose()

    def __repr__(self) -> str:
        return "ClienteInterno()"
