"""JSON-RPC 2.0 de MCP (SPEC-0007 E1, E3, E5, RF-02), sin FastAPI.

Todo lo que llega es entrada hostil: se acotan el `id`, el `method` y la forma de `params`, y
ningún error repite lo recibido. Los `arguments` de una herramienta los valida después el broker o
el egreso web, como por REST.
"""

import json
from dataclasses import dataclass
from typing import Any

# La más reciente primero: es la que se ofrece si el cliente pide otra (E3). Las anteriores a
# 2025-06-18 exigen aceptar lotes y no mandan `MCP-Protocol-Version`: quedan fuera.
VERSIONES = ("2025-11-25", "2025-06-18")

ERROR_DE_LECTURA = -32700
PETICION_INVALIDA = -32600
METODO_DESCONOCIDO = -32601
PARAMETROS_INVALIDOS = -32602

MAX_METODO = 128
MAX_ID_TEXTO = 128
MAX_ID_ENTERO = 2**53  # lo que un cliente JavaScript representa sin perder precisión

IdJsonRpc = str | int


class ErrorProtocolo(Exception):
    """Un error JSON-RPC. `mensaje` es siempre un texto fijo: nunca lleva valores recibidos."""

    def __init__(self, codigo: int, mensaje: str, id_peticion: IdJsonRpc | None = None) -> None:
        super().__init__(mensaje)
        self.codigo, self.mensaje, self.id = codigo, mensaje, id_peticion

    def respuesta(self) -> dict[str, Any]:
        return error(self.id, self.codigo, self.mensaje)


@dataclass(frozen=True)
class Peticion:
    id: IdJsonRpc
    metodo: str
    params: dict[str, Any]


@dataclass(frozen=True)
class Notificacion:
    metodo: str


@dataclass(frozen=True)
class RespuestaDelCliente:
    """Respuesta a algo que el servidor pidió. Este servidor no pide nada: se acepta y se ignora."""


Mensaje = Peticion | Notificacion | RespuestaDelCliente


def leer(cuerpo: bytes) -> Mensaje:
    """Del cuerpo HTTP al mensaje. `ErrorProtocolo` con id `null` si no se puede leer."""
    try:
        datos = json.loads(cuerpo)
    except (ValueError, RecursionError):
        # RecursionError: un JSON anidado miles de niveles no es un mensaje MCP.
        raise ErrorProtocolo(ERROR_DE_LECTURA, "JSON inválido") from None
    return clasificar(datos)


def clasificar(datos: Any) -> Mensaje:
    if isinstance(datos, list):
        raise ErrorProtocolo(PETICION_INVALIDA, "No se aceptan lotes")
    if not isinstance(datos, dict) or datos.get("jsonrpc") != "2.0":
        raise ErrorProtocolo(PETICION_INVALIDA, "Se esperaba un objeto JSON-RPC 2.0")
    tiene_id = "id" in datos
    id_peticion = _id(datos["id"]) if tiene_id else None
    if "method" not in datos:
        if tiene_id and ("result" in datos or "error" in datos):
            return RespuestaDelCliente()
        raise ErrorProtocolo(PETICION_INVALIDA, "Falta method")
    metodo = datos["method"]
    if not isinstance(metodo, str) or not metodo or len(metodo) > MAX_METODO:
        raise ErrorProtocolo(PETICION_INVALIDA, "method inválido", id_peticion)
    if id_peticion is None:  # sin `id`: notificación (`_id` nunca devuelve None)
        return Notificacion(metodo)
    params = datos.get("params", {})
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ErrorProtocolo(PARAMETROS_INVALIDOS, "params debe ser un objeto", id_peticion)
    return Peticion(id_peticion, metodo, params)


def _id(valor: Any) -> IdJsonRpc:
    # bool es subclase de int: `true` no es un id.
    if isinstance(valor, str) and 0 < len(valor) <= MAX_ID_TEXTO:
        return valor
    if isinstance(valor, int) and not isinstance(valor, bool) and abs(valor) <= MAX_ID_ENTERO:
        return valor
    raise ErrorProtocolo(PETICION_INVALIDA, "id inválido")


def negociar(pedida: Any) -> str:
    """E3: la pedida si se soporta; si no, la más reciente (el cliente decide si sigue)."""
    return pedida if isinstance(pedida, str) and pedida in VERSIONES else VERSIONES[0]


def resultado(id_peticion: IdJsonRpc, contenido: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_peticion, "result": contenido}


def error(id_peticion: IdJsonRpc | None, codigo: int, mensaje: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_peticion, "error": {"code": codigo, "message": mensaje}}
