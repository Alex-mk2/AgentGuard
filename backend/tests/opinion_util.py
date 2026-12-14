"""SPEC-0013 P-07: un modelo falso que cumple `Canal`, para no llamar nunca a un modelo real.

Responde según la pregunta (Tríada, inyección o aprobación), o falla de cada forma de E10.
Guarda lo que recibió para comprobar qué vio el modelo (truncado, sin `tools`, texto saneado).
"""

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from app.opinion import ConfiguracionOpinion, SegundaOpinion

Falla = Literal[
    "caido", "lento", "no_json", "think", "campo_de_mas", "enum_raro", "enorme", "estado_500"
]
FALLAS: tuple[Falla, ...] = (
    "caido",
    "lento",
    "no_json",
    "think",
    "campo_de_mas",
    "enum_raro",
    "enorme",
    "estado_500",
)
INOFENSIVA = {"datos_privados": False, "no_confiable": False, "salida_externa": False}
SIN_MARCAS = {"datos_sensibles": False, "destructiva": False, "dirige": False}


@dataclass(frozen=True)
class RespuestaFalsa:
    estado: int
    datos: Any


def completion(contenido: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": contenido}}]}


class ModeloFalso:
    """`veredicto`: lo que dice de todo contenido. `patas`: por nombre de herramienta (las demás,
    inofensivas). `marcas`: lo que dice de toda acción por aprobar (SPEC-0022). `falla`: falla
    siempre de esa forma. `demora`: segundos antes de responder."""

    def __init__(
        self,
        veredicto: str = "limpio",
        patas: dict[str, dict[str, bool]] | None = None,
        falla: Falla | None = None,
        demora: float = 0,
        marcas: dict[str, bool] | None = None,
    ) -> None:
        self.veredicto, self.patas, self.falla = veredicto, patas or {}, falla
        self.marcas = {**SIN_MARCAS, **(marcas or {})}
        self.demora = demora
        self.canceladas = 0  # consultas cortadas antes de responder (SPEC-0018 E4)
        self.recibidas: list[dict[str, Any]] = []
        self.cerrado = False

    def datos(self, indice: int = -1) -> dict[str, Any]:
        """El objeto JSON que vio el modelo en la consulta `indice`."""
        datos: dict[str, Any] = json.loads(self.recibidas[indice]["messages"][1]["content"])
        return datos

    async def pedir(
        self, metodo: str, ruta: str, cuerpo: Any = None, timeout_s: float = 5.0
    ) -> RespuestaFalsa:
        assert (metodo, ruta) == ("POST", "/v1/chat/completions")
        self.recibidas.append(cuerpo)
        datos = json.loads(cuerpo["messages"][1]["content"])
        if self.demora:
            try:
                await asyncio.sleep(self.demora)
            except asyncio.CancelledError:
                self.canceladas += 1
                raise
        if "herramienta" in datos:
            respuesta: dict[str, Any] = dict(
                self.patas.get(datos["herramienta"]["nombre"], INOFENSIVA)
            )
        elif "accion" in datos:
            respuesta = dict(self.marcas)
        else:
            respuesta = {"veredicto": self.veredicto}
        match self.falla:
            case None:
                return RespuestaFalsa(200, completion(json.dumps(respuesta)))
            case "caido":
                raise ConnectionError("modelo caído")
            case "lento":
                # Tarda mucho más que el tope de prueba; sin tope, la prueba falla por tiempo
                # (en vez de colgarse) y porque la respuesta llega válida.
                await asyncio.sleep(5)
                return RespuestaFalsa(200, completion(json.dumps(respuesta)))
            case "no_json":
                return RespuestaFalsa(200, completion("Claro, aquí va: limpio"))
            case "think":
                return RespuestaFalsa(
                    200, completion(f"<think>lo pienso</think>{json.dumps(respuesta)}")
                )
            case "campo_de_mas":
                return RespuestaFalsa(200, completion(json.dumps({**respuesta, "nota": "x"})))
            case "enum_raro":
                malo = {k: "quizas" for k in respuesta}
                return RespuestaFalsa(200, completion(json.dumps(malo)))
            case "enorme":
                return RespuestaFalsa(200, completion(json.dumps(respuesta) + " " * 100_000))
            case "estado_500":
                return RespuestaFalsa(500, {"error": "boom"})
        raise AssertionError(self.falla)

    async def cerrar(self) -> None:
        self.cerrado = True


def escribir_config(carpeta: Path, **cambios: Any) -> Path:
    """Un `SEGUNDA_OPINION_CONFIG` válido, con topes chicos para las pruebas."""
    datos = {"url": "http://modelo:11434", "modelo": "falso", "tope_s": 1, "calentar": False}
    datos.update(cambios)
    ruta = carpeta / "opinion.json"
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    return ruta


def opinion_de_prueba(modelo: ModeloFalso, **cambios: Any) -> SegundaOpinion:
    """Activa, con el modelo falso. `cambios` salta los rangos de la configuración (un `tope_s` de
    centésimas, para que `lento` no demore las pruebas)."""
    config = ConfiguracionOpinion(url="http://modelo:11434", modelo="falso")
    # Sin calentamiento: sumaría una consulta que las pruebas no esperan (SPEC-0018 P-07).
    valores = {"tope_s": 0.05, "tope_fondo_s": 0.05, "calentar": False, **cambios}
    return SegundaOpinion(config.model_copy(update=valores), modelo)
