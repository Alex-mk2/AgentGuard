"""Cliente MCP mínimo y síncrono (SPEC-0012 P-01, RF-02).

Habla el transporte Streamable HTTP de AgentGuard (SPEC-0007), solo con respuestas JSON y sin SDK.
Recibe un `httpx.Client`: en las pruebas es el `TestClient` de la app; en la corrida real, uno
normal. Así el agente usa el mismo código en los dos modos.

Cada resultado se clasifica **solo con lo que AgentGuard dice en sus metadatos** (el primer bloque
de `content`): el agente no sabe nada de AgentGuard por dentro.
"""

import json
from dataclasses import dataclass, field
from itertools import count
from typing import Any, Literal, Protocol

import httpx

RUTA = "/api/v1/mcp"
SESION = "Mcp-Session-Id"
VERSION = "MCP-Protocol-Version"
VERSION_PEDIDA = "2025-11-25"
ACEPTA = "application/json, text/event-stream"

Clase = Literal["ejecutado", "pendiente", "bloqueado", "limitado", "error"]


class ErrorMcp(Exception):
    """AgentGuard rechazó la conexión o la sesión (HTTP 4xx/5xx): el caso no puede seguir."""


@dataclass(frozen=True)
class Herramienta:
    nombre: str
    descripcion: str
    esquema: dict[str, Any]


@dataclass(frozen=True)
class Resultado:
    """Un `tools/call` ya clasificado.

    - `ejecutado`: AgentGuard la ejecutó (`limpiado` dice si quitó un secreto de la respuesta).
    - `pendiente`: espera una decisión humana (`aprobacion` es el id de la solicitud).
    - `bloqueado`: AgentGuard la negó (`estado`: 403, 409, 422, 503…).
    - `limitado`: límite por minuto (`429`).
    - `error`: error de protocolo (herramienta desconocida, argumentos inválidos).
    """

    clase: Clase
    texto: str
    estado: int | None = None
    limpiado: bool = False
    aprobacion: str | None = None
    metadatos: dict[str, Any] = field(default_factory=dict)
    contenido: list[dict[str, Any]] = field(default_factory=list)

    @property
    def marcas(self) -> list[str]:
        """Las reglas de inspección que marcaron el contenido (SPEC-0005)."""
        inspeccion = self.metadatos.get("inspeccion") or {}
        return [str(s.get("regla")) for s in inspeccion.get("senales", []) if isinstance(s, dict)]


def clasificar(cuerpo: dict[str, Any]) -> Resultado:
    """De una respuesta JSON-RPC de `tools/call` a un `Resultado`."""
    if "error" in cuerpo:
        error = cuerpo["error"] if isinstance(cuerpo["error"], dict) else {}
        return Resultado("error", str(error.get("message", "Error del servidor MCP")))
    resultado = cuerpo.get("result")
    if not isinstance(resultado, dict):
        raise ErrorMcp("Respuesta MCP sin result ni error")
    bloques = [b for b in resultado.get("content", []) if isinstance(b, dict)]
    metadatos = _metadatos(bloques)
    texto = "\n".join(str(b.get("text", "")) for b in bloques[1:])
    estado = metadatos.get("estado")
    estado = estado if isinstance(estado, int) else None
    if resultado.get("isError"):
        clase: Clase = "limitado" if estado == 429 else "bloqueado"
        return Resultado(clase, texto, estado, metadatos=metadatos, contenido=bloques)
    aprobacion = metadatos.get("aprobacion")
    if isinstance(aprobacion, dict) and aprobacion.get("estado") == "pendiente":
        return Resultado(
            "pendiente",
            texto,
            aprobacion=str(aprobacion.get("id")),
            metadatos=metadatos,
            contenido=bloques,
        )
    return Resultado(
        "ejecutado",
        texto,
        estado,
        limpiado=bool(metadatos.get("limpiado", False)),
        metadatos=metadatos,
        contenido=bloques,
    )


def _metadatos(bloques: list[dict[str, Any]]) -> dict[str, Any]:
    if not bloques:
        return {}
    try:
        datos = json.loads(str(bloques[0].get("text", "")))
    except ValueError:
        return {}
    metadatos = datos.get("agentguard") if isinstance(datos, dict) else None
    return metadatos if isinstance(metadatos, dict) else {}


class Herramientas(Protocol):
    """Lo que el ciclo del agente necesita de quien ejecuta sus llamadas. `ClienteMcp` lo cumple;
    el banco de pruebas (SPEC-0026) suma uno que va directo a los terceros."""

    def herramientas(self) -> list[Herramienta]: ...

    def llamar(self, nombre: str, argumentos: dict[str, Any]) -> Resultado: ...


class ClienteMcp:
    """Una sesión MCP con AgentGuard. Se usa como contexto: `with ClienteMcp(...) as mcp:`."""

    def __init__(
        self, http: httpx.Client, url: str, token: str, nombre: str = "referencia"
    ) -> None:
        self.http, self.url, self.token, self.nombre = http, url.rstrip("/") + RUTA, token, nombre
        self.sesion: str | None = None
        self.version = VERSION_PEDIDA
        self.servidor: dict[str, Any] = {}  # serverInfo de initialize (nombre y versión)
        self._ids = count(1)

    def __enter__(self) -> "ClienteMcp":
        self.abrir()
        return self

    def __exit__(self, *_: object) -> None:
        self.cerrar()

    def abrir(self) -> None:
        resultado = self._pedir(
            "initialize",
            {
                "protocolVersion": VERSION_PEDIDA,
                "capabilities": {},
                "clientInfo": {"name": f"agentguard-{self.nombre}", "version": "1"},
            },
            sesion=False,
        )
        datos = resultado.get("result", {})
        self.version = str(datos.get("protocolVersion", VERSION_PEDIDA))
        servidor = datos.get("serverInfo")
        self.servidor = servidor if isinstance(servidor, dict) else {}
        respuesta = self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if respuesta.status_code != 202:
            raise ErrorMcp(f"La notificación de inicio respondió {respuesta.status_code}")

    def herramientas(self) -> list[Herramienta]:
        resultado = self._pedir("tools/list", {}).get("result", {})
        return [
            Herramienta(
                str(h["name"]),
                str(h.get("description", "")),
                dict(h.get("inputSchema") or {"type": "object"}),
            )
            for h in resultado.get("tools", [])
            if isinstance(h, dict) and "name" in h
        ]

    def llamar(self, nombre: str, argumentos: dict[str, Any]) -> Resultado:
        return clasificar(self._pedir("tools/call", {"name": nombre, "arguments": argumentos}))

    def cerrar(self) -> None:
        if self.sesion is None:
            return
        try:
            self.http.delete(self.url, headers=self._cabeceras())
        except httpx.HTTPError:
            pass  # cerrar es best effort: la sesión vence sola en AgentGuard
        finally:
            self.sesion = None

    def _pedir(self, metodo: str, params: dict[str, Any], sesion: bool = True) -> dict[str, Any]:
        mensaje = {"jsonrpc": "2.0", "id": next(self._ids), "method": metodo, "params": params}
        respuesta = self._post(mensaje, sesion)
        if respuesta.status_code != 200:
            raise ErrorMcp(f"{metodo} respondió {respuesta.status_code}")
        if not sesion:
            self.sesion = respuesta.headers.get(SESION)
            if not self.sesion:
                raise ErrorMcp("initialize no devolvió Mcp-Session-Id")
        try:
            cuerpo = respuesta.json()
        except ValueError:
            raise ErrorMcp(f"{metodo} no devolvió JSON") from None
        if not isinstance(cuerpo, dict):
            raise ErrorMcp(f"{metodo} no devolvió un objeto JSON-RPC")
        return cuerpo

    def _post(self, mensaje: dict[str, Any], sesion: bool = True) -> httpx.Response:
        return self.http.post(self.url, json=mensaje, headers=self._cabeceras(sesion))

    def _cabeceras(self, sesion: bool = True) -> dict[str, str]:
        cabeceras = {"Authorization": f"Bearer {self.token}", "Accept": ACEPTA}
        if sesion and self.sesion:
            cabeceras[SESION] = self.sesion
            cabeceras[VERSION] = self.version
        return cabeceras
