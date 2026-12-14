"""Logging de la app y log de acceso sin IP ni query string (SPEC-0001 RF-08).

Reemplaza el log de acceso de uvicorn, que registra la IP: arrancar con `--no-access-log`.
"""

import logging
import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("agentguard.acceso")


# Registran en INFO la URL completa de cada petición, con la query: puede traer un secreto
# inyectado (SPEC-0003 RF-03, `inyeccion.query`) y los parámetros del agente.
SILENCIADOS = ("httpx", "httpcore")


# SPEC-0023: los loggers que alimentan el historial, con la parte de la que habla cada uno. El del
# broker aparte no está: su log se queda en su proceso (P-3).
AUDITADOS = {
    "agentguard.secretos.auditoria": "secretos",
    "agentguard.egresos.auditoria": "egresos",
    "agentguard.inyeccion.auditoria": "inyeccion",
    "agentguard.aprobacion.auditoria": "aprobacion",
    "agentguard.mcp.auditoria": "mcp",
    "agentguard.identidad": "identidad",
}


class NivelDeConsola(logging.Filter):
    """SPEC-0023 P-02: los loggers auditados emiten desde `INFO` para que el historial no dependa
    de `LOG_LEVEL`; este filtro, puesto en la salida, deja en consola lo mismo que antes."""

    def __init__(self, minimo: int) -> None:
        super().__init__()
        self.minimo = minimo

    def filter(self, registro: logging.LogRecord) -> bool:
        return registro.name not in AUDITADOS or registro.levelno >= self.minimo


def configurar_logging(nivel: str = "INFO") -> None:
    logging.basicConfig(level=nivel, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for nombre in SILENCIADOS:
        logging.getLogger(nombre).setLevel(logging.WARNING)
    minimo = logging.getLevelNamesMapping()[nivel]
    for nombre in AUDITADOS:
        # Explícito: heredado de la raíz, el historial perdería eventos según cómo esté.
        logging.getLogger(nombre).setLevel(min(minimo, logging.INFO))
    for salida in logging.getLogger().handlers:
        for anterior in [f for f in salida.filters if isinstance(f, NivelDeConsola)]:
            salida.removeFilter(anterior)
        salida.addFilter(NivelDeConsola(minimo))


class RegistroAcceso:
    """Registra método, ruta, código y duración. Nunca la IP, la query string (puede traer tokens)
    ni el cuerpo."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        inicio = time.perf_counter()
        estado: int | str = "excepción"  # si no llega a enviarse respuesta desde aquí

        async def enviar(mensaje: Message) -> None:
            nonlocal estado
            if mensaje["type"] == "http.response.start":
                estado = mensaje["status"]
            await send(mensaje)

        try:
            await self.app(scope, receive, enviar)
        finally:
            duracion_ms = (time.perf_counter() - inicio) * 1000
            logger.info("%s %s %s %.0fms", scope["method"], scope["path"], estado, duracion_ms)
