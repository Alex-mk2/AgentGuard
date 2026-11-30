"""Ayudas para las pruebas de SPEC-0007: un cliente MCP mínimo sobre el `TestClient`."""

import json
from itertools import count
from typing import Any

import httpx
from fastapi.testclient import TestClient

from tests.secretos_util import TOKEN_SOPORTE

MCP = "/api/v1/mcp"
ESTADO_MCP = "/api/v1/mcp/estado"
SESION_MCP = "Mcp-Session-Id"
VERSION_MCP = "MCP-Protocol-Version"
ACEPTA = "application/json, text/event-stream"


def mensaje(
    metodo: str, params: dict[str, Any] | None = None, id_peticion: Any = 1
) -> dict[str, Any]:
    cuerpo: dict[str, Any] = {"jsonrpc": "2.0", "id": id_peticion, "method": metodo}
    if params is not None:
        cuerpo["params"] = params
    return cuerpo


def iniciar(params: dict[str, Any] | None = None) -> dict[str, Any]:
    return mensaje(
        "initialize",
        params
        or {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "prueba", "version": "0"},
        },
    )


class ClienteMcp:
    """Inicializa al crearse y manda cada petición con la sesión, la versión y el token."""

    def __init__(self, cliente: TestClient, token: str = TOKEN_SOPORTE) -> None:
        self.cliente, self.token = cliente, token
        self._ids = count(2)
        respuesta = cliente.post(MCP, json=iniciar(), headers=self.cabeceras(sesion=False))
        assert respuesta.status_code == 200, respuesta.text
        self.sesion = respuesta.headers[SESION_MCP]
        self.version = respuesta.json()["result"]["protocolVersion"]
        notificado = cliente.post(
            MCP,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers=self.cabeceras(),
        )
        assert notificado.status_code == 202, notificado.text

    def cabeceras(self, sesion: bool = True) -> dict[str, str]:
        cabeceras = {"Authorization": f"Bearer {self.token}", "Accept": ACEPTA}
        if sesion:
            cabeceras[SESION_MCP] = self.sesion
            cabeceras[VERSION_MCP] = self.version
        return cabeceras

    def enviar(self, metodo: str, params: dict[str, Any] | None = None) -> httpx.Response:
        respuesta: httpx.Response = self.cliente.post(
            MCP, json=mensaje(metodo, params, next(self._ids)), headers=self.cabeceras()
        )
        return respuesta

    def pedir(self, metodo: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """El `result`; falla si la respuesta no es un resultado JSON-RPC."""
        respuesta = self.enviar(metodo, params)
        assert respuesta.status_code == 200, respuesta.text
        cuerpo: dict[str, Any] = respuesta.json()
        assert "result" in cuerpo, cuerpo
        resultado: dict[str, Any] = cuerpo["result"]
        return resultado

    def herramientas(self) -> list[str]:
        return [h["name"] for h in self.pedir("tools/list")["tools"]]

    def llamar(self, nombre: str, argumentos: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.pedir("tools/call", {"name": nombre, "arguments": argumentos or {}})

    def cerrar(self) -> httpx.Response:
        respuesta: httpx.Response = self.cliente.delete(MCP, headers=self.cabeceras())
        return respuesta


def metadatos(resultado: dict[str, Any]) -> dict[str, Any]:
    """Lo que AgentGuard dice del resultado: el primer bloque de `content` (fix/mcp-contenido)."""
    datos: dict[str, Any] = json.loads(resultado["content"][0]["text"])["agentguard"]
    return datos


def cuerpo(resultado: dict[str, Any]) -> str:
    """El texto del resultado (cuerpo, aviso o detalle), después de los metadatos."""
    return str(resultado["content"][1]["text"])
