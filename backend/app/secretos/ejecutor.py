"""La parte del broker que necesita el secreto (SPEC-0010 P-01).

`SecretBroker` gobierna la llamada (agente, sesión, permisos, límite, aprobación); un `Ejecutor`
hace lo único que necesita la credencial: obtenerla, armar la petición, enviarla y limpiar la
respuesta. Hay dos:
- `EjecutorLocal`: el código de siempre. Lo usan el modo integrado y el propio broker aparte, así
  la ejecución con credencial tiene una sola implementación.
- `EjecutorRemoto` (`remoto.py`): le pide la ejecución al broker aparte; aquí no hay secretos.
"""

from dataclasses import dataclass
from typing import Any, Protocol

from app.egresos import (
    Bloqueado,
    RespuestaExterna,
    Salida,
    Valor,
    limpiar,
    limpiar_cabeceras,
    variantes,
)
from app.secretos.config import Accion
from app.secretos.fuentes import FuenteSecretos
from app.secretos.peticion import construir


class SinSecreto(Exception):
    """La acción declara un secreto que no está cargado (503)."""


class BrokerNoDisponible(Exception):
    """El broker aparte no respondió o respondió algo inesperado (503). Sin la URL."""


class AccionDesconocida(Exception):
    """El broker aparte no conoce la acción: las configuraciones no coinciden (503)."""


class BloqueadoEnBroker(Bloqueado):
    """Lo bloqueó la salida del broker aparte, no la de este proceso: se cuenta aquí también."""


class LimiteBroker(Exception):
    """El broker aparte pasó su límite global por minuto (429)."""

    def __init__(self, espera_s: int) -> None:
        super().__init__("límite del broker")
        self.espera_s = espera_s


@dataclass(frozen=True)
class Resultado:
    """La respuesta de la API externa, ya limpia de secretos y con las cabeceras permitidas."""

    estado: int
    cabeceras: dict[str, str]
    cuerpo: bytes
    limpiado: bool


class Ejecutor(Protocol):
    remoto: bool

    async def preparar(self) -> None:
        """Lo que haga falta antes de la primera petición (registrar variantes en el DLP)."""
        ...

    async def tiene_secreto(self, nombre: str) -> bool: ...

    async def ejecutar(self, accion: Accion, valores: dict[str, Valor], agente: str) -> Resultado:
        """Lanza `SinSecreto`, `DestinoAlterado`, `Bloqueado`, `ErrorExterno` y, en remoto,
        `BrokerNoDisponible`, `AccionDesconocida` o `LimiteBroker`."""
        ...

    async def estado(self) -> dict[str, Any]:
        """`{"secretos": [nombres cargados], "acciones": [...] | None, "error": str | None}`.
        Nunca valores."""
        ...

    async def cerrar(self) -> None: ...


class EjecutorLocal:
    """El secreto vive en este proceso. En el modo integrado, ese proceso es el principal (D-02);
    en el broker aparte, el contenedor `broker`."""

    remoto = False

    def __init__(self, fuente: FuenteSecretos, salida: Salida) -> None:
        self.fuente, self.salida = fuente, salida
        self._formas: tuple[bytes, ...] | None = None

    async def formas(self) -> tuple[bytes, ...]:
        """Variantes de **todos** los secretos cargados: se registran en el DLP de la salida
        (`dlp.secreto_cargado`) y limpian toda respuesta, también la de acciones sin secreto."""
        if self._formas is None:
            formas: set[bytes] = set()
            for nombre in sorted(self.fuente.nombres()):
                secreto = await self.fuente.obtener(nombre)
                if secreto is not None:
                    formas.update(variantes(secreto.get_secret_value()))
            self._formas = tuple(sorted(formas, key=len, reverse=True))
            self.salida.dlp.registrar_sensibles(self._formas)
        return self._formas

    async def preparar(self) -> None:
        await self.formas()

    async def tiene_secreto(self, nombre: str) -> bool:
        return nombre in self.fuente.nombres()

    async def ejecutar(self, accion: Accion, valores: dict[str, Valor], agente: str) -> Resultado:
        secreto = None
        if accion.secreto is not None:
            secreto = await self.fuente.obtener(accion.secreto)
            if secreto is None:
                raise SinSecreto(accion.secreto)
        formas = await self.formas()
        respuesta = await self.salida.enviar(construir(accion, valores, secreto), agente)
        return limpiar_respuesta(respuesta, formas)

    async def estado(self) -> dict[str, Any]:
        return {"secretos": sorted(self.fuente.nombres()), "acciones": None, "error": None}

    async def cerrar(self) -> None:
        return None


def limpiar_respuesta(respuesta: RespuestaExterna, formas: tuple[bytes, ...]) -> Resultado:
    cuerpo, cuerpo_limpiado = limpiar(respuesta.cuerpo, formas)
    cabeceras, cabeceras_limpiadas = limpiar_cabeceras(respuesta.cabeceras, formas)
    return Resultado(respuesta.estado, cabeceras, cuerpo, cuerpo_limpiado or cabeceras_limpiadas)
