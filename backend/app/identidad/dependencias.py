"""Quién puede usar cada ruta (SPEC-0009 H3, E18, E19): dependencias de FastAPI.

`Annotated[Persona, Depends(lector)]` o `Depends(aprobador)` en la ruta: la regla queda junto a
ella y las rutas de los agentes no cambian (RF-05). El rol se lee de la base en cada pedido.
"""

from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.identidad.almacen import Persona
from app.identidad.servicio import Identidad

COOKIE = "__Host-agentguard"
CABECERA_CSRF = "X-AgentGuard-CSRF"
# SPEC-0025: el dashboard marca lo que consulta solo. No cuenta como uso de la sesión.
CABECERA_AUTOMATICA = "X-AgentGuard-Automatica"
ESCRITURAS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SIN_SESION = "Inicia sesión en el dashboard"
SIN_PERMISO = "Tu rol no permite esta acción"
SIN_CSRF = "Petición rechazada: falta la cabecera X-AgentGuard-CSRF o el origen no es el propio"


class SinPersona(Exception):
    """`401`: sin sesión, vencida o de una cuenta desactivada."""


class SinPermiso(Exception):
    """`403`: rol insuficiente o una escritura sin la protección de E18."""

    def __init__(self, detalle: str = SIN_PERMISO) -> None:
        super().__init__(detalle)
        self.detalle = detalle


def _identidad(request: Request) -> Identidad:
    identidad: Identidad = request.app.state.identidad
    return identidad


def tiene_cookie(request: Request) -> bool:
    return COOKIE in request.cookies


def exigir_mismo_origen(request: Request) -> None:
    """E18: un `Origin` presente debe ser el propio (o uno de los del frontend en desarrollo)."""
    origen = request.headers.get("origin")
    if origen is None:
        return
    propios: list[str] = request.app.state.settings.origenes_frontend
    if urlsplit(origen).netloc != request.headers.get("host") and origen not in propios:
        raise SinPermiso(SIN_CSRF)


def exigir_csrf(request: Request) -> None:
    """E18: toda escritura con cookie lleva una cabecera que un formulario ajeno no puede poner."""
    if request.headers.get(CABECERA_CSRF) != "1":
        raise SinPermiso(SIN_CSRF)
    exigir_mismo_origen(request)


async def lector(request: Request) -> Persona:
    persona = await _identidad(request).persona(
        request.cookies.get(COOKIE),
        renovar=request.headers.get(CABECERA_AUTOMATICA) != "1",
    )
    if persona is None:
        raise SinPersona
    if request.method in ESCRITURAS:
        exigir_csrf(request)
    return persona


async def aprobador(request: Request) -> Persona:
    persona = await lector(request)
    if persona.rol != "aprobador":
        raise SinPermiso
    return persona


async def _sin_persona(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=401,
        content={"detail": SIN_SESION},
        headers={"WWW-Authenticate": 'Cookie realm="agentguard"', "Cache-Control": "no-store"},
    )


async def _sin_permiso(request: Request, exc: Exception) -> JSONResponse:
    detalle = exc.detalle if isinstance(exc, SinPermiso) else SIN_PERMISO
    return JSONResponse(
        status_code=403, content={"detail": detalle}, headers={"Cache-Control": "no-store"}
    )


class SinCache:
    """E19: nada de lo que se responde a una persona con sesión queda en una caché."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _aplica(scope):
            await self.app(scope, receive, send)
            return

        async def enviar(mensaje: Message) -> None:
            if mensaje["type"] == "http.response.start":
                cabeceras = [
                    (k, v) for k, v in mensaje.get("headers", []) if k.lower() != b"cache-control"
                ]
                cabeceras.append((b"cache-control", b"no-store"))
                mensaje["headers"] = cabeceras
            await send(mensaje)

        await self.app(scope, receive, enviar)


def _aplica(scope: Scope) -> bool:
    ruta: str = scope.get("path", "")
    if not ruta.startswith("/api/"):
        return False
    if ruta.startswith("/api/v1/identidad"):
        return True
    for nombre, valor in scope.get("headers", []):
        if nombre == b"cookie" and COOKIE.encode("ascii") in valor:
            return True
    return False


def registrar(app: FastAPI) -> None:
    app.add_exception_handler(SinPersona, _sin_persona)
    app.add_exception_handler(SinPermiso, _sin_permiso)
