"""El cliente de la segunda opinión (SPEC-0013 P-01 a P-03), compartido por la Tríada y la
inspección.

La regla de oro vive aquí: **cualquier cosa que no sea un JSON exacto, a tiempo, es «sin
opinión»** (`None`), y quien llama decide como si no hubiera modelo. Nunca se lanza una excepción
hacia afuera por culpa del modelo, nunca se rescata JSON de texto libre y nunca se registra el
contenido ni la URL.

No importa `httpx` ni ningún módulo: el `Canal` lo arma `main.py` con `ClienteInterno` (la red
solo sale por `egresos`) y las pruebas con un modelo falso.
"""

import asyncio
import json
import logging
import time
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from app.opinion import instrucciones
from app.opinion.config import (
    ConfiguracionOpinion,
    ConfiguracionOpinionInvalida,
    cargar_configuracion,
)

logger = logging.getLogger("agentguard.opinion")

RUTA = "/v1/chat/completions"
MAX_BYTES = 64 * 1024  # lo que el canal acepta del modelo (lo aplica `ClienteInterno`)
MAX_RESPUESTA = 4096  # caracteres del `content`: el JSON esperado ocupa menos de 100
MAX_DESCRIPCION = 2000
MAX_PARAMETROS = 50

Motivo = Literal["caido", "tiempo", "invalida"]
MOTIVOS: tuple[Motivo, ...] = ("caido", "tiempo", "invalida")
Uso = Literal["triada", "inyeccion"]


class RespuestaCanal(Protocol):
    @property
    def estado(self) -> int: ...

    @property
    def datos(self) -> Any: ...


class Canal(Protocol):
    """Lo que la segunda opinión necesita de la red: `ClienteInterno` lo cumple."""

    async def pedir(
        self, metodo: str, ruta: str, cuerpo: Any = None, timeout_s: float = 5.0
    ) -> RespuestaCanal: ...

    async def cerrar(self) -> None: ...


# --- Lo único que se acepta del modelo (RF-02): estricto, sin campos de más.


class PatasModelo(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    datos_privados: bool
    no_confiable: bool
    salida_externa: bool


class VeredictoModelo(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    veredicto: Literal["inyeccion", "limpio"]


class SinOpinion(Exception):
    def __init__(self, motivo: Motivo) -> None:
        super().__init__(motivo)
        self.motivo: Motivo = motivo


class SegundaOpinion:
    """Apagada (sin `config` o con `error`) responde siempre `None` sin consultar a nadie."""

    def __init__(
        self,
        config: ConfiguracionOpinion | None = None,
        canal: Canal | None = None,
        error: str | None = None,
        reloj: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config if error is None else None
        self.canal = canal if self.config is not None else None
        self.error = error
        self.reloj = reloj
        self.contadores: Counter[str] = Counter()
        concurrencia = self.config.concurrencia if self.config is not None else 1
        self._semaforo = asyncio.Semaphore(concurrencia)

    @property
    def activa(self) -> bool:
        return self.config is not None and self.canal is not None

    @property
    def para_triada(self) -> ConfiguracionOpinion | None:
        """La configuración, si la Tríada debe consultar al modelo."""
        return self.config if self.activa and self.config and self.config.triada else None

    @property
    def para_inyeccion(self) -> ConfiguracionOpinion | None:
        return self.config if self.activa and self.config and self.config.inyeccion else None

    # --- las dos preguntas

    async def patas(
        self,
        nombre: str,
        descripcion: str,
        parametros: Sequence[str],
        tope_s: float | None = None,
    ) -> PatasModelo | None:
        """E1: ¿qué patas tiene esta herramienta? `None` = sin opinión."""
        config = self.para_triada
        if config is None:
            return None
        datos = {
            "herramienta": {
                "nombre": nombre,
                "descripcion": descripcion[:MAX_DESCRIPCION],
                "parametros": list(parametros[:MAX_PARAMETROS]),
            }
        }
        respuesta = await self._consultar("triada", instrucciones.TRIADA, datos, tope_s)
        return None if respuesta is None else self._validar(PatasModelo, respuesta, "triada")

    async def inyeccion(self, texto: str) -> bool | None:
        """E6: `True` = inyección, `False` = limpio (E8: no quita nada), `None` = sin opinión."""
        config = self.para_inyeccion
        if config is None or not texto.strip():
            return None
        datos = {"contenido": texto[: config.tope_texto]}
        respuesta = await self._consultar("inyeccion", instrucciones.INYECCION, datos, None)
        if respuesta is None:
            return None
        veredicto = self._validar(VeredictoModelo, respuesta, "inyeccion")
        return None if veredicto is None else veredicto.veredicto == "inyeccion"

    def anotar_suma(self) -> None:
        """Quien llama avisa cuando la opinión sumó algo (una señal o una pata)."""
        self.contadores["sumo"] += 1

    # --- el pedido

    async def _consultar(
        self, uso: Uso, sistema: str, datos: dict[str, Any], tope_s: float | None
    ) -> str | None:
        config, canal = self.config, self.canal
        if config is None or canal is None:
            return None
        tope = config.tope_s if tope_s is None else min(tope_s, config.tope_s)
        cuerpo = {
            "model": config.modelo,
            "temperature": 0,
            "stream": False,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": sistema},
                {"role": "user", "content": json.dumps(datos, ensure_ascii=False)},
            ],
        }
        self.contadores["consultas"] += 1
        inicio = self.reloj()
        try:
            # El tope incluye la espera del semáforo (P-03): con cola larga, «tiempo» y se sigue.
            return await asyncio.wait_for(self._pedir(canal, cuerpo, tope), tope)
        except SinOpinion as error:
            self._sin_opinion(uso, error.motivo, inicio)
        except TimeoutError:
            self._sin_opinion(uso, "tiempo", inicio)
        except Exception:  # cualquier falla del canal: el modelo no puede tumbar una petición
            self._sin_opinion(uso, "caido", inicio)
        return None

    async def _pedir(self, canal: Canal, cuerpo: dict[str, Any], tope: float) -> str:
        async with self._semaforo:
            respuesta = await canal.pedir("POST", RUTA, cuerpo, tope)
        if respuesta.estado != 200:
            raise SinOpinion("caido")
        try:
            contenido = respuesta.datos["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise SinOpinion("invalida") from None
        if not isinstance(contenido, str) or len(contenido) > MAX_RESPUESTA:
            raise SinOpinion("invalida")
        return contenido

    def _validar[T: BaseModel](self, esquema: type[T], contenido: str, uso: Uso) -> T | None:
        """JSON exacto o nada: sin rescatar un objeto de un texto con `<think>` o comentarios."""
        try:
            valor = esquema.model_validate(json.loads(contenido.strip()))
        except (ValueError, ValidationError):
            self._sin_opinion(uso, "invalida", None)
            return None
        self.contadores["respondidas"] += 1
        return valor

    def _sin_opinion(self, uso: Uso, motivo: Motivo, inicio: float | None) -> None:
        self.contadores[f"sin_opinion.{motivo}"] += 1
        ms = None if inicio is None else round((self.reloj() - inicio) * 1000)
        logger.warning("Sin segunda opinión (%s): %s, %s ms", uso, motivo, ms)

    # --- estado y cierre

    def estado(self) -> dict[str, Any]:
        """E13. Sin la URL (puede nombrar la red interna) ni contenido."""
        return {
            "activa": self.activa,
            "modelo": self.config.modelo if self.config is not None else None,
            "error": self.error,
            "triada": self.para_triada is not None,
            "inyeccion": self.para_inyeccion is not None,
            "consultas": self.contadores["consultas"],
            "respondidas": self.contadores["respondidas"],
            "sin_opinion": {m: self.contadores[f"sin_opinion.{m}"] for m in MOTIVOS},
            "sumo": self.contadores["sumo"],
        }

    async def cerrar(self) -> None:
        if self.canal is not None:
            await self.canal.cerrar()

    def __repr__(self) -> str:
        return f"SegundaOpinion(activa={self.activa})"


def crear_segunda_opinion(
    ruta: Path | None, abrir_canal: Callable[[ConfiguracionOpinion], Canal]
) -> SegundaOpinion:
    """Sin archivo: apagada (RF-01). Inválido: apagada con `error` y aviso; la app arranca igual.
    `abrir_canal` recibe la configuración ya validada (URL local, E14)."""
    if ruta is None:
        return SegundaOpinion()
    try:
        config = cargar_configuracion(ruta)
    except ConfiguracionOpinionInvalida as error:
        logger.error("Segunda opinión apagada, configuración inválida: %s", error)
        return SegundaOpinion(error=str(error))
    logger.info("Segunda opinión activa con el modelo «%s»", config.modelo)
    return SegundaOpinion(config, abrir_canal(config))
