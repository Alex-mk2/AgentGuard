"""La página de firma del broker (SPEC-0015 H1, H3; P-09 a P-11).

Corre en su propio socket (`FIRMA_PUERTO`, P-01) y es lo único del broker que habla con personas.
Sin token y sin sesión: ver una solicitud exige conocer su id (192 bits, RF-05) y firmarla exige
una passkey del archivo, con el origen de **esta** página (RF-03). Lo que muestra, lo que se firma
y lo que se ejecuta salen del mismo `Anuncio`.

Superficie acotada a propósito:
- HTML, JS y CSS son archivos del build de la página (`dist-firma`), nunca algo del principal
  (RF-02), con la CSP de P-11 y sin poder cargarse en un `iframe`;
- la API son cuatro operaciones en `/pagina/v1`, con modelos cerrados, `no-store` y un límite
  global por minuto;
- los `POST` exigen `Content-Type: application/json` y un `Origin` de `origenes_pagina`: otro
  sitio, el dashboard incluido, no puede ni intentarlo desde el navegador;
- ningún error refleja lo recibido, y ni la aserción ni el registro van al log (RF-06).
"""

import json
import logging
import re
from pathlib import Path
from typing import Annotated, Any

from fastapi import Body, FastAPI, Request
from fastapi import Path as Ruta
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import ValidationError
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.broker.limite import Limite
from app.core import version
from app.core.errores import registrar_manejadores
from app.core.tope import TopePeticion
from app.firma import (
    PATRON_SOLICITUD,
    Anuncios,
    Asercion,
    FirmaInvalida,
    PedidoRegistro,
    PedidoRegistroDesafio,
    Registro,
    RegistroRechazado,
)

auditoria = logging.getLogger("agentguard.broker.auditoria")

PREFIJO = "/pagina/v1"
POR_MINUTO = 60
MAX_BYTES = 64 * 1024  # una aserción o un registro caben de sobra
HTML = "firma.html"  # el build de `frontend/firma.html` (P-10)
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
CABECERAS = {
    "content-security-policy": CSP,
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
    "x-content-type-options": "nosniff",
}
# Solo nombres planos del build: sin `/`, sin empezar con `.`, con una extensión conocida.
NOMBRE_ASSET = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}$")
TIPOS = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}
SOLICITUD = re.compile(PATRON_SOLICITUD)
NO_CONOCIDA = "El broker no conoce esa solicitud, ya venció o ya se usó"


class Cabeceras:
    """P-11 en toda respuesta de la página, también en los errores; `no-store` en la API."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        api = scope["path"].startswith(f"{PREFIJO}/")

        async def enviar(mensaje: Message) -> None:
            if mensaje["type"] == "http.response.start":
                cabeceras = MutableHeaders(scope=mensaje)
                for nombre, valor in CABECERAS.items():
                    cabeceras[nombre] = valor
                if api:
                    cabeceras["cache-control"] = "no-store"
            await send(mensaje)

        await self.app(scope, receive, enviar)


def _error(estado: int, codigo: str, detalle: str, **extra: Any) -> JSONResponse:
    return JSONResponse(status_code=estado, content={"detail": detalle, "codigo": codigo, **extra})


def _invalido() -> JSONResponse:
    return _error(422, "forma", "Forma inválida")


def _auditar(evento: str, resultado: str, nivel: int = logging.INFO, **extra: str) -> None:
    """E12: una línea JSON. Nunca la aserción, el registro ni la clave."""
    registro = {"pagina": evento, "resultado": resultado, **extra}
    auditoria.log(nivel, json.dumps(registro, ensure_ascii=False))


def crear_app_pagina(anuncios: Anuncios, registro: Registro, dist: Path) -> FastAPI:
    verificador = anuncios.verificador
    limite = Limite(POR_MINUTO)
    app = FastAPI(
        title="AgentGuard: firma en el broker",
        version=version.VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    registrar_manejadores(app)
    app.add_middleware(TopePeticion, maximo=MAX_BYTES)
    app.add_middleware(Cabeceras)

    def revisar(request: Request) -> JSONResponse | None:
        """Límite, configuración y, en los `POST`, `Content-Type` y `Origin` (P-11)."""
        espera = limite.permitir()
        if espera is not None:
            respuesta = _error(429, "limite", "Demasiados pedidos: espera un momento")
            respuesta.headers["Retry-After"] = str(espera)
            return respuesta
        aprobadores = verificador.aprobadores
        if aprobadores is None or verificador.error is not None:
            return _error(503, "config", "La verificación de firmas no está configurada")
        if request.method == "POST":
            tipo = request.headers.get("content-type", "").split(";")[0].strip().lower()
            if tipo != "application/json":
                return _error(415, "tipo", "Se espera application/json")
            if request.headers.get("origin") not in aprobadores.origenes:
                return _error(403, "origen", "Pedido desde otro origen")
        return None

    @app.get(f"{PREFIJO}/solicitudes/{{solicitud}}")
    async def ver(
        request: Request, solicitud: Annotated[str, Ruta(max_length=128)]
    ) -> JSONResponse:
        """E3. Desconocida, vencida o usada: el mismo 404 (la página no distingue)."""
        if (rechazo := revisar(request)) is not None:
            return rechazo
        try:
            if not SOLICITUD.fullmatch(solicitud):
                raise FirmaInvalida("desconocida")
            vista = anuncios.vista(solicitud)
        except FirmaInvalida:
            return _error(404, "desconocida", NO_CONOCIDA)
        return JSONResponse(vista.model_dump(mode="json"))

    @app.post(f"{PREFIJO}/solicitudes/{{solicitud}}/firma")
    async def firmar(
        request: Request,
        solicitud: Annotated[str, Ruta(max_length=128)],
        cuerpo: Annotated[Any, Body()] = None,
    ) -> JSONResponse:
        """E4, E5: verifica con el origen de esta página y guarda solo quién firmó."""
        if (rechazo := revisar(request)) is not None:
            return rechazo
        try:
            asercion = Asercion.model_validate(cuerpo)
        except ValidationError:
            return _invalido()
        try:
            if not SOLICITUD.fullmatch(solicitud):
                raise FirmaInvalida("desconocida")
            vista = anuncios.vista(solicitud)
            usuario = anuncios.firmar(solicitud, asercion)
        except FirmaInvalida as error:
            if error.motivo == "desconocida":
                return _error(404, "desconocida", NO_CONOCIDA)
            _auditar("firma", "rechazada", logging.WARNING, motivo=error.motivo)
            if error.motivo == "ya-firmada":
                return _error(409, "ya_firmada", "La solicitud ya está firmada")
            if error.motivo == "config":
                return _error(503, "config", "La verificación de firmas no está configurada")
            return _error(403, "firma", "La firma no verifica", motivo=error.motivo)
        _auditar("firma", "aceptada", aprobador=usuario, agente=vista.agente, accion=vista.accion)
        return JSONResponse({"usuario": usuario})

    @app.post(f"{PREFIJO}/registro/desafio")
    async def desafio_registro(
        request: Request, cuerpo: Annotated[Any, Body()] = None
    ) -> JSONResponse:
        """E9, P-09: sin sesión; el desafío vale 5 minutos y una sola vez."""
        if (rechazo := revisar(request)) is not None:
            return rechazo
        try:
            pedido = PedidoRegistroDesafio.model_validate(cuerpo)
            desafio = registro.desafio(pedido.usuario, pedido.nombre)
        except ValidationError:
            return _invalido()
        except RegistroRechazado as error:
            return _rechazo_registro(error)
        return JSONResponse(desafio.model_dump())

    @app.post(f"{PREFIJO}/registro")
    async def registrar(request: Request, cuerpo: Annotated[Any, Body()] = None) -> JSONResponse:
        """E9: el bloque para `APROBADORES_CONFIG`, calculado por el broker. No guarda nada."""
        if (rechazo := revisar(request)) is not None:
            return rechazo
        try:
            pedido = PedidoRegistro.model_validate(cuerpo)
            bloque = registro.registrar(pedido)
        except ValidationError:
            return _invalido()
        except RegistroRechazado as error:
            _auditar("registro", "rechazado", logging.WARNING, motivo=error.motivo)
            return _rechazo_registro(error)
        _auditar("registro", "aceptado", usuario=bloque["usuario"])
        return JSONResponse({"bloque": bloque})

    # --- los archivos del build (P-10)

    @app.get("/firmar")
    @app.get("/registro")
    async def pagina() -> Response:
        """El id va en el fragmento (`/firmar#<id>`): no llega a ningún log ni a un `Referer`."""
        archivo = dist / HTML
        if not archivo.is_file():
            return _error(503, "sin_pagina", "La página de firma no está construida")
        # `no-cache`: tras actualizar el broker, un HTML viejo en caché pediría assets que ya no
        # están. Los assets llevan un hash en el nombre y pueden quedar en caché.
        return FileResponse(
            archivo, media_type="text/html; charset=utf-8", headers={"cache-control": "no-cache"}
        )

    @app.get("/assets/{nombre}")
    async def asset(nombre: Annotated[str, Ruta(max_length=128)]) -> Response:
        tipo = TIPOS.get(Path(nombre).suffix)
        archivo = dist / "assets" / nombre
        if tipo is None or not NOMBRE_ASSET.fullmatch(nombre) or not archivo.is_file():
            return _error(404, "no_encontrado", "No encontrado")
        return FileResponse(archivo, media_type=tipo)

    return app


def _rechazo_registro(error: RegistroRechazado) -> JSONResponse:
    if error.motivo == "config":
        return _error(503, "config", "La verificación de firmas no está configurada")
    if error.motivo == "tope":
        return _error(429, "limite", "Demasiados registros pendientes: prueba en unos minutos")
    if error.motivo == "nombre":
        return _error(422, "nombre", "El nombre no puede tener caracteres de control ni invisibles")
    if error.motivo == "desconocido":
        return _error(404, "desconocido", "El desafío de registro no existe o venció: pide otro")
    return _error(403, "registro", "El registro no verifica", motivo=error.motivo)
