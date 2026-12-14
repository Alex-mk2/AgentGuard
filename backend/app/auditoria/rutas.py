"""Consulta del historial (SPEC-0023). Solo lectura: no hay rutas que escriban ni borren (E8).

`auditoria` no importa módulos de dominio (P-07): quién puede mirar lo dice quien arma la app."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import JSONResponse

from app.auditoria.almacen import Filtros
from app.auditoria.servicio import Historial

LIMITE = 50
MAX_LIMITE = 100
Texto = Annotated[str | None, Query(max_length=256)]


def _historial(request: Request) -> Historial:
    historial: Historial = request.app.state.historial
    return historial


def _con_zona(momento: datetime | None) -> datetime | None:
    return momento if momento is None or momento.tzinfo else momento.replace(tzinfo=UTC)


def crear_router(lector: Callable[..., Awaitable[Any]]) -> APIRouter:
    """`lector`: la dependencia que exige una persona con sesión (SPEC-0009)."""
    router = APIRouter(prefix="/auditoria", tags=["auditoria"], dependencies=[Depends(lector)])

    @router.get("/eventos", responses={401: {}, 503: {}})
    async def eventos(
        request: Request,
        agente: Texto = None,
        parte: Texto = None,
        resultado: Texto = None,
        solicitud: Texto = None,
        sesion: Texto = None,
        desde: datetime | None = None,
        hasta: datetime | None = None,
        antes: Annotated[int | None, Query(ge=1)] = None,
        limite: Annotated[int, Query(ge=1, le=MAX_LIMITE)] = LIMITE,
    ) -> JSONResponse:
        """E5 a E7: del más nuevo al más antiguo; `siguiente` es el cursor de la otra página."""
        filtros = Filtros(
            agente=agente or None,
            parte=parte or None,
            resultado=resultado or None,
            solicitud=solicitud or None,
            sesion=sesion or None,
            desde=_con_zona(desde),
            hasta=_con_zona(hasta),
            antes=antes,
        )
        vistos = await _historial(request).listar(filtros, limite + 1)
        pagina = vistos[:limite]
        siguiente = pagina[-1].id if len(vistos) > limite else None
        return JSONResponse(
            content={"eventos": [e.para_persona() for e in pagina], "siguiente": siguiente}
        )

    @router.get("/eventos/{id_evento}/horas", responses={401: {}, 404: {}, 503: {}})
    async def horas(
        request: Request, id_evento: Annotated[int, Path(ge=1, le=2**63 - 1)]
    ) -> JSONResponse:
        """E6b: la hora de cada repetición de una fila."""
        evento = await _historial(request).obtener(id_evento)
        if evento is None:
            return JSONResponse(status_code=404, content={"detail": "No existe ese evento"})
        return JSONResponse(
            content={"horas": [h.isoformat() for h in evento.horas()], "veces": evento.veces}
        )

    @router.get("/estado", responses={401: {}})
    async def estado(request: Request) -> JSONResponse:
        """RF-07: si se está guardando y cuánto no se pudo guardar."""
        return JSONResponse(content=_historial(request).estado())

    return router
