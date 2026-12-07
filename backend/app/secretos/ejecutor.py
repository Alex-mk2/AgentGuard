"""La parte del broker que necesita el secreto (SPEC-0010 P-01).

`SecretBroker` gobierna la llamada (agente, sesión, permisos, límite, aprobación); un `Ejecutor`
hace lo único que necesita la credencial: obtenerla, armar la petición, enviarla y limpiar la
respuesta. Hay dos:
- `EjecutorLocal`: el código de siempre. Lo usan el modo integrado y el propio broker aparte, así
  la ejecución con credencial tiene una sola implementación.
- `EjecutorRemoto` (`remoto.py`): le pide la ejecución al broker aparte; aquí no hay secretos.
"""

from dataclasses import dataclass
from datetime import datetime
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
from app.firma import EstadoVerificacion
from app.secretos.config import Accion
from app.secretos.fuentes import FuenteRotativa, FuenteSecretos
from app.secretos.peticion import construir


class SinSecreto(Exception):
    """La acción declara un secreto que no está cargado (503)."""


class BrokerNoDisponible(Exception):
    """El broker aparte no respondió o respondió algo inesperado (503). Sin la URL."""


class AccionDesconocida(Exception):
    """El broker aparte no conoce la acción: las configuraciones no coinciden (503)."""


class BloqueadoEnBroker(Bloqueado):
    """Lo bloqueó la salida del broker aparte, no la de este proceso: se cuenta aquí también."""


class AprobacionNoVerificada(Exception):
    """SPEC-0014, SPEC-0015 E8: el broker aparte no encontró la firma de quien aprobó (403).
    `motivo` va al log, nunca al agente."""

    def __init__(self, motivo: str) -> None:
        super().__init__("aprobación no verificada")
        self.motivo = motivo


class AnuncioNoAceptado(Exception):
    """SPEC-0015 E1: el broker no guardó el anuncio. `motivo` (su código) va al log; la solicitud
    queda sin poder firmarse y el agente no se entera (P-02)."""

    def __init__(self, motivo: str) -> None:
        super().__init__("anuncio no aceptado")
        self.motivo = motivo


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

    async def ejecutar(
        self,
        accion: Accion,
        valores: dict[str, Valor],
        agente: str,
        solicitud: str | None = None,
    ) -> Resultado:
        """Lanza `SinSecreto`, `DestinoAlterado`, `Bloqueado`, `ErrorExterno` y, en remoto,
        `BrokerNoDisponible`, `AccionDesconocida`, `LimiteBroker` o `AprobacionNoVerificada`.
        `solicitud`: el id de la aprobación consumida; el broker aparte busca con él la firma
        hecha en su página (SPEC-0015 E8, P-06)."""
        ...

    async def anunciar(
        self,
        solicitud: str,
        accion: Accion,
        valores: dict[str, Valor],
        agente: str,
        vence: datetime,
    ) -> None:
        """SPEC-0015 E1, P-02: le cuenta al broker aparte qué se va a firmar. `vence`: el último
        momento en que la acción puede ejecutarse. En remoto lanza `BrokerNoDisponible` o
        `AnuncioNoAceptado`; el local no anuncia (no hay otro proceso que muestre la página)."""
        ...

    async def firmada_por(self, solicitud: str) -> tuple[bool, str | None]:
        """SPEC-0015 E6: (¿el broker conoce la solicitud?, quién la firmó). En remoto,
        `BrokerNoDisponible` si no responde; el local no tiene firmas."""
        ...

    async def verificacion(self) -> EstadoVerificacion | None:
        """SPEC-0014 P-05: si el broker aparte verifica las aprobaciones. `None` en modo
        integrado o con un broker anterior; en remoto, `BrokerNoDisponible` si no responde."""
        ...

    async def estado(self) -> dict[str, Any]:
        """`{"secretos": [nombres cargados], "acciones": [...] | None, "error": str | None,
        "fuente": EstadoFuente | None}` (SPEC-0011 E11). Nunca valores ni rutas del gestor."""
        ...

    async def cerrar(self) -> None: ...


class EjecutorLocal:
    """El secreto vive en este proceso. En el modo integrado, ese proceso es el principal (D-02);
    en el broker aparte, el contenedor `broker`."""

    remoto = False

    def __init__(self, fuente: FuenteSecretos, salida: Salida) -> None:
        self.fuente, self.salida = fuente, salida
        self._formas: tuple[bytes, ...] | None = None
        self._version = 0

    async def formas(self) -> tuple[bytes, ...]:
        """Variantes de **todos** los secretos cargados: se registran en el DLP de la salida
        (`dlp.secreto_cargado`) y limpian toda respuesta, también la de acciones sin secreto.

        SPEC-0011 P-05: con una `FuenteRotativa`, cada valor nuevo suma sus variantes y ninguna se
        quita: el valor anterior de un secreto rotado sigue bloqueado y limpiado (E6). Se lee solo
        la caché, así `/filtrar` nunca espera al gestor (E9)."""
        rotativa = self.fuente if isinstance(self.fuente, FuenteRotativa) else None
        version = rotativa.version if rotativa is not None else 0
        if self._formas is None or version != self._version:
            self._version = version
            nuevas: set[bytes] = set()
            for nombre in sorted(self.fuente.nombres()):
                if rotativa is not None:
                    secreto = rotativa.en_cache(nombre)
                else:
                    secreto = await self.fuente.obtener(nombre)
                if secreto is not None:
                    nuevas.update(variantes(secreto.get_secret_value()))
            todas = set(self._formas or ()) | nuevas
            self._formas = tuple(sorted(todas, key=len, reverse=True))
            self.salida.dlp.registrar_sensibles(nuevas)
        return self._formas

    async def preparar(self) -> None:
        await self.formas()

    async def tiene_secreto(self, nombre: str) -> bool:
        return nombre in self.fuente.nombres()

    async def ejecutar(
        self,
        accion: Accion,
        valores: dict[str, Valor],
        agente: str,
        solicitud: str | None = None,
    ) -> Resultado:
        """E11 de SPEC-0014: en modo integrado no hay otro proceso que verifique; el id se
        ignora. En el broker aparte, `servicio.py` consume el anuncio antes de llamar aquí."""
        del solicitud
        secreto = None
        if accion.secreto is not None:
            secreto = await self.fuente.obtener(accion.secreto)
            if secreto is None:
                raise SinSecreto(accion.secreto)
        formas = await self.formas()
        respuesta = await self.salida.enviar(construir(accion, valores, secreto), agente)
        return limpiar_respuesta(respuesta, formas)

    async def anunciar(
        self,
        solicitud: str,
        accion: Accion,
        valores: dict[str, Valor],
        agente: str,
        vence: datetime,
    ) -> None:
        return None

    async def firmada_por(self, solicitud: str) -> tuple[bool, str | None]:
        return (False, None)

    async def verificacion(self) -> EstadoVerificacion | None:
        return None

    async def estado(self) -> dict[str, Any]:
        estado_fuente = getattr(self.fuente, "estado", None)
        return {
            "secretos": sorted(self.fuente.nombres()),
            "acciones": None,
            "error": None,
            "fuente": estado_fuente().model_dump() if callable(estado_fuente) else None,
        }

    async def cerrar(self) -> None:
        return None


def limpiar_respuesta(respuesta: RespuestaExterna, formas: tuple[bytes, ...]) -> Resultado:
    cuerpo, cuerpo_limpiado = limpiar(respuesta.cuerpo, formas)
    cabeceras, cabeceras_limpiadas = limpiar_cabeceras(respuesta.cabeceras, formas)
    return Resultado(respuesta.estado, cabeceras, cuerpo, cuerpo_limpiado or cabeceras_limpiadas)
