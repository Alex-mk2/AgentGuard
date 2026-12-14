"""`APROBACION_CONFIG` (SPEC-0006 RF-01). Sin archivo valen los valores por defecto.

Que `notificar` nombre una acción válida del broker lo revisa `main` al armar la app: este módulo
no conoce el broker (RF-03).
"""

import ipaddress
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

# Mismo patrón que los ids de acción del broker (SPEC-0003).
ID_ACCION = r"^[a-z0-9][a-z0-9._-]{0,63}$"

# Un nombre de una sola etiqueta: un servicio del compose, nunca un dominio.
_ETIQUETA = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
# ASCII imprimible sin espacios: va dentro de un texto de una sola línea (SPEC-0021 P-02).
_SIN_ESPACIOS = re.compile(r"[\x21-\x7e]+")
MAX_URL_DASHBOARD = 200


class ConfiguracionAprobacionInvalida(Exception):
    """El archivo no existe, no es JSON o no cumple el esquema. El mensaje no trae valores."""


def _es_local(host: str) -> bool:
    """`localhost`, una IP literal privada, de loopback o link-local, o un nombre sin puntos.
    Es la regla de SPEC-0010 y SPEC-0013; se repite aquí porque un módulo no importa a otro."""
    host = host.lower()
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return _ETIQUETA.fullmatch(host) is not None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local


def validar_url_dashboard(url: str) -> str:
    """SPEC-0021 RF-01: `https://host[:puerto][/ruta]` sin barra final, credenciales, query ni
    fragmento; `http` solo en una red local. Los errores no repiten la URL."""
    if len(url) > MAX_URL_DASHBOARD or _SIN_ESPACIOS.fullmatch(url) is None:
        raise ValueError("`url_dashboard` inválida: ASCII sin espacios, de hasta 200 caracteres")
    try:
        partes = urlsplit(url)
        partes.port  # noqa: B018 — valida el puerto (lanza ValueError si no es número)
    except ValueError:
        raise ValueError("`url_dashboard` inválida") from None
    if (
        partes.scheme not in ("http", "https")
        or not partes.hostname
        or partes.username
        or partes.password
        or partes.query
        or partes.fragment
        or "?" in url
        or "#" in url
    ):
        raise ValueError(
            "`url_dashboard` inválida: https://host[:puerto][/ruta], sin credenciales ni query"
        )
    if partes.scheme == "http" and not _es_local(partes.hostname):
        raise ValueError(
            "`url_dashboard` usa http: solo en localhost, una IP privada o un nombre sin puntos"
        )
    return url.rstrip("/")


class ConfiguracionAprobacion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    minutos_decision: int = Field(default=15, ge=1, le=1440)  # E11
    minutos_boleto: int = Field(default=5, ge=1, le=60)  # E11
    max_pendientes_agente: int = Field(default=20, ge=1, le=1000)  # RF-02
    max_pendientes: int = Field(default=1000, ge=1, le=100_000)  # RF-02
    notificar: str | None = Field(default=None, pattern=ID_ACCION)  # E13
    url_dashboard: str | None = None  # SPEC-0021 RF-01: base del enlace del aviso

    @field_validator("url_dashboard")
    @classmethod
    def _validar_url_dashboard(cls, valor: str | None) -> str | None:
        return None if valor is None else validar_url_dashboard(valor)


def cargar_configuracion(ruta: Path) -> ConfiguracionAprobacion:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except OSError as error:
        raise ConfiguracionAprobacionInvalida(f"no se pudo leer {ruta.name}") from error
    except json.JSONDecodeError as error:
        raise ConfiguracionAprobacionInvalida(
            f"{ruta.name} no es JSON válido (línea {error.lineno})"
        ) from None
    try:
        return ConfiguracionAprobacion.model_validate(datos)
    except ValidationError as error:
        problemas = "; ".join(
            f"{'.'.join(str(parte) for parte in detalle['loc']) or 'raíz'}: {detalle['msg']}"
            for detalle in error.errors(include_input=False, include_url=False)[:5]
        )
        raise ConfiguracionAprobacionInvalida(f"{ruta.name} inválido: {problemas}") from None
