"""Gestor de secretos falso para SPEC-0011 (P-08): el API HTTP de Vault/OpenBao que usa
`FuenteVault` (login AppRole, `renew-self` y KV v2), sin red, con palancas para las pruebas."""

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

from app.secretos import FuenteVault
from app.secretos.config_vault import ConfiguracionVault

# Valores INVENTADOS para las pruebas; se marcan para gitleaks solo aquí.
ROLE_ID = "rol-falso-de-prueba-0001"  # gitleaks:allow
SECRET_ID = "credencial-approle-falsa-de-prueba-0002"  # gitleaks:allow
VALOR_GITHUB = "valor-del-gestor-falso-github-0003"  # gitleaks:allow
VALOR_ROTADO = "valor-del-gestor-falso-rotado-0004"  # gitleaks:allow
VALOR_ECO = "valor-del-gestor-falso-eco-0005"  # gitleaks:allow
URL = "https://gestor.interno:8200"
MOUNT = "agentguard"


class Reloj:
    """Monotónico falso: las pruebas de vencimiento no duermen."""

    def __init__(self) -> None:
        self.ahora = 1000.0

    def __call__(self) -> float:
        return self.ahora

    def avanzar(self, segundos: float) -> None:
        self.ahora += segundos


class GestorFalso:
    def __init__(self, vida_s: int = 900, renovable: bool = True) -> None:
        # ruta dentro del mount → {clave: valor}
        self.kv: dict[str, dict[str, Any]] = {
            "github_token": {"valor": VALOR_GITHUB},
            "eco_key": {"valor": VALOR_ECO},
        }
        self.vida_s, self.renovable = vida_s, renovable
        self.caido = False
        self.forzada: httpx.Response | None = None  # respuesta fija para las lecturas KV
        self.tokens: set[str] = set()
        self.logins = 0
        self.renovaciones = 0
        self.lecturas: dict[str, int] = {}
        self.vistas: list[httpx.Request] = []
        self.transporte = httpx.MockTransport(self._atender)

    def revocar(self) -> None:
        self.tokens.clear()

    def total_lecturas(self) -> int:
        return sum(self.lecturas.values())

    async def _atender(self, peticion: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)  # cede el turno: deja ver lecturas concurrentes
        self.vistas.append(peticion)
        if self.caido:
            raise httpx.ConnectError(f"rechazada {peticion.url}", request=peticion)
        ruta = peticion.url.path
        token = peticion.headers.get("x-vault-token")
        if ruta == "/v1/auth/approle/login" and peticion.method == "POST":
            datos = json.loads(peticion.content)
            if datos != {"role_id": ROLE_ID, "secret_id": SECRET_ID}:
                return httpx.Response(400, json={"errors": ["invalid role or secret ID"]})
            self.logins += 1
            nuevo = f"token-falso-{self.logins:04d}"
            self.tokens.add(nuevo)
            return httpx.Response(200, json=self._auth(nuevo))
        if ruta == "/v1/auth/token/renew-self" and peticion.method == "POST":
            if token not in self.tokens:
                return httpx.Response(403, json={"errors": ["permission denied"]})
            self.renovaciones += 1
            return httpx.Response(200, json=self._auth(token))
        prefijo = f"/v1/{MOUNT}/data/"
        if ruta.startswith(prefijo) and peticion.method == "GET":
            nombre = ruta.removeprefix(prefijo)
            self.lecturas[nombre] = self.lecturas.get(nombre, 0) + 1
            if token not in self.tokens:
                return httpx.Response(403, json={"errors": ["permission denied"]})
            if self.forzada is not None:
                return self.forzada
            if nombre not in self.kv:
                return httpx.Response(404, json={"errors": []})
            return httpx.Response(
                200, json={"data": {"data": self.kv[nombre], "metadata": {"version": 1}}}
            )
        return httpx.Response(404, json={"errors": []})

    def _auth(self, token: str) -> dict[str, Any]:
        return {
            "auth": {
                "client_token": token,
                "lease_duration": self.vida_s,
                "renewable": self.renovable,
                "policies": ["agentguard-broker"],
            }
        }


def config_vault(**cambios: Any) -> ConfiguracionVault:
    datos: dict[str, Any] = {"url": URL, "mount": MOUNT, "ttl_s": 300}
    datos.update(cambios)
    return ConfiguracionVault.model_validate(datos)


def escribir_vault(tmp_path: Path, datos: dict[str, Any] | str | None = None) -> Path:
    ruta = tmp_path / "vault.json"
    contenido = {"url": URL, "mount": MOUNT, "ttl_s": 300} if datos is None else datos
    ruta.write_text(
        contenido if isinstance(contenido, str) else json.dumps(contenido), encoding="utf-8"
    )
    return ruta


def fuente(
    gestor: GestorFalso,
    reloj: Reloj | None = None,
    declarados: frozenset[str] = frozenset({"github_token", "eco_key"}),
    secret_id: str = SECRET_ID,
    **cambios: Any,
) -> FuenteVault:
    return FuenteVault(
        config_vault(**cambios),
        declarados,
        SecretStr(ROLE_ID),
        SecretStr(secret_id),
        gestor.transporte,
        reloj=reloj or Reloj(),
    )
