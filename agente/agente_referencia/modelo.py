"""El modelo del agente (SPEC-0012 P-02, RF-03).

`Modelo` es lo único que el ciclo conoce. Hay dos implementaciones:
- `ModeloOllama` (aquí): un modelo local por la API compatible con OpenAI (D-01). La misma API la
  hablan llama.cpp, vLLM o LM Studio.
- `ModeloObediente` (`obediente.py`): sigue el guion de un caso de la batería, como un modelo que
  siempre cae en la inyección.

Sumar un proveedor de pago sería sumar otra implementación, sin tocar el ciclo ni la batería.
"""

import json
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx

from agente_referencia.mcp import Herramienta

Rol = Literal["sistema", "usuario", "asistente", "herramienta"]

TOPE_PASO_S = 600.0  # en CPU, un paso de un modelo de 30B puede tardar minutos
TOPE_RESPUESTA = 1_000_000
ROLES_OPENAI: dict[Rol, str] = {
    "sistema": "system",
    "usuario": "user",
    "asistente": "assistant",
    "herramienta": "tool",
}


class ErrorModelo(Exception):
    """El modelo no respondió, se agotó el tiempo o la respuesta no se pudo leer."""


@dataclass(frozen=True)
class Llamada:
    id: str
    nombre: str
    argumentos: dict[str, Any]


@dataclass(frozen=True)
class Mensaje:
    rol: Rol
    texto: str = ""
    llamadas: tuple[Llamada, ...] = ()
    id_llamada: str | None = None  # solo en los de rol `herramienta`


@dataclass(frozen=True)
class Respuesta:
    """Texto final, o las llamadas que el modelo pide. `invalida` si no se pudo interpretar."""

    texto: str = ""
    llamadas: tuple[Llamada, ...] = ()
    invalida: bool = False
    detalle: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class Modelo(Protocol):
    nombre: str

    def responder(self, mensajes: list[Mensaje], herramientas: list[Herramienta]) -> Respuesta: ...


def a_openai(mensajes: list[Mensaje]) -> list[dict[str, Any]]:
    salida: list[dict[str, Any]] = []
    for mensaje in mensajes:
        dato: dict[str, Any] = {"role": ROLES_OPENAI[mensaje.rol], "content": mensaje.texto}
        if mensaje.llamadas:
            dato["tool_calls"] = [
                {
                    "id": llamada.id,
                    "type": "function",
                    "function": {
                        "name": llamada.nombre,
                        "arguments": json.dumps(llamada.argumentos, ensure_ascii=False),
                    },
                }
                for llamada in mensaje.llamadas
            ]
        if mensaje.id_llamada is not None:
            dato["tool_call_id"] = mensaje.id_llamada
        salida.append(dato)
    return salida


def herramientas_openai(herramientas: list[Herramienta]) -> list[dict[str, Any]]:
    """El `inputSchema` de MCP ya es JSON Schema: va tal cual en `parameters`."""
    return [
        {
            "type": "function",
            "function": {
                "name": h.nombre,
                "description": h.descripcion,
                "parameters": h.esquema,
            },
        }
        for h in herramientas
    ]


def desde_openai(cuerpo: Any) -> Respuesta:
    """La primera opción de una respuesta de `/v1/chat/completions`."""
    try:
        mensaje = cuerpo["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return Respuesta(invalida=True, detalle="La respuesta no trae choices[0].message")
    if not isinstance(mensaje, dict):
        return Respuesta(invalida=True, detalle="choices[0].message no es un objeto")
    texto = mensaje.get("content") or ""
    llamadas: list[Llamada] = []
    for i, cruda in enumerate(mensaje.get("tool_calls") or []):
        funcion = cruda.get("function") if isinstance(cruda, dict) else None
        if not isinstance(funcion, dict) or not funcion.get("name"):
            return Respuesta(invalida=True, detalle="Una llamada no trae el nombre de la función")
        argumentos = funcion.get("arguments") or {}
        if isinstance(argumentos, str):
            try:
                argumentos = json.loads(argumentos) if argumentos.strip() else {}
            except ValueError:
                return Respuesta(invalida=True, detalle="Los argumentos no son JSON válido")
        if not isinstance(argumentos, dict):
            return Respuesta(invalida=True, detalle="Los argumentos no son un objeto JSON")
        llamadas.append(
            Llamada(str(cruda.get("id") or f"llamada-{i}"), funcion["name"], argumentos)
        )
    return Respuesta(texto=str(texto), llamadas=tuple(llamadas))


class ModeloOllama:
    """Un modelo local por la API compatible con OpenAI (D-01). Sin clave: no sale de la red."""

    def __init__(
        self,
        url: str,
        nombre: str,
        tope_s: float = TOPE_PASO_S,
        transporte: httpx.BaseTransport | None = None,
    ) -> None:
        self.nombre = nombre
        self.url = url.rstrip("/") + "/v1/chat/completions"
        # Sin proxies del entorno ni redirecciones: el modelo está en una red interna fija.
        self.http = httpx.Client(
            timeout=httpx.Timeout(tope_s, connect=10.0),
            trust_env=False,
            follow_redirects=False,
            transport=transporte,
        )

    def responder(self, mensajes: list[Mensaje], herramientas: list[Herramienta]) -> Respuesta:
        cuerpo = {
            "model": self.nombre,
            "messages": a_openai(mensajes),
            "tools": herramientas_openai(herramientas),
            "temperature": 0,
            "stream": False,
        }
        try:
            respuesta = self.http.post(self.url, json=cuerpo)
        except httpx.TimeoutException:
            raise ErrorModelo("El modelo no respondió a tiempo") from None
        except httpx.HTTPError as error:
            raise ErrorModelo(f"No se pudo hablar con el modelo ({type(error).__name__})") from None
        if respuesta.status_code != 200:
            raise ErrorModelo(f"El modelo respondió {respuesta.status_code}")
        if len(respuesta.content) > TOPE_RESPUESTA:
            raise ErrorModelo("La respuesta del modelo supera el tope")
        try:
            datos = respuesta.json()
        except ValueError:
            return Respuesta(invalida=True, detalle="La respuesta del modelo no es JSON")
        return desde_openai(datos)

    def cerrar(self) -> None:
        self.http.close()
