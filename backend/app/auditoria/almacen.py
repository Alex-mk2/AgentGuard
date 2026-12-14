"""Dónde vive el historial (SPEC-0023). Solo inserta, lee y purga: no hay `UPDATE`."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from app.auditoria.modelos import Evento
from app.base import ConexionPostgres


@dataclass(frozen=True)
class Filtros:
    agente: str | None = None
    parte: str | None = None
    resultado: str | None = None
    solicitud: str | None = None
    sesion: str | None = None
    desde: datetime | None = None
    hasta: datetime | None = None
    antes: int | None = None  # cursor: solo eventos con `id` menor


class AlmacenHistorial(Protocol):
    async def guardar(self, eventos: Sequence[Evento]) -> None: ...

    async def listar(self, filtros: Filtros, limite: int) -> list[Evento]:
        """Del más nuevo al más antiguo, sin las horas de las repeticiones."""
        ...

    async def obtener(self, id_evento: int) -> Evento | None:
        """Un evento con sus horas."""
        ...

    async def purgar(self, antes_de: datetime, tanda: int) -> int:
        """Borra hasta `tanda` eventos anteriores a `antes_de` y dice cuántos."""
        ...


_COLUMNAS = (
    "cuando, parte, resultado, agente, destino, sesion, solicitud, persona, detalle, veces, desde"
)
_IGUALES = ("agente", "parte", "resultado", "solicitud", "sesion")


class AlmacenHistorialPostgres:
    def __init__(self, base: ConexionPostgres) -> None:
        self.base = base

    async def guardar(self, eventos: Sequence[Evento]) -> None:
        if not eventos:
            return
        filas = [
            {
                "cuando": e.cuando.isoformat(),
                "parte": e.parte,
                "resultado": e.resultado,
                "agente": e.agente,
                "destino": e.destino,
                "sesion": e.sesion,
                "solicitud": e.solicitud,
                "persona": e.persona,
                "detalle": dict(e.detalle),
                "veces": e.veces,
                "desde": None if e.desde is None else e.desde.isoformat(),
                "horas_ms": None if e.horas_ms is None else list(e.horas_ms),
            }
            for e in eventos
        ]
        await self.base.execute(
            f"INSERT INTO eventos_auditoria ({_COLUMNAS}, horas_ms) "  # nosec B608
            f"SELECT {_COLUMNAS}, CASE WHEN jsonb_typeof(horas_ms) = 'array' THEN "
            "ARRAY(SELECT jsonb_array_elements_text(horas_ms)::integer) END "
            "FROM jsonb_to_recordset($1::jsonb) AS e(cuando timestamptz, parte text, "
            "resultado text, agente text, destino text, sesion text, solicitud text, "
            "persona text, detalle jsonb, veces integer, desde timestamptz, horas_ms jsonb)",
            json.dumps(filas, ensure_ascii=False),
        )

    async def listar(self, filtros: Filtros, limite: int) -> list[Evento]:
        condiciones: list[str] = []
        argumentos: list[Any] = []

        def agregar(condicion: str, valor: Any) -> None:
            argumentos.append(valor)
            condiciones.append(f"{condicion} ${len(argumentos)}")

        # Los nombres de columna son fijos; los valores van siempre como parámetros.
        for columna in _IGUALES:
            valor = getattr(filtros, columna)
            if valor is not None:
                agregar(f"{columna} =", valor)
        if filtros.desde is not None:
            agregar("cuando >=", filtros.desde)
        if filtros.hasta is not None:
            agregar("cuando <=", filtros.hasta)
        if filtros.antes is not None:
            agregar("id <", filtros.antes)
        donde = f" WHERE {' AND '.join(condiciones)}" if condiciones else ""
        argumentos.append(limite)
        filas = await self.base.fetch(
            f"SELECT id, {_COLUMNAS} FROM eventos_auditoria{donde} "  # nosec B608
            f"ORDER BY id DESC LIMIT ${len(argumentos)}",
            *argumentos,
        )
        return [_evento(fila) for fila in filas]

    async def obtener(self, id_evento: int) -> Evento | None:
        fila = await self.base.fetchrow(
            f"SELECT id, {_COLUMNAS}, horas_ms FROM eventos_auditoria WHERE id = $1",  # nosec B608
            id_evento,
        )
        return None if fila is None else _evento(fila)

    async def purgar(self, antes_de: datetime, tanda: int) -> int:
        resultado = await self.base.execute(
            "DELETE FROM eventos_auditoria WHERE id IN "
            "(SELECT id FROM eventos_auditoria WHERE cuando < $1 LIMIT $2)",
            antes_de,
            tanda,
        )
        return int(resultado.split()[-1])


def _evento(fila: dict[str, Any]) -> Evento:
    detalle = fila["detalle"]
    horas = fila.get("horas_ms")
    return Evento(
        id=fila["id"],
        cuando=fila["cuando"],
        parte=fila["parte"],
        resultado=fila["resultado"],
        agente=fila["agente"],
        destino=fila["destino"],
        sesion=fila["sesion"],
        solicitud=fila["solicitud"],
        persona=fila["persona"],
        detalle=json.loads(detalle) if isinstance(detalle, str) else dict(detalle),
        veces=fila["veces"],
        desde=fila["desde"],
        horas_ms=None if horas is None else tuple(horas),
    )
