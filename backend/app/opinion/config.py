"""Configuración de la segunda opinión (SPEC-0013 P-03, P-04, RF-01).

Opcional y apagada por defecto. El archivo nombra el modelo y sus topes; la URL tiene que ser
**local** (E14), y eso se decide sin DNS: un nombre con puntos podría resolver hoy a una IP privada
y mañana a una pública.
"""

import ipaddress
import json
import re
from pathlib import Path
from typing import Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

# Un nombre de una sola etiqueta: un servicio del compose (`modelo`), nunca un dominio.
_ETIQUETA = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class ConfiguracionOpinionInvalida(Exception):
    """El archivo no existe, no es JSON o no cumple el esquema. El mensaje no trae valores."""


def es_local(host: str) -> bool:
    """`localhost`, una IP literal privada, de loopback o link-local, o un nombre sin puntos."""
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


def validar_url_local(url: str) -> str:
    """La URL base sin barra final. http(s)://host[:puerto][/ruta], sin credenciales, query ni
    fragmento, y con un host local. Los errores no repiten la URL."""
    try:
        partes = urlsplit(url)
        partes.port  # noqa: B018 — valida el puerto (lanza ValueError si no es número)
    except ValueError:
        raise ValueError("`url` inválida") from None
    if (
        partes.scheme not in ("http", "https")
        or not partes.hostname
        or partes.username
        or partes.password
        or partes.query
        or partes.fragment
    ):
        raise ValueError("`url` inválida: http(s)://host[:puerto], sin credenciales ni query")
    if not es_local(partes.hostname):
        raise ValueError(
            "`url` no es local: usa localhost, una IP privada o un nombre de servicio sin puntos"
        )
    return url.rstrip("/")


class ConfiguracionOpinion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str = Field(min_length=1, max_length=2000)
    modelo: str = Field(min_length=1, max_length=200)
    tope_s: float = Field(default=10, ge=1, le=120)  # por consulta (D-01)
    tope_texto: int = Field(default=8000, ge=500, le=100_000)  # RF-06
    max_herramientas: int = Field(default=20, ge=1, le=100)  # RF-05
    tope_triada_s: float = Field(default=60, ge=1, le=600)  # total de un análisis
    concurrencia: int = Field(default=2, ge=1, le=16)
    tope_fondo_s: float = Field(default=120, ge=1, le=600)  # SPEC-0018: nadie está esperando
    cache: int = Field(default=1024, ge=0, le=10_000)  # entradas; 0 la apaga
    calentar: bool = True  # una consulta mínima al arrancar (SPEC-0018 E10)
    razonar: bool = False  # `True`: el modelo puede «pensar» antes; mucho más lento en CPU
    inyeccion: bool = True
    triada: bool = True
    aprobacion: bool = True  # marcas para quien aprueba (SPEC-0022 RF-01)

    @model_validator(mode="after")
    def _validar(self) -> Self:
        if not self.modelo.isprintable():
            raise ValueError("`modelo`: solo caracteres imprimibles")
        object.__setattr__(self, "url", validar_url_local(self.url))
        return self


def cargar_configuracion(ruta: Path) -> ConfiguracionOpinion:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except OSError as error:
        raise ConfiguracionOpinionInvalida(f"no se pudo leer {ruta.name}") from error
    except json.JSONDecodeError as error:
        raise ConfiguracionOpinionInvalida(
            f"{ruta.name} no es JSON válido (línea {error.lineno})"
        ) from None
    try:
        return ConfiguracionOpinion.model_validate(datos)
    except ValidationError as error:
        problemas = "; ".join(
            f"{'.'.join(str(parte) for parte in detalle['loc']) or 'raíz'}: {detalle['msg']}"
            for detalle in error.errors(include_input=False, include_url=False)[:5]
        )
        raise ConfiguracionOpinionInvalida(f"{ruta.name} inválido: {problemas}") from None
