"""`POST /api/v1/triada/analisis` (SPEC-0002 RF-01)."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from app.opinion import SegundaOpinion
from app.triada.analisis import analizar, analizar_con_opinion
from app.triada.modelos import Reporte
from app.triada.normalizar import ManifiestoInvalido

router = APIRouter(prefix="/triada", tags=["triada"])


@router.post("/analisis", response_model=Reporte, responses={422: {}, 413: {}})
async def analisis(request: Request, manifiesto: Annotated[Any, Body()]) -> Reporte | JSONResponse:
    """Recibe un manifiesto MCP (`tools/list`) o de AgentGuard y responde el reporte.

    No guarda nada (D-03). Es CPU pura y acotada (RF-06), así que corre en el bucle sin hilo aparte.
    Con la segunda opinión activa (SPEC-0013), además espera al modelo, con su tope total.
    """
    opinion: SegundaOpinion | None = getattr(request.app.state, "opinion", None)
    try:
        if opinion is not None and opinion.para_triada is not None:
            return await analizar_con_opinion(manifiesto, opinion)
        return analizar(manifiesto)
    except ManifiestoInvalido as error:
        return JSONResponse(status_code=422, content={"detail": error.errores})
