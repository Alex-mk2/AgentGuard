"""Ayudas para las pruebas de SPEC-0023."""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from app.auditoria import Evento, Historial
from tests.dobles.auditoria import HistorialMemoria

INICIO = datetime(2026, 12, 14, 15, 0, tzinfo=UTC)


class Reloj:
    """El reloj de las ventanas y el de las horas, movidos a mano."""

    def __init__(self) -> None:
        self.segundos = 0.0

    def __call__(self) -> float:
        return self.segundos

    def avanzar(self, segundos: float) -> None:
        self.segundos += segundos

    def hora(self) -> datetime:
        return INICIO + timedelta(seconds=self.segundos)


def rechazo(reloj: Reloj, **cambios: Any) -> Evento:
    """Un `429`: agrupable."""
    valores: dict[str, Any] = {
        "cuando": reloj.hora(),
        "parte": "secretos",
        "resultado": "429",
        "agente": "demo",
        "destino": "github.crear_issue",
        **cambios,
    }
    return Evento(**valores)


def ejecucion(reloj: Reloj, **cambios: Any) -> Evento:
    """Se intentó el envío (`ms`): va sola."""
    return rechazo(reloj, resultado="201", detalle={"ms": 12}, **cambios)


def nuevo_historial() -> tuple[Historial, HistorialMemoria, Reloj]:
    almacen, reloj = HistorialMemoria(), Reloj()
    return Historial(almacen, reloj=reloj, ahora=reloj.hora), almacen, reloj


def historial_en_memoria(cliente: TestClient) -> HistorialMemoria:
    """Cambia el almacén de una app armada con ayudas que no lo reciben. Antes de arrancarla."""
    almacen = HistorialMemoria()
    cliente.app.state.historial.almacen = almacen  # type: ignore[attr-defined]
    return almacen


def guardado(cliente: TestClient) -> list[Evento]:
    """Todo lo anotado, también las repeticiones que aún esperan cerrar su ventana."""
    historial: Historial = cliente.app.state.historial  # type: ignore[attr-defined]
    assert cliente.portal is not None
    historial.cerrar_ventanas(todas=True)
    cliente.portal.call(historial.vaciar)
    almacen: HistorialMemoria = historial.almacen  # type: ignore[assignment]
    return list(almacen.filas)
