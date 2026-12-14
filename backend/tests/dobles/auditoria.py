"""Doble del almacén del historial (SPEC-0023): mismo contrato que `AlmacenHistorialPostgres`, en
memoria. `test_spec0023_integracion.py` comprueba el contrato contra Postgres."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime

from app.auditoria import Evento, Filtros
from app.core.errores import ServicioNoDisponible


class HistorialMemoria:
    def __init__(self) -> None:
        self.filas: list[Evento] = []
        self.caida = False  # True: como la base caída, todo lanza ServicioNoDisponible
        self._ultimo = 0

    def _base(self) -> None:
        if self.caida:
            raise ServicioNoDisponible("postgres")

    async def guardar(self, eventos: Sequence[Evento]) -> None:
        self._base()
        for evento in eventos:
            self._ultimo += 1
            self.filas.append(replace(evento, id=self._ultimo))

    async def listar(self, filtros: Filtros, limite: int) -> list[Evento]:
        self._base()
        vistas = [
            e
            for e in reversed(self.filas)
            if all(
                getattr(filtros, campo) is None or getattr(e, campo) == getattr(filtros, campo)
                for campo in ("agente", "parte", "resultado", "solicitud", "sesion")
            )
            and (filtros.desde is None or e.cuando >= filtros.desde)
            and (filtros.hasta is None or e.cuando <= filtros.hasta)
            and (filtros.antes is None or (e.id or 0) < filtros.antes)
        ]
        return [replace(e, horas_ms=None) for e in vistas[:limite]]

    async def obtener(self, id_evento: int) -> Evento | None:
        self._base()
        return next((e for e in self.filas if e.id == id_evento), None)

    async def purgar(self, antes_de: datetime, tanda: int) -> int:
        self._base()
        viejas = [e for e in self.filas if e.cuando < antes_de][:tanda]
        self.filas = [e for e in self.filas if e not in viejas]
        return len(viejas)
