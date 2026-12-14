"""Un evento del historial (SPEC-0023). Lo que viene del agente es entrada hostil: se recorta y
se sanea antes de guardarlo (RF-02)."""

import json
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

MAX_TEXTO = 256
MAX_DETALLE = 2048  # caracteres del `detalle` serializado
MAX_ELEMENTOS = 50
# Control, formato (invisibles), sustitutos, privados, sin asignar y separadores de línea.
CATEGORIAS_FUERA = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


@dataclass(frozen=True)
class Evento:
    """Una fila. `veces`, `desde` y `horas_ms` solo cambian en las que agrupan repeticiones."""

    cuando: datetime
    parte: str
    resultado: str
    agente: str | None = None
    destino: str | None = None
    sesion: str | None = None
    solicitud: str | None = None
    persona: str | None = None
    detalle: Mapping[str, Any] = field(default_factory=dict)
    veces: int = 1
    desde: datetime | None = None
    horas_ms: tuple[int, ...] | None = None
    id: int | None = None

    def horas(self) -> list[datetime]:
        """La hora de cada repetición que se conservó; en una fila suelta, la suya."""
        if self.desde is None:
            return [self.cuando]
        return [self.desde + timedelta(milliseconds=ms) for ms in self.horas_ms or ()]

    def para_persona(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "cuando": self.cuando.isoformat(),
            "desde": None if self.desde is None else self.desde.isoformat(),
            "veces": self.veces,
            "parte": self.parte,
            "resultado": self.resultado,
            "agente": self.agente,
            "destino": self.destino,
            "sesion": self.sesion,
            "solicitud": self.solicitud,
            "persona": self.persona,
            "detalle": dict(self.detalle),
        }


def limpio(texto: str) -> str:
    recortado = texto[: MAX_TEXTO * 4]  # no recorrer un texto enorme para quedarse con 256
    return "".join(c for c in recortado if unicodedata.category(c) not in CATEGORIAS_FUERA)[
        :MAX_TEXTO
    ]


def _sanear(valor: Any, profundidad: int = 0) -> Any:
    if valor is None or isinstance(valor, bool | int | float):
        return valor
    if isinstance(valor, str):
        return limpio(valor)
    if profundidad < 3 and isinstance(valor, list | tuple):
        return [_sanear(v, profundidad + 1) for v in valor[:MAX_ELEMENTOS]]
    if profundidad < 3 and isinstance(valor, dict):
        pares = list(valor.items())[:MAX_ELEMENTOS]
        return {limpio(str(k)): _sanear(v, profundidad + 1) for k, v in pares}
    return limpio(str(valor))


def detalle_limpio(valores: Mapping[str, Any]) -> dict[str, Any]:
    detalle = {limpio(str(k)): _sanear(v) for k, v in list(valores.items())[:MAX_ELEMENTOS]}
    if len(json.dumps(detalle, ensure_ascii=False, default=str)) > MAX_DETALLE:
        return {"recortado": True}
    return detalle
