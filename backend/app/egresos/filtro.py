"""Revisar y limpiar secretos sin tenerlos (SPEC-0010 P-03, E13, E13b).

En modo integrado, la salida conoce las variantes de los secretos (`Dlp.registrar_sensibles`) y
hace las dos cosas sola. En modo aparte, el proceso principal no tiene ningún secreto: le pregunta
al broker por un `FiltroSecretos`. Este módulo solo define el contrato; la implementación remota
vive en `app.secretos`, que es quien conoce al broker.
"""

from collections.abc import Sequence
from typing import Protocol

Cabeceras = list[tuple[str, str]]


class FiltroSecretos(Protocol):
    async def contiene(self, textos: Sequence[str]) -> bool:
        """Si algún texto contiene un secreto cargado completo (o una variante). Solo sí o no.
        Si no se puede saber, lanza `ErrorExterno(503)`: falla cerrado."""
        ...

    async def limpiar(self, cuerpo: bytes, cabeceras: Cabeceras) -> tuple[bytes, Cabeceras, bool]:
        """El cuerpo y las cabeceras con `[SECRETO]` en vez de cada variante, y si cambió algo.
        Si no se puede, lanza `ErrorExterno(503)`."""
        ...
