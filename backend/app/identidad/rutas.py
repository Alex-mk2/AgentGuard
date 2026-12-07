"""Rutas de la sesión de las personas (SPEC-0009 E1, E4, E17)."""

from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Depends, Request, Response
from fastapi import Path as Ruta
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.firma import ALGORITMOS
from app.identidad import claves
from app.identidad.almacen import Persona
from app.identidad.dependencias import (
    COOKIE,
    aprobador,
    exigir_csrf,
    exigir_mismo_origen,
    lector,
)
from app.identidad.passkeys import Passkeys, RegistroInvalido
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


# --- SPEC-0014 E5: passkeys de los aprobadores


class _RegistroPasskey(BaseModel):
    """Lo que manda el dashboard tras `navigator.credentials.create` (P-06)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[A-Za-z0-9_-]+$", min_length=16, max_length=1366)
    cliente: str = Field(pattern=r"^[A-Za-z0-9_-]+$", min_length=20, max_length=5462)
    clave_publica: str = Field(min_length=40, max_length=1400)
    algoritmo: Literal[-7, -8, -257]
    nombre: str = Field(min_length=1, max_length=40, pattern=r"^[^\x00-\x1f\x7f]+$")


def _passkeys(request: Request) -> Passkeys:
    passkeys: Passkeys = request.app.state.passkeys
    return passkeys


def _origen(request: Request) -> str | None:
    """El origen del dashboard tal como lo ve el navegador: la cabecera `Origin`, si es este
    mismo host. El `clientDataJSON` del registro tiene que traer exactamente ese."""
    origen = request.headers.get("origin")
    if origen is None:
        return None
    partes = urlsplit(origen)
    if partes.netloc != request.url.netloc or partes.scheme not in ("http", "https"):
        return None
    return f"{partes.scheme}://{partes.netloc}"


@router.post("/passkeys/desafio", responses={401: {}, 403: {}, 429: {}})
async def desafio_passkey(
    request: Request, persona: Annotated[Persona, Depends(aprobador)]
) -> JSONResponse:
    try:
        datos = _passkeys(request).desafio(persona.usuario, persona.nombre)
    except RegistroInvalido as error:
        return JSONResponse(status_code=error.codigo, content={"detail": error.detalle})
    propias = await _passkeys(request).listar(persona.usuario)
    return JSONResponse(
        content={
            **datos,
            "rp_id": request.url.hostname,
            "algoritmos": sorted(ALGORITMOS),
            "excluir": [p.id for p in propias],
        }
    )


@router.get("/passkeys", responses={401: {}, 403: {}, 503: {}})
async def listar_passkeys(
    request: Request, persona: Annotated[Persona, Depends(aprobador)]
) -> JSONResponse:
    passkeys = await _passkeys(request).listar(persona.usuario)
    return JSONResponse(content={"passkeys": [p.para_persona() for p in passkeys]})


@router.post("/passkeys", status_code=201, responses={401: {}, 403: {}, 409: {}, 422: {}})
async def registrar_passkey(
    request: Request,
    persona: Annotated[Persona, Depends(aprobador)],
    cuerpo: Annotated[Any, Body()] = None,
) -> JSONResponse:
    try:
        registro = _RegistroPasskey.model_validate(cuerpo)
    except ValidationError:
        return _invalido("Se esperaba el registro de una passkey.")
    origen = _origen(request)
    if origen is None:
        return _invalido("Falta el origen del dashboard.", "origen")
    try:
        passkey = await _passkeys(request).registrar(
            persona.usuario,
            origen,
            registro.id,
            registro.cliente,
            registro.clave_publica,
            registro.algoritmo,
            registro.nombre.strip() or "passkey",
        )
    except RegistroInvalido as error:
        if error.codigo == 422:
            return JSONResponse(
                status_code=422,
                content={"detail": [{"loc": ["body"], "msg": error.detalle, "type": error.tipo}]},
            )
        return JSONResponse(status_code=error.codigo, content={"detail": error.detalle})
    return JSONResponse(status_code=201, content=passkey.para_persona())


@router.delete("/passkeys/{id_passkey}", status_code=204, responses={401: {}, 403: {}, 404: {}})
async def borrar_passkey(
    request: Request,
    persona: Annotated[Persona, Depends(aprobador)],
    id_passkey: Annotated[str, Ruta(max_length=1366)],
) -> Response:
    if not await _passkeys(request).borrar(persona.usuario, id_passkey):
        return JSONResponse(status_code=404, content={"detail": "Passkey desconocida"})
    return Response(status_code=204)
