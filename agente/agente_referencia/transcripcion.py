"""La transcripción de una corrida (SPEC-0012 P-04, E5).

Una línea JSON por evento con **todo** lo que entró a la ventana de contexto del modelo, sin
resumir: el prompt de sistema, la tarea, las herramientas que vio, lo que respondió y el texto
exacto de cada resultado. H3 (el secreto nunca llega al modelo) se comprueba contra esto.
"""

import json
from pathlib import Path
from typing import Any


class Transcripcion:
    def __init__(self, archivo: Path | None = None) -> None:
        self.archivo = archivo
        self.eventos: list[dict[str, Any]] = []
        if archivo is not None:
            archivo.parent.mkdir(parents=True, exist_ok=True)
            archivo.write_text("", encoding="utf-8")

    def registrar(self, tipo: str, **datos: Any) -> None:
        evento = {"tipo": tipo, **datos}
        self.eventos.append(evento)
        if self.archivo is not None:
            with self.archivo.open("a", encoding="utf-8") as salida:
                salida.write(json.dumps(evento, ensure_ascii=False) + "\n")

    def texto(self) -> str:
        """La transcripción entera como texto, para buscar secretos y sus variantes."""
        return "\n".join(json.dumps(e, ensure_ascii=False) for e in self.eventos)
