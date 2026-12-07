"""Rutas de la aprobación humana (SPEC-0006): bandeja, decisión, consulta del agente y estado."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Header, Path, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.agentes import RegistroAgentes, token_bearer
from app.aprobacion.puerta import REINTENTAR_S, Puerta, Rechazada
from app.firma import FirmaDecision
from app.identidad import Persona, aprobador, lector

router = APIRouter(prefix="/aprobacion", tags=["aprobacion"])

MAX_NOTA = 500
IdSolicitud = Annotated[str, Path(min_length=1, max_length=64)]


def _puerta(request: Request) -> Puerta:
    puerta: Puerta = request.app.state.puerta
    return puerta


def _agentes(request: Request) -> RegistroAgentes:
    agentes: RegistroAgentes = request.app.state.agentes
    return agentes


def _error(codigo: int, detalle: Any, cabeceras: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=codigo, content={"detail": detalle}, headers=cabeceras)


def _no_configurada(request: Request) -> JSONResponse | None:
    """Quien ve y decide es una persona con sesión (SPEC-0009); un token de agente da `401`: el
    agente no puede aprobarse a sí mismo (E6)."""
    if _puerta(request).error is not None:
        return _error(503, "Aprobación humana no configurada: revisa APROBACION_CONFIG")
    return None


@router.get("/solicitudes", responses={401: {}, 503: {}})
async def solicitudes(request: Request, _: Annotated[Persona, Depends(lector)]) -> JSONResponse:
    """E5: pendientes y últimas decididas, con lo necesario para decidir."""
    rechazo = _no_configurada(request)
    if rechazo is not None:
        return rechazo
    try:
        lista = await _puerta(request).listar()
    except Rechazada as error:
        return _error(error.codigo, error.detalle)
    return JSONResponse(content={"solicitudes": [s.para_aprobador() for s in lista]})


@router.get("/solicitudes/{id_solicitud}", responses={401: {}, 404: {}, 503: {}})
async def consultar(
    request: Request,
    id_solicitud: IdSolicitud,
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """E10: el agente dueño espera la decisión sin dejar una conexión abierta."""
    agente = _agentes(request).identificar(token_bearer(authorization))
    if agente is None:
        return _error(401, "Token de agente inválido", {"WWW-Authenticate": "Bearer"})
    puerta = _puerta(request)
    if puerta.error is not None:
        return _error(503, "Aprobación humana no configurada")
    try:
        solicitud = await puerta.consultar(id_solicitud, agente.id)
    except Rechazada as error:
        return _error(error.codigo, error.detalle)
    cabeceras = {"Retry-After": str(REINTENTAR_S)} if solicitud.estado == "pendiente" else None
    return JSONResponse(content=solicitud.para_agente(), headers=cabeceras)


@router.post(
    "/solicitudes/{id_solicitud}/decision", responses={401: {}, 404: {}, 409: {}, 422: {}, 503: {}}
)
async def decidir(
    request: Request,
    id_solicitud: IdSolicitud,
    persona: Annotated[Persona, Depends(aprobador)],
    cuerpo: Annotated[Any, Body()] = None,
) -> JSONResponse:
    """E6. El cuerpo se valida después de autenticar (patrón de SPEC-0003); el usuario queda en
    la decisión (SPEC-0009 E6)."""
    rechazo = _no_configurada(request)
    if rechazo is not None:
        return rechazo
    if not isinstance(cuerpo, dict) or set(cuerpo) - {"decision", "nota", "firma"}:
        return _invalido(
            'Se esperaba {"decision": "aprobar" | "negar", "nota": "...", "firma": {...}}.'
        )
    decision, nota = cuerpo.get("decision"), cuerpo.get("nota")
    if decision not in ("aprobar", "negar"):
        return _invalido("Uno de: aprobar, negar.", "decision")
    if nota is not None and (not isinstance(nota, str) or len(nota) > MAX_NOTA):
        return _invalido(f"Se esperaba un texto de hasta {MAX_NOTA} caracteres.", "nota")
    firma: FirmaDecision | None = None
    if cuerpo.get("firma") is not None:
        try:
            firma = FirmaDecision.model_validate(cuerpo["firma"])
        except ValidationError:
            # Sin el valor recibido (context.md §2): solo que la forma no es la esperada.
            return _invalido("La firma no tiene la forma esperada.", "firma")
    try:
        solicitud = await _puerta(request).decidir(
            id_solicitud, decision == "aprobar", nota, persona.usuario, firma
        )
    except Rechazada as error:
        if error.codigo == 422 and error.tipo is not None:
            return _error(
                422, [{"loc": ["body", "firma"], "msg": error.detalle, "type": error.tipo}]
            )
        return _error(error.codigo, error.detalle)
    return JSONResponse(content=solicitud.para_aprobador())


@router.post("/solicitudes/{id_solicitud}/desafio", responses={401: {}, 404: {}, 409: {}, 503: {}})
async def desafio(
    request: Request,
    id_solicitud: IdSolicitud,
    persona: Annotated[Persona, Depends(aprobador)],
) -> JSONResponse:
    """SPEC-0014 E7: lo que firma la passkey de quien aprueba. POST (con CSRF): fija el
    vencimiento de la firma."""
    rechazo = _no_configurada(request)
    if rechazo is not None:
        return rechazo
    try:
        return JSONResponse(content=await _puerta(request).desafio(id_solicitud, persona.usuario))
    except Rechazada as error:
        return _error(error.codigo, error.detalle)


@router.get("/estado", responses={401: {}})
async def estado(request: Request, _: Annotated[Persona, Depends(lector)]) -> JSONResponse:
    """E15. Responde aunque la configuración sea inválida: es donde se ve el motivo."""
    return JSONResponse(content=await _puerta(request).estado())


def _invalido(msg: str, campo: str | None = None) -> JSONResponse:
    loc = ["body", campo] if campo else ["body"]
    return _error(422, [{"loc": loc, "msg": msg, "type": "forma"}])
