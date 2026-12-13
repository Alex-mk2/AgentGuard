"""Consultas en segundo plano (SPEC-0018 P-02 y P-03).

Un solo trabajador que consulta únicamente cuando no hay ninguna consulta que decida. Si llega una,
cancela la que tiene en vuelo (cierra la conexión y el modelo deja de generar) y la reintenta
después. Solo se cancela la consulta al modelo, nunca lo que se hace con su respuesta.
"""

import asyncio
import logging
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

logger = logging.getLogger("agentguard.opinion")

MAXIMO = 100  # trabajos en espera, contando el que está en vuelo


@dataclass(frozen=True)
class Trabajo:
    consultar: Callable[[], Awaitable[object]]  # cancelable: se repite desde cero
    terminar: Callable[[object], Awaitable[None]]  # recibe lo que devolvió `consultar`


class Fondo:
    def __init__(self, maximo: int = MAXIMO) -> None:
        self.maximo = maximo
        self.descartadas = 0
        self._cola: deque[Trabajo] = deque()
        self._delante = 0  # consultas que deciden en curso
        self._libre = asyncio.Event()
        self._libre.set()
        self._vacia = asyncio.Event()
        self._vacia.set()
        self._consulta: asyncio.Future[object] | None = None
        self._trabajador: asyncio.Task[None] | None = None
        self._cerrado = False

    @property
    def pendientes(self) -> int:
        return len(self._cola)

    def encolar(self, trabajo: Trabajo) -> bool:
        """`False`: la cola está llena (o cerrada) y el trabajo se descarta (E5)."""
        if self._cerrado or len(self._cola) >= self.maximo:
            self.descartadas += 1
            return False
        self._cola.append(trabajo)
        self._vacia.clear()
        if self._trabajador is None or self._trabajador.done():
            self._trabajador = asyncio.create_task(self._correr())
        return True

    @asynccontextmanager
    async def delante(self) -> AsyncIterator[None]:
        """Mientras dure, el segundo plano no consulta (E4)."""
        self._delante += 1
        self._libre.clear()
        if self._consulta is not None:
            self._consulta.cancel()
        try:
            yield
        finally:
            self._delante -= 1
            if not self._delante:
                self._libre.set()

    async def vaciar(self) -> None:
        """Espera a que no quede nada pendiente."""
        await self._vacia.wait()

    async def cerrar(self) -> None:
        """RF-04: lo pendiente se cancela, sin esperar al modelo."""
        self._cerrado = True
        self._cola.clear()
        tareas = [t for t in (self._consulta, self._trabajador) if t is not None]
        for tarea in tareas:
            tarea.cancel()
        await asyncio.gather(*tareas, return_exceptions=True)
        self._vacia.set()

    async def _correr(self) -> None:
        try:
            while self._cola:
                while not self._libre.is_set():
                    await self._libre.wait()
                if not self._cola:
                    break
                trabajo = self._cola[0]
                consulta = asyncio.ensure_future(trabajo.consultar())
                self._consulta = consulta
                await asyncio.wait({consulta})
                self._consulta = None
                if consulta.cancelled():
                    continue  # cedió el paso: sigue en la cola
                self._cola.popleft()
                try:
                    await trabajo.terminar(consulta.result())
                except Exception as error:  # solo el tipo: el mensaje puede traer contenido
                    logger.warning("Falló un trabajo en segundo plano: %s", type(error).__name__)
        finally:
            if not self._cola:
                self._vacia.set()
