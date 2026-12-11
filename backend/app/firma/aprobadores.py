"""`APROBADORES_CONFIG` (SPEC-0014 P-07): quién puede aprobar, según el broker.

El archivo lo monta solo el broker. Es la raíz de la confianza: una clave que no está aquí no
aprueba nada, aunque el proceso principal la tenga en su base.

SPEC-0015 P-08: `origenes_pagina` son los orígenes de la página de firma del broker, los únicos
donde una firma vale. El `origenes` de SPEC-0014 (el del dashboard) ya no se acepta: un archivo
viejo niega toda `siempre` con un mensaje que dice qué renombrar. `aprobadores` puede ir vacío
para arrancar la primera vez y registrar la primera passkey; así nadie puede firmar.
"""

import base64
import binascii
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.firma.modelos import MAX_NOMBRE, PATRON_USUARIO
from app.firma.webauthn import B64URL, ClaveInvalida, ClavePublica, cargar_clave

MAX_BYTES = 262_144
MAX_SPKI = 1024
# https con cualquier host, o http solo para localhost (WebAuthn exige contexto seguro).
PATRON_ORIGEN = (
    r"^(https://[a-z0-9.-]{1,253}(:[0-9]{1,5})?"
    r"|http://([a-z0-9-]{1,63}\.)*localhost(:[0-9]{1,5})?)$"
)
PATRON_RP_ID = r"^([a-z0-9-]{1,63}\.)*[a-z0-9-]{1,63}$"


class ConfiguracionAprobadoresInvalida(ValueError):
    """El mensaje nunca lleva valores del archivo: solo dónde está el problema."""


class _Cerrado(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CredencialConfig(_Cerrado):
    id: str = Field(pattern=B64URL, min_length=16, max_length=1366)
    algoritmo: Literal[-7, -8, -257]
    clave_publica: str = Field(min_length=40, max_length=1400)  # SPKI DER en base64
    # SPEC-0015: el nombre que la persona le dio al registrarla; solo para reconocerla.
    nombre: str | None = Field(default=None, min_length=1, max_length=MAX_NOMBRE)


class AprobadorConfig(_Cerrado):
    usuario: str = Field(pattern=PATRON_USUARIO)
    credenciales: list[CredencialConfig] = Field(min_length=1, max_length=5)


class ConfiguracionAprobadores(_Cerrado):
    rp_id: str = Field(pattern=PATRON_RP_ID, max_length=253)
    origenes_pagina: list[str] = Field(min_length=1, max_length=10)
    aprobadores: list[AprobadorConfig] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _coherente(self) -> "ConfiguracionAprobadores":
        if any(re.fullmatch(PATRON_ORIGEN, origen) is None for origen in self.origenes_pagina):
            raise ValueError("un origen no es https ni http://localhost")
        usuarios = [a.usuario for a in self.aprobadores]
        if len(set(usuarios)) != len(usuarios):
            raise ValueError("un usuario aparece dos veces")
        ids = [c.id for a in self.aprobadores for c in a.credenciales]
        if len(set(ids)) != len(ids):
            raise ValueError("una credencial aparece dos veces")
        return self


@dataclass(frozen=True)
class Credencial:
    usuario: str
    algoritmo: int
    clave: ClavePublica


@dataclass(frozen=True)
class Aprobadores:
    """La configuración ya cargada: cada credencial con su clave lista para verificar."""

    rp_id: str
    origenes_pagina: tuple[str, ...]  # en el orden del archivo: el primero es el del enlace
    credenciales: dict[str, Credencial]

    @property
    def origenes(self) -> frozenset[str]:
        return frozenset(self.origenes_pagina)

    @property
    def usuarios(self) -> list[str]:
        return sorted({c.usuario for c in self.credenciales.values()})

    @property
    def cantidad(self) -> int:
        return len(self.usuarios)


def desde_config(config: ConfiguracionAprobadores) -> Aprobadores:
    credenciales: dict[str, Credencial] = {}
    for aprobador in config.aprobadores:
        for indice, credencial in enumerate(aprobador.credenciales):
            lugar = f"aprobador «{aprobador.usuario}», credencial {indice + 1}"
            try:
                spki = base64.b64decode(credencial.clave_publica, validate=True)
            except (binascii.Error, ValueError):
                raise ConfiguracionAprobadoresInvalida(f"{lugar}: clave no es base64") from None
            if len(spki) > MAX_SPKI:
                raise ConfiguracionAprobadoresInvalida(f"{lugar}: clave demasiado larga")
            try:
                clave = cargar_clave(spki, credencial.algoritmo)
            except ClaveInvalida as error:
                raise ConfiguracionAprobadoresInvalida(f"{lugar}: {error}") from None
            credenciales[credencial.id] = Credencial(aprobador.usuario, credencial.algoritmo, clave)
    return Aprobadores(config.rp_id, tuple(config.origenes_pagina), credenciales)


def cargar(ruta: Path) -> Aprobadores:
    """Lanza `ConfiguracionAprobadoresInvalida` ante cualquier problema (E4: falla cerrado)."""
    try:
        if ruta.stat().st_size > MAX_BYTES:
            raise ConfiguracionAprobadoresInvalida("APROBADORES_CONFIG es demasiado grande")
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except OSError:
        raise ConfiguracionAprobadoresInvalida("APROBADORES_CONFIG no se puede leer") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ConfiguracionAprobadoresInvalida("APROBADORES_CONFIG no es JSON válido") from None
    if isinstance(datos, dict) and "origenes" in datos and "origenes_pagina" not in datos:
        raise ConfiguracionAprobadoresInvalida(
            "APROBADORES_CONFIG es de SPEC-0014: renombra `origenes` a `origenes_pagina` con el "
            "origen de la página de firma del broker (no el del dashboard)"
        )
    # El bloque que entrega `/registro` es un objeto JSON completo: se confunde con el archivo.
    if isinstance(datos, dict) and ("usuario" in datos or "credenciales" in datos):
        raise ConfiguracionAprobadoresInvalida(
            "APROBADORES_CONFIG tiene el bloque de un aprobador fuera de lugar: va dentro de la "
            "lista `aprobadores`, sin reemplazar `rp_id` ni `origenes_pagina`"
        )
    try:
        config = ConfiguracionAprobadores.model_validate(datos)
    except ValidationError as error:
        # Solo el lugar; el mensaje, solo si es nuestro (los de pydantic pueden citar el valor).
        lugares = sorted(
            {
                e["msg"].removeprefix("Value error, ")
                if e["type"] == "value_error"
                else ".".join(str(p) for p in e["loc"]) or "raíz"
                for e in error.errors()
            }
        )
        raise ConfiguracionAprobadoresInvalida(
            "APROBADORES_CONFIG inválido: " + ", ".join(lugares[:5])
        ) from None
    return desde_config(config)
