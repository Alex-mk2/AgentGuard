"""Un proceso, dos sockets: el canal y la página de firma (SPEC-0015 P-01, RF-01).

uvicorn sirve una sola app; esta reparte cada conexión por el **puerto local** del socket que la
recibió (`scope["server"]`), que pone el servidor y no depende de lo que mande el cliente (ni
`Host` ni ninguna cabecera). Así el puerto de la página nunca sirve el canal ni al revés, y las dos
apps comparten la memoria de anuncios sin red entre ellas. El ciclo de vida (fuente de secretos,
salida) es el del canal.

SPEC-0016 P-05: con TLS mutuo en el canal, un tercer socket solo en `127.0.0.1` responde la salud,
porque el healthcheck no tiene certificado de cliente. `escuchas` dice qué socket lleva qué TLS.
"""

from collections.abc import Sequence

from starlette.datastructures import State
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.arranque import Escucha


class Despacho:
    def __init__(
        self,
        canal: ASGIApp,
        pagina: ASGIApp,
        puerto_canal: int,
        puerto_pagina: int,
        escuchas: Sequence[Escucha] = (),
        salud: tuple[int, ASGIApp] | None = None,
    ) -> None:
        self.canal, self.pagina = canal, pagina
        self.escuchas = list(escuchas)
        self._apps = {puerto_canal: canal, puerto_pagina: pagina}
        if salud is not None:
            self._apps[salud[0]] = salud[1]

    @property
    def state(self) -> State:
        """El del canal: lo que leen las pruebas (`fuente_secretos`, `anuncios`)."""
        estado: State = self.canal.state  # type: ignore[attr-defined]
        return estado

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.canal(scope, receive, send)
            return
        servidor = scope.get("server")
        app = self._apps.get(servidor[1]) if servidor else None
        if app is not None:
            await app(scope, receive, send)
        elif scope["type"] == "http":
            await JSONResponse({"detail": "No encontrado"}, status_code=404)(scope, receive, send)
        else:
            await send({"type": "websocket.close", "code": 1008})
