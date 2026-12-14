"""El cliente de la segunda opinión (SPEC-0013 P-01 a P-03), compartido por la Tríada y la
inspección.

La regla de oro vive aquí: **cualquier cosa que no sea un JSON exacto, a tiempo, es «sin
opinión»** (`None`), y quien llama decide como si no hubiera modelo. Nunca se lanza una excepción
hacia afuera por culpa del modelo, nunca se rescata JSON de texto libre y nunca se registra el
contenido ni la URL.

SPEC-0018: una respuesta válida se guarda por la huella de lo que se mandó, y lo que no puede
cambiar una decisión se consulta en segundo plano, detrás de lo que sí.

No importa `httpx` ni ningún módulo: el `Canal` lo arma `main.py` con `ClienteInterno` (la red
solo sale por `egresos`) y las pruebas con un modelo falso.
"""

import asyncio
import json
import logging
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from app.opinion import instrucciones
from app.opinion.cache import Cache, huella
from app.opinion.config import (
    ConfiguracionOpinion,
    ConfiguracionOpinionInvalida,
    cargar_configuracion,
)
from app.opinion.fondo import Fondo, Trabajo

logger = logging.getLogger("agentguard.opinion")

RUTA = "/v1/chat/completions"
MAX_BYTES = 64 * 1024  # lo que el canal acepta del modelo (lo aplica `ClienteInterno`)
MAX_RESPUESTA = 4096  # caracteres del `content`: el JSON esperado ocupa menos de 100
MAX_DESCRIPCION = 2000
MAX_PARAMETROS = 50

Motivo = Literal["caido", "tiempo", "invalida"]
MOTIVOS: tuple[Motivo, ...] = ("caido", "tiempo", "invalida")
Uso = Literal["triada", "inyeccion", "aprobacion"]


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


class MarcasModelo(BaseModel):
    """SPEC-0022 E1: lo que el modelo puede decir de una acción pendiente. Sin texto libre."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    datos_sensibles: bool
    destructiva: bool
    dirige: bool

    def marcadas(self) -> tuple[str, ...]:
        return tuple(marca for marca, si in self if si)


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
        self._cache = Cache(self.config.cache if self.config is not None else 0)
        self.fondo = Fondo()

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

    @property
    def para_aprobacion(self) -> ConfiguracionOpinion | None:
        return self.config if self.activa and self.config and self.config.aprobacion else None

    # --- las preguntas

    def patas_en_cache(
        self, nombre: str, descripcion: str, parametros: Sequence[str]
    ) -> PatasModelo | None:
        """Lo que ya respondió sobre esta herramienta, sin consultarlo (SPEC-0018 E6)."""
        if self.para_triada is None:
            return None
        datos = _datos_herramienta(nombre, descripcion, parametros)
        return self._en_cache("triada", instrucciones.TRIADA, datos, PatasModelo)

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
        datos = _datos_herramienta(nombre, descripcion, parametros)
        tope = config.tope_s if tope_s is None else min(tope_s, config.tope_s)
        async with self.fondo.delante():
            return await self._preguntar(
                "triada", instrucciones.TRIADA, datos, PatasModelo, tope, cupo=True
            )

    def inyeccion_en_cache(self, texto: str) -> bool | None:
        """Como `inyeccion`, solo si ya lo respondió (SPEC-0018 E6)."""
        config = self.para_inyeccion
        if config is None:
            return None
        datos = {"contenido": texto[: config.tope_texto]}
        veredicto = self._en_cache("inyeccion", instrucciones.INYECCION, datos, VeredictoModelo)
        return None if veredicto is None else veredicto.veredicto == "inyeccion"

    async def inyeccion(self, texto: str) -> bool | None:
        """E6: `True` = inyección, `False` = limpio (E8: no quita nada), `None` = sin opinión."""
        config = self.para_inyeccion
        if config is None or not texto.strip():
            return None
        datos = {"contenido": texto[: config.tope_texto]}
        async with self.fondo.delante():
            veredicto = await self._preguntar(
                "inyeccion",
                instrucciones.INYECCION,
                datos,
                VeredictoModelo,
                config.tope_s,
                cupo=True,
            )
        return None if veredicto is None else veredicto.veredicto == "inyeccion"

    # --- en segundo plano (SPEC-0018 H1)

    def en_fondo(self, texto: str, al_sumar: Callable[[], Awaitable[None]]) -> None:
        """Como `inyeccion`, sin hacer esperar a nadie: `al_sumar` corre si dice «inyeccion»."""
        config = self.para_inyeccion
        if config is None or not texto.strip():
            return
        datos = {"contenido": texto[: config.tope_texto]}

        async def consultar() -> object:
            return await self._preguntar(
                "inyeccion",
                instrucciones.INYECCION,
                datos,
                VeredictoModelo,
                config.tope_fondo_s,
                cupo=False,
            )

        async def terminar(veredicto: object) -> None:
            if isinstance(veredicto, VeredictoModelo) and veredicto.veredicto == "inyeccion":
                await al_sumar()

        if not self.fondo.encolar(Trabajo(consultar, terminar)):
            logger.warning("Cola de la segunda opinión llena: consulta descartada")

    def marcas_en_fondo(
        self,
        metodo: str,
        destino: str,
        parametros: Mapping[str, Any],
        al_responder: Callable[[tuple[str, ...] | None], Awaitable[None]],
    ) -> bool:
        """SPEC-0022 E1, E5: las marcas de una acción que espera aprobación, sin hacer esperar
        a nadie. Cuando la consulta termina, `al_responder` recibe las marcas, o `None` sin
        opinión. `False`: apagada o cola llena, y no se llamará."""
        config = self.para_aprobacion
        if config is None:
            return False
        texto = json.dumps(parametros, ensure_ascii=False)[: config.tope_texto]
        datos = {"accion": {"metodo": metodo, "destino": destino, "parametros": texto}}

        async def consultar() -> object:
            return await self._preguntar(
                "aprobacion",
                instrucciones.APROBACION,
                datos,
                MarcasModelo,
                config.tope_fondo_s,
                cupo=False,
            )

        async def terminar(valor: object) -> None:
            marcas = valor.marcadas() if isinstance(valor, MarcasModelo) else None
            if marcas:
                self.anotar_suma()
            await al_responder(marcas)

        if not self.fondo.encolar(Trabajo(consultar, terminar)):
            logger.warning("Cola de la segunda opinión llena: consulta descartada")
            return False
        return True

    def arrancar(self) -> None:
        """E10: que el modelo cargue antes de que alguien lo necesite. No demora el arranque."""
        config, canal = self.config, self.canal
        if config is None or canal is None or not config.calentar:
            return
        cuerpo = self._cuerpo(config, instrucciones.INYECCION, {"contenido": "hola"})

        async def consultar() -> object:
            try:
                tope = config.tope_fondo_s
                await asyncio.wait_for(self._pedir(canal, cuerpo, tope), tope)
            except Exception as error:
                logger.warning("El modelo no respondió al calentarlo: %s", type(error).__name__)
            return None

        async def terminar(_: object) -> None:
            return None

        self.fondo.encolar(Trabajo(consultar, terminar))

    def anotar_suma(self) -> None:
        """Quien llama avisa cuando la opinión sumó algo (una señal o una pata)."""
        self.contadores["sumo"] += 1

    # --- el pedido

    def _en_cache[T: BaseModel](
        self, uso: Uso, sistema: str, datos: dict[str, Any], esquema: type[T]
    ) -> T | None:
        if self.config is None:
            return None
        valor = self._cache.leer(huella(uso, self.config.modelo, sistema, datos))
        if not isinstance(valor, esquema):
            return None
        self.contadores["cache"] += 1
        return valor

    async def _preguntar[T: BaseModel](
        self,
        uso: Uso,
        sistema: str,
        datos: dict[str, Any],
        esquema: type[T],
        tope: float,
        cupo: bool,
    ) -> T | None:
        """De la caché o del modelo; solo una respuesta válida se guarda (E7)."""
        config, canal = self.config, self.canal
        if config is None or canal is None:
            return None
        guardada = self._en_cache(uso, sistema, datos, esquema)
        if guardada is not None:
            return guardada
        cuerpo = self._cuerpo(config, sistema, datos)
        contenido = await self._consultar(uso, canal, cuerpo, tope, cupo)
        if contenido is None:
            return None
        valor = self._validar(esquema, contenido, uso)
        if valor is not None:
            self._cache.guardar(huella(uso, config.modelo, sistema, datos), valor)
        return valor

    @staticmethod
    def _cuerpo(
        config: ConfiguracionOpinion, sistema: str, datos: dict[str, Any]
    ) -> dict[str, Any]:
        # Solo se usa el JSON final: el razonamiento se paga en tiempo y no cambia la respuesta.
        razonamiento = {} if config.razonar else {"reasoning_effort": "none"}
        return {
            **razonamiento,
            "model": config.modelo,
            "temperature": 0,
            "stream": False,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": sistema},
                {"role": "user", "content": json.dumps(datos, ensure_ascii=False)},
            ],
        }

    async def _consultar(
        self, uso: Uso, canal: Canal, cuerpo: dict[str, Any], tope: float, cupo: bool
    ) -> str | None:
        """`cupo`: las que deciden esperan el semáforo; el segundo plano va de a una por su
        cuenta (SPEC-0018 P-02)."""
        self.contadores["consultas"] += 1
        inicio = self.reloj()
        pedido = self._con_cupo if cupo else self._pedir
        try:
            # El tope incluye la espera del semáforo (P-03): con cola larga, «tiempo» y se sigue.
            return await asyncio.wait_for(pedido(canal, cuerpo, tope), tope)
        except asyncio.CancelledError:
            self.contadores["consultas"] -= 1  # cedió el paso: no es una consulta hecha
            raise
        except SinOpinion as error:
            self._sin_opinion(uso, error.motivo, inicio)
        except TimeoutError:
            self._sin_opinion(uso, "tiempo", inicio)
        except Exception:  # cualquier falla del canal: el modelo no puede tumbar una petición
            self._sin_opinion(uso, "caido", inicio)
        return None

    async def _con_cupo(self, canal: Canal, cuerpo: dict[str, Any], tope: float) -> str:
        async with self._semaforo:
            return await self._pedir(canal, cuerpo, tope)

    async def _pedir(self, canal: Canal, cuerpo: dict[str, Any], tope: float) -> str:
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
            "aprobacion": self.para_aprobacion is not None,  # SPEC-0022 E9
            "consultas": self.contadores["consultas"],
            "respondidas": self.contadores["respondidas"],
            "sin_opinion": {m: self.contadores[f"sin_opinion.{m}"] for m in MOTIVOS},
            "sumo": self.contadores["sumo"],
            "cache": self.contadores["cache"],  # SPEC-0018 E12
            "fondo": {"pendientes": self.fondo.pendientes, "descartadas": self.fondo.descartadas},
        }

    async def vaciar(self) -> None:
        """Espera a que el segundo plano no tenga nada pendiente."""
        await self.fondo.vaciar()

    async def cerrar(self) -> None:
        await self.fondo.cerrar()
        if self.canal is not None:
            await self.canal.cerrar()

    def __repr__(self) -> str:
        return f"SegundaOpinion(activa={self.activa})"


def _datos_herramienta(nombre: str, descripcion: str, parametros: Sequence[str]) -> dict[str, Any]:
    return {
        "herramienta": {
            "nombre": nombre,
            "descripcion": descripcion[:MAX_DESCRIPCION],
            "parametros": list(parametros[:MAX_PARAMETROS]),
        }
    }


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
