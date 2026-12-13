"""Caché de respuestas del modelo (SPEC-0018 H2, P-04).

La clave es la huella de lo que se le mandaría al modelo y el valor, la respuesta ya validada:
nunca el contenido. Con tope de entradas; sale la usada hace más tiempo.
"""

import hashlib
import json
from collections import OrderedDict
from typing import Any


def huella(uso: str, modelo: str, sistema: str, datos: dict[str, Any]) -> bytes:
    """RF-01. Como lista JSON, para que ningún reparto entre campos dé la misma huella."""
    texto = json.dumps([uso, modelo, sistema, datos], sort_keys=True)  # ASCII: admite suplentes
    return hashlib.sha256(texto.encode("ascii")).digest()


class Cache:
    """`maximo` 0: no guarda nada."""

    def __init__(self, maximo: int) -> None:
        self.maximo = maximo
        self._entradas: OrderedDict[bytes, object] = OrderedDict()

    def leer(self, clave: bytes) -> object | None:
        valor = self._entradas.get(clave)
        if valor is not None:
            self._entradas.move_to_end(clave)
        return valor

    def guardar(self, clave: bytes, valor: object) -> None:
        if self.maximo <= 0:
            return
        self._entradas[clave] = valor
        self._entradas.move_to_end(clave)
        while len(self._entradas) > self.maximo:
            self._entradas.popitem(last=False)

    def __len__(self) -> int:
        return len(self._entradas)
