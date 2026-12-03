"""Configuración del gestor de secretos del broker aparte (SPEC-0011 P-03).

`SECRETOS_VAULT_CONFIG` la monta **solo** el broker: las rutas del gestor son configuración suya, no
del proceso principal ni del dashboard (E11). Qué secretos leer no se repite aquí: son los `secreto`
de las acciones de `SECRETOS_CONFIG`. Por convención, `github_token` se lee de
`<mount>/data/github_token`, clave `valor`; `rutas` solo cambia esa convención para un nombre.
"""

import json
import re
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from app.secretos.config import NOMBRE_SECRETO

# Sin `.` (así tampoco `..`), sin `/` inicial ni final y sin `//`: una ruta no sale del mount.
SEGMENTOS = r"^[A-Za-z0-9_-][A-Za-z0-9_/-]{0,199}$"
CLAVE_POR_DEFECTO = "valor"
TTL_POR_DEFECTO = 300


def _segmentos(valor: str) -> str:
    if "//" in valor or valor.endswith("/"):
        raise ValueError("sin «//» ni «/» al final")
    return valor


Segmentos = Annotated[str, Field(pattern=SEGMENTOS), AfterValidator(_segmentos)]


class ConfiguracionVaultInvalida(Exception):
    """El archivo no existe, no es JSON o no cumple el esquema. El mensaje no trae valores."""


class _Estricto(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RutaSecreto(_Estricto):
    ruta: Segmentos
    clave: str = Field(default=CLAVE_POR_DEFECTO, pattern=r"^[A-Za-z0-9_.-]{1,128}$")


class ConfiguracionVault(_Estricto):
    url: str = Field(min_length=1, max_length=500)
    mount: Segmentos
    ttl_s: int = Field(default=TTL_POR_DEFECTO, ge=10, le=3600)
    ca: str | None = Field(default=None, min_length=1, max_length=500)
    rutas: dict[str, RutaSecreto] = Field(default_factory=dict, max_length=500)

    def ruta(self, nombre: str) -> RutaSecreto:
        return self.rutas.get(nombre) or RutaSecreto(ruta=nombre)

    def sobrantes(self, declarados: frozenset[str]) -> list[str]:
        """Rutas para nombres que ninguna acción usa: aviso, no error."""
        return sorted(set(self.rutas) - declarados)


def cargar_vault(ruta: Path) -> ConfiguracionVault:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except OSError:
        raise ConfiguracionVaultInvalida(f"no se pudo leer {ruta.name}") from None
    except json.JSONDecodeError as error:
        raise ConfiguracionVaultInvalida(
            f"{ruta.name} no es JSON válido (línea {error.lineno})"
        ) from None
    try:
        config = ConfiguracionVault.model_validate(datos)
    except ValidationError as error:
        problemas = "; ".join(
            f"{'.'.join(str(parte) for parte in detalle['loc']) or 'raíz'}: {detalle['msg']}"
            for detalle in error.errors(include_input=False, include_url=False)[:5]
        )
        raise ConfiguracionVaultInvalida(f"{ruta.name} inválido: {problemas}") from None
    malos = [n for n in config.rutas if not _nombre_valido(n)]
    if malos:
        raise ConfiguracionVaultInvalida(f"{ruta.name} inválido: rutas con nombres no válidos")
    return config


def _nombre_valido(nombre: str) -> bool:
    return re.fullmatch(NOMBRE_SECRETO, nombre) is not None
