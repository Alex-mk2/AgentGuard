"""Rutas de la sesión de las personas (SPEC-0009 E1, E4, E17)."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Request, Response
from fastapi.responses import JSONResponse

from app.identidad import claves
from app.identidad.almacen import Persona
from app.identidad.dependencias import (
    COOKIE,
    exigir_csrf,
    exigir_mismo_origen,
    lector,
)
from app.identidad.servicio import Bloqueado, CredencialesInvalidas, Identidad

router = APIRouter(prefix="/identidad", tags=["identidad"])

CREDENCIALES_INVALIDAS = "Usuario o clave incorrectos"
MAX_USUARIO = 64


def _identidad(request: Request) -> Identidad:
    identidad: Identidad = request.app.state.identidad
    return identidad


def _invalido(msg: str, campo: str | None = None) -> JSONResponse:
    """Como el resto de la API: nunca refleja lo recibido (RF-03)."""
    loc = ["body", campo] if campo else ["body"]
    return JSONResponse(
        status_code=422, content={"detail": [{"loc": loc, "msg": msg, "type": "forma"}]}
    )


@router.post("/sesion", status_code=204, responses={401: {}, 403: {}, 422: {}, 429: {}, 503: {}})
async def ingresar(request: Request, cuerpo: Annotated[Any, Body()] = None) -> Response:
    """E1. Sin cabecera CSRF (todavía no hay cookie que proteger), pero sí con el origen propio:
    un sitio ajeno no puede iniciar una sesión en el navegador de otro."""
    exigir_mismo_origen(request)
    if not isinstance(cuerpo, dict) or set(cuerpo) != {"usuario", "clave"}:
        return _invalido('Se esperaba {"usuario": "...", "clave": "..."}.')
    usuario, clave = cuerpo["usuario"], cuerpo["clave"]
    if not isinstance(usuario, str) or not 1 <= len(usuario) <= MAX_USUARIO:
        return _invalido(f"Se esperaba un texto de 1 a {MAX_USUARIO} caracteres.", "usuario")
    if not isinstance(clave, str) or not 1 <= len(clave) <= claves.MAXIMO_CLAVE:
        return _invalido(f"Se esperaba un texto de 1 a {claves.MAXIMO_CLAVE} caracteres.", "clave")
    ip = request.client.host if request.client is not None else "-"
    identidad = _identidad(request)
    try:
        valor = await identidad.ingresar(usuario, clave, ip)
    except Bloqueado as bloqueo:
        return JSONResponse(
            status_code=429,
            content={"detail": "Demasiados intentos fallidos; espera antes de reintentar"},
            headers={"Retry-After": str(bloqueo.segundos)},
        )
    except CredencialesInvalidas:
        return JSONResponse(status_code=401, content={"detail": CREDENCIALES_INVALIDAS})
    respuesta = Response(status_code=204)
    respuesta.set_cookie(
        COOKIE,
        valor,
        max_age=int(identidad.vigencia.maxima.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )
    return respuesta


@router.delete("/sesion", status_code=204, responses={403: {}})
async def salir(request: Request) -> Response:
    """E4. `204` también si la sesión ya no existía: salir siempre deja sin sesión."""
    exigir_csrf(request)
    await _identidad(request).salir(request.cookies.get(COOKIE))
    respuesta = Response(status_code=204)
    respuesta.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return respuesta


@router.get("/yo", responses={401: {}})
async def yo(persona: Annotated[Persona, Depends(lector)]) -> JSONResponse:
    return JSONResponse(
        content={"usuario": persona.usuario, "nombre": persona.nombre, "rol": persona.rol}
    )
