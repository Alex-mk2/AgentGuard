"""Límite global del broker aparte (SPEC-0010 E11, P-06).

No depende del agente que declara el proceso principal: si ese proceso está comprometido, puede
falsearlo. Ventana deslizante de 60 s en memoria; el broker corre con un solo worker.
"""

import math
import time
from collections import deque
from collections.abc import Callable

VENTANA_S = 60.0


class Limite:
    def __init__(self, por_minuto: int, reloj: Callable[[], float] = time.monotonic) -> None:
        self.por_minuto = por_minuto
        self._reloj = reloj
        self._marcas: deque[float] = deque()

    def permitir(self) -> int | None:
        """`None` si pasa (y lo cuenta); si no, los segundos enteros que hay que esperar."""
        ahora = self._reloj()
        while self._marcas and ahora - self._marcas[0] >= VENTANA_S:
            self._marcas.popleft()
        if len(self._marcas) >= self.por_minuto:
            return max(1, math.ceil(VENTANA_S - (ahora - self._marcas[0])))
        self._marcas.append(ahora)
        return None
