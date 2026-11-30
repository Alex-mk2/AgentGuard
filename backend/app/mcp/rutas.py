"""Transporte Streamable HTTP de MCP (SPEC-0007 E1 a E6, E17, E18), solo con respuestas JSON.

Orden fijo: configuración → `Origin` → token → `Accept` → mensaje → sesión → versión. Lo que falla
antes de autenticar no revela nada del protocolo ni de las herramientas.
"""

from typing import Annotated

from fastapi import APIRouter, Header, Request, Response
from fastapi.responses import JSONResponse

from app.agentes import Agente, token_bearer
from app.inyeccion import Contenida
from app.mcp.protocolo import (
    VERSIONES,
    ErrorProtocolo,
    Notificacion,
    Peticion,
    RespuestaDelCliente,
    leer,
    resultado,
)
from app.mcp.servidor import NoDisponible, ServidorMcp, SesionMcpDesconocida

router = APIRouter(prefix="/mcp", tags=["mcp"])

CABECERA_SESION_MCP = "Mcp-Session-Id"
CABECERA_VERSION = "MCP-Protocol-Version"
NO_CONFIGURADO = "Servidor MCP no disponible: el Secret Broker no está configurado"


def _servidor(request: Request) -> ServidorMcp:
    servidor: ServidorMcp = request.app.state.servidor_mcp
    return servidor


def _detalle(codigo: int, detalle: str, cabeceras: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=codigo, content={"detail": detalle}, headers=cabeceras)


def _sin_token() -> JSONResponse:
    return _detalle(401, "Token de agente inválido", {"WWW-Authenticate": "Bearer"})


def _entrada(
    servidor: ServidorMcp, origen: str | None, authorization: str | None
) -> Agente | JSONResponse:
    """Lo común a POST y DELETE: configuración, `Origin` (E6) y token (E2)."""
    if servidor.broker.config is None:
        return _detalle(503, NO_CONFIGURADO)
    if not servidor.origen_permitido(origen):
        return _detalle(403, "Origen no permitido")
    agente = servidor.autenticar(token_bearer(authorization))
    return _sin_token() if agente is None else agente


def _acepta_json(accept: str | None) -> bool:
    if accept is None:
        return True
    tipos = {parte.split(";")[0].strip().lower() for parte in accept.split(",")}
    return bool(tipos & {"application/json", "application/*", "*/*"})


@router.post("", responses={202: {}, 400: {}, 401: {}, 403: {}, 404: {}, 406: {}, 429: {}, 503: {}})
async def mensaje(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    origin: Annotated[str | None, Header(max_length=512)] = None,
    accept: Annotated[str | None, Header(max_length=512)] = None,
    id_sesion: Annotated[str | None, Header(alias=CABECERA_SESION_MCP, max_length=128)] = None,
    version_pedida: Annotated[str | None, Header(alias=CABECERA_VERSION, max_length=32)] = None,
) -> Response:
    servidor = _servidor(request)
    agente = _entrada(servidor, origin, authorization)
    if isinstance(agente, JSONResponse):
        return agente
    if not _acepta_json(accept):
        return _detalle(406, "Este servidor responde application/json")
    try:
        recibido = leer(await request.body())
    except ErrorProtocolo as error:
        return JSONResponse(status_code=400, content=error.respuesta())

    # `initialize` siempre abre una sesión nueva, también para reconectar (acotado por el tope de
    # sesiones de la contención, 429).
    if isinstance(recibido, Peticion) and recibido.metodo == "initialize":
        try:
            contenido, nueva = servidor.iniciar(agente, recibido)
        except NoDisponible:
            return _detalle(503, NO_CONFIGURADO)
        except Contenida as error:
            return _detalle(error.codigo, error.detalle)
        return JSONResponse(
            content=resultado(recibido.id, contenido), headers={CABECERA_SESION_MCP: nueva}
        )

    # E4: fuera de `initialize`, siempre una sesión propia y una versión soportada.
    if id_sesion is None:
        return _detalle(400, f"Falta {CABECERA_SESION_MCP}: primero initialize")
    try:
        servidor.sesion(agente, id_sesion)
    except SesionMcpDesconocida:
        return _detalle(404, "Sesión MCP desconocida: vuelve a inicializar")
    if version_pedida is not None and version_pedida not in VERSIONES:
        return _detalle(400, "Versión de MCP no soportada")

    if isinstance(recibido, Notificacion | RespuestaDelCliente):
        return Response(status_code=202)  # E5: se aceptan y no hay nada que responder
    try:
        contenido = await servidor.atender(agente, token_bearer(authorization), id_sesion, recibido)
    except ErrorProtocolo as error:
        return JSONResponse(content=error.respuesta())
    except NoDisponible:
        return _detalle(503, NO_CONFIGURADO)
    except Contenida:
        # La sesión venció entre la verificación y la llamada.
        return _detalle(404, "Sesión MCP desconocida: vuelve a inicializar")
    return JSONResponse(content=resultado(recibido.id, contenido))


@router.get("", status_code=405, responses={405: {}})
async def sin_flujo() -> Response:
    """E1: sin SSE, el servidor nunca inicia mensajes."""
    return Response(status_code=405, headers={"Allow": "POST, DELETE"})


@router.delete("", status_code=204, responses={400: {}, 401: {}, 403: {}, 404: {}, 503: {}})
async def cerrar(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    origin: Annotated[str | None, Header(max_length=512)] = None,
    id_sesion: Annotated[str | None, Header(alias=CABECERA_SESION_MCP, max_length=128)] = None,
) -> Response:
    """E17: cierra la sesión de contención y cancela sus aprobaciones pendientes."""
    servidor = _servidor(request)
    agente = _entrada(servidor, origin, authorization)
    if isinstance(agente, JSONResponse):
        return agente
    if id_sesion is None:
        return _detalle(400, f"Falta {CABECERA_SESION_MCP}")
    if not servidor.cerrar(agente, id_sesion):
        return _detalle(404, "Sesión MCP desconocida")
    return Response(status_code=204)


@router.get("/estado", responses={401: {}})
async def estado(
    request: Request, authorization: Annotated[str | None, Header()] = None
) -> JSONResponse:
    """E18, con el token de administración."""
    servidor = _servidor(request)
    if not servidor.registro.es_admin(token_bearer(authorization)):
        return _detalle(401, "Token de administración inválido", {"WWW-Authenticate": "Bearer"})
    return JSONResponse(content=servidor.estado())
